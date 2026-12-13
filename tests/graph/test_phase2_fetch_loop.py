"""Phase 2 offline graph tests covering fetch loop, fallback, broadening, and errors."""
from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from langchain_core.messages import AIMessage, BaseMessage
from langgraph.checkpoint.memory import MemorySaver
from tests.fixtures.synthetic import SyntheticJobsProvider, generate_synthetic_postings

from scout.agent.graph import GraphDeps, build_graph
from scout.config import Settings, ThinkingLevel
from scout.domain.schemas import (
    BatchAnalysisResponse,
    BriefDraft,
    HiringRequest,
    InsightDraft,
    IntakeResult,
    PostingAnalysis,
    SearchPlan,
)
from scout.infra.jobs.base import ProviderRateLimited
from scout.runner import start_run


class ScriptedPhase2LLMGateway:
    """Fake LLMGateway serving scripted structured outputs and tool calls."""

    def __init__(
        self,
        *,
        intake: IntakeResult,
        plan: SearchPlan,
        tool_call_responses: list[AIMessage] | None = None,
    ) -> None:
        self._intake = intake
        self._plan = plan
        self._tool_responses = list(tool_call_responses or [])
        self.structured_calls: list[dict[str, Any]] = []
        self.tool_calls: list[dict[str, Any]] = []

    def structured(
        self,
        schema: Any,
        messages: Sequence[BaseMessage],
        *,
        thinking: ThinkingLevel,
    ) -> Any:
        self.structured_calls.append({"schema": schema.__name__, "thinking": thinking})
        if schema is IntakeResult:
            return self._intake
        if schema is SearchPlan:
            return self._plan
        if schema is BatchAnalysisResponse:
            import re

            refs = re.findall(r'<posting ref="(P\d+)">', str(messages[-1].content))
            return BatchAnalysisResponse(
                items=[PostingAnalysis(ref=r, relevant=True, skills=["SQL"]) for r in refs]
            )
        if schema is BriefDraft:
            import ast
            import re

            m = re.search(
                r"Allowed suggested_title options \(pick verbatim\): (\[.*?\])",
                str(messages[-1].content),
            )
            titles = ast.literal_eval(m.group(1)) if m else ["Data Analyst"]
            picked = titles[0] if titles else "Data Analyst"
            return BriefDraft(
                summary="Analysed relevant postings in Bangalore.",
                insights=[
                    InsightDraft(metric_key="volume", statement="Relevant volume observed."),
                ],
                suggested_title=picked,
                outlook="Competitive",
                outlook_reason=(
                    "With 33% posted in the last 7 days and 100% within 30 days, "
                    "employer demand is active."
                ),
            )
        raise AssertionError(f"Unexpected schema {schema}")

    def tool_call(
        self,
        messages: Sequence[BaseMessage],
        tools: Sequence[Any],
        *,
        thinking: ThinkingLevel,
    ) -> AIMessage:
        self.tool_calls.append(
            {"messages": list(messages), "tools": [t.name for t in tools], "thinking": thinking}
        )
        if self._tool_responses:
            return self._tool_responses.pop(0)
        return AIMessage(content="", tool_calls=[])


def _clear_intake() -> IntakeResult:
    return IntakeResult(
        request=HiringRequest(role="Data Analyst", location="Bangalore", country_code="in"),
        needs_clarification=False,
        questions=[],
        assumptions=[],
    )


def test_graph_happy_path_parallel_multipage_no_broadening() -> None:
    postings = generate_synthetic_postings(total=90, relevant_count=45)
    provider = SyntheticJobsProvider(postings)
    plan = SearchPlan(
        title_variants=["Data Analyst", "BI Analyst"],
        location_query="Bangalore",
        max_days_old=30,
        target_postings=100,
    )
    tool_msg = AIMessage(
        content="",
        tool_calls=[
            {
                "name": "search_jobs",
                "args": {
                    "country": "in",
                    "what": "Data Analyst",
                    "where": "Bangalore",
                    "page": 1,
                    "results_per_page": 50,
                    "max_days_old": 30,
                },
                "id": "call_p1",
                "type": "tool_call",
            },
            {
                "name": "search_jobs",
                "args": {
                    "country": "in",
                    "what": "Data Analyst",
                    "where": "Bangalore",
                    "page": 2,
                    "results_per_page": 50,
                    "max_days_old": 30,
                },
                "id": "call_p2",
                "type": "tool_call",
            },
        ],
    )
    settings = Settings(_env_file=None, thinking_fetch_agent="medium")
    llm = ScriptedPhase2LLMGateway(
        intake=_clear_intake(), plan=plan, tool_call_responses=[tool_msg]
    )
    graph = build_graph(
        GraphDeps(settings=settings, llm_gateway=llm, jobs_provider=provider),
        checkpointer=MemorySaver(),
    )

    result = start_run(graph, "Data Analyst, Bangalore")
    assert not result.interrupted
    assert result.state["status"] == "ok"
    assert result.state["fetch_attempts"] == 0
    assert result.state["api_calls_used"] == 2
    assert len(result.state["postings"]) == 90
    assert result.state["relevant_prefilter_count"] == 45
    assert llm.tool_calls[0]["thinking"] == "medium"


