"""Shared execution helpers for starting, resuming, and saving Scout runs."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from langgraph.types import Command

from scout.domain.formatting import sanitize_url
from scout.domain.schemas import MarketBrief, QAPair
from scout.render import render_evidence_markdown

NodeUpdateCallback = Callable[[str, dict[str, Any]], None]


DEFAULT_INTERRUPT_KIND = "clarify"
UiPhase = str


@dataclass(frozen=True)
class RunResult:
    """Normalized outcome of starting or resuming a graph thread."""

    thread_id: str
    interrupted: bool
    questions: list[str] = field(default_factory=list)
    round: int | None = None
    interrupt_kind: str | None = None
    interrupt_payload: dict[str, Any] | None = None
    state: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class ThreadInspection:
    """Checkpointer-derived runtime state for a graph thread."""

    thread_id: str
    phase: UiPhase
    next_nodes: tuple[str, ...] = ()
    interrupt_kind: str | None = None
    interrupt_payload: dict[str, Any] | None = None
    questions: list[str] = field(default_factory=list)
    round: int | None = None
    error_message: str | None = None
    state: dict[str, Any] = field(default_factory=dict)


def parse_interrupt_payload(raw_interrupt: Any) -> tuple[str, dict[str, Any]]:
    """Normalize a LangGraph interrupt object/value into `(kind, payload_dict)`."""
    payload = getattr(raw_interrupt, "value", raw_interrupt)
    if isinstance(payload, dict):
        raw_kind = payload.get("kind")
        kind = (
            str(raw_kind).strip()
            if isinstance(raw_kind, str) and raw_kind.strip()
            else DEFAULT_INTERRUPT_KIND
        )
        normalized = dict(payload)
        normalized.setdefault("kind", kind)
        return kind, normalized
    return DEFAULT_INTERRUPT_KIND, {
        "kind": DEFAULT_INTERRUPT_KIND,
        "questions": [str(payload)],
        "round": None,
    }


def _extract_snapshot_interrupts(snapshot: Any) -> list[Any]:
    """Read pending interrupt objects from a LangGraph StateSnapshot."""
    top_level = getattr(snapshot, "interrupts", None)
    if top_level:
        return list(top_level)
    extracted: list[Any] = []
    for task in getattr(snapshot, "tasks", None) or ():
        task_interrupts = getattr(task, "interrupts", None) or ()
        extracted.extend(task_interrupts)
    return extracted


def _extract_snapshot_task_errors(snapshot: Any) -> list[str]:
    """Read recorded task errors from a LangGraph StateSnapshot."""
    errors: list[str] = []
    for task in getattr(snapshot, "tasks", None) or ():
        err = getattr(task, "error", None)
        if err:
            errors.append(str(err))
    return errors


def inspect_thread(
    graph: Any,
    thread_id: str | None,
    *,
    is_running: bool = False,
) -> ThreadInspection:
    """Derive UI phase and pending interrupt payload strictly from `graph.get_state(config)`."""
    if not thread_id or not str(thread_id).strip():
        return ThreadInspection(thread_id="", phase="idle")
    tid = str(thread_id).strip()
    snapshot = graph.get_state(_build_config(tid, None))
    values = dict(getattr(snapshot, "values", None) or {})
    next_nodes = tuple(str(node) for node in (getattr(snapshot, "next", None) or ()))
    interrupts = _extract_snapshot_interrupts(snapshot)
    task_errors = _extract_snapshot_task_errors(snapshot)

    if is_running:
        return ThreadInspection(
            thread_id=tid,
            phase="running",
            next_nodes=next_nodes,
            state=values,
        )

    if task_errors or values.get("status") == "error" or values.get("error"):
        err_msg = task_errors[0] if task_errors else str(values.get("error") or "Run failed.")
        return ThreadInspection(
            thread_id=tid,
            phase="error",
            next_nodes=next_nodes,
            error_message=err_msg,
            state=values,
        )

    if interrupts:
        kind, payload = parse_interrupt_payload(interrupts[0])
        questions = [str(q) for q in payload.get("questions", [])]
        raw_round = payload.get("round")
        round_num = int(raw_round) if isinstance(raw_round, int) else None
        phase = (
            "awaiting_plan_review"
            if kind == "plan_review" or "review_plan" in next_nodes
            else "awaiting_clarification"
        )
        return ThreadInspection(
            thread_id=tid,
            phase=phase,
            next_nodes=next_nodes,
            interrupt_kind=kind,
            interrupt_payload=payload,
            questions=questions,
            round=round_num,
            state=values,
        )

    if next_nodes:
        return ThreadInspection(
            thread_id=tid,
            phase="running",
            next_nodes=next_nodes,
            state=values,
        )

    if values:
        return ThreadInspection(
            thread_id=tid,
            phase="done",
            next_nodes=next_nodes,
            state=values,
        )

    return ThreadInspection(thread_id=tid, phase="idle")


def _build_config(thread_id: str, max_concurrency: int | None) -> dict[str, Any]:
    config: dict[str, Any] = {"configurable": {"thread_id": thread_id}}
    if max_concurrency is not None:
        config["max_concurrency"] = max_concurrency
    return config


def _interrupt_to_run_result(thread_id: str, interrupts: Any, state: dict[str, Any]) -> RunResult:
    kind, payload = parse_interrupt_payload(interrupts[0])
    questions = [str(q) for q in payload.get("questions", [])]
    round_num = payload.get("round")
    return RunResult(
        thread_id=thread_id,
        interrupted=True,
        questions=questions,
        round=int(round_num) if isinstance(round_num, int) else None,
        interrupt_kind=kind,
        interrupt_payload=payload,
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
    *,
    max_concurrency: int | None = None,
) -> RunResult:
    config = _build_config(thread_id, max_concurrency)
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
    review_plan: bool | None = None,
    on_node_update: NodeUpdateCallback | None = None,
    max_concurrency: int | None = None,
) -> RunResult:
    """Start a new hiring brief run and return either an interrupt or final state."""
    tid = thread_id or str(uuid.uuid4())
    config = _build_config(tid, max_concurrency)
    initial_state: dict[str, Any] = {
        "raw_request": raw_request,
        "clarify_rounds": 0,
        "qa_history": [],
        "assumptions": [],
        "plan_review_rounds": 0,
        "plan_review_error": None,
        "plan_edits_note": None,
        "fetch_attempts": 0,
        "api_calls_used": 0,
        "raw_fetched_count": 0,
        "postings": [],
        "fetch_errors": [],
        "executed_queries": [],
        "total_matches_by_query": {},
        "batch_results": [],
        "run_notes": [],
    }
    if review_plan is not None:
        initial_state["review_plan"] = bool(review_plan)
    if on_node_update is not None:
        return _run_with_stream(
            graph,
            initial_state,
            tid,
            on_node_update,
            max_concurrency=max_concurrency,
        )
    raw_state = graph.invoke(initial_state, config=config)
    return _to_run_result(tid, raw_state)


def resume_run(
    graph: Any,
    thread_id: str,
    answers: Any,
    *,
    on_node_update: NodeUpdateCallback | None = None,
    max_concurrency: int | None = None,
) -> RunResult:
    """Resume a paused run on the same thread_id with answers or a plan decision."""
    config = _build_config(thread_id, max_concurrency)
    cmd = Command(resume=answers)
    if on_node_update is not None:
        return _run_with_stream(
            graph,
            cmd,
            thread_id,
            on_node_update,
            max_concurrency=max_concurrency,
        )
    raw_state = graph.invoke(cmd, config=config)
    return _to_run_result(thread_id, raw_state)


def format_questions_markdown(qa_history: list[QAPair]) -> str:
    """Render clarification Q&A pairs as Markdown for saved run artifacts."""
    lines = ["# Clarifying Questions & Answers", ""]
    for idx, pair in enumerate(qa_history, 1):
        lines.append(f"## Question {idx}")
        lines.append(f"- **Q:** {pair.question}")
        lines.append(f"- **A:** {pair.answer}")
        lines.append("")
    return "\n".join(lines)


def write_brief_outputs(state: dict[str, Any], out_dir: Path | None = None) -> Path:
    """Write brief.json, brief.md, and questions.md (if paused) to `out_dir`."""
    target_dir = out_dir or (Path("outputs") / datetime.now(UTC).strftime("%Y%m%d_%H%M%S"))
    target_dir.mkdir(parents=True, exist_ok=True)

    brief = state.get("brief")
    if isinstance(brief, MarketBrief):
        sanitized_appendix = [
            item.model_copy(update={"url": sanitize_url(item.url)})
            for item in brief.evidence_appendix
        ]
        safe_brief = brief.model_copy(update={"evidence_appendix": sanitized_appendix})
        (target_dir / "brief.json").write_text(
            safe_brief.model_dump_json(indent=2), encoding="utf-8"
        )
        (target_dir / "evidence.md").write_text(
            render_evidence_markdown(safe_brief), encoding="utf-8"
        )

    markdown = state.get("brief_markdown")
    if isinstance(markdown, str) and markdown.strip():
        (target_dir / "brief.md").write_text(markdown, encoding="utf-8")

    qa_history: list[QAPair] = list(state.get("qa_history") or [])
    if qa_history:
        (target_dir / "questions.md").write_text(
            format_questions_markdown(qa_history), encoding="utf-8"
        )

    return target_dir
