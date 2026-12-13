"""Tool execution node: runs bounded search_jobs calls and merges artifacts."""
from __future__ import annotations

import json
from typing import Any

from scout.agent.state import ScoutState
from scout.agent.tools import ToolRuntimeContext, make_search_jobs_tool
from scout.config import Settings
from scout.domain.schemas import Posting
from scout.infra.jobs.base import JobsProvider
from scout.infra.jobs.cache import AdzunaCallBudget

APPROXIMATE_REPLAY_NOTE = (
    "Some results were replayed from cache and may not match the requested location"
)


def _format_query_note(args: dict[str, Any]) -> str:
    return (
        f"what={args.get('what', '')!r}, where={args.get('where', '')!r}, "
        f"page={args.get('page', 1)}, max_days_old={args.get('max_days_old')}"
    )


def _extract_error(content: Any) -> str | None:
    if not isinstance(content, str):
        return None
    stripped = content.strip()
    if not stripped.startswith("{"):
        return None
    try:
        data = json.loads(stripped)
    except ValueError:
        return None
    if isinstance(data, dict) and "error" in data:
        msg = data.get("message") or data["error"]
        return f"{data['error']}: {msg}"
    return None


def make_execute_tool_calls_node(
    provider: JobsProvider,
    settings: Settings,
    *,
    call_budget: AdzunaCallBudget | None = None,
):
    """Return the execute_tool_calls node bound to an injected JobsProvider."""

    def execute_tool_calls(state: ScoutState) -> dict[str, Any]:
        ai_message = state.get("fetch_ai_message")
        request = state["request"]
        plan = state["plan"]
        fetch_attempts = int(state.get("fetch_attempts", 0))
        api_calls_used = int(state.get("api_calls_used", 0))
        existing_postings = list(state.get("postings", []))

        allotment = settings.call_allotment_for_attempt(fetch_attempts, api_calls_used)
        raw_calls = list(getattr(ai_message, "tool_calls", None) or [])
        allowed_calls = raw_calls[:allotment]

        run_notes: list[str] = []
        if len(raw_calls) > allotment:
            dropped = len(raw_calls) - allotment
            run_notes.append(
                f"Dropped {dropped} extra tool call(s) exceeding attempt allotment ({allotment})."
            )

        context = ToolRuntimeContext(
            expected_country=request.country_code,
            max_api_calls=settings.max_api_calls_per_run,
            api_calls_used=api_calls_used,
            seen_postings=list(existing_postings),
            call_budget=call_budget,
            what_or=plan.what_or,
            distance=plan.distance,
        )
        search_tool = make_search_jobs_tool(provider, context)

        collected_postings: list[Posting] = []
        raw_fetched = 0
        errors: list[str] = []
        executed_queries: list[str] = []

        for tc in allowed_calls:
            name = tc.get("name")
            args = tc.get("args") if isinstance(tc.get("args"), dict) else {}
            executed_queries.append(_format_query_note(args))

            if name != search_tool.name:
                errors.append(f"Unsupported tool call {name!r} skipped.")
                continue

            try:
                tool_msg = search_tool.invoke(tc)
            except Exception as exc:
                errors.append(f"Invalid tool call args for {name}: {exc}")
                continue

            err_msg = _extract_error(getattr(tool_msg, "content", None))
            if err_msg:
                errors.append(err_msg)
                continue

            artifact = getattr(tool_msg, "artifact", None) or []
            if isinstance(artifact, list):
                for item in artifact:
                    posting = (
                        item
                        if isinstance(item, Posting)
                        else Posting.model_validate(item)
                    )
                    collected_postings.append(posting)
                raw_fetched += len(artifact)

        run_notes.extend(context.run_notes)
        if (
            context.used_approximate_replay
            and APPROXIMATE_REPLAY_NOTE not in state.get("run_notes", [])
            and APPROXIMATE_REPLAY_NOTE not in run_notes
        ):
            run_notes.append(APPROXIMATE_REPLAY_NOTE)

        update: dict[str, Any] = {
            "postings": collected_postings,
            "raw_fetched_count": raw_fetched,
            "api_calls_used": context.api_calls_used,
            "fetch_errors": errors,
            "executed_queries": executed_queries,
            "total_matches_by_query": context.total_matches_by_query,
        }
        if run_notes:
            update["run_notes"] = run_notes
        return update

    return execute_tool_calls
