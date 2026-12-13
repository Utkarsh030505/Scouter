"""Offline Phase A (B1) unit and Streamlit AppTest tests for checkpointer-driven HITL UI."""

from __future__ import annotations

import json
import re
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import app as scout_app
import cli as scout_cli
import pytest
from langchain_core.messages import AIMessage
from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt
from streamlit.testing.v1 import AppTest

from scout.agent.graph import GraphDeps, build_graph
from scout.config import Settings
from scout.domain.schemas import (
    BatchAnalysisResponse,
    BriefDraft,
    HiringRequest,
    InsightDraft,
    IntakeResult,
    Posting,
    PostingAnalysis,
    SearchPlan,
)
from scout.infra.jobs.base import SearchResult
from scout.infra.llm_gateway import BudgetExceeded, LLMUnavailable
from scout.runner import (
    DEFAULT_INTERRUPT_KIND,
    ThreadInspection,
    inspect_thread,
    parse_interrupt_payload,
)
from scout.ui_helpers import (
    ScoutUIResources,
    acquire_thread_flight,
    extract_clarify_round_cap_note,
    format_friendly_error,
    is_thread_in_flight,
    normalize_thread_id_param,
    release_thread_flight,
    set_ui_resource_factory,
)

_REF_RE = re.compile(r'<posting ref="(P\d+)">')
_APP_PATH = str(Path(__file__).resolve().parents[2] / "app.py")


@pytest.fixture(autouse=True)
def _reset_ui_factory_and_cache() -> Iterator[None]:
    """Ensure the UI resource factory and @st.cache_resource reset cleanly around every test."""
    scout_app.clear_ui_cache()
    set_ui_resource_factory(None)
    yield
    scout_app.clear_ui_cache()
    set_ui_resource_factory(None)


def _make_software_engineer_postings(total: int = 35) -> list[Posting]:
    """Return clearly labelled SYNTHETIC Software Engineer postings for offline UI tests."""
    base_time = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)
    postings: list[Posting] = []
    for idx in range(total):
        disclose = idx < 20
        postings.append(
            Posting(
                id=f"SYNTHETIC-UI-{idx + 1:03d}",
                title="Software Engineer",
                company=f"SYNTHETIC UI Corp {(idx % 10) + 1}",
                location="Austin, Texas",
                created=base_time - timedelta(days=idx % 20),
                url=f"https://example.invalid/jobs/ui-{idx + 1}",
                salary_min=110_000.0 if disclose else None,
                salary_max=150_000.0 if disclose else None,
                salary_is_predicted=False,
                description=(
                    f"SYNTHETIC posting #{idx + 1}: Software Engineer building backend services "
                    "with Python, SQL, AWS, and Docker."
                ),
            )
        )
    return postings


class _UiFakeJobsProvider:
    """In-memory synthetic JobsProvider supporting UI reset hooks with zero network calls."""

    def __init__(self, postings: list[Posting] | None = None) -> None:
        self._postings = postings if postings is not None else _make_software_engineer_postings()
        self.calls: list[dict[str, object]] = []

    def reset_run_state(self) -> None:
        return None

    def search(
        self,
        *,
        country: str,
        what: str,
        where: str,
        page: int = 1,
        results_per_page: int = 50,
        max_days_old: int | None = None,
        what_or: str | None = None,
        distance: int | None = None,
    ) -> SearchResult:
        self.calls.append(
            {
                "country": country,
                "what": what,
                "where": where,
                "page": page,
                "results_per_page": results_per_page,
                "max_days_old": max_days_old,
            }
        )
        start = max(0, (page - 1) * results_per_page)
        end = start + results_per_page
        return SearchResult(
            count=len(self._postings),
            postings=self._postings[start:end],
            replayed_from_cache=False,
        )


