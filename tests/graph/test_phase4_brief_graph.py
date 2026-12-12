"""Phase 4 offline graph tests for write_brief assembly, repairs, fallback, and insufficient."""
from __future__ import annotations

import re
from collections.abc import Sequence
from typing import Any

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage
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
    MarketBrief,
    Posting,
    PostingAnalysis,
    SearchPlan,
)
from scout.infra.llm_gateway import BudgetExceeded, LLMOutputError
from scout.runner import start_run


class ScriptedPhase4LLMGateway:
    """Fake LLMGateway serving scripted BriefDraft responses and error modes."""

    def __init__(
        self,
        *,
        brief_responses: list[Any],
        skills: list[str] | None = None,
    ) -> None:
        self._brief_responses = list(brief_responses)
        self._skills = skills or ["SQL", "Python"]
        self.brief_calls: list[list[BaseMessage]] = []

    def structured(
        self,
        schema: Any,
        messages: Sequence[BaseMessage],
        *,
        thinking: ThinkingLevel,
    ) -> Any:
        if schema is IntakeResult:
            return IntakeResult(
                request=HiringRequest(role="Data Analyst", location="Bangalore", country_code="in"),
                needs_clarification=False,
                questions=[],
                assumptions=[],
            )
        if schema is SearchPlan:
            return SearchPlan(
                title_variants=["Data Analyst"],
                location_query="Bangalore",
                max_days_old=30,
                target_postings=100,
            )
        if schema is BatchAnalysisResponse:
            refs = re.findall(r'<posting ref="(P\d+)">', str(messages[-1].content))
            return BatchAnalysisResponse(
                items=[
                    PostingAnalysis(ref=r, relevant=True, skills=list(self._skills))
                    for r in refs
                ]
            )
        if schema is BriefDraft:
            self.brief_calls.append(list(messages))
            nxt = self._brief_responses.pop(0)
            if isinstance(nxt, Exception):
                raise nxt
            return nxt
        raise AssertionError(f"Unexpected schema {schema}")

    def tool_call(
        self,
        messages: Sequence[BaseMessage],
        tools: Sequence[Any],
        *,
        thinking: ThinkingLevel,
    ) -> AIMessage:
        return AIMessage(
            content="",
            tool_calls=[
                {
                    "name": "search_jobs",
                    "args": {"country": "in", "what": "Data Analyst", "where": "Bangalore"},
                    "id": "p4_call",
                    "type": "tool_call",
                }
            ],
        )


def test_write_brief_overwrites_confidence_and_postings_behind_and_captures_matches() -> None:
    postings = generate_synthetic_postings(total=40, relevant_count=40)
    provider = SyntheticJobsProvider(postings)
    draft = BriefDraft(
        summary="40 relevant postings found out of 40 analysed.",
        insights=[
            InsightDraft(metric_key="volume", statement="40 relevant postings observed."),
            InsightDraft(metric_key="skills_top", statement="SQL appears in 40 postings."),
        ],
        suggested_title="Data Analyst",
        outlook="Competitive",
        outlook_reason="40 relevant postings observed.",
    )
    llm = ScriptedPhase4LLMGateway(brief_responses=[draft])
    graph = build_graph(
        GraphDeps(settings=Settings(_env_file=None), llm_gateway=llm, jobs_provider=provider),
        checkpointer=MemorySaver(),
    )

    res = start_run(graph, "Data Analyst, Bangalore")
    assert res.state["status"] == "ok"
    brief: MarketBrief = res.state["brief"]
    assert brief.recommendations.suggested_title == "Data Analyst"
    assert brief.recommendations.lead_skills == ["Python", "SQL"]
    assert brief.recommendations.salary_band is not None
    # Python sets confidence and postings_behind from stats (skills capped at Medium even at 40)
    ins_map = {ins.metric_key: ins for ins in brief.insights}
    assert ins_map["volume"].confidence == "High"
    assert ins_map["volume"].postings_behind == 40
    assert ins_map["skills_top"].confidence == "Medium"
    assert ins_map["skills_top"].postings_behind == 40
    # Volume honesty: total_matches_by_query preserved and labelled upper bound
    assert brief.stats is not None
    assert brief.stats.demand.total_matches_label == "keyword matches, upper bound"
    assert brief.run_notes.total_matches_by_query == {"Data Analyst | Bangalore | p1": 40}
    assert "keyword matches, upper bound" in res.state["brief_markdown"]


