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


@dataclass(frozen=True)
class RunResult:
    """Normalized outcome of starting or resuming a graph thread."""

    thread_id: str
    interrupted: bool
    questions: list[str] = field(default_factory=list)
    round: int | None = None
    state: dict[str, Any] = field(default_factory=dict)


def _build_config(thread_id: str, max_concurrency: int | None) -> dict[str, Any]:
    config: dict[str, Any] = {"configurable": {"thread_id": thread_id}}
    if max_concurrency is not None:
        config["max_concurrency"] = max_concurrency
    return config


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
    on_node_update: NodeUpdateCallback | None = None,
    max_concurrency: int | None = None,
) -> RunResult:
    """Start a new hiring brief run and return either an interrupt or final state."""
    tid = thread_id or str(uuid.uuid4())
    config = _build_config(tid, max_concurrency)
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
        "total_matches_by_query": {},
        "batch_results": [],
        "run_notes": [],
    }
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
    answers: list[str],
    *,
    on_node_update: NodeUpdateCallback | None = None,
    max_concurrency: int | None = None,
) -> RunResult:
    """Resume a paused run on the same thread_id with user answers."""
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
    target_dir = out_dir or (
        Path("outputs") / datetime.now(UTC).strftime("%Y%m%d_%H%M%S")
    )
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