class _UiFakeGateway:
    """Scriptable offline LLMGateway double counting calls and simulating pauses or errors."""

    def __init__(
        self,
        *,
        always_clarify: bool = False,
        error_on_intake: Exception | None = None,
        error_on_plan_search: Exception | None = None,
    ) -> None:
        self.always_clarify = always_clarify
        self.error_on_intake = error_on_intake
        self.error_on_plan_search = error_on_plan_search
        self.calls_used = 0
        self.repair_retries = 0
        self.total_calls = 0

    def reset_run_counters(self) -> None:
        self.calls_used = 0
        self.repair_retries = 0

    def structured(self, schema: Any, messages: Any, *, thinking: Any = None) -> Any:
        self.calls_used += 1
        self.total_calls += 1
        human_text = "\n".join(str(getattr(m, "content", "")) for m in messages[1:])

        if schema is IntakeResult:
            if self.error_on_intake is not None:
                raise self.error_on_intake
            if self.always_clarify:
                return IntakeResult(
                    request=HiringRequest(
                        role="Software Engineer",
                        location="Austin, Texas",
                        country_code="us",
                    ),
                    needs_clarification=True,
                    questions=["Which engineering discipline and city should we target?"],
                    assumptions=["Assumed Software Engineer in Austin, Texas."],
                )
            has_answers = "Q:" in human_text or "A:" in human_text or "Clarifications" in human_text
            if (
                not has_answers
                and "engineer" in human_text.lower()
                and "texas" in human_text.lower()
            ):
                return IntakeResult(
                    request=HiringRequest(
                        role="Engineer",
                        location="Texas",
                        country_code="us",
                    ),
                    needs_clarification=True,
                    questions=[
                        "Which engineering discipline (for example, Software Engineer)?",
                        "Which city in Texas?",
                    ],
                    assumptions=[],
                )
            return IntakeResult(
                request=HiringRequest(
                    role="Software Engineer",
                    location="Austin, Texas",
                    country_code="us",
                ),
                needs_clarification=False,
                questions=[],
                assumptions=[],
            )

        if schema is SearchPlan:
            if self.error_on_plan_search is not None:
                raise self.error_on_plan_search
            return SearchPlan(
                title_variants=["Software Engineer"],
                location_query="Austin, Texas",
                max_days_old=30,
                target_postings=150,
            )

        if schema is BatchAnalysisResponse:
            refs = _REF_RE.findall(human_text)
            return BatchAnalysisResponse(
                items=[
                    PostingAnalysis(ref=ref, relevant=True, skills=["Python", "SQL", "AWS"])
                    for ref in refs
                ]
            )

        if schema is BriefDraft:
            rel_m = re.search(r'"relevant_count":\s*(\d+)', human_text)
            disc_m = re.search(r'"n_disclosed":\s*(\d+)', human_text)
            emp_m = re.search(r'"distinct_employers":\s*(\d+)', human_text)
            rel = rel_m.group(1) if rel_m else "35"
            disc = disc_m.group(1) if disc_m else "20"
            emp = emp_m.group(1) if emp_m else "10"
            return BriefDraft(
                summary=(
                    f"In a sample of {rel} postings, all {rel} were Software Engineer roles "
                    f"across {emp} employers, with {disc} postings disclosing pay and "
                    "consistent demand for Python and SQL."
                ),
                insights=[
                    InsightDraft(
                        statement=(
                            f"We observed {rel} relevant postings across {emp} distinct employers."
                        ),
                        metric_key="volume",
                        skills_named=[],
                        uses_source_totals=False,
                    ),
                    InsightDraft(
                        statement=f"Salary ranges were disclosed on {disc} of {rel} postings.",
                        metric_key="pay_disclosure",
                        skills_named=[],
                        uses_source_totals=False,
                    ),
                    InsightDraft(
                        statement=f"Python and SQL appeared across {rel} postings in snippets.",
                        metric_key="skills_top",
                        skills_named=["Python", "SQL"],
                        uses_source_totals=False,
                    ),
                ],
                suggested_title="Software Engineer",
                outlook="Competitive",
                outlook_reason=(
                    f"With {rel} relevant postings across {emp} employers and {disc} pay-disclosed "
                    "listings, hiring demand is active."
                ),
            )

        raise AssertionError(f"Unexpected schema requested by node: {schema}")

    def tool_call(self, messages: Any, tools: Any, *, thinking: Any = None) -> AIMessage:
        self.calls_used += 1
        self.total_calls += 1
        return AIMessage(
            content="",
            tool_calls=[
                {
                    "name": "search_jobs",
                    "args": {
                        "country": "us",
                        "what": "Software Engineer",
                        "where": "Austin, Texas",
                        "page": 1,
                        "results_per_page": 50,
                    },
                    "id": "call_ui_1",
                }
            ],
        )


