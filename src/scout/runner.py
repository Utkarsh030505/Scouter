"""Shared execution helpers for starting and resuming Scout runs."""
from __future__ import annotations

import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from langgraph.types import Command

NodeUpdateCallback = Callable[[str, dict[str, Any]], None]


@dataclass(frozen=True)
class RunResult:
    """Normalized outcome of starting or resuming a graph thread."""

    thread_id: str
    interrupted: bool
    questions: list[str] = field(default_factory=list)
    round: int | None = None
    state: dict[str, Any] = field(default_factory=dict)


def _interrupt_to_run_result(
    thread_id: str, interrupts: Any, state: dict[str, Any]
) -> RunResult:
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
        state=state,
    )


def _to_run_result(thread_id: str, raw_state: dict[str, Any]) -> RunResult:
    interrupts = raw_state.get("__interrupt__") or []
    if interrupts:
        return _interrupt_to_run_result(thread_id, interrupts, raw_state)
    return RunResult(
        thread_id=thread_id,
        interrupted=False,
        state=raw_state,
    )


def _run_with_stream(
    graph: Any,
    input_data: Any,
    thread_id: str,
    on_node_update: NodeUpdateCallback,
) -> RunResult:
    config = {"configurable": {"thread_id": thread_id}}
    interrupts: Any = None
    for chunk in graph.stream(input_data, config=config, stream_mode="updates"):
        if not isinstance(chunk, dict):
            continue
        if "__interrupt__" in chunk:
            interrupts = chunk["__interrupt__"]
            continue
        for node_name, update in chunk.items():
            if isinstance(update, dict):
                on_node_update(node_name, update)
    snapshot = graph.get_state(config)
    state = dict(getattr(snapshot, "values", {}) or {})
    if interrupts:
        return _interrupt_to_run_result(thread_id, interrupts, state)
    return RunResult(thread_id=thread_id, interrupted=False, state=state)


def start_run(
    graph: Any,
    raw_request: str,
    *,
    thread_id: str | None = None,
    on_node_update: NodeUpdateCallback | None = None,
) -> RunResult:
    """Start a new hiring brief run and return either an interrupt or final state."""
    tid = thread_id or str(uuid.uuid4())
    config = {"configurable": {"thread_id": tid}}
    initial_state = {
        "raw_request": raw_request,
        "clarify_rounds": 0,
        "qa_history": [],
        "assumptions": [],
        "fetch_attempts": 0,
        "api_calls_used": 0,
        "raw_fetched_count": 0,
        "postings": [],
        "fetch_errors": [],
        "executed_queries": [],
        "run_notes": [],
    }
    if on_node_update is not None:
        return _run_with_stream(graph, initial_state, tid, on_node_update)
    raw_state = graph.invoke(initial_state, config=config)
    return _to_run_result(tid, raw_state)


def resume_run(
    graph: Any,
    thread_id: str,
    answers: list[str],
    *,
    on_node_update: NodeUpdateCallback | None = None,
) -> RunResult:
    """Resume a paused run on the same thread_id with user answers."""
    config = {"configurable": {"thread_id": thread_id}}
    cmd = Command(resume=answers)
    if on_node_update is not None:
        return _run_with_stream(graph, cmd, thread_id, on_node_update)
    raw_state = graph.invoke(cmd, config=config)
    return _to_run_result(thread_id, raw_state)
