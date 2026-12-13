"""Clarify node: pauses via LangGraph interrupt() to collect user answers."""

from __future__ import annotations

from typing import Any

from langgraph.types import interrupt

from scout.agent.state import ScoutState
from scout.domain.schemas import QAPair


def _normalize_answers(raw: Any, count: int) -> list[str]:
    if isinstance(raw, str):
        answers = [raw]
    elif isinstance(raw, list):
        answers = [str(item) for item in raw]
    elif raw is None:
        answers = []
    else:
        answers = [str(raw)]
    if len(answers) < count:
        answers.extend([""] * (count - len(answers)))
    return answers[:count]


def clarify(state: ScoutState) -> dict[str, Any]:
    """Pause the graph for clarifying answers without side effects before interrupt()."""
    questions = list(state.get("questions", []))
    next_round = int(state.get("clarify_rounds", 0)) + 1

    # No LLM or API calls may occur before interrupt(), as LangGraph re-runs the node on resume.
    raw_answers = interrupt({"kind": "clarify", "questions": questions, "round": next_round})
    answers = _normalize_answers(raw_answers, len(questions))

    pairs = [
        QAPair(question=question, answer=answer.strip())
        for question, answer in zip(questions, answers, strict=True)
    ]
    return {
        "qa_history": pairs,
        "clarify_rounds": next_round,
    }