def _build_fake_ui_resources(
    *,
    gateway: _UiFakeGateway | None = None,
    provider: _UiFakeJobsProvider | None = None,
    max_clarify_rounds: int = 2,
    app_max_runs: int = 5,
    app_passcode: str | None = None,
) -> tuple[ScoutUIResources, _UiFakeGateway]:
    gw = gateway or _UiFakeGateway()
    prov = provider or _UiFakeJobsProvider()
    settings = Settings(
        _env_file=None,
        jobs_mode="replay",
        adzuna_call_cap=0,
        max_clarify_rounds=max_clarify_rounds,
        app_max_runs=app_max_runs,
        app_passcode=app_passcode,
    )
    checkpointer = MemorySaver()
    graph = build_graph(
        GraphDeps(settings=settings, llm_gateway=gw, jobs_provider=prov, call_budget=None),
        checkpointer=checkpointer,
    )
    resources = ScoutUIResources(
        settings=settings,
        gateway=gw,
        provider=prov,
        call_budget=None,
        graph=graph,
    )
    return resources, gw


# ---------------------------------------------------------------------------
# Unit tests: checkpointer inspection, backward-compatible payloads, dispatcher
# ---------------------------------------------------------------------------


def test_parse_interrupt_payload_backward_compatibility() -> None:
    kind_explicit, payload_explicit = parse_interrupt_payload(
        {"kind": "clarify", "questions": ["Which city?"], "round": 1}
    )
    assert kind_explicit == "clarify"
    assert payload_explicit["questions"] == ["Which city?"]

    # Missing `kind` must default cleanly to 'clarify' for backward compatibility.
    kind_legacy, payload_legacy = parse_interrupt_payload(
        {"questions": ["Which role?"], "round": 2}
    )
    assert kind_legacy == DEFAULT_INTERRUPT_KIND == "clarify"
    assert payload_legacy["kind"] == "clarify"
    assert payload_legacy["round"] == 2

    # Raw string payload normalizes into the same shape.
    kind_raw, payload_raw = parse_interrupt_payload("What country?")
    assert kind_raw == "clarify"
    assert payload_raw["questions"] == ["What country?"]


