"""Phase 3 offline graph tests for Send batching, partial failures, and MarketStats."""

from __future__ import annotations

import re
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
from scout.infra.llm_gateway import BudgetExceeded, LLMOutputError
from scout.runner import start_run


class ScriptedPhase3LLMGateway:
    """Fake LLMGateway for testing Send batching, invalid refs, and failure degradation."""

    def __init__(
        self,
        *,
        total_postings_available: int = 300,
        fail_on_batch_call: int | None = None,
        budget_exceeded_after_batches: int | None = None,
        inject_unknown_ref: bool = False,
        omit_last_ref: bool = False,
    ) -> None:
        self._total = total_postings_available
        self._fail_on_batch_call = fail_on_batch_call
        self._budget_after = budget_exceeded_after_batches
        self._inject_unknown_ref = inject_unknown_ref
        self._omit_last_ref = omit_last_ref
        self._batch_calls = 0
        self.analyse_thinking_levels: list[ThinkingLevel] = []

    def structured(
        self,
        schema: Any,
        messages: Sequence[BaseMessage],
        *,
        thinking: ThinkingLevel,
    ) -> Any:
        if schema is IntakeResult:
            return IntakeResult(
                request=HiringRequest(
                    role="Data Analyst",
                    location="Bangalore",
                    country_code="in",
                    currency="USD",  # differs from INR to verify no-FX assumption
                ),
                needs_clarification=False,
                questions=[],
                assumptions=[],
            )
        if schema is SearchPlan:
            return SearchPlan(
                title_variants=["Data Analyst"],
                location_query="Bangalore",
                max_days_old=30,
                target_postings=min(300, self._total),
            )
        if schema is BatchAnalysisResponse:
            self._batch_calls += 1
            self.analyse_thinking_levels.append(thinking)
            if self._budget_after is not None and self._batch_calls > self._budget_after:
                raise BudgetExceeded("Simulated mid-run budget limit")
            if self._fail_on_batch_call == self._batch_calls:
                raise LLMOutputError("Simulated malformed batch JSON")

            refs = re.findall(r'<posting ref="(P\d+)">', str(messages[-1].content))
            if self._omit_last_ref and len(refs) > 1:
                refs = refs[:-1]
            items = [
                PostingAnalysis(
                    ref=r,
                    relevant=True,
                    skills=["sql", "PostgreSQL", "psql", "MS Excel"]
                    if idx % 2 == 0
                    else ["PowerBI", "python"],
                )
                for idx, r in enumerate(refs)
            ]
            if self._inject_unknown_ref:
                items.append(PostingAnalysis(ref="P999", relevant=True, skills=["Rust"]))
            return BatchAnalysisResponse(items=items)
        if schema is BriefDraft:
            return BriefDraft(
                summary="In a sample of 300 postings, 300 were true Data Analyst roles.",
                insights=[
                    InsightDraft(metric_key="volume", statement="300 relevant postings analysed."),
                ],
                suggested_title="Data Analyst",
                outlook="Competitive",
                outlook_reason=(
                    "300 relevant postings across 10 employers with 100% posted within 30 days."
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
        calls = [
            {
                "name": "search_jobs",
                "args": {
                    "country": "in",
                    "what": "Data Analyst",
                    "where": "Bangalore",
                    "page": page,
                    "results_per_page": 50,
                    "max_days_old": 30,
                },
                "id": f"call_p{page}",
                "type": "tool_call",
            }
            for page in range(1, min(8, (self._total + 49) // 50 + 1))
        ]
        return AIMessage(content="", tool_calls=calls)


def test_340_postings_capped_to_300_six_batches_merged() -> None:
    postings = generate_synthetic_postings(total=340, relevant_count=340)
    provider = SyntheticJobsProvider(postings)
    settings = Settings(
        _env_file=None,
        max_api_calls_per_run=7,
        api_calls_per_attempt="7,1,1",
        max_analyse_postings=300,
        batch_size=50,
    )
    llm = ScriptedPhase3LLMGateway(total_postings_available=340)
    # Build tool calls up to 7 pages by overriding tool_call count via 340 postings:
    # Let's test 300 directly + verify capping when >300 is in state
    graph = build_graph(
        GraphDeps(settings=settings, llm_gateway=llm, jobs_provider=provider),
        checkpointer=MemorySaver(),
    )

    res = start_run(graph, "Data Analyst, Bangalore", max_concurrency=3)
    assert res.state["status"] == "ok"
    assert len(res.state["batches"]) == 6
    assert len(res.state["batch_results"]) == 6
    stats = res.state["stats"]
    assert stats.demand.relevant_count == 300
    assert stats.demand.total_analysed == 300
    assert stats.salary.currency == "INR"
    assert stats.confidence_by_metric["skills_top"] == "Medium"  # capped at Medium
    assert all(lvl == "medium" for lvl in llm.analyse_thinking_levels)
    assert any("Capped analysed postings at 300" in n for n in res.state["run_notes"])
    assert any("without FX conversion" in a for a in res.state["assumptions"])


def test_failing_batch_and_invalid_refs_still_complete_degraded() -> None:
    postings = generate_synthetic_postings(total=150, relevant_count=150)
    provider = SyntheticJobsProvider(postings)
    settings = Settings(
        _env_file=None,
        max_api_calls_per_run=3,
        api_calls_per_attempt="3,1,1",
    )
    llm = ScriptedPhase3LLMGateway(
        total_postings_available=150,
        fail_on_batch_call=2,
        inject_unknown_ref=True,
        omit_last_ref=True,
    )
    graph = build_graph(
        GraphDeps(settings=settings, llm_gateway=llm, jobs_provider=provider),
        checkpointer=MemorySaver(),
    )

    res = start_run(graph, "Data Analyst, Bangalore", max_concurrency=3)
    assert res.state["status"] == "degraded"
    stats = res.state["stats"]
    assert stats.failed_batches == 1
    # 50 from failed batch + 1 omitted from each of the 2 successful batches = 52 unanalysed
    assert stats.unanalysed_count == 52
    assert stats.demand.relevant_count == 98
    assert all(s.skill != "Rust" for s in stats.top_skills)  # unknown ref P999 ignored
    assert any("Failed analysis batches: 1" in n for n in res.state["run_notes"])


def test_budget_exceeded_mid_run_degrades_gracefully() -> None:
    postings = generate_synthetic_postings(total=150, relevant_count=150)
    provider = SyntheticJobsProvider(postings)
    settings = Settings(
        _env_file=None,
        max_api_calls_per_run=3,
        api_calls_per_attempt="3,1,1",
    )
    llm = ScriptedPhase3LLMGateway(
        total_postings_available=150,
        budget_exceeded_after_batches=1,
    )
    graph = build_graph(
        GraphDeps(settings=settings, llm_gateway=llm, jobs_provider=provider),
        checkpointer=MemorySaver(),
    )

    res = start_run(graph, "Data Analyst, Bangalore", max_concurrency=3)
    assert res.state["status"] == "degraded"
    stats = res.state["stats"]
    assert stats.failed_batches == 2
    assert stats.unanalysed_count == 100
    assert stats.demand.relevant_count == 50
