"""Offline tests for Streamlit Community Cloud deployment readiness and DEPLOYED guards."""

from __future__ import annotations

import tomllib
from collections.abc import Iterator
from pathlib import Path

import app as scout_app
import pytest
from streamlit.testing.v1 import AppTest
from tests.unit.test_app_hitl import _build_fake_ui_resources

from scout.config import Settings
from scout.ui_helpers import (
    apply_deployed_mode_policy,
    bridge_streamlit_secrets,
    extract_settings_secrets,
    format_friendly_error,
    set_ui_resource_factory,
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
        "ALLOW_LIVE_JOBS",
        "APP_PASSCODE",
        "JOBS_MODE",
        "GEMINI_API_KEY",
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
