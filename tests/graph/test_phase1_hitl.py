"""Phase 1 graph tests covering clear path, interrupt/resume, and round cap."""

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
from scout.runner import resume_run, start_run


class FakeIntakeLLMGateway:
    """Deterministic scripted gateway returning IntakeResult plus stubbed Phase 2 fetch calls."""

    def __init__(self, results: list[IntakeResult]) -> None:
        self._results = list(results)
        self.calls: list[dict[str, Any]] = []

    def structured(
        self,
        schema: Any,
        messages: Sequence[BaseMessage],
        *,
        thinking: ThinkingLevel,
    ) -> Any:
        self.calls.append({"schema": schema, "messages": list(messages), "thinking": thinking})
        if schema is IntakeResult:
            return self._results.pop(0)
        if schema is SearchPlan:
            return SearchPlan(
                title_variants=["Data Analyst", "Software Engineer", "Data Engineer"],
                location_query="Bangalore",
                max_days_old=30,
                target_postings=150,
            )
        if schema is BatchAnalysisResponse:
            import re

            refs = re.findall(r'<posting ref="(P\d+)">', str(messages[-1].content))
            return BatchAnalysisResponse(
                items=[PostingAnalysis(ref=r, relevant=True, skills=["SQL"]) for r in refs]
            )
        if schema is BriefDraft:
            return BriefDraft(
                summary=(
                    "In a sample of 35 postings from the last 30 days, "
                    "35 were true Data Analyst roles."
                ),
                insights=[
                    InsightDraft(metric_key="volume", statement="35 relevant postings."),
                    InsightDraft(
                        metric_key="skills_top",
                        skills_named=["SQL"],
                        statement="SQL appears in 35 of 35 postings.",
                    ),
                ],
                suggested_title="Data Analyst",
                outlook="Competitive",
                outlook_reason="35 relevant postings across 35 employers with SQL demand.",
            )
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
                    "args": {
                        "country": "in",
                        "what": "Data Analyst",
                        "where": "Bangalore",
                        "page": 1,
                    },
                    "id": "phase1_test_call",
                    "type": "tool_call",
                }
            ],
        )


def _enough_provider() -> SyntheticJobsProvider:
    return SyntheticJobsProvider(
        generate_synthetic_postings(total=35, relevant_count=35, relevant_title="Data Analyst")
    )


def test_clear_request_runs_without_interrupt() -> None:
    settings = Settings(_env_file=None, thinking_intake="medium")
    fake_llm = FakeIntakeLLMGateway(
        [
            IntakeResult(
                request=HiringRequest(
                    role="Data Analyst",
                    location="Bangalore",
                    country_code="in",
                ),
                needs_clarification=False,
                questions=[],
                assumptions=[],
            )
        ]
    )
    graph = build_graph(
        GraphDeps(settings=settings, llm_gateway=fake_llm, jobs_provider=_enough_provider()),
        checkpointer=MemorySaver(),
    )

    result = start_run(graph, "Data Analyst, Bangalore")
    assert not result.interrupted
    assert result.state["status"] == "ok"
    assert result.state["request"].role == "Data Analyst"
    assert result.state["request"].country_code == "in"
    assert result.state["qa_history"] == []
    assert fake_llm.calls[0]["thinking"] == "medium"