def test_unknown_metric_key_and_bad_title_trigger_repair_then_succeed() -> None:
    postings = generate_synthetic_postings(total=35, relevant_count=35)
    provider = SyntheticJobsProvider(postings)
    bad_key_draft = BriefDraft.model_construct(
        summary="35 relevant postings.",
        insights=[InsightDraft.model_construct(metric_key="bogus_key", statement="35 postings.")],
        suggested_title="Data Analyst",
        outlook="Competitive",
        outlook_reason="35 postings.",
    )
    bad_title_draft = BriefDraft(
        summary="35 relevant postings.",
        insights=[InsightDraft(metric_key="volume", statement="35 postings.")],
        suggested_title="Chief Data Wizard",
        outlook="Competitive",
        outlook_reason="35 postings.",
    )
    valid_draft = BriefDraft(
        summary="35 relevant postings.",
        insights=[InsightDraft(metric_key="volume", statement="35 postings.")],
        suggested_title="Data Analyst",
        outlook="Competitive",
        outlook_reason="35 postings.",
    )
    llm = ScriptedPhase4LLMGateway(
        brief_responses=[bad_key_draft, bad_title_draft, valid_draft]
    )
    graph = build_graph(
        GraphDeps(settings=Settings(_env_file=None), llm_gateway=llm, jobs_provider=provider),
        checkpointer=MemorySaver(),
    )

    res = start_run(graph, "Data Analyst, Bangalore")
    assert res.state["status"] == "ok"
    assert len(llm.brief_calls) == 3
    assert isinstance(llm.brief_calls[1][-1], HumanMessage)
    assert "bogus_key" in str(llm.brief_calls[1][-1].content)
    assert isinstance(llm.brief_calls[2][-1], HumanMessage)
    assert "Chief Data Wizard" in str(llm.brief_calls[2][-1].content)


def test_malformed_brief_twice_and_budget_exceeded_fall_back_to_degraded() -> None:
    postings = generate_synthetic_postings(total=35, relevant_count=35)
    for exc in (LLMOutputError("bad json"), BudgetExceeded("budget cap reached")):
        provider = SyntheticJobsProvider(postings)
        llm = ScriptedPhase4LLMGateway(brief_responses=[exc])
        graph = build_graph(
            GraphDeps(settings=Settings(_env_file=None), llm_gateway=llm, jobs_provider=provider),
            checkpointer=MemorySaver(),
        )
        res = start_run(graph, "Data Analyst, Bangalore")
        assert res.state["status"] == "degraded"
        brief: MarketBrief = res.state["brief"]
        assert brief.status == "degraded"
        assert any("deterministic fallback brief" in d for d in brief.run_notes.degradations)
        assert "## Summary" in res.state["brief_markdown"]


def test_no_salary_data_disallows_salary_range_and_omits_band() -> None:
    postings = [
        Posting(
            id=f"NS-{i}",
            title="Data Analyst",
            company=f"Acme {i}",
            description="SQL Python",
        )
        for i in range(35)
    ]
    provider = SyntheticJobsProvider(postings)
    # First draft illegally references salary_range when no pay data exists; second fixes it
    bad_pay_draft = BriefDraft(
        summary="35 relevant postings.",
        insights=[InsightDraft(metric_key="salary_range", statement="0 pay disclosed.")],
        suggested_title="Data Analyst",
        outlook="Competitive",
        outlook_reason="35 postings.",
    )
    good_draft = BriefDraft(
        summary="35 relevant postings with no employer-disclosed pay.",
        insights=[InsightDraft(metric_key="pay_disclosure", statement="0 of 35 disclosed pay.")],
        suggested_title="Data Analyst",
        outlook="Competitive",
        outlook_reason="35 relevant postings.",
    )
    llm = ScriptedPhase4LLMGateway(brief_responses=[bad_pay_draft, good_draft])
    graph = build_graph(
        GraphDeps(settings=Settings(_env_file=None), llm_gateway=llm, jobs_provider=provider),
        checkpointer=MemorySaver(),
    )

    res = start_run(graph, "Data Analyst, Bangalore")
    assert res.state["status"] == "ok"
    brief: MarketBrief = res.state["brief"]
    assert brief.recommendations.salary_band is None
    assert "Insufficient disclosed pay data" in res.state["brief_markdown"]
    assert len(llm.brief_calls) == 2


def test_insufficient_path_with_zero_and_four_postings() -> None:
    for count in (0, 4):
        postings = generate_synthetic_postings(total=count, relevant_count=count)
        provider = SyntheticJobsProvider(postings)
        llm = ScriptedPhase4LLMGateway(brief_responses=[])
        graph = build_graph(
            GraphDeps(settings=Settings(_env_file=None), llm_gateway=llm, jobs_provider=provider),
            checkpointer=MemorySaver(),
        )
        res = start_run(graph, "Data Analyst, Bangalore")
        assert res.state["status"] == "insufficient_data"
        brief: MarketBrief = res.state["brief"]
        assert brief.status == "insufficient_data"
        assert brief.recommendations.salary_band is None
        assert llm.brief_calls == []  # insufficient node makes zero LLM calls
        assert "## Summary" in res.state["brief_markdown"]
        assert "minimum threshold (5)" in res.state["brief_markdown"]
