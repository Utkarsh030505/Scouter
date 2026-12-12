"""Phase 4/4b offline graph tests for write_brief assembly, repairs, fallback, and evidence."""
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
        per_posting_skills: dict[int, list[str]] | None = None,
    ) -> None:
        self._brief_responses = list(brief_responses)
        self._skills = skills or ["SQL", "Python"]
        self._per_posting_skills = per_posting_skills or {}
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
            lines = str(messages[-1].content).splitlines()
            items: list[PostingAnalysis] = []
            for idx, line in enumerate(lines):
                m = re.match(r'^<posting ref="(P\d+)">(.*)$', line)
                if not m:
                    continue
                ref = m.group(1)
                if self._per_posting_skills:
                    # Extract skill tags encoded in test snippet (SKILL_TAGS:[...]) or by idx
                    tm = re.search(r"SKILL_TAGS:([^|<]+)", m.group(2))
                    if tm:
                        raw = tm.group(1).strip()
                        sk = [s.strip() for s in raw.split(",") if s.strip()]
                    else:
                        sk = list(self._per_posting_skills.get(idx, []))
                else:
                    sk = list(self._skills)
                items.append(PostingAnalysis(ref=ref, relevant=True, skills=sk))
            return BatchAnalysisResponse(items=items)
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


def test_write_brief_overwrites_confidence_min_named_skill_and_evidence() -> None:
    postings = generate_synthetic_postings(total=40, relevant_count=40)
    # Assign SQL to first 15 postings, Python to first 4, Power BI to 2 (< threshold 3), DAX to 1
    expected_sql_or_python_ids: set[str] = set()
    for idx, p in enumerate(postings):
        tags: list[str] = []
        if idx < 15:
            tags.append("SQL")
            expected_sql_or_python_ids.add(p.id)
        if idx < 4:
            tags.append("Python")
            expected_sql_or_python_ids.add(p.id)
        if 30 <= idx < 32:
            tags.append("Power BI")
        if idx == 35:
            tags.append("DAX")
        p.description = f"SKILL_TAGS:{','.join(tags)} | Data analysis role."

    provider = SyntheticJobsProvider(postings)
    draft = BriefDraft(
        summary=(
            "In a sample of 40 postings from the last 30 days, 40 were true Data Analyst roles."
        ),
        insights=[
            InsightDraft(metric_key="volume", statement="40 relevant postings observed."),
            InsightDraft(
                metric_key="skills_top",
                skills_named=["SQL", "Python"],
                statement="SQL appears in 15 of 40 and Python in 4 of 40 postings.",
            ),
        ],
        suggested_title="Data Analyst",
        outlook="Competitive",
        outlook_reason=(
            "40 relevant postings across 40 employers with 100% posted within 30 days."
        ),
    )
    llm = ScriptedPhase4LLMGateway(
        brief_responses=[draft],
        per_posting_skills={0: ["sentinel"]},
    )
    graph = build_graph(
        GraphDeps(settings=Settings(_env_file=None), llm_gateway=llm, jobs_provider=provider),
        checkpointer=MemorySaver(),
    )

    res = start_run(graph, "Data Analyst, Bangalore")
    assert res.state["status"] == "ok"
    brief: MarketBrief = res.state["brief"]
    assert brief.recommendations.suggested_title == "Data Analyst"
    # P1-5: Power BI (2 postings < threshold 3) excluded, fewer than 3 qualify -> thin evidence
    assert brief.recommendations.lead_skills == ["SQL", "Python"]
    assert brief.recommendations.lead_skills_note is not None
    assert "thin evidence" in brief.recommendations.lead_skills_note.lower()
    assert "thin evidence" in res.state["brief_markdown"].lower()

    ins_map = {ins.metric_key: ins for ins in brief.insights}
    assert ins_map["volume"].confidence == "High"
    assert ins_map["volume"].postings_behind == 40
    # P1-4: skills_top postings_behind = min(SQL=15, Python=4) = 4 -> Low confidence
    assert ins_map["skills_top"].postings_behind == 4
    assert ins_map["skills_top"].confidence == "Low"
    assert ins_map["skills_top"].base_sample_size == 40
    assert ins_map["skills_top"].skills_named == ["SQL", "Python"]

    # P1-3: skills_top evidence matches postings mentioning SQL/Python (first 15 only)
    assert len(brief.evidence["skills_top"]) == 15
    assert set(brief.evidence["skills_top"]) == expected_sql_or_python_ids
    assert len(brief.evidence["pay_disclosure"]) == len(brief.evidence["salary_range"])
    assert brief.stats is not None
    assert "do not add them together" in brief.stats.demand.total_matches_label
    assert brief.run_notes.total_matches_by_query == {"Data Analyst": 40}
    assert "## Evidence Appendix" not in res.state["brief_markdown"]