def test_graph_no_tool_call_fallback_and_extra_calls_dropped() -> None:
    postings = generate_synthetic_postings(total=35, relevant_count=35)
    provider = SyntheticJobsProvider(postings)
    plan = SearchPlan(
        title_variants=["Data Analyst"],
        location_query="Bangalore",
        max_days_old=30,
        target_postings=100,
    )
    # First run: empty tool_calls triggers deterministic fallback (page 1)
    settings = Settings(_env_file=None, api_calls_per_attempt="2,1,1")
    llm_empty = ScriptedPhase2LLMGateway(
        intake=_clear_intake(),
        plan=plan,
        tool_call_responses=[AIMessage(content="I will search", tool_calls=[])],
    )
    graph = build_graph(
        GraphDeps(settings=settings, llm_gateway=llm_empty, jobs_provider=provider),
        checkpointer=MemorySaver(),
    )
    res = start_run(graph, "Data Analyst, Bangalore")
    assert res.state["status"] == "ok"
    assert res.state["api_calls_used"] == 1
    assert len(res.state["postings"]) == 35
    assert any("deterministic fallback" in n for n in res.state["run_notes"])

    # Second check: model emits 3 calls when allotment for attempt 0 is 2 -> 1 dropped
    extra_calls = AIMessage(
        content="",
        tool_calls=[
            {
                "name": "search_jobs",
                "args": {"country": "in", "what": "Data Analyst", "where": "Bangalore", "page": p},
                "id": f"c_{p}",
                "type": "tool_call",
            }
            for p in (1, 2, 3)
        ],
    )
    provider2 = SyntheticJobsProvider(postings)
    llm_extra = ScriptedPhase2LLMGateway(
        intake=_clear_intake(),
        plan=plan,
        tool_call_responses=[extra_calls],
    )
    graph2 = build_graph(
        GraphDeps(settings=settings, llm_gateway=llm_extra, jobs_provider=provider2),
        checkpointer=MemorySaver(),
    )
    res2 = start_run(graph2, "Data Analyst, Bangalore")
    assert res2.state["api_calls_used"] == 2
    assert any("Dropped 1 extra tool call" in n for n in res2.state["run_notes"])


def test_graph_broadens_exactly_twice_then_continues_with_note() -> None:
    # 10 relevant postings < 30 -> triggers 2 broadenings -> >= 5 so continues to summary
    postings = generate_synthetic_postings(total=10, relevant_count=10, relevant_title="Niche Role")
    provider = SyntheticJobsProvider(postings)
    plan = SearchPlan(
        title_variants=["Senior Niche Role"],
        location_query="Austin, Texas",
        max_days_old=30,
        target_postings=150,
    )
    intake = IntakeResult(
        request=HiringRequest(
            role="Senior Niche Role", location="Austin, Texas", country_code="us"
        ),
        needs_clarification=False,
        questions=[],
        assumptions=[],
    )
    # Every attempt triggers fallback or single call returning same 10 postings (<30)
    calls = [
        AIMessage(
            content="",
            tool_calls=[
                {
                    "name": "search_jobs",
                    "args": {
                        "country": "us",
                        "what": "Senior Niche Role",
                        "where": "Austin, Texas",
                        "page": 1,
                    },
                    "id": f"c{i}",
                    "type": "tool_call",
                }
            ],
        )
        for i in range(3)
    ]
    llm = ScriptedPhase2LLMGateway(intake=intake, plan=plan, tool_call_responses=calls)
    graph = build_graph(
        GraphDeps(settings=Settings(_env_file=None), llm_gateway=llm, jobs_provider=provider),
        checkpointer=MemorySaver(),
    )

    res = start_run(graph, "Senior Niche Role, Austin, Texas")
    assert res.state["status"] == "ok"
    assert res.state["fetch_attempts"] == 2
    assert res.state["api_calls_used"] == 3
    assert any(
        "continued with 10 postings after 2 broadenings" in n for n in res.state["run_notes"]
    )


