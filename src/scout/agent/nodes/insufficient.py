"""Insufficient-data terminal node for unsupported countries, provider outages, and thin data."""

from __future__ import annotations

from typing import Any

from scout.agent.prompts import SUPPORTED_COUNTRIES
from scout.agent.state import ScoutState
from scout.config import COUNTRY_CURRENCY
from scout.domain.formatting import clean_query_matches
from scout.domain.schemas import (
    HiringOutlook,
    MarketBrief,
    Recommendations,
    RunNotes,
)
from scout.render import render_brief_markdown

_USAGE_OR_RATE_ERROR_MARKERS = (
    "rate_limited",
    "429",
    "402",
    "403",
    "cap reached",
    "usage limit",
    "quota",
)


def _has_usage_or_rate_error(errors: list[str]) -> bool:
    joined = " ".join(errors).lower()
    return any(marker in joined for marker in _USAGE_OR_RATE_ERROR_MARKERS)


def insufficient(state: ScoutState) -> dict[str, Any]:
    """Build an honest insufficient_data brief covering country, outage, and zero-match cases."""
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
    cc_clean = (country_code or "").strip().lower()

    if cc_clean and cc_clean not in COUNTRY_CURRENCY:
        note = f"Unsupported country '{cc_clean}': Adzuna only covers {SUPPORTED_COUNTRIES}."
        summary = (
            f"Country code '{cc_clean}' for {location} is not supported by the Adzuna Jobs API. "
            f"Supported Adzuna country codes are: {SUPPORTED_COUNTRIES}."
        )
        outlook_reason = (
            f"Target country '{cc_clean}' is outside Adzuna's supported markets "
            f"({SUPPORTED_COUNTRIES})."
        )
    elif (unique == 0 and errors) or (errors and _has_usage_or_rate_error(errors)):
        note = (
            f"Data source unavailable: {len(errors)} job-search call(s) failed "
            f"({'; '.join(errors[:2])})."
        )
        summary = (
            f"Data source unavailable: job-search API calls failed for {role} in {location}, "
            "so live job data could not be retrieved. Try again later or verify API "
            "quotas."
        )
        outlook_reason = (
            f"Data source unavailable across {len(errors)} failed API call(s); "
            f"{unique} postings fetched."
        )
    else:
        note = (
            f"Insufficient data: no sufficient results found ({relevant} prefilter-relevant "
            f"postings, {unique} unique, {fetched} fetched) for {role!r} in {location!r} after "
            f"{attempts} broadening attempt(s)."
        )
        summary = (
            f"No sufficient results found: only {relevant} prefilter-relevant postings ({unique} "
            f"unique of {fetched} fetched) matched {role} in {location} after {attempts} "
            "broadening attempts, below the minimum threshold (5) needed for a reliable brief. "
            "Try broadening the role title, expanding the geographic radius to a major metro "
            "or region, or checking another supported country."
        )
        outlook_reason = (
            f"Only {relevant} matching postings remained after {attempts} broadening attempts "
            "(below minimum threshold 5)."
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
            reason=outlook_reason,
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