def test_unknown_metric_key_bad_title_one_signal_and_bad_skill_trigger_repair() -> None:
    postings = generate_synthetic_postings(total=35, relevant_count=35)
    provider = SyntheticJobsProvider(postings)
    bad_key_draft = BriefDraft.model_construct(
        summary="35 relevant postings.",
        insights=[InsightDraft.model_construct(metric_key="bogus_key", statement="35 postings.")],
        suggested_title="Data Analyst",
        outlook="Competitive",
        outlook_reason="35 postings across 35 employers.",
    )
    one_signal_outlook = BriefDraft(
        summary="35 relevant postings.",
        insights=[
            InsightDraft(metric_key="volume", statement="35 postings."),
            InsightDraft(
                metric_key="skills_top",
                skills_named=["Rust"],  # unknown skill -> triggers repair too if tested alone
                statement="Rust in 10 postings.",
            ),
        ],
        suggested_title="Data Analyst",
        outlook="Competitive",
        outlook_reason="With 31% of postings posted in the last 7 days, hiring is competitive.",
    )
    bad_title_draft = BriefDraft(
        summary="35 relevant postings.",
        insights=[InsightDraft(metric_key="volume", statement="35 postings.")],
        suggested_title="Chief Data Wizard",
        outlook="Competitive",
        outlook_reason="35 postings across 35 employers.",
    )
    valid_draft = BriefDraft(
        summary="35 relevant postings.",
        insights=[
            InsightDraft(metric_key="volume", statement="35 postings."),
            InsightDraft(
                metric_key="skills_top",
                skills_named=["SQL"],
                statement="SQL appears in 35 of 35 postings.",
            ),
        ],
        suggested_title="Data Analyst",
        outlook="Competitive",
        outlook_reason="35 postings across 35 employers.",
    )
    # Test 1: bogus metric_key + bad title repair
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
    assert "Chief Data Wizard" in str(llm.brief_calls[2][-1].content)

    # Test 2: one-signal outlook and unknown skills_named trigger repair
    bad_skill_only = BriefDraft(
        summary="35 relevant postings.",
        insights=[
            InsightDraft(
                metric_key="skills_top",
                skills_named=["Rust"],
                statement="Rust noted.",
            )
        ],
        suggested_title="Data Analyst",
        outlook="Competitive",
        outlook_reason="35 postings across 35 employers.",
    )
    one_signal_only = BriefDraft(
        summary="35 relevant postings.",
        insights=[InsightDraft(metric_key="volume", statement="35 postings.")],
        suggested_title="Data Analyst",
        outlook="Competitive",
        outlook_reason="With 31% posted in the last 7 days, hiring is competitive.",
    )
    llm2 = ScriptedPhase4LLMGateway(
        brief_responses=[bad_skill_only, one_signal_only, valid_draft]
    )
    graph2 = build_graph(
        GraphDeps(
            settings=Settings(_env_file=None),
            llm_gateway=llm2,
            jobs_provider=SyntheticJobsProvider(postings),
        ),
        checkpointer=MemorySaver(),
    )
    res2 = start_run(graph2, "Data Analyst, Bangalore")
    assert res2.state["status"] == "ok"
    assert len(llm2.brief_calls) == 3
    assert "Rust" in str(llm2.brief_calls[1][-1].content)
    assert "at least two distinct statistics" in str(llm2.brief_calls[2][-1].content)
    assert one_signal_outlook.outlook == "Competitive"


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
        assert "thin evidence" in res.state["brief_markdown"].lower()
        assert not re.search(r"\b\d+\.0\b", res.state["brief_markdown"])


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
    bad_pay_draft = BriefDraft(
        summary="35 relevant postings.",
        insights=[InsightDraft(metric_key="salary_range", statement="0 pay disclosed.")],
        suggested_title="Data Analyst",
        outlook="Competitive",
        outlook_reason="35 postings across 35 employers.",
    )
    good_draft = BriefDraft(
        summary="35 relevant postings with no employer-disclosed pay.",
        insights=[InsightDraft(metric_key="pay_disclosure", statement="0 of 35 disclosed pay.")],
        suggested_title="Data Analyst",
        outlook="Competitive",
        outlook_reason="35 relevant postings across 35 employers with 0 disclosed pay.",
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
        assert llm.brief_calls == []
        assert "## Summary" in res.state["brief_markdown"]
        assert "minimum threshold (5)" in res.state["brief_markdown"]
