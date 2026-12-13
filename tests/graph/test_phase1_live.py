"""Opt-in live Phase 1 tests against Gemini (skipped in default pytest runs)."""

from __future__ import annotations

import pytest
from langgraph.checkpoint.memory import MemorySaver

from scout.agent.graph import GraphDeps, build_graph
from scout.config import get_settings
from scout.infra.llm_gateway import LLMGateway
from scout.runner import resume_run, start_run


@pytest.mark.live
def test_live_phase1_clear_and_ambiguous_paths() -> None:
    settings = get_settings()
    if settings.gemini_api_key is None or not settings.gemini_api_key.get_secret_value():
        pytest.skip("GEMINI_API_KEY not configured.")

    graph = build_graph(
        GraphDeps(settings=settings, llm_gateway=LLMGateway(settings)),
        checkpointer=MemorySaver(),
    )

    clear = start_run(graph, "Data Analyst, Bangalore")
    assert not clear.interrupted
    assert clear.state["status"] == "ok"
    assert clear.state["request"].country_code == "in"

    paused = start_run(graph, "Engineer, Texas")
    assert paused.interrupted
    assert 1 <= len(paused.questions) <= 3
    resumed = resume_run(
        graph,
        paused.thread_id,
        ["Software Engineer" if i == 0 else "Austin" for i in range(len(paused.questions))],
    )
    assert not resumed.interrupted
    assert resumed.state["status"] == "ok"
    assert resumed.state["request"].country_code == "us"
    assert len(resumed.state["qa_history"]) == len(paused.questions)
