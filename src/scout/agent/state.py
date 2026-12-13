"""LangGraph state schema and reducers for Talent Market Scout."""

from __future__ import annotations

import re
from operator import add
from typing import Annotated, Literal, TypedDict

from langchain_core.messages import AIMessage

from scout.domain.schemas import (
    BatchAnalysis,
    HiringRequest,
    MarketBrief,
    MarketStats,
    PlanDecision,
    Posting,
    QAPair,
    SearchPlan,
)

_NON_ALNUM_RE = re.compile(r"[^a-z0-9]+")


def _normalize_text(value: str | None) -> str:
    if not value:
        return ""
    return _NON_ALNUM_RE.sub(" ", value.lower()).strip()


def posting_dedupe_key(posting: Posting) -> tuple[str, str, str]:
    """Build normalized (title, company, location) key for cross-query deduplication."""
    return (
        _normalize_text(posting.title),
        _normalize_text(posting.company),
        _normalize_text(posting.location),
    )


def merge_dedupe(existing: list[Posting] | None, new: list[Posting] | None) -> list[Posting]:
    """State reducer that merges posting lists, deduping by id then normalized key."""
    merged: list[Posting] = []
    seen_ids: set[str] = set()
    seen_keys: set[tuple[str, str, str]] = set()

    for posting in list(existing or []) + list(new or []):
        if posting.id in seen_ids:
            continue
        key = posting_dedupe_key(posting)
        if key in seen_keys:
            continue
        seen_ids.add(posting.id)
        seen_keys.add(key)
        merged.append(posting)

    return merged


def merge_dicts(existing: dict[str, int] | None, new: dict[str, int] | None) -> dict[str, int]:
    """State reducer that merges query -> total match count mappings."""
    merged = dict(existing or {})
    merged.update(new or {})
    return merged


class ScoutState(TypedDict, total=False):
    """Shared state passed across the Scout StateGraph."""

    # --- intake ---
    raw_request: str  # written by runner/caller, read by intake
    review_plan: bool  # copied into state at intake, read by route_after_plan
    request: HiringRequest  # written by intake, read by plan_search, tools, broaden, compute_stats
    needs_clarification: bool  # written by intake, read by route_after_intake
    questions: list[str]  # written by intake, read by clarify and runner/UI
    qa_history: Annotated[list[QAPair], add]  # appended by clarify, read by intake and run notes
    clarify_rounds: int  # initialized by runner, incremented by clarify, read by intake/routing
    assumptions: Annotated[list[str], add]  # appended by intake/review_plan/compute_stats

    # --- planning, review, and fetching ---
    plan: SearchPlan  # written by plan_search/review_plan/broaden, read by fetch_agent/assess
    plan_decision: PlanDecision  # written by review_plan
    plan_review_rounds: int  # init by runner (0), incremented by review_plan (max 2)
    plan_review_error: str | None  # set by review_plan on invalid edit for re-prompting
    plan_edits_note: str | None  # latest summary of user plan edits
    fetch_ai_message: AIMessage  # set per attempt by fetch_agent, read by execute_tool_calls
    postings: Annotated[list[Posting], merge_dedupe]  # merged by execute_tool_calls
    raw_fetched_count: Annotated[int, add]  # incremented by execute_tool_calls, read by brief
    relevant_prefilter_count: int  # written by assess, read by route_after_assess/plan_batches
    fetch_attempts: int  # init by runner, incremented by broaden, read by routing/fetch_agent
    api_calls_used: int  # init by runner, updated by execute_tool_calls, read by fetch_agent
    fetch_errors: Annotated[list[str], add]  # appended by execute_tool_calls, read by brief
    executed_queries: Annotated[list[str], add]  # appended by execute_tool_calls, read by agent
    total_matches_by_query: Annotated[dict[str, int], merge_dicts]  # query -> Adzuna count

    # --- analysis ---
    batches: list[list[Posting]]  # written by plan_batches, read by route_batches/compute_stats
    batch_results: Annotated[list[BatchAnalysis], add]  # fan-in from Send analyse_batch workers
    stats: MarketStats  # written by compute_stats, read by write_brief

    # --- output & notes ---
    brief: MarketBrief  # written by write_brief or insufficient, read by runner/CLI/UI
    brief_markdown: str  # written by write_brief or insufficient, read by runner/CLI/UI
    status: Literal["ok", "degraded", "insufficient_data", "cancelled"]  # written by terminal node
    run_notes: Annotated[list[str], add]  # appended by nodes, read by terminal node/UI