def test_ambiguous_request_pauses_and_resumes_on_same_thread() -> None:
    settings = Settings(_env_file=None)
    fake_llm = FakeIntakeLLMGateway(
        [
            IntakeResult(
                request=HiringRequest(role="Engineer", location="Texas", country_code="us"),
                needs_clarification=True,
                questions=[
                    "Which engineering discipline (software, data, mechanical) are you hiring for?",
                    "Do you want all of Texas or a specific city like Austin or Dallas?",
                ],
                assumptions=[],
            ),
            IntakeResult(
                request=HiringRequest(
                    role="Software Engineer",
                    location="Austin, Texas",
                    country_code="us",
                ),
                needs_clarification=False,
                questions=[],
                assumptions=["Interpreted target role as full-time Software Engineer in Austin."],
            ),
        ]
    )
    graph = build_graph(
        GraphDeps(settings=settings, llm_gateway=fake_llm, jobs_provider=_enough_provider()),
        checkpointer=MemorySaver(),
    )

    paused = start_run(graph, "Engineer, Texas")
    assert paused.interrupted
    assert paused.round == 1
    assert len(paused.questions) == 2

    resumed = resume_run(graph, paused.thread_id, ["Software Engineer", "Austin"])
    assert not resumed.interrupted
    assert resumed.state["status"] == "ok"
    assert resumed.state["clarify_rounds"] == 1
    assert resumed.state["request"].role == "Software Engineer"
    assert resumed.state["request"].location == "Austin, Texas"
    assert len(resumed.state["qa_history"]) == 2
    assert resumed.state["qa_history"][0].answer == "Software Engineer"
    assert resumed.state["qa_history"][1].answer == "Austin"
    # Second intake call must have received the Q&A answers in the prompt
    assert "Austin" in str(fake_llm.calls[1]["messages"][-1].content)


def test_vague_answers_hit_round_cap_and_proceed_with_note() -> None:
    settings = Settings(_env_file=None, max_clarify_rounds=2)
    ambiguous = IntakeResult(
        request=HiringRequest(role="Engineer", location="Texas", country_code="us"),
        needs_clarification=True,
        questions=["Which engineering field?"],
        assumptions=["Defaulted to Software Engineer after vague reply."],
    )
    # Even if LLM keeps asking on round 2, intake enforces the round cap and proceeds.
    fake_llm = FakeIntakeLLMGateway([ambiguous, ambiguous, ambiguous])
    graph = build_graph(
        GraphDeps(settings=settings, llm_gateway=fake_llm, jobs_provider=_enough_provider()),
        checkpointer=MemorySaver(),
    )

    r1 = start_run(graph, "Engineer, Texas")
    assert r1.interrupted and r1.round == 1

    r2 = resume_run(graph, r1.thread_id, ["whatever"])
    assert r2.interrupted and r2.round == 2

    r3 = resume_run(graph, r1.thread_id, ["anything"])
    assert not r3.interrupted
    assert r3.state["status"] == "ok"
    assert r3.state["clarify_rounds"] == 2
    assert len(r3.state["qa_history"]) == 2
    assert any("round limit" in note.lower() for note in r3.state["run_notes"])


def test_cli_loops_on_interrupts(monkeypatch, capsys, tmp_path) -> None:
    import cli

    settings = Settings(_env_file=None)
    fake_llm = FakeIntakeLLMGateway(
        [
            IntakeResult(
                request=HiringRequest(role="Engineer", location="Texas", country_code="us"),
                needs_clarification=True,
                questions=["Which engineering discipline?"],
                assumptions=[],
            ),
            IntakeResult(
                request=HiringRequest(
                    role="Data Engineer", location="Austin, Texas", country_code="us"
                ),
                needs_clarification=False,
                questions=[],
                assumptions=[],
            ),
        ]
    )
    graph = build_graph(
        GraphDeps(settings=settings, llm_gateway=fake_llm, jobs_provider=_enough_provider()),
        checkpointer=MemorySaver(),
    )
    monkeypatch.setattr(cli, "_build_default_graph", lambda *, offline, jobs_mode=None: graph)
    answers = iter(["Data Engineer in Austin"])
    monkeypatch.setattr("builtins.input", lambda prompt="": next(answers))

    rc = cli.main(["Engineer, Texas", "--offline", "--out", str(tmp_path)])
    out = capsys.readouterr().out
    assert rc == 0
    assert "Clarifying questions (round 1):" in out
    assert "Data Engineer" in out
    assert "Austin, Texas" in out
    assert (tmp_path / "questions.md").exists()
