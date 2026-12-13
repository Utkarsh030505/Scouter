"""Optional search-plan review node (B3): single-interrupt approval, edit validation, and cancel."""

from __future__ import annotations

import math
import re
from typing import Any

from langgraph.types import interrupt
from pydantic import ValidationError

from scout.agent.state import ScoutState
from scout.config import Settings
from scout.domain.schemas import PlanDecision, PlanEdit, SearchPlan

MAX_PLAN_TITLE_VARIANTS = 4
MAX_TITLE_VARIANT_CHARS = 100
MAX_LOCATION_QUERY_CHARS = 120
_CONTROL_CHARS_RE = re.compile(r"[\x00-\x1f\x7f]")
_SAFE_PLAN_TEXT_RE = re.compile(r"^[A-Za-z0-9\s,.\-/+&()'#:]+$")


def estimate_plan_calls(
    plan: SearchPlan,
    *,
    results_per_page: int = 50,
    attempt_cap: int = 4,
    run_cap: int = 12,
) -> dict[str, int]:
    """Return bounded Adzuna API call estimate `{adzuna_calls, call_cap}` for the plan."""
    rpp = min(max(1, int(results_per_page)), 50)
    effective_cap = max(1, min(int(attempt_cap), int(run_cap)))
    needed_calls = max(1, math.ceil(max(1, int(plan.target_postings)) / rpp))
    return {
        "adzuna_calls": min(needed_calls, effective_cap),
        "call_cap": effective_cap,
    }


def build_plan_review_payload(state: ScoutState, *, settings: Settings) -> dict[str, Any]:
    """Build pure `plan_review` interrupt payload without side effects."""
    plan = state["plan"]
    attempt_cap = settings.call_allotment_for_attempt(0, int(state.get("api_calls_used", 0)))
    if attempt_cap <= 0:
        attempt_cap = 1
    payload: dict[str, Any] = {
        "kind": "plan_review",
        "plan": plan,
        "estimate": estimate_plan_calls(
            plan,
            results_per_page=settings.results_per_page,
            attempt_cap=attempt_cap,
            run_cap=settings.max_api_calls_per_run,
        ),
        "round": int(state.get("plan_review_rounds", 0)) + 1,
    }
    err = state.get("plan_review_error")
    if err:
        payload["error"] = str(err)
    return payload


def _validate_safe_text(value: str, *, field_name: str, max_len: int) -> str:
    if _CONTROL_CHARS_RE.search(value):
        raise ValueError(f"{field_name} contains disallowed control characters or line breaks.")
    cleaned = " ".join(value.split()).strip()
    if not cleaned:
        raise ValueError(f"{field_name} cannot be empty.")
    if len(cleaned) > max_len:
        raise ValueError(f"{field_name} exceeds {max_len} characters.")
    if not _SAFE_PLAN_TEXT_RE.fullmatch(cleaned):
        raise ValueError(
            f"{field_name} contains unsupported characters; use plain search words and "
            "common punctuation only."
        )
    return cleaned


