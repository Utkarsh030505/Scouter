"""Offline tests for Streamlit Community Cloud deployment readiness and DEPLOYED guards."""

from __future__ import annotations

import logging
import tomllib
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import app as scout_app
import httpx
import pytest
import respx
from streamlit.testing.v1 import AppTest
from tests.unit.test_app_hitl import (
    _build_fake_ui_resources,
    _make_software_engineer_postings,
)

from scout.agent.tools import ToolRuntimeContext, make_search_jobs_tool
from scout.config import Settings
from scout.infra.jobs.adzuna import AdzunaProvider
from scout.infra.jobs.base import ProviderRateLimited, SearchResult
from scout.infra.jobs.cache import AdzunaCallBudget, AdzunaDiskCache
from scout.infra.llm_gateway import LLMGateway, _record_daily_call
from scout.ui_helpers import (
    apply_deployed_mode_policy,
    bridge_streamlit_secrets,
    build_ui_resources,
    cooldown_remaining_seconds,
    extract_settings_secrets,
    format_friendly_error,
    requires_passcode_lockdown,
    set_ui_resource_factory,
    try_claim_total_run,
)

_ROOT = Path(__file__).resolve().parents[2]
_APP_PATH = str(_ROOT / "app.py")


@pytest.fixture(autouse=True)
def _reset_ui_and_env(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Keep UI cache/factory and deployment env vars isolated per test."""
    scout_app.clear_ui_cache()
    set_ui_resource_factory(None)
    for key in (
        "DEPLOYED",
        "ALLOW_PUBLIC_ACCESS",
        "ALLOW_LIVE_JOBS",
        "APP_PASSCODE",
        "APP_MAX_RUNS",
        "APP_MAX_TOTAL_RUNS",
        "APP_RUN_COOLDOWN_SECONDS",
        "JOBS_MODE",
        "GEMINI_API_KEY",
        "ADZUNA_APP_ID",
        "ADZUNA_APP_KEY",
        "_SCOUT_TEST_CUSTOM",
    ):
        monkeypatch.delenv(key, raising=False)
    yield
    scout_app.clear_ui_cache()
    set_ui_resource_factory(None)


def test_requirements_txt_matches_pyproject_pins_and_secrets_gitignored() -> None:
    pyproject = tomllib.loads((_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    expected_deps = set(pyproject["project"]["dependencies"]) | set(
        pyproject["project"]["optional-dependencies"]["ui"]
    )
    req_lines = [
        line.strip()
        for line in (_ROOT / "requirements.txt").read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.strip().startswith("#")
    ]
    assert "-e ." in req_lines or "." in req_lines
    pinned = {line for line in req_lines if line not in {"-e .", "."}}
    assert expected_deps.issubset(pinned)
    assert pinned == expected_deps

    gitignore = (_ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()
    assert ".streamlit/secrets.toml" in gitignore
    assert (_ROOT / ".streamlit" / "secrets.toml.example").is_file()


def test_secrets_bridge_populates_unset_env_vars_and_handles_missing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake_env: dict[str, str] = {"GEMINI_API_KEY": "already-set-in-env"}
    fake_secrets = {
        "GEMINI_API_KEY": "ignored-because-already-set",
        "DEPLOYED": True,
        "ALLOW_LIVE_JOBS": False,
        "APP_PASSCODE": "cloud-pass-123",
        "APP_MAX_RUNS": 3,
        "nested_table": {"sub": "ignored"},
    }
    added = bridge_streamlit_secrets(fake_secrets, environ=fake_env)
    assert added == 4
    assert fake_env["GEMINI_API_KEY"] == "already-set-in-env"
    assert fake_env["DEPLOYED"] == "true"
    assert fake_env["ALLOW_LIVE_JOBS"] == "false"
    assert fake_env["APP_PASSCODE"] == "cloud-pass-123"
    assert fake_env["APP_MAX_RUNS"] == "3"
    assert "nested_table" not in fake_env

    # Missing secrets file / failing st.secrets accessor must degrade safely cleanly
    class _BrokenSecrets:
        def keys(self):
            raise FileNotFoundError("No secrets file found.")

    assert bridge_streamlit_secrets(_BrokenSecrets(), environ={}) == 0

    # Real app.py integration via st.secrets without factory injection
    monkeypatch.chdir(_ROOT)
    at = AppTest.from_file(_APP_PATH, default_timeout=30)
    at.secrets["DEPLOYED"] = "true"
    at.secrets["APP_PASSCODE"] = "bridge-pass-9"
    at.secrets["JOBS_MODE"] = "live"
    at.secrets["ALLOW_LIVE_JOBS"] = "false"
    at.secrets["GEMINI_API_KEY"] = "fake-gemini-key-value"
    at.run()
    assert not at.exception
    sidebar_text = "\n".join(t.value for t in at.sidebar.text)
    assert "Jobs mode: replay" in sidebar_text
    assert any("replay mode" in info.value.lower() for info in at.info)
    assert any("enter the configured access passcode" in w.value.lower() for w in at.warning)

    pass_input = next(ti for ti in at.sidebar.text_input if "passcode" in ti.label.lower())
    pass_input.set_value("bridge-pass-9").run()
    assert not at.exception
    assert any(b.label == "Run analysis" for b in at.button)


def test_deployed_guards_refuse_without_passcode_and_on_wrong_passcode() -> None:
    # 1. DEPLOYED=true without APP_PASSCODE refuses completely before rendering request form
    res_no_pass, _ = _build_fake_ui_resources()
    res_no_pass.settings = res_no_pass.settings.model_copy(
        update={"deployed": True, "app_passcode": None}
    )
    set_ui_resource_factory(lambda: res_no_pass)

    at_locked = AppTest.from_file(_APP_PATH, default_timeout=30)
    at_locked.run()
    assert not at_locked.exception
    assert any("requires app_passcode" in e.value.lower() for e in at_locked.error)
    assert not any(b.label == "Run analysis" for b in at_locked.button)

    # 2. DEPLOYED=true with wrong passcode keeps access locked and reports incorrect passcode
    scout_app.clear_ui_cache()
    res_auth, gw_auth = _build_fake_ui_resources(app_passcode="secret-cloud-42")
    res_auth.settings = res_auth.settings.model_copy(update={"deployed": True})
    set_ui_resource_factory(lambda: res_auth)

    at_auth = AppTest.from_file(_APP_PATH, default_timeout=30)
    at_auth.run()
    assert not any(b.label == "Run analysis" for b in at_auth.button)

    pass_input = next(ti for ti in at_auth.sidebar.text_input if "passcode" in ti.label.lower())
    pass_input.set_value("wrong-guess").run()
    assert any("incorrect access passcode" in w.value.lower() for w in at_auth.warning)
    assert not any(b.label == "Run analysis" for b in at_auth.button)
    assert gw_auth.total_calls == 0

    pass_input = next(ti for ti in at_auth.sidebar.text_input if "passcode" in ti.label.lower())
    pass_input.set_value("secret-cloud-42").run()
    assert any(b.label == "Run analysis" for b in at_auth.button)


def test_deployed_forces_replay_unless_allow_live_jobs_enabled() -> None:
    # Policy check: DEPLOYED=true forces replay unless ALLOW_LIVE_JOBS=true
    s_forced = apply_deployed_mode_policy(
        Settings(_env_file=None, deployed=True, jobs_mode="live", allow_live_jobs=False)
    )
    assert s_forced.jobs_mode == "replay"
    s_live_allowed = apply_deployed_mode_policy(
        Settings(_env_file=None, deployed=True, jobs_mode="live", allow_live_jobs=True)
    )
    assert s_live_allowed.jobs_mode == "live"

    # AppTest verification of forced replay banner + sidebar mode
    res, _ = _build_fake_ui_resources(app_passcode="demo-pass")
    res.settings = res.settings.model_copy(
        update={"deployed": True, "jobs_mode": "live", "allow_live_jobs": False}
    )
    set_ui_resource_factory(lambda: res)

    at = AppTest.from_file(_APP_PATH, default_timeout=30)
    at.run()
    assert not at.exception
    assert any("Jobs mode: replay" in t.value for t in at.sidebar.text)
    assert any("replay mode" in info.value.lower() for info in at.info)


def test_deployed_missing_secrets_gives_friendly_message_with_no_paths_or_keys(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Unit scrubbing guarantees keys, paths, query strings, and tracebacks never render
    cfg = Settings(
        _env_file=None,
        deployed=True,
        app_passcode="cloud-pass-secret",
        gemini_api_key="AIzaSyFakeKeyDoNotLeak12345",
        adzuna_app_id="appid99",
        adzuna_app_key="appkey99",
    )
    scrub = extract_settings_secrets(cfg)
    msg = format_friendly_error(
        r"File C:\Users\alice\secret.json?app_key=appkey99 failed for AIzaSyFakeKeyDoNotLeak12345",
        secrets_to_scrub=scrub,
    )
    assert "AIzaSyFakeKeyDoNotLeak12345" not in msg
    assert "appkey99" not in msg
    assert "C:\\Users" not in msg
    assert "?app_key" not in msg

    # AppTest with REAL build_ui_resources and missing GEMINI_API_KEY -> friendly message, no trace
    monkeypatch.setenv("GEMINI_API_KEY", "")
    at = AppTest.from_file(_APP_PATH, default_timeout=30)
    at.secrets["DEPLOYED"] = "true"
    at.secrets["APP_PASSCODE"] = "demo-pass-1"
    at.secrets["JOBS_MODE"] = "replay"
    at.run()
    assert not at.exception

    pass_input = next(ti for ti in at.sidebar.text_input if "passcode" in ti.label.lower())
    pass_input.set_value("demo-pass-1").run()

    at.text_input[0].set_value("Data Analyst, Bangalore")
    next(b for b in at.button if b.label == "Run analysis").click().run()
    assert not at.exception
    assert len(at.error) >= 1
    rendered_errors = "\n".join(e.value for e in at.error)
    assert "gemini_api_key" in rendered_errors.lower()
    assert "traceback" not in rendered_errors.lower()
    assert "b:\\" not in rendered_errors.lower()
    assert "c:\\" not in rendered_errors.lower()


def test_deployed_live_path_uses_live_adzuna_and_enforces_passcode(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    # 1. Real build_ui_resources in deployed live mode builds AdzunaProvider(live) + LLMGateway
    monkeypatch.setenv("DEPLOYED", "true")
    monkeypatch.setenv("ALLOW_LIVE_JOBS", "true")
    monkeypatch.setenv("JOBS_MODE", "live")
    monkeypatch.setenv("APP_PASSCODE", "live-pass-42")
    monkeypatch.setenv("GEMINI_API_KEY", "AIzaFakeLiveKey999")
    monkeypatch.setenv("ADZUNA_APP_ID", "adzuna_id_999")
    monkeypatch.setenv("ADZUNA_APP_KEY", "adzuna_key_999")
    monkeypatch.setenv("CACHE_DIR", str(tmp_path / "missing_cache"))

    real_res = build_ui_resources()
    assert isinstance(real_res.provider, AdzunaProvider)
    assert real_res.provider._mode == "live"
    assert isinstance(real_res.gateway, LLMGateway)
    assert real_res.settings.jobs_mode == "live"

    # 2. AppTest end-to-end with live AdzunaProvider subclass (fake transport) and fake LLM
    class _FakeLiveAdzunaProvider(AdzunaProvider):
        def __init__(self) -> None:
            super().__init__(
                app_id="adzuna_id_999",
                app_key="adzuna_key_999",
                mode="live",
                disk_cache=None,
                call_budget=None,
            )
            self.calls: list[dict[str, Any]] = []

        def search(self, **kwargs: Any) -> SearchResult:
            self.calls.append(kwargs)
            return SearchResult(
                count=35,
                postings=_make_software_engineer_postings(),
                replayed_from_cache=False,
            )

    live_provider = _FakeLiveAdzunaProvider()
    res, gw = _build_fake_ui_resources(app_passcode="live-pass-42")
    res.provider = live_provider
    res.settings = Settings(
        _env_file=None,
        deployed=True,
        allow_live_jobs=True,
        jobs_mode="live",
        app_passcode="live-pass-42",
        gemini_api_key="AIzaFakeLiveKey999",
        adzuna_app_id="adzuna_id_999",
        adzuna_app_key="adzuna_key_999",
        cache_dir=tmp_path / "missing_cache",
    )
    from scout.agent.graph import GraphDeps, build_graph, make_checkpointer

    res.graph = build_graph(
        GraphDeps(
            settings=res.settings,
            llm_gateway=gw,
            jobs_provider=live_provider,
            call_budget=None,
        ),
        checkpointer=make_checkpointer(),
    )
    set_ui_resource_factory(lambda: res)

    at = AppTest.from_file(_APP_PATH, default_timeout=30)
    at.run()
    assert not at.exception
    # Passcode required before access
    assert not any(b.label == "Run analysis" for b in at.button)

    pass_input = next(ti for ti in at.sidebar.text_input if "passcode" in ti.label.lower())
    pass_input.set_value("live-pass-42").run()
    assert not at.exception
    sidebar_text = "\n".join(t.value for t in at.sidebar.text)
    assert "Jobs mode: live" in sidebar_text
    assert "Live data: Adzuna" in sidebar_text
    assert not any("deployed in replay mode" in i.value.lower() for i in at.info)
    for secret in ("AIzaFakeLiveKey999", "adzuna_id_999", "adzuna_key_999", "live-pass-42"):
        assert secret not in sidebar_text

    at.text_input[0].set_value("Software Engineer, Austin")
    next(b for b in at.button if b.label == "Run analysis").click().run()
    assert not at.exception
    assert len(live_provider.calls) >= 1
    assert any("Summary" in m.value for m in at.markdown)


@pytest.mark.parametrize("missing_key", ["GEMINI_API_KEY", "ADZUNA_APP_ID", "ADZUNA_APP_KEY"])
def test_deployed_live_missing_credentials_shows_neutral_message_no_names_or_paths(
    monkeypatch: pytest.MonkeyPatch, missing_key: str
) -> None:
    monkeypatch.chdir(_ROOT)
    for k in ("GEMINI_API_KEY", "GOOGLE_API_KEY", "ADZUNA_APP_ID", "ADZUNA_APP_KEY"):
        monkeypatch.setenv(k, "")

    at = AppTest.from_file(_APP_PATH, default_timeout=30)
    at.secrets["DEPLOYED"] = "true"
    at.secrets["ALLOW_LIVE_JOBS"] = "true"
    at.secrets["JOBS_MODE"] = "live"
    at.secrets["APP_PASSCODE"] = "live-pass-cred"
    if missing_key != "GEMINI_API_KEY":
        at.secrets["GEMINI_API_KEY"] = "AIzaSecretValueNotLeaked"
    if missing_key != "ADZUNA_APP_ID":
        at.secrets["ADZUNA_APP_ID"] = "idSecretNotLeaked"
    if missing_key != "ADZUNA_APP_KEY":
        at.secrets["ADZUNA_APP_KEY"] = "keySecretNotLeaked"

    at.run()
    assert not at.exception
    pass_input = next(ti for ti in at.sidebar.text_input if "passcode" in ti.label.lower())
    pass_input.set_value("live-pass-cred").run()
    assert not at.exception
    assert len(at.error) >= 1
    err_text = "\n".join(e.value for e in at.error)
    assert "credentials" in err_text.lower()
    for forbidden in (
        "gemini_api_key",
        "google_api_key",
        "adzuna_app_id",
        "adzuna_app_key",
        "aizasecretvaluenotleaked",
        "idsecretnotleaked",
        "keysecretnotleaked",
        ".env",
        "secrets.toml",
        "b:\\",
        "c:\\",
        "/home/",
    ):
        assert forbidden not in err_text.lower()
    run_btn = next(b for b in at.button if b.label == "Run analysis")
    assert run_btn.disabled


def test_process_wide_cap_app_max_total_runs_enforced_and_thread_safe() -> None:
    res, gw = _build_fake_ui_resources(app_max_runs=5, app_passcode="cap-pass")
    res.settings = res.settings.model_copy(update={"deployed": True, "app_max_total_runs": 1})

    # Thread-safe atomic counter check across concurrent threads
    res_conc, _ = _build_fake_ui_resources()
    with ThreadPoolExecutor(max_workers=8) as pool:
        outcomes = list(pool.map(lambda _: try_claim_total_run(res_conc, 3), range(16)))
    assert outcomes.count(True) == 3
    assert res_conc.total_runs == 3

    # AppTest across two independent browser sessions sharing the same cached ScoutUIResources
    set_ui_resource_factory(lambda: res)
    at1 = AppTest.from_file(_APP_PATH, default_timeout=30)
    at1.run()
    next(ti for ti in at1.sidebar.text_input if "passcode" in ti.label.lower()).set_value(
        "cap-pass"
    ).run()
    assert any("Demo runs remaining: 1 / 1" in t.value for t in at1.sidebar.text)

    at1.text_input[0].set_value("Software Engineer, Austin")
    next(b for b in at1.button if b.label == "Run analysis").click().run()
    assert not at1.exception
    calls_after_first = gw.total_calls
    assert calls_after_first > 0
    assert any("Demo runs remaining: 0 / 1" in t.value for t in at1.sidebar.text)
    assert any("this demo has reached its usage limit" in w.value.lower() for w in at1.warning)

    # Fresh session on same server process sees cap reached and invokes zero graph calls
    at2 = AppTest.from_file(_APP_PATH, default_timeout=30)
    at2.run()
    next(ti for ti in at2.sidebar.text_input if "passcode" in ti.label.lower()).set_value(
        "cap-pass"
    ).run()
    assert any("Demo runs remaining: 0 / 1" in t.value for t in at2.sidebar.text)
    assert any("this demo has reached its usage limit" in w.value.lower() for w in at2.warning)
    assert next(b for b in at2.button if b.label == "Run analysis").disabled
    assert gw.total_calls == calls_after_first


def test_missing_and_unwritable_cache_dir_degrades_gracefully_without_paths(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    sample = {
        "count": 2,
        "results": [
            {"id": "1", "title": "Data Analyst", "description": "SQL Python"},
            {"id": "2", "title": "Data Analyst", "description": "SQL Power BI"},
        ],
    }

    # 1. Missing .cache/ directory starts and completes live search cleanly
    absent_cache = tmp_path / "clean_clone" / ".cache"
    assert not absent_cache.exists()
    provider = AdzunaProvider(
        app_id="clean_id",
        app_key="clean_key",
        mode="live",
        disk_cache=AdzunaDiskCache(absent_cache),
        call_budget=AdzunaCallBudget(absent_cache, cap=0),
        transport=httpx.MockTransport(lambda req: httpx.Response(200, json=sample)),
    )
    res_ok = provider.search(country="in", what="Data Analyst", where="Bangalore")
    assert len(res_ok.postings) == 2

    # 2. Unwritable cache directory (regular file blocking mkdir) degrades gracefully and logs
    caplog.clear()
    with caplog.at_level(logging.WARNING):
        blocked_cache = tmp_path / "blocked_cache_secret_dir"
        blocked_cache.write_text("not-a-directory", encoding="utf-8")
        unwritable_budget = AdzunaCallBudget(blocked_cache, cap=5)
        unwritable_provider = AdzunaProvider(
            app_id="live_id_abc",
            app_key="live_key_xyz",
            mode="live",
            disk_cache=AdzunaDiskCache(blocked_cache),
            call_budget=unwritable_budget,
            transport=httpx.MockTransport(lambda req: httpx.Response(200, json=sample)),
        )
        res_unwritable = unwritable_provider.search(
            country="in", what="Data Analyst", where="Bangalore"
        )
        daily_count = _record_daily_call(blocked_cache, warn_at=400)

    assert len(res_unwritable.postings) == 2
    assert unwritable_budget.used() == 1
    assert daily_count >= 1
    assert len(caplog.records) >= 2
    assert "blocked_cache_secret_dir" not in caplog.text
    assert "live_id_abc" not in caplog.text
    assert "live_key_xyz" not in caplog.text


def test_deployed_failure_ux_and_show_demo_data_fixture_fallback(
    tmp_path: Path,
) -> None:
    from scout.agent.graph import GraphDeps, build_graph, make_checkpointer

    class _RateLimitedLiveProvider:
        def reset_run_state(self) -> None:
            return None

        def search(self, **kwargs: Any) -> SearchResult:
            raise ProviderRateLimited("Adzuna HTTP 429 rate limited")

    # 1. Non-deployed failure shows friendly message, distinct from "no results", NO demo button
    res_local, _ = _build_fake_ui_resources()
    res_local.provider = _RateLimitedLiveProvider()
    res_local.graph = build_graph(
        GraphDeps(
            settings=res_local.settings,
            llm_gateway=res_local.gateway,
            jobs_provider=res_local.provider,
            call_budget=None,
        ),
        checkpointer=make_checkpointer(),
    )
    set_ui_resource_factory(lambda: res_local)

    at_local = AppTest.from_file(_APP_PATH, default_timeout=30)
    at_local.run()
    at_local.text_input[0].set_value("Software Engineer, Austin")
    next(b for b in at_local.button if b.label == "Run analysis").click().run()
    assert not at_local.exception
    local_errors = "\n".join(e.value for e in at_local.error)
    assert "Live job data is temporarily unavailable. Please try again later." in local_errors
    assert "no sufficient results" not in local_errors.lower()
    assert "traceback" not in local_errors.lower()
    assert not any(b.label == "Show demo data" for b in at_local.button)

    # 2. Deployed-live failure shows unavailable message + "Show demo data" -> FixtureProvider
    scout_app.clear_ui_cache()
    res_dep, gw_dep = _build_fake_ui_resources(app_passcode="dep-demo-pass")
    res_dep.provider = _RateLimitedLiveProvider()
    res_dep.settings = Settings(
        _env_file=None,
        deployed=True,
        allow_live_jobs=True,
        jobs_mode="live",
        app_passcode="dep-demo-pass",
        gemini_api_key="AIzaDemoPassKey",
        adzuna_app_id="demo_id",
        adzuna_app_key="demo_key",
        cache_dir=tmp_path / "dep_cache",
    )
    res_dep.graph = build_graph(
        GraphDeps(
            settings=res_dep.settings,
            llm_gateway=gw_dep,
            jobs_provider=res_dep.provider,
            call_budget=None,
        ),
        checkpointer=make_checkpointer(),
    )
    set_ui_resource_factory(lambda: res_dep)

    at_dep = AppTest.from_file(_APP_PATH, default_timeout=30)
    at_dep.run()
    next(ti for ti in at_dep.sidebar.text_input if "passcode" in ti.label.lower()).set_value(
        "dep-demo-pass"
    ).run()
    at_dep.text_input[0].set_value("Software Engineer, Austin")
    next(b for b in at_dep.button if b.label == "Run analysis").click().run()
    assert not at_dep.exception
    dep_errors = "\n".join(e.value for e in at_dep.error)
    assert "Live job data is temporarily unavailable. Please try again later." in dep_errors
    demo_btn = next(b for b in at_dep.button if b.label == "Show demo data")
    demo_btn.click().run()
    assert not at_dep.exception
    all_text = "\n".join(
        [w.value for w in at_dep.warning]
        + [m.value for m in at_dep.markdown]
        + [c.value for c in at_dep.caption]
    )
    assert "DEMO DATA, not live" in all_text
    assert any("Summary" in m.value for m in at_dep.markdown)


def test_live_mode_httpx_exceptions_and_logs_scrub_secrets_ids_and_paths(
    caplog: pytest.LogCaptureFixture, tmp_path: Path
) -> None:
    secret_id = "adzuna_id_secret_77"
    secret_key = "key/with+special=77"
    secret_gemini = "AIzaLiveSecret77"
    provider = AdzunaProvider(
        app_id=secret_id,
        app_key=secret_key,
        mode="live",
        retries=0,
        disk_cache=AdzunaDiskCache(tmp_path / "absent"),
        call_budget=AdzunaCallBudget(tmp_path / "absent", cap=0),
    )

    caplog.set_level(logging.INFO)
    caplog.clear()
    with respx.mock() as mock:
        mock.get("https://api.adzuna.com/v1/api/jobs/in/search/1").mock(
            side_effect=httpx.ConnectError(
                "GET https://api.adzuna.com/v1/api/jobs/in/search/1"
                "?app_id=adzuna_id_secret_77&app_key=key%2Fwith%2Bspecial%3D77 "
                r"failed reading C:\Users\alice\.env"
            )
        )
        ctx = ToolRuntimeContext(expected_country="in", max_api_calls=2)
        search_tool = make_search_jobs_tool(provider, ctx)
        msg = search_tool.invoke(
            {
                "name": "search_jobs",
                "args": {"country": "in", "what": "Data Analyst", "where": "Bangalore"},
                "id": "scrub_1",
                "type": "tool_call",
            }
        )

    friendly = format_friendly_error(
        msg.content,
        secrets_to_scrub=(secret_id, secret_key, secret_gemini),
    )
    for corpus in (msg.content, friendly, caplog.text):
        assert secret_id not in corpus
        assert secret_key not in corpus
        assert "key%2Fwith%2Bspecial%3D77" not in corpus
        assert secret_gemini not in corpus
        assert "C:\\Users" not in corpus
        assert "?app_id" not in corpus


def test_public_mode_shows_form_without_passcode_while_default_refuses(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.chdir(_ROOT)
    # 1. Default flag (ALLOW_PUBLIC_ACCESS=false) + no APP_PASSCODE still refuses
    assert requires_passcode_lockdown(Settings(_env_file=None, deployed=True))
    assert not requires_passcode_lockdown(
        Settings(_env_file=None, deployed=True, allow_public_access=True)
    )
    assert not requires_passcode_lockdown(
        Settings(
            _env_file=None,
            deployed=True,
            allow_public_access=True,
            app_passcode="still-set",
        )
    )

    at_default = AppTest.from_file(_APP_PATH, default_timeout=30)
    at_default.secrets["DEPLOYED"] = "true"
    at_default.secrets["ALLOW_LIVE_JOBS"] = "true"
    at_default.secrets["JOBS_MODE"] = "live"
    at_default.secrets["GEMINI_API_KEY"] = "AIzaDefaultLock9"
    at_default.secrets["ADZUNA_APP_ID"] = "default_id_9"
    at_default.secrets["ADZUNA_APP_KEY"] = "default_key_9"
    at_default.run()
    assert not at_default.exception
    assert any("requires app_passcode" in e.value.lower() for e in at_default.error)
    assert not any(b.label == "Run analysis" for b in at_default.button)

    # 2. ALLOW_PUBLIC_ACCESS=true + empty APP_PASSCODE renders open form directly
    for k in ("DEPLOYED", "ALLOW_PUBLIC_ACCESS", "ALLOW_LIVE_JOBS", "JOBS_MODE", "APP_PASSCODE"):
        monkeypatch.delenv(k, raising=False)
    scout_app.clear_ui_cache()
    at_public = AppTest.from_file(_APP_PATH, default_timeout=30)
    at_public.secrets["DEPLOYED"] = "true"
    at_public.secrets["ALLOW_PUBLIC_ACCESS"] = "true"
    at_public.secrets["ALLOW_LIVE_JOBS"] = "true"
    at_public.secrets["JOBS_MODE"] = "live"
    at_public.secrets["APP_PASSCODE"] = ""
    at_public.secrets["APP_MAX_TOTAL_RUNS"] = "10"
    at_public.secrets["GEMINI_API_KEY"] = "AIzaPublicSecret99"
    at_public.secrets["ADZUNA_APP_ID"] = "pub_id_99"
    at_public.secrets["ADZUNA_APP_KEY"] = "pub_key_99"
    at_public.run()
    assert not at_public.exception
    assert at_public.sidebar.text_input == []
    run_btn = next(b for b in at_public.button if b.label == "Run analysis")
    assert not run_btn.disabled
    sidebar_text = "\n".join(t.value for t in at_public.sidebar.text)
    assert "Jobs mode: live" in sidebar_text
    assert "Live data: Adzuna" in sidebar_text
    assert "Demo runs remaining: 10 / 10" in sidebar_text
    for secret in ("AIzaPublicSecret99", "pub_id_99", "pub_key_99"):
        assert secret not in sidebar_text

    # 3. ALLOW_PUBLIC_ACCESS=true with non-empty APP_PASSCODE keeps passcode gate active
    for k in ("DEPLOYED", "ALLOW_PUBLIC_ACCESS", "ALLOW_LIVE_JOBS", "JOBS_MODE", "APP_PASSCODE"):
        monkeypatch.delenv(k, raising=False)
    scout_app.clear_ui_cache()
    at_guarded = AppTest.from_file(_APP_PATH, default_timeout=30)
    at_guarded.secrets["DEPLOYED"] = "true"
    at_guarded.secrets["ALLOW_PUBLIC_ACCESS"] = "true"
    at_guarded.secrets["APP_PASSCODE"] = "override-pass"
    at_guarded.secrets["GEMINI_API_KEY"] = "AIzaPublicSecret99"
    at_guarded.run()
    assert not any(b.label == "Run analysis" for b in at_guarded.button)
    next(ti for ti in at_guarded.sidebar.text_input if "passcode" in ti.label.lower()).set_value(
        "override-pass"
    ).run()
    assert any(b.label == "Run analysis" for b in at_guarded.button)


def test_public_mode_caps_cooldown_and_input_limit_enforced(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    assert cooldown_remaining_seconds(None, 100.0, 20) == 0
    assert cooldown_remaining_seconds(100.0, 100.5, 20) == 20
    assert cooldown_remaining_seconds(100.0, 119.2, 20) == 1
    assert cooldown_remaining_seconds(100.0, 120.0, 20) == 0

    now_holder = {"t": 100.0}
    monkeypatch.setattr(scout_app.time, "monotonic", lambda: now_holder["t"])

    res, gw = _build_fake_ui_resources(app_max_runs=3)
    res.settings = Settings(
        _env_file=None,
        deployed=True,
        allow_public_access=True,
        allow_live_jobs=True,
        jobs_mode="live",
        app_passcode=None,
        app_max_runs=3,
        app_max_total_runs=2,
        app_run_cooldown_seconds=20,
        gemini_api_key="AIzaPubCap1",
        adzuna_app_id="pub_cap_id",
        adzuna_app_key="pub_cap_key",
        cache_dir=tmp_path / "pub_cache",
    )
    set_ui_resource_factory(lambda: res)

    at = AppTest.from_file(_APP_PATH, default_timeout=30)
    at.run()
    assert at.sidebar.text_input == []
    req_input = at.text_input[0]
    assert req_input.proto.max_chars == 500
    req_input.set_value("Software Engineer, Austin")
    next(b for b in at.button if b.label == "Run analysis").click().run()
    assert not at.exception
    calls_after_run1 = gw.total_calls
    assert calls_after_run1 > 0

    # 5s later: cooldown (15s remaining) disables Run analysis and prevents rapid rerun
    now_holder["t"] = 105.0
    at.run()
    assert any("wait 15s" in info.value.lower() for info in at.info)
    assert next(b for b in at.button if b.label == "Run analysis").disabled
    assert gw.total_calls == calls_after_run1

    # After 20s cooldown: Run 2 allowed cleanly, reaching APP_MAX_TOTAL_RUNS=2
    now_holder["t"] = 121.0
    at.run()
    assert not next(b for b in at.button if b.label == "Run analysis").disabled
    at.text_input[0].set_value("Software Engineer, Austin")
    next(b for b in at.button if b.label == "Run analysis").click().run()
    assert not at.exception
    assert any("Demo runs remaining: 0 / 2" in t.value for t in at.sidebar.text)
    assert any("this demo has reached its usage limit" in w.value.lower() for w in at.warning)
    assert next(b for b in at.button if b.label == "Run analysis").disabled


def test_sample_results_view_on_cap_and_unavailable_makes_zero_api_calls(
    tmp_path: Path,
) -> None:
    from scout.agent.graph import GraphDeps, build_graph, make_checkpointer

    class _SpyFailingProvider:
        def __init__(self) -> None:
            self.calls = 0

        def reset_run_state(self) -> None:
            return None

        def search(self, **kwargs: Any) -> SearchResult:
            self.calls += 1
            raise ProviderRateLimited("Adzuna 429 rate limited")

    # 1. Process cap already reached in public mode: sample view renders with 0 provider & LLM calls
    res_capped, gw_capped = _build_fake_ui_resources(app_max_runs=5)
    spy_prov_capped = _SpyFailingProvider()
    res_capped.provider = spy_prov_capped
    res_capped.total_runs = 1
    res_capped.settings = Settings(
        _env_file=None,
        deployed=True,
        allow_public_access=True,
        allow_live_jobs=True,
        jobs_mode="live",
        app_passcode=None,
        app_max_total_runs=1,
        gemini_api_key="AIzaCapSampleSecret",
        adzuna_app_id="sample_cap_id",
        adzuna_app_key="sample_cap_key",
        cache_dir=tmp_path / "capped_cache",
    )
    set_ui_resource_factory(lambda: res_capped)

    at_capped = AppTest.from_file(_APP_PATH, default_timeout=30)
    at_capped.run()
    assert not at_capped.exception
    assert spy_prov_capped.calls == 0
    assert gw_capped.total_calls == 0
    assert any(
        "this demo has reached its usage limit" in w.value.lower() for w in at_capped.warning
    )
    sidebar_capped = "\n".join(t.value for t in at_capped.sidebar.text)
    assert "Demo runs remaining: 0 / 1" in sidebar_capped
    for secret in ("AIzaCapSampleSecret", "sample_cap_id", "sample_cap_key"):
        assert secret not in sidebar_capped

    rendered = "\n".join(
        [m.value for m in at_capped.markdown]
        + [i.value for i in at_capped.info]
        + [c.value for c in at_capped.caption]
    )
    assert "Sample results" in rendered
    assert "Pre-generated sample, not live" in rendered
    assert "Data Analyst — Bangalore" in rendered
    assert "Software Engineer — Austin, Texas" in rendered

    # 2. Live Adzuna unavailable in public mode shows unavailable error + Sample results view
    scout_app.clear_ui_cache()
    res_fail, gw_fail = _build_fake_ui_resources(app_max_runs=5)
    spy_prov_fail = _SpyFailingProvider()
    res_fail.provider = spy_prov_fail
    res_fail.settings = Settings(
        _env_file=None,
        deployed=True,
        allow_public_access=True,
        allow_live_jobs=True,
        jobs_mode="live",
        app_passcode=None,
        app_max_total_runs=5,
        gemini_api_key="AIzaFailSampleSecret",
        adzuna_app_id="fail_id",
        adzuna_app_key="fail_key",
        cache_dir=tmp_path / "fail_cache",
    )
    res_fail.graph = build_graph(
        GraphDeps(
            settings=res_fail.settings,
            llm_gateway=gw_fail,
            jobs_provider=spy_prov_fail,
            call_budget=None,
        ),
        checkpointer=make_checkpointer(),
    )
    set_ui_resource_factory(lambda: res_fail)

    at_fail = AppTest.from_file(_APP_PATH, default_timeout=30)
    at_fail.run()
    at_fail.text_input[0].set_value("Software Engineer, Austin")
    next(b for b in at_fail.button if b.label == "Run analysis").click().run()
    assert not at_fail.exception
    calls_before_sample_rerun = gw_fail.total_calls
    prov_before_sample_rerun = spy_prov_fail.calls
    assert any(
        "Live job data is temporarily unavailable. Please try again later." in e.value
        for e in at_fail.error
    )
    fail_rendered = "\n".join(
        [m.value for m in at_fail.markdown]
        + [i.value for i in at_fail.info]
        + [c.value for c in at_fail.caption]
    )
    assert "Sample results" in fail_rendered
    assert "Pre-generated sample, not live" in fail_rendered
    assert "Data Analyst — Bangalore" in fail_rendered
    assert "Software Engineer — Austin, Texas" in fail_rendered
    at_fail.run()
    assert gw_fail.total_calls == calls_before_sample_rerun
    assert spy_prov_fail.calls == prov_before_sample_rerun
