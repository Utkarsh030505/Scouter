"""Shared execution helpers for starting and resuming Scout runs."""
from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from typing import Any

from langgraph.types import Command


@dataclass(frozen=True)
class RunResult:
    """Normalized outcome of starting or resuming a graph thread."""

    thread_id: str
    interrupted: bool
    questions: list[str] = field(default_factory=list)
    round: int | None = None
    state: dict[str, Any] = field(default_factory=dict)


def _to_run_result(thread_id: str, raw_state: dict[str, Any]) -> RunResult:
    interrupts = raw_state.get("__interrupt__") or []
    if interrupts:
        first = interrupts[0]
        payload = getattr(first, "value", first)
        if isinstance(payload, dict):
            questions = [str(q) for q in payload.get("questions", [])]
            round_num = payload.get("round")
        else:
            questions = [str(payload)]
            round_num = None
        return RunResult(
            thread_id=thread_id,
            interrupted=True,
            questions=questions,
            round=int(round_num) if isinstance(round_num, int) else None,
            state=raw_state,
        )
    return RunResult(
        thread_id=thread_id,
        interrupted=False,
        state=raw_state,
    )


def start_run(
    graph: Any,
    raw_request: str,
    *,
    thread_id: str | None = None,
) -> RunResult:
    """Start a new hiring brief run and return either an interrupt or final state."""
    tid = thread_id or str(uuid.uuid4())
    config = {"configurable": {"thread_id": tid}}
    initial_state = {
        "raw_request": raw_request,
        "clarify_rounds": 0,
        "qa_history": [],
        "assumptions": [],
        "run_notes": [],
    }
    raw_state = graph.invoke(initial_state, config=config)
    return _to_run_result(tid, raw_state)


def resume_run(
    graph: Any,
    thread_id: str,
    answers: list[str],
) -> RunResult:
    """Resume a paused run on the same thread_id with user answers."""
    config = {"configurable": {"thread_id": thread_id}}
    raw_state = graph.invoke(Command(resume=answers), config=config)
    return _to_run_result(thread_id, raw_state)