def test_inspect_thread_derives_all_phases_from_checkpointer() -> None:
    def _clarify_with_kind(state: dict[str, Any]) -> dict[str, Any]:
        ans = interrupt({"kind": "clarify", "questions": ["City?"], "round": 1})
        return {"value": f"done:{ans}"}

    def _clarify_legacy(state: dict[str, Any]) -> dict[str, Any]:
        ans = interrupt({"questions": ["Legacy?"], "round": 1})
        return {"value": f"done:{ans}"}

    def _plan_review(state: dict[str, Any]) -> dict[str, Any]:
        ans = interrupt({"kind": "plan_review", "round": 1})
        return {"value": f"plan:{ans}"}

    def _fail_node(state: dict[str, Any]) -> dict[str, Any]:
        raise RuntimeError("boom during execution")

    from typing import TypedDict

    class _MiniState(TypedDict, total=False):
        mode: str
        value: str

    builder = StateGraph(_MiniState)
    builder.add_node("clarify", _clarify_with_kind)
    builder.add_node("legacy", _clarify_legacy)
    builder.add_node("review_plan", _plan_review)
    builder.add_node("fail", _fail_node)
    builder.add_conditional_edges(START, lambda s: s["mode"])
    for node in ("clarify", "legacy", "review_plan", "fail"):
        builder.add_edge(node, END)
    mini_graph = builder.compile(checkpointer=MemorySaver())

    # 1. Idle (missing / unknown thread_id)
    assert inspect_thread(mini_graph, None).phase == "idle"
    assert inspect_thread(mini_graph, "does_not_exist").phase == "idle"

    # 2. Awaiting clarification (explicit kind)
    cfg_clarify = {"configurable": {"thread_id": "t_clarify"}}
    mini_graph.invoke({"mode": "clarify"}, config=cfg_clarify)
    insp_c = inspect_thread(mini_graph, "t_clarify")
    assert insp_c.phase == "awaiting_clarification"
    assert insp_c.interrupt_kind == "clarify"
    assert insp_c.questions == ["City?"]
    assert insp_c.round == 1
    assert inspect_thread(mini_graph, "t_clarify", is_running=True).phase == "running"

    # 3. Legacy payload without `kind` still routes to awaiting_clarification
    cfg_legacy = {"configurable": {"thread_id": "t_legacy"}}
    mini_graph.invoke({"mode": "legacy"}, config=cfg_legacy)
    insp_l = inspect_thread(mini_graph, "t_legacy")
    assert insp_l.phase == "awaiting_clarification"
    assert insp_l.interrupt_kind == "clarify"
    assert insp_l.questions == ["Legacy?"]

    # 4. Plan review interrupt phase preview
    cfg_plan = {"configurable": {"thread_id": "t_plan"}}
    mini_graph.invoke({"mode": "review_plan"}, config=cfg_plan)
    insp_p = inspect_thread(mini_graph, "t_plan")
    assert insp_p.phase == "awaiting_plan_review"
    assert insp_p.interrupt_kind == "plan_review"

    # 5. Completed state -> done
    mini_graph.invoke(Command(resume="Austin"), config=cfg_clarify)
    insp_done = inspect_thread(mini_graph, "t_clarify")
    assert insp_done.phase == "done"
    assert insp_done.state["value"] == "done:Austin"

    # 6. Node exception recorded in checkpointer -> error
    cfg_err = {"configurable": {"thread_id": "t_err"}}
    with pytest.raises(RuntimeError):
        mini_graph.invoke({"mode": "fail"}, config=cfg_err)
    insp_err = inspect_thread(mini_graph, "t_err")
    assert insp_err.phase == "error"
    assert insp_err.error_message and "boom" in insp_err.error_message


def test_ui_helpers_thread_id_round_cap_and_friendly_error() -> None:
    assert normalize_thread_id_param("abc-123_XYZ") == "abc-123_XYZ"
    assert normalize_thread_id_param(["thread_1"]) == "thread_1"
    assert normalize_thread_id_param("") is None
    assert normalize_thread_id_param("bad value!") is None
    assert normalize_thread_id_param("x" * 65) is None

    cap_note, assumptions = extract_clarify_round_cap_note(
        {
            "run_notes": ["Clarification round limit (2) reached; proceeding cleanly."],
            "assumptions": ["Assumed US software engineering market."],
        }
    )
    assert cap_note is not None and "round limit" in cap_note.lower()
    assert assumptions == ["Assumed US software engineering market."]

    assert "budget" in format_friendly_error(BudgetExceeded("cap hit")).lower()
    assert "temporarily unavailable" in format_friendly_error(LLMUnavailable("503")).lower()
    assert "structured output" in format_friendly_error("LLMOutputError('bad')").lower()
    assert "provider" in format_friendly_error("Adzuna request timed out").lower()
    assert format_friendly_error("") != ""


def test_interrupt_registries_dispatch_by_kind() -> None:
    assert "clarify" in scout_app.UI_INTERRUPT_HANDLERS
    assert "clarify" in scout_cli.CLI_INTERRUPT_HANDLERS

    seen: list[str] = []
    custom_kind = "_test_custom_kind"
    scout_app.UI_INTERRUPT_HANDLERS[custom_kind] = lambda res, insp: seen.append(insp.thread_id)
    try:
        res, _ = _build_fake_ui_resources()
        scout_app.dispatch_ui_interrupt(
            res,
            ThreadInspection(
                thread_id="t-custom",
                phase="awaiting_plan_review",
                interrupt_kind=custom_kind,
            ),
        )
        assert seen == ["t-custom"]
    finally:
        scout_app.UI_INTERRUPT_HANDLERS.pop(custom_kind, None)


