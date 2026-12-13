"""Search planning node: translates HiringRequest into a bounded SearchPlan."""

from __future__ import annotations

from typing import Any

from scout.agent.prompts import build_plan_search_messages
from scout.agent.state import ScoutState
from scout.config import Settings
from scout.domain.schemas import SearchPlan


def make_plan_search_node(llm_gateway: Any, settings: Settings):
    """Return the plan_search node bound to an LLMGateway and Settings."""

    def plan_search(state: ScoutState) -> dict[str, Any]:
        request = state["request"]
        messages = build_plan_search_messages(
            request,
            default_target_postings=settings.default_target_postings,
            max_api_calls=settings.max_api_calls_per_run,
        )
        raw_plan = llm_gateway.structured(
            SearchPlan,
            messages,
            thinking=settings.thinking_plan_search,
        )

        variants = [v.strip() for v in raw_plan.title_variants if v.strip()][:4]
        if not variants:
            variants = [request.role]
        location_query = raw_plan.location_query.strip() or request.location
        max_days_old = max(1, min(int(raw_plan.max_days_old), 365))
        max_fetchable = settings.max_api_calls_per_run * settings.results_per_page
        target_cap = min(settings.default_target_postings, max_fetchable)
        target_postings = max(10, min(int(raw_plan.target_postings), target_cap))

        plan = SearchPlan(
            title_variants=variants,
            location_query=location_query,
            max_days_old=max_days_old,
            target_postings=target_postings,
            what_or=None,
            distance=None,
        )
        return {
            "plan": plan,
            "run_notes": [
                f"Search plan: variants={plan.title_variants}, "
                f"where={plan.location_query!r}, max_days_old={plan.max_days_old}, "
                f"target={plan.target_postings}"
            ],
        }

    return plan_search
