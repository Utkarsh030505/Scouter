"""Fetch-agent node: one LLM turn bound to search_jobs with deterministic fallback."""

from __future__ import annotations

from typing import Any

from langchain_core.messages import AIMessage

from scout.agent.prompts import build_fetch_agent_messages
from scout.agent.state import ScoutState
from scout.agent.tools import ToolRuntimeContext, make_search_jobs_tool
from scout.config import Settings
from scout.domain.schemas import HiringRequest, SearchPlan
from scout.infra.jobs.base import JobsProvider
from scout.infra.llm_gateway import BudgetExceeded, LLMOutputError, LLMUnavailable


def _fallback_tool_call(
    request: HiringRequest,
    plan: SearchPlan,
    *,
    fetch_attempts: int,
    results_per_page: int,
) -> dict[str, Any]:
    """Build a deterministic search_jobs tool call when the LLM emits none."""
    variant_idx = min(fetch_attempts, max(0, len(plan.title_variants) - 1))
    what = plan.title_variants[variant_idx] if plan.title_variants else request.role
    return {
        "name": "search_jobs",
        "args": {
            "country": (request.country_code or "us").lower(),
            "what": what,
            "where": plan.location_query,
            "page": 1,
            "results_per_page": min(results_per_page, 50),
            "max_days_old": plan.max_days_old,
        },
        "id": f"fallback_attempt_{fetch_attempts}_1",
        "type": "tool_call",
    }


def make_fetch_agent_node(
    llm_gateway: Any,
    provider: JobsProvider,
    settings: Settings,
):
    """Return the single-turn tool-calling fetch_agent node."""
    # Schema-only tool binding; actual execution occurs in execute_tool_calls.
    schema_tool = make_search_jobs_tool(provider, ToolRuntimeContext())

    def fetch_agent(state: ScoutState) -> dict[str, Any]:
        request = state["request"]
        plan = state["plan"]
        fetch_attempts = int(state.get("fetch_attempts", 0))
        api_calls_used = int(state.get("api_calls_used", 0))
        allotment = settings.call_allotment_for_attempt(fetch_attempts, api_calls_used)
        remaining_run_calls = max(0, settings.max_api_calls_per_run - api_calls_used)

        if allotment <= 0:
            return {
                "fetch_ai_message": AIMessage(content=""),
                "run_notes": [
                    f"Fetch attempt {fetch_attempts}: 0 API calls allotted; skipping tool calls."
                ],
            }

        messages = build_fetch_agent_messages(
            request,
            plan,
            fetch_attempts=fetch_attempts,
            call_allotment=allotment,
            remaining_run_calls=remaining_run_calls,
            already_fetched_count=len(state.get("postings", [])),
            executed_queries=list(state.get("executed_queries", [])),
        )

        run_notes: list[str] = []
        try:
            ai_message = llm_gateway.tool_call(
                messages,
                [schema_tool],
                thinking=settings.thinking_fetch_agent,
            )
        except (BudgetExceeded, LLMOutputError, LLMUnavailable) as exc:
            fallback = _fallback_tool_call(
                request,
                plan,
                fetch_attempts=fetch_attempts,
                results_per_page=settings.results_per_page,
            )
            run_notes.append(
                f"fetch_agent LLM unavailable ({exc}); using deterministic fallback "
                "(first title variant, page 1)."
            )
            return {
                "fetch_ai_message": AIMessage(content="", tool_calls=[fallback]),
                "run_notes": run_notes,
            }

        if not getattr(ai_message, "tool_calls", None):
            fallback = _fallback_tool_call(
                request,
                plan,
                fetch_attempts=fetch_attempts,
                results_per_page=settings.results_per_page,
            )
            run_notes.append(
                "fetch_agent returned no tool calls; using deterministic fallback "
                "(first title variant, page 1)."
            )
            ai_message = AIMessage(content="", tool_calls=[fallback])

        update: dict[str, Any] = {"fetch_ai_message": ai_message}
        if run_notes:
            update["run_notes"] = run_notes
        return update

    return fetch_agent