# ---------------------------------------------------------------------------
# AppTest offline integration tests (real app.py + fake runtime factory)
# ---------------------------------------------------------------------------


def test_apptest_clear_request_completes_without_interrupt() -> None:
    resources, _ = _build_fake_ui_resources()
    set_ui_resource_factory(lambda: resources)

    at = AppTest.from_file(_APP_PATH, default_timeout=30)
    at.run()
    assert not at.exception

    at.text_input[0].set_value("Data Analyst, Bangalore")
    next(b for b in at.button if b.label == "Run analysis").click().run()
    assert not at.exception
    assert "Clarify Search Target" not in "\n".join(m.value for m in at.markdown)
    assert "Review Search Plan" not in "\n".join(m.value for m in at.markdown)
    assert any("Status: ok" in c.value for c in at.caption)
    assert {"Download brief.md", "Download brief.json"}.issubset(
        {d.label for d in at.download_button}
    )


def test_apptest_clarify_pause_resume_full_brief() -> None:
    resources, _ = _build_fake_ui_resources()
    set_ui_resource_factory(lambda: resources)

    at = AppTest.from_file(_APP_PATH, default_timeout=30)
    at.run()
    assert not at.exception
    assert any(b.label == "Run analysis" and b.proto.type == "primary" for b in at.button)

    # Submit ambiguous request -> pauses on clarifying questions
    at.text_input[0].set_value("Engineer, Texas")
    at.button[0].click().run()
    assert not at.exception

    markdown_text = "\n".join(m.value for m in at.markdown)
    assert "Clarify Search Target (Round 1)" in markdown_text
    assert any(b.label == "Run analysis" and b.proto.type == "secondary" for b in at.button)
    assert any(b.label == "Continue analysis" and b.proto.type == "primary" for b in at.button)

    tid = at.query_params["thread_id"]
    assert isinstance(tid, str) and tid

    # Fill every clarification input cleanly and submit 'Continue analysis'
    question_inputs = [
        ti
        for ti in at.text_input
        if "engineering" in ti.label.lower() or "city" in ti.label.lower()
    ]
    assert len(question_inputs) == 2
    question_inputs[0].set_value("Software Engineer")
    question_inputs[1].set_value("Austin, Texas")

    continue_btn = next(b for b in at.button if b.label == "Continue analysis")
    continue_btn.click().run()
    assert not at.exception

    resumed_md = "\n".join(m.value for m in at.markdown)
    assert "Software Engineer" in resumed_md
    assert any("Status: ok" in c.value for c in at.caption)

    dl_labels = {d.label for d in at.download_button}
    assert {"Download brief.md", "Download brief.json"}.issubset(dl_labels)

    inspection = inspect_thread(resources.graph, tid)
    assert inspection.phase == "done"
    assert inspection.state["brief"].status == "ok"
    assert json.loads(inspection.state["brief"].model_dump_json())["status"] == "ok"


def test_apptest_vague_answers_hit_round_cap_and_show_note() -> None:
    gw = _UiFakeGateway(always_clarify=True)
    resources, _ = _build_fake_ui_resources(gateway=gw, max_clarify_rounds=2)
    set_ui_resource_factory(lambda: resources)

    at = AppTest.from_file(_APP_PATH, default_timeout=30)
    at.run()
    at.text_input[0].set_value("Engineer, Texas")
    at.button[0].click().run()
    assert "Clarify Search Target (Round 1)" in "\n".join(m.value for m in at.markdown)

    # Round 1 vague answer
    at.text_input[1].set_value("whatever works")
    next(b for b in at.button if b.label == "Continue analysis").click().run()
    assert "Clarify Search Target (Round 2)" in "\n".join(m.value for m in at.markdown)

    # Round 2 empty/vague answer -> hits round cap cleanly and produces brief with note
    next(b for b in at.button if b.label == "Continue analysis").click().run()
    assert not at.exception
    assert any("clarification round limit" in w.value.lower() for w in at.warning)
    assert any("assumptions used" in w.value.lower() for w in at.warning)
    assert any("Status: ok" in c.value for c in at.caption)