def validate_and_apply_plan_edit(
    current_plan: SearchPlan,
    edit: PlanEdit,
    *,
    settings: Settings,
    api_calls_used: int = 0,
) -> tuple[SearchPlan, list[str], str | None]:
    """Validate and clamp edited fields, returning `(updated_plan, change_notes, clamp_note)`."""
    if not isinstance(edit.title_variants, list):
        raise ValueError("title_variants must be a list of job title strings.")
    cleaned_variants: list[str] = []
    seen_lower: set[str] = set()
    for raw_variant in edit.title_variants:
        if not isinstance(raw_variant, str):
            raise ValueError("Each title variant must be text.")
        if not raw_variant.strip():
            continue
        safe_variant = _validate_safe_text(
            raw_variant, field_name="title variant", max_len=MAX_TITLE_VARIANT_CHARS
        )
        key = safe_variant.lower()
        if key not in seen_lower:
            seen_lower.add(key)
            cleaned_variants.append(safe_variant)

    if not cleaned_variants:
        raise ValueError("Provide at least 1 non-empty job title variant.")
    if len(cleaned_variants) > MAX_PLAN_TITLE_VARIANTS:
        raise ValueError(f"Provide at most {MAX_PLAN_TITLE_VARIANTS} title variants.")

    if not isinstance(edit.location_query, str):
        raise ValueError("location_query must be text.")
    cleaned_location = _validate_safe_text(
        edit.location_query, field_name="location_query", max_len=MAX_LOCATION_QUERY_CHARS
    )

    if isinstance(edit.max_days_old, bool) or not isinstance(edit.max_days_old, int):
        raise ValueError("max_days_old must be an integer between 1 and 365.")
    if edit.max_days_old < 1 or edit.max_days_old > 365:
        raise ValueError("max_days_old must be between 1 and 365 days.")

    if isinstance(edit.target_postings, bool) or not isinstance(edit.target_postings, int):
        raise ValueError("target_postings must be a positive integer (>= 10).")
    if edit.target_postings < 10:
        raise ValueError("target_postings must be at least 10 postings.")

    rpp = min(max(1, int(settings.results_per_page)), 50)
    attempt_cap = max(
        1,
        min(
            settings.call_allotment_for_attempt(0, api_calls_used) or 1,
            settings.max_api_calls_per_run,
        ),
    )
    max_target_for_cap = min(300, max(10, attempt_cap * rpp))
    requested_target = int(edit.target_postings)
    clamp_note: str | None = None
    clamped_target = requested_target
    if requested_target > max_target_for_cap:
        clamped_target = max_target_for_cap
        clamp_note = (
            f"Target postings {requested_target} exceeded per-attempt API cap "
            f"({attempt_cap} call(s) x {rpp}/page = {max_target_for_cap} max); "
            f"clamped to {clamped_target}."
        )

    # Preserve read-only fields untouched.
    updated_plan = SearchPlan(
        title_variants=cleaned_variants,
        location_query=cleaned_location,
        max_days_old=int(edit.max_days_old),
        target_postings=clamped_target,
        what_or=current_plan.what_or,
        distance=current_plan.distance,
    )

    changes: list[str] = []
    if updated_plan.title_variants != current_plan.title_variants:
        changes.append(
            f"title_variants {current_plan.title_variants} -> {updated_plan.title_variants}"
        )
    if updated_plan.location_query != current_plan.location_query:
        changes.append(
            f"location_query {current_plan.location_query!r} -> {updated_plan.location_query!r}"
        )
    if updated_plan.max_days_old != current_plan.max_days_old:
        changes.append(f"max_days_old {current_plan.max_days_old} -> {updated_plan.max_days_old}")
    if updated_plan.target_postings != current_plan.target_postings:
        changes.append(
            f"target_postings {current_plan.target_postings} -> {updated_plan.target_postings}"
        )

    return updated_plan, changes, clamp_note


def _parse_plan_decision(raw_decision: Any) -> PlanDecision:
    if isinstance(raw_decision, PlanDecision):
        return raw_decision
    if isinstance(raw_decision, dict):
        return PlanDecision.model_validate(raw_decision)
    raise ValueError("Resume value must be a valid PlanDecision ('approve', 'edit', or 'cancel').")


