"""Broaden node: deterministic 2-rung broadening ladder when postings are scarce."""

from __future__ import annotations

import re
from typing import Any

from scout.agent.state import ScoutState

_SENIORITY_RE = re.compile(
    r"\b(senior|sr\.?|junior|jr\.?|lead|principal|staff|entry(?:-level)?|associate|intern|mid-level|mid|iii|ii|i)\b",
    re.I,
)
_WHITESPACE_RE = re.compile(r"\s+")


def _strip_seniority(title: str) -> str:
    cleaned = _SENIORITY_RE.sub("", title)
    return _WHITESPACE_RE.sub(" ", cleaned).strip(" -/,")


def _widen_location(location: str) -> str:
    """Widen 'City, State/Region' to the parent region when comma-separated."""
    parts = [part.strip() for part in location.split(",") if part.strip()]
    if len(parts) >= 2:
        return parts[-1]
    return location


def broaden(state: ScoutState) -> dict[str, Any]:
    """Apply the next deterministic broadening rung and increment fetch_attempts."""
    plan = state["plan"]
    request = state["request"]
    next_attempt = int(state.get("fetch_attempts", 0)) + 1

    if next_attempt == 1:
        old_days = plan.max_days_old
        new_days = max(90, old_days) if old_days < 90 else min(180, old_days * 2)
        variants = list(plan.title_variants)
        if request.role.strip() and request.role.strip() not in variants and len(variants) < 4:
            variants.append(request.role.strip())
        updated_plan = plan.model_copy(
            update={
                "max_days_old": new_days,
                "title_variants": variants[:4],
            }
        )
        note = (
            f"Broadening attempt 1: widened max_days_old ({old_days} -> {new_days}) "
            f"with title variants {updated_plan.title_variants}."
        )
        return {
            "plan": updated_plan,
            "fetch_attempts": next_attempt,
            "run_notes": [note],
        }

    # Attempt 2: drop seniority, enable what_or relaxation, and widen location/distance.
    stripped_variants: list[str] = []
    for variant in plan.title_variants:
        cleaned = _strip_seniority(variant)
        if cleaned and cleaned not in stripped_variants:
            stripped_variants.append(cleaned)
    if not stripped_variants:
        fallback_role = _strip_seniority(request.role) or request.role
        stripped_variants = [fallback_role]

    or_tokens: list[str] = []
    for variant in stripped_variants:
        for tok in re.findall(r"[a-z0-9]+", variant.lower()):
            if tok not in or_tokens:
                or_tokens.append(tok)
    what_or = " ".join(or_tokens) if or_tokens else None

    widened_location = _widen_location(plan.location_query)
    distance = max(plan.distance or 0, 50)
    updated_plan = plan.model_copy(
        update={
            "title_variants": stripped_variants[:4],
            "location_query": widened_location,
            "what_or": what_or,
            "distance": distance,
        }
    )
    note = (
        f"Broadening attempt 2: dropped seniority terms -> {updated_plan.title_variants}, "
        f"what_or={what_or!r}, location={widened_location!r}, distance={distance}km."
    )
    return {
        "plan": updated_plan,
        "fetch_attempts": next_attempt,
        "run_notes": [note],
    }