def test_apptest_rerun_after_submit_does_not_reinvoke_graph() -> None:
    resources, gw = _build_fake_ui_resources()
    set_ui_resource_factory(lambda: resources)

    at = AppTest.from_file(_APP_PATH, default_timeout=30)
    at.run()
    at.text_input[0].set_value("Engineer, Texas")
    at.button[0].click().run()

    at.text_input[1].set_value("Software Engineer")
    at.text_input[2].set_value("Austin, Texas")
    next(b for b in at.button if b.label == "Continue analysis").click().run()
    assert not at.exception

    calls_after_completion = gw.total_calls
    assert calls_after_completion > 0

    # Simulate subsequent Streamlit UI reruns without submitting a form again.
    at.run()
    at.run()
    assert not at.exception
    assert gw.total_calls == calls_after_completion
    assert {"Download brief.md", "Download brief.json"}.issubset(
        {d.label for d in at.download_button}
    )


def test_apptest_browser_refresh_with_thread_id_recovers_clarify_form() -> None:
    resources, gw = _build_fake_ui_resources()
    set_ui_resource_factory(lambda: resources)

    at1 = AppTest.from_file(_APP_PATH, default_timeout=30)
    at1.run()
    at1.text_input[0].set_value("Engineer, Texas")
    at1.button[0].click().run()
    tid = at1.query_params["thread_id"]
    calls_before_refresh = gw.total_calls
    assert calls_before_refresh > 0

    # Fresh AppTest (fresh browser session_state), keeping the same cached MemorySaver.
    at2 = AppTest.from_file(_APP_PATH, default_timeout=30)
    at2.query_params["thread_id"] = tid
    at2.run()
    assert not at2.exception
    assert at2.session_state["thread_id"] == tid
    assert "Clarify Search Target (Round 1)" in "\n".join(m.value for m in at2.markdown)
    assert gw.total_calls == calls_before_refresh

    # Resume cleanly after browser refresh on the same thread_id
    at2.text_input[1].set_value("Software Engineer")
    at2.text_input[2].set_value("Austin, Texas")
    next(b for b in at2.button if b.label == "Continue analysis").click().run()
    assert not at2.exception
    assert any("Status: ok" in c.value for c in at2.caption)

    # Unknown thread_id falls back cleanly to idle instead of crashing
    at3 = AppTest.from_file(_APP_PATH, default_timeout=30)
    at3.query_params["thread_id"] = "stale_unknown_thread"
    at3.run()
    assert not at3.exception
    assert "Clarify Search Target" not in "\n".join(m.value for m in at3.markdown)
    assert any(b.label == "Run analysis" and b.proto.type == "primary" for b in at3.button)


def test_apptest_error_path_renders_friendly_message() -> None:
    # A. Failure on initial run (LLMUnavailable)
    gw_err = _UiFakeGateway(error_on_intake=LLMUnavailable("HTTP 503 downstream timeout"))
    res_err, _ = _build_fake_ui_resources(gateway=gw_err)
    set_ui_resource_factory(lambda: res_err)

    at = AppTest.from_file(_APP_PATH, default_timeout=30)
    at.run()
    at.text_input[0].set_value("Data Analyst, Bangalore")
    at.button[0].click().run()
    assert not at.exception
    assert any("temporarily unavailable" in e.value.lower() for e in at.error)

    # B. Failure on resume after clarify pause (BudgetExceeded)
    scout_app.clear_ui_cache()
    gw_quota = _UiFakeGateway(error_on_plan_search=BudgetExceeded("Daily quota exceeded"))
    res_quota, _ = _build_fake_ui_resources(gateway=gw_quota)
    set_ui_resource_factory(lambda: res_quota)

    at_q = AppTest.from_file(_APP_PATH, default_timeout=30)
    at_q.run()
    at_q.text_input[0].set_value("Engineer, Texas")
    at_q.button[0].click().run()
    at_q.text_input[1].set_value("Software Engineer")
    at_q.text_input[2].set_value("Austin, Texas")
    next(b for b in at_q.button if b.label == "Continue analysis").click().run()
    assert not at_q.exception
    assert any("budget" in e.value.lower() or "quota" in e.value.lower() for e in at_q.error)


