"""Pure conditional-edge routing functions for the Scout StateGraph."""

from __future__ import annotations

from typing import Literal

from langgraph.types import Send

from scout.agent.state import ScoutState
from scout.config import COUNTRY_CURRENCY


def route_after_intake(
    state: ScoutState, *, max_clarify_rounds: int = 2
) -> Literal["clarify", "plan_search", "insufficient"]:
    """Decide whether to clarify, stop for an unsupported country, or plan search."""
    request = state.get("request")
    if request is not None and request.country_code:
        cc = request.country_code.strip().lower()
        if cc not in COUNTRY_CURRENCY:
            return "insufficient"

    needs = bool(state.get("needs_clarification"))
    rounds = int(state.get("clarify_rounds", 0))
    has_questions = bool(state.get("questions"))
    if needs and has_questions and rounds < max_clarify_rounds:
        return "clarify"
    return "plan_search"


def route_after_plan(state: ScoutState) -> Literal["review_plan", "fetch_agent"]:
    """Route to optional `review_plan` pause when enabled in state, else directly to fetch."""
    if bool(state.get("review_plan")):
        return "review_plan"
    return "fetch_agent"


def route_after_plan_review(
    state: ScoutState, *, max_plan_review_rounds: int = 2
) -> Literal["review_plan", "fetch_agent", "end"]:
    """Loop back to `review_plan` on retryable errors, stop on cancel, or proceed to fetch."""
    if state.get("status") == "cancelled":
        return "end"
    has_error = bool(state.get("plan_review_error"))
    rounds = int(state.get("plan_review_rounds", 0))
    if has_error and rounds < max_plan_review_rounds:
        return "review_plan"
    return "fetch_agent"


def route_after_assess(
    state: ScoutState,
    *,
    min_relevant_postings: int = 30,
    min_postings_for_brief: int = 5,
    max_fetch_attempts: int = 2,
) -> Literal["plan_batches", "broaden", "insufficient"]:
    """Decide whether to analyse postings, broaden the search, or stop insufficient."""
    relevant = int(state.get("relevant_prefilter_count", 0))
    attempts = int(state.get("fetch_attempts", 0))

    if relevant >= min_relevant_postings:
        return "plan_batches"
    if attempts < max_fetch_attempts:
        return "broaden"
    if relevant >= min_postings_for_brief:
        return "plan_batches"
    return "insufficient"


def route_batches(state: ScoutState) -> list[Send] | Literal["compute_stats"]:
    """Fan out one Send per posting batch to `analyse_batch`, or go straight to stats."""
    batches = list(state.get("batches", []))
    if not batches:
        return "compute_stats"
    request = state["request"]
    return [
        Send(
            "analyse_batch",
            {
                "batch_id": idx,
                "request": request,
                "batch_postings": batch,
            },
        )
        for idx, batch in enumerate(batches)
    ]
