"""Insufficient-data terminal node producing an honest MarketBrief without an LLM call."""
from __future__ import annotations

from typing import Any

from scout.agent.state import ScoutState
from scout.domain.formatting import clean_query_matches
from scout.domain.schemas import (
    HiringOutlook,
    MarketBrief,
    Recommendations,
    RunNotes,
)
from scout.render import render_brief_markdown


def insufficient(state: ScoutState) -> dict[str, Any]:
    """Build an honest insufficient_data brief with concrete widening suggestions."""
    req = state.get("request")
    postings = list(state.get("postings", []))
    fetched = int(state.get("raw_fetched_count", len(postings)))
    unique = len(postings)
    relevant = int(state.get("relevant_prefilter_count", 0))
    attempts = int(state.get("fetch_attempts", 0))
    errors = list(state.get("fetch_errors", []))
    matches = clean_query_matches(dict(state.get("total_matches_by_query", {})))

    role = req.role if req else state.get("raw_request", "requested role")
    location = req.location if req else "target location"
    country_code = req.country_code if req else None

    note = (
        f"Insufficient data: found {relevant} prefilter-relevant postings "
        f"({unique} unique, {fetched} fetched) for {role!r} in {location!r} "
        f"after {attempts} broadening attempt(s). "
        "Suggestions: widen the job title to a broader standard role, expand from a "
        "city to a larger metro/state, or confirm the target country."
    )
    summary = (
        f"Only {relevant} prefilter-relevant postings ({unique} unique of {fetched} "
        f"fetched) were found for {role} in {location} after {attempts} broadening "
        "attempts, which is below the minimum threshold (5) needed for a reliable brief. "
        "Try broadening the role title, expanding the geographic radius to a major metro "
        "or region, or checking another country market."
    )
    run_notes_list = [*list(state.get("run_notes", [])), note]

    brief = MarketBrief(
        role=role,
        location=location,
        country_code=country_code,
        status="insufficient_data",
        summary=summary,
        insights=[],
        recommendations=Recommendations(
            suggested_title=role,
            salary_band=None,
            lead_skills=[],
        ),
        hiring_outlook=HiringOutlook(
            rating="Hard to fill",
            reason=(
                f"Only {relevant} matching postings remained after {attempts} broadening "
                "attempts, preventing reliable market estimation."
            ),
        ),
        stats=None,
        run_notes=RunNotes(
            qa_history=list(state.get("qa_history", [])),
            postings_fetched=fetched,
            postings_unique=unique,
            postings_analysed=0,
            postings_relevant=relevant,
            fetch_attempts=attempts,
            total_matches_by_query=matches,
            assumptions=list(state.get("assumptions", [])),
            degradations=[note],
            fetch_errors=errors,
            notes=run_notes_list,
        ),
        evidence={},
        evidence_appendix=[],
    )
    markdown = render_brief_markdown(brief)
    return {
        "status": "insufficient_data",
        "brief": brief,
        "brief_markdown": markdown,
        "run_notes": [note],
    }