def test_apptest_passcode_max_runs_and_double_submit_guard() -> None:
    # 1. APP_MAX_RUNS=1 disables starting a 2nd run, but still permits resuming run #1 cleanly.
    res_limit, gw_limit = _build_fake_ui_resources(app_max_runs=1)
    set_ui_resource_factory(lambda: res_limit)

    at = AppTest.from_file(_APP_PATH, default_timeout=30)
    at.run()
    at.text_input[0].set_value("Engineer, Texas")
    at.button[0].click().run()
    assert not at.exception
    assert next(b for b in at.button if b.label == "Run analysis").disabled
    assert not next(b for b in at.button if b.label == "Continue analysis").disabled

    # In-flight guard prevents duplicate invocation if session flag is active.
    calls_before_lock = gw_limit.total_calls
    at.session_state["is_running"] = True
    at.text_input[1].set_value("Software Engineer")
    at.text_input[2].set_value("Austin, Texas")
    at.run()
    assert any("currently running" in info.value.lower() for info in at.info)
    assert gw_limit.total_calls == calls_before_lock

    at.session_state["is_running"] = False
    at.run()
    at.text_input[1].set_value("Software Engineer")
    at.text_input[2].set_value("Austin, Texas")
    next(b for b in at.button if b.label == "Continue analysis").click().run()
    assert not at.exception
    assert any("Status: ok" in c.value for c in at.caption)
    tid = at.query_params["thread_id"]

    # 2. APP_PASSCODE blocks unauthorized access even with a valid ?thread_id= query param.
    scout_app.clear_ui_cache()
    res_auth, _ = _build_fake_ui_resources(app_passcode="secret-42")
    # Reuse the completed thread inside res_auth only via fresh run or separate resource:
    set_ui_resource_factory(lambda: res_auth)
    at_auth = AppTest.from_file(_APP_PATH, default_timeout=30)
    at_auth.query_params["thread_id"] = tid
    at_auth.run()
    assert not at_auth.exception
    assert any("passcode" in w.value.lower() for w in at_auth.warning)
    assert len(at_auth.download_button) == 0

    passcode_input = next(ti for ti in at_auth.text_input if "passcode" in ti.label.lower())
    passcode_input.set_value("secret-42").run()
    assert not any("passcode" in w.value.lower() for w in at_auth.warning)
    assert any(b.label == "Run analysis" and not b.disabled for b in at_auth.button)


def test_process_level_thread_flight_lock_and_refresh_during_resume() -> None:
    res, _ = _build_fake_ui_resources()
    # Unit lock semantics: exclusive per thread_id, non-blocking across distinct threads.
    assert acquire_thread_flight(res, "thread-a") is True
    assert acquire_thread_flight(res, "thread-a") is False
    assert is_thread_in_flight(res, "thread-a") is True
    assert acquire_thread_flight(res, "thread-b") is True
    release_thread_flight(res, "thread-a")
    release_thread_flight(res, "thread-b")
    assert is_thread_in_flight(res, "thread-a") is False

    # Browser refresh while a resume on `tid` is actively executing in the server process.
    set_ui_resource_factory(lambda: res)
    at1 = AppTest.from_file(_APP_PATH, default_timeout=30)
    at1.run()
    at1.text_input[0].set_value("Engineer, Texas")
    at1.button[0].click().run()
    tid = at1.query_params["thread_id"]
    assert "Clarify Search Target (Round 1)" in "\n".join(m.value for m in at1.markdown)

    # Simulate an in-flight resume in process-level ScoutUIResources during page reload.
    assert acquire_thread_flight(res, tid) is True
    try:
        at_refresh = AppTest.from_file(_APP_PATH, default_timeout=30)
        at_refresh.query_params["thread_id"] = tid
        at_refresh.run()
        assert not at_refresh.exception
        assert any("currently running" in msg.value.lower() for msg in at_refresh.info)
        assert not any(b.label == "Continue analysis" for b in at_refresh.button)
        assert next(b for b in at_refresh.button if b.label == "Run analysis").disabled
    finally:
        release_thread_flight(res, tid)

    # Once released, another refresh cleanly recovers the still-pending clarify form.
    at_after = AppTest.from_file(_APP_PATH, default_timeout=30)
    at_after.query_params["thread_id"] = tid
    at_after.run()
    assert "Clarify Search Target (Round 1)" in "\n".join(m.value for m in at_after.markdown)