def test_graph_zero_postings_ends_in_insufficient() -> None:
    provider = SyntheticJobsProvider([])
    plan = SearchPlan(
        title_variants=["Rare Role"],
        location_query="Smalltown",
        max_days_old=30,
        target_postings=150,
    )
    llm = ScriptedPhase2LLMGateway(intake=_clear_intake(), plan=plan)
    graph = build_graph(
        GraphDeps(settings=Settings(_env_file=None), llm_gateway=llm, jobs_provider=provider),
        checkpointer=MemorySaver(),
    )
    res = start_run(graph, "Rare Role, Smalltown")
    assert res.state["status"] == "insufficient_data"
    assert res.state["fetch_attempts"] == 2
    assert any("Insufficient data" in n for n in res.state["run_notes"])


def test_graph_partial_tool_error_still_completes() -> None:
    postings = generate_synthetic_postings(total=40, relevant_count=40)
    provider = SyntheticJobsProvider(
        postings,
        error_on_calls={2: ProviderRateLimited("429 on page 2", retry_after=30)},
    )
    plan = SearchPlan(
        title_variants=["Data Analyst"],
        location_query="Bangalore",
        max_days_old=30,
        target_postings=100,
    )
    two_calls = AIMessage(
        content="",
        tool_calls=[
            {
                "name": "search_jobs",
                "args": {"country": "in", "what": "Data Analyst", "where": "Bangalore", "page": 1},
                "id": "p1",
                "type": "tool_call",
            },
            {
                "name": "search_jobs",
                "args": {"country": "in", "what": "Data Analyst", "where": "Bangalore", "page": 2},
                "id": "p2",
                "type": "tool_call",
            },
        ],
    )
    llm = ScriptedPhase2LLMGateway(
        intake=_clear_intake(),
        plan=plan,
        tool_call_responses=[two_calls],
    )
    graph = build_graph(
        GraphDeps(settings=Settings(_env_file=None), llm_gateway=llm, jobs_provider=provider),
        checkpointer=MemorySaver(),
    )

    res = start_run(graph, "Data Analyst, Bangalore")
    assert res.state["status"] == "ok"
    assert len(res.state["postings"]) == 40
    assert len(res.state["fetch_errors"]) == 1
    assert "rate_limited" in res.state["fetch_errors"][0]


def test_cli_prints_compact_node_progress_and_fetch_summary(
    monkeypatch, capsys, tmp_path
) -> None:
    import cli

    postings = generate_synthetic_postings(total=35, relevant_count=35)
    provider = SyntheticJobsProvider(postings)
    plan = SearchPlan(
        title_variants=["Data Analyst"],
        location_query="Bangalore",
        max_days_old=30,
        target_postings=100,
    )
    llm = ScriptedPhase2LLMGateway(intake=_clear_intake(), plan=plan)
    settings = Settings(_env_file=None)
    graph = build_graph(
        GraphDeps(settings=settings, llm_gateway=llm, jobs_provider=provider),
        checkpointer=MemorySaver(),
    )
    monkeypatch.setattr(
        cli, "_build_default_graph", lambda *, offline, jobs_mode=None: (settings, graph)
    )

    rc = cli.main(["Data Analyst, Bangalore", "--offline", "--out", str(tmp_path)])
    out = capsys.readouterr().out
    assert rc == 0
    assert "[intake]" in out
    assert "[plan_search]" in out
    assert "[fetch_agent]" in out
    assert "[execute_tool_calls]" in out
    assert "[assess]" in out
    assert "[plan_batches]" in out
    assert "[analyse_batch]" in out
    assert "[compute_stats]" in out
    assert "[write_brief]" in out
    assert "=== Scout Brief Complete" in out
    assert (tmp_path / "brief.json").exists()
    assert (tmp_path / "brief.md").exists()