def make_review_plan_node(settings: Settings):
    """Return the `review_plan` HITL node where `interrupt()` executes before any side effect."""

    def review_plan(state: ScoutState) -> dict[str, Any]:
        # Strictly first statement: LangGraph re-runs this node from the top upon resume.
        raw_decision = interrupt(build_plan_review_payload(state, settings=settings))

        current_plan = state["plan"]
        next_round = int(state.get("plan_review_rounds", 0)) + 1
        existing_notes = set(state.get("run_notes", []))
        existing_assumptions = set(state.get("assumptions", []))

        try:
            decision = _parse_plan_decision(raw_decision)
        except (ValidationError, ValueError) as exc:
            error_msg = f"Invalid plan review decision: {exc}"
            if next_round < settings.max_plan_review_rounds:
                return {
                    "plan_review_rounds": next_round,
                    "plan_review_error": error_msg,
                }
            cap_note = (
                f"Plan review error limit ({settings.max_plan_review_rounds}) reached; "
                "proceeding with last valid search plan."
            )
            return {
                "plan_decision": PlanDecision(action="approve", plan=None),
                "plan_review_rounds": next_round,
                "plan_review_error": None,
                "assumptions": [] if cap_note in existing_assumptions else [cap_note],
                "run_notes": [] if cap_note in existing_notes else [cap_note],
            }

        if decision.action == "cancel":
            cancel_note = "Search cancelled by user during plan review (0 fetch calls executed)."
            return {
                "status": "cancelled",
                "plan_decision": decision,
                "plan_review_rounds": next_round,
                "plan_review_error": None,
                "run_notes": [] if cancel_note in existing_notes else [cancel_note],
            }

        if decision.action == "approve":
            approve_note = "Search plan approved by user."
            return {
                "plan_decision": decision,
                "plan_review_rounds": next_round,
                "plan_review_error": None,
                "run_notes": [] if approve_note in existing_notes else [approve_note],
            }

        # decision.action == "edit"
        if decision.plan is None:
            error_msg = "Plan edit action requires updated plan fields."
            if next_round < settings.max_plan_review_rounds:
                return {
                    "plan_review_rounds": next_round,
                    "plan_review_error": error_msg,
                }
            cap_note = (
                f"Plan review error limit ({settings.max_plan_review_rounds}) reached; "
                "proceeding with last valid search plan."
            )
            return {
                "plan_decision": PlanDecision(action="approve", plan=None),
                "plan_review_rounds": next_round,
                "plan_review_error": None,
                "assumptions": [] if cap_note in existing_assumptions else [cap_note],
                "run_notes": [] if cap_note in existing_notes else [cap_note],
            }

        try:
            updated_plan, changes, clamp_note = validate_and_apply_plan_edit(
                current_plan,
                decision.plan,
                settings=settings,
                api_calls_used=int(state.get("api_calls_used", 0)),
            )
        except ValueError as exc:
            error_msg = str(exc)
            if next_round < settings.max_plan_review_rounds:
                return {
                    "plan_review_rounds": next_round,
                    "plan_review_error": error_msg,
                }
            cap_note = (
                f"Plan review error limit ({settings.max_plan_review_rounds}) reached; "
                "proceeding with last valid search plan."
            )
            return {
                "plan_decision": PlanDecision(action="approve", plan=None),
                "plan_review_rounds": next_round,
                "plan_review_error": None,
                "assumptions": [] if cap_note in existing_assumptions else [cap_note],
                "run_notes": [] if cap_note in existing_notes else [cap_note],
            }

        notes_to_add: list[str] = []
        assumptions_to_add: list[str] = []
        edit_summary: str | None = None
        if changes:
            edit_summary = f"Search plan edited by user: {'; '.join(changes)}"
            if edit_summary not in existing_notes:
                notes_to_add.append(edit_summary)
            if edit_summary not in existing_assumptions:
                assumptions_to_add.append(edit_summary)
        else:
            no_change_note = "Search plan reviewed and approved by user (no field changes)."
            if no_change_note not in existing_notes:
                notes_to_add.append(no_change_note)

        if clamp_note:
            if clamp_note not in existing_notes:
                notes_to_add.append(clamp_note)
            if clamp_note not in existing_assumptions:
                assumptions_to_add.append(clamp_note)

        return {
            "plan": updated_plan,
            "plan_decision": PlanDecision(
                action="edit",
                plan=PlanEdit(
                    title_variants=updated_plan.title_variants,
                    location_query=updated_plan.location_query,
                    max_days_old=updated_plan.max_days_old,
                    target_postings=updated_plan.target_postings,
                ),
            ),
            "plan_review_rounds": next_round,
            "plan_review_error": None,
            "plan_edits_note": edit_summary or clamp_note,
            "assumptions": assumptions_to_add,
            "run_notes": notes_to_add,
        }

    return review_plan