def test_apptest_plan_review_form_edit_invalid_approve_and_cancel() -> None:
    # 1. Opt in via checkbox -> pause at plan review -> invalid edit -> Round 2 -> edit & approve
    res_edit, _ = _build_fake_ui_resources()
    set_ui_resource_factory(lambda: res_edit)

    at = AppTest.from_file(_APP_PATH, default_timeout=30)
    at.run()
    review_cb = next(cb for cb in at.checkbox if "review search plan" in cb.label.lower())
    assert review_cb.value is False
    review_cb.check()
    at.text_input[0].set_value("Software Engineer, Austin")
    next(b for b in at.button if b.label == "Run analysis").click().run()
    assert not at.exception
    assert "Review Search Plan (Round 1)" in "\n".join(m.value for m in at.markdown)
    assert any(b.label == "Approve and fetch" and b.proto.type == "primary" for b in at.button)
    assert any(b.label == "Cancel run" and b.proto.type == "secondary" for b in at.button)
    assert any(b.label == "Run analysis" and b.proto.type == "secondary" for b in at.button)

    # Invalid edit (days = 0) re-pauses via router loop cleanly with error message on Round 2
    days_input = next(ni for ni in at.number_input if "max days old" in ni.label.lower())
    days_input.set_value(0).run()
    next(b for b in at.button if b.label == "Approve and fetch").click().run()
    assert not at.exception
    assert "Review Search Plan (Round 2)" in "\n".join(m.value for m in at.markdown)
    assert any("between 1 and 365" in e.value.lower() for e in at.error)

    # Now enter valid lower target_postings=80 -> live diff shows before submitting!
    target_input = next(ni for ni in at.number_input if "target postings" in ni.label.lower())
    target_input.set_value(80).run()
    assert any("150 -> 80" in info.value for info in at.info)

    next(b for b in at.button if b.label == "Approve and fetch").click().run()
    assert not at.exception
    assert any("Status: ok" in c.value for c in at.caption)
    tid = at.query_params["thread_id"]
    insp = inspect_thread(res_edit.graph, tid)
    edit_assumptions = [
        a for a in insp.state["brief"].run_notes.assumptions if "Search plan edited by user" in a
    ]
    assert len(edit_assumptions) == 1
    assert "150 -> 80" in edit_assumptions[0]

    # 2. Plan review cancel flow -> status='cancelled', 0 fetch calls, no brief
    scout_app.clear_ui_cache()
    prov_cancel = _UiFakeJobsProvider()
    res_cancel, _ = _build_fake_ui_resources(provider=prov_cancel)
    set_ui_resource_factory(lambda: res_cancel)

    at_c = AppTest.from_file(_APP_PATH, default_timeout=30)
    at_c.run()
    next(cb for cb in at_c.checkbox if "review search plan" in cb.label.lower()).check()
    at_c.text_input[0].set_value("Software Engineer, Austin")
    next(b for b in at_c.button if b.label == "Run analysis").click().run()
    assert "Review Search Plan (Round 1)" in "\n".join(m.value for m in at_c.markdown)

    next(b for b in at_c.button if b.label == "Cancel run").click().run()
    assert not at_c.exception
    assert any("cancelled by user" in info.value.lower() for info in at_c.info)
    assert len(at_c.download_button) == 0
    assert prov_cancel.calls == []
