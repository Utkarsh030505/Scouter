"""Intake node: parses the hiring request and identifies blocking ambiguities."""

from __future__ import annotations

import re
from typing import Any

from scout.agent.prompts import (
    MAX_RAW_REQUEST_CHARS,
    SUPPORTED_COUNTRIES,
    build_intake_messages,
)
from scout.agent.state import ScoutState
from scout.config import COUNTRY_CURRENCY, Settings
from scout.domain.schemas import HiringRequest, IntakeResult

_CONTROL_CHARS_RE = re.compile(r"[\x00-\x1f\x7f]")


def make_intake_node(llm_gateway: Any, settings: Settings):
    """Return the intake node bound to an LLMGateway and Settings."""

    def intake(state: ScoutState) -> dict[str, Any]:
        raw_request = state.get("raw_request", "")
        review_flag = (
            bool(state["review_plan"])
            if "review_plan" in state and state.get("review_plan") is not None
            else bool(settings.review_plan)
        )
        cleaned_request = _CONTROL_CHARS_RE.sub(" ", raw_request).strip()
        qa_history = list(state.get("qa_history", []))
        clarify_rounds = int(state.get("clarify_rounds", 0))
        existing_assumptions = set(state.get("assumptions", []))
        existing_notes = set(state.get("run_notes", []))
        run_notes: list[str] = []

        if len(cleaned_request) > MAX_RAW_REQUEST_CHARS:
            trunc_note = f"Input request truncated to {MAX_RAW_REQUEST_CHARS} characters."
            if trunc_note not in existing_notes:
                run_notes.append(trunc_note)
            cleaned_request = cleaned_request[:MAX_RAW_REQUEST_CHARS].rstrip()

        if not cleaned_request and not qa_history:
            questions = [
                "What job role, city, and country would you like to research "
                "(for example: Data Analyst, Bangalore)?"
            ]
            empty_note = "Empty hiring request received; requesting role and location."
            if empty_note not in existing_notes:
                run_notes.append(empty_note)
            return {
                "request": HiringRequest(
                    role="Unspecified",
                    location="Unspecified",
                    country_code=None,
                ),
                "needs_clarification": True,
                "questions": questions,
                "review_plan": review_flag,
                "assumptions": [],
                "run_notes": run_notes,
            }

        messages = build_intake_messages(
            cleaned_request,
            qa_history,
            clarify_rounds=clarify_rounds,
            max_clarify_rounds=settings.max_clarify_rounds,
        )
        result = llm_gateway.structured(
            IntakeResult,
            messages,
            thinking=settings.thinking_intake,
        )

        request = result.request
        cc = (request.country_code or "").strip().lower() or None
        if cc != request.country_code:
            request = request.model_copy(update={"country_code": cc})

        questions = [q.strip() for q in result.questions if q.strip()][: settings.max_questions]
        needs_clarification = bool(result.needs_clarification and questions)

        # Explicitly unsupported country bypasses clarify/search -> insufficient
        if cc is not None and cc not in COUNTRY_CURRENCY:
            needs_clarification = False
            questions = []
            unsupported_note = (
                f"Unsupported country code {cc!r}; supported Adzuna countries: "
                f"{SUPPORTED_COUNTRIES}."
            )
            if unsupported_note not in existing_notes:
                run_notes.append(unsupported_note)
        elif clarify_rounds >= settings.max_clarify_rounds and needs_clarification:
            needs_clarification = False
            questions = []
            round_note = (
                f"Clarification round limit ({settings.max_clarify_rounds}) reached; "
                "proceeding with best-effort assumptions."
            )
            if round_note not in existing_notes:
                run_notes.append(round_note)

        new_assumptions = [
            a.strip()
            for a in result.assumptions
            if a.strip() and a.strip() not in existing_assumptions
        ]

        update: dict[str, Any] = {
            "request": request,
            "needs_clarification": needs_clarification,
            "questions": questions,
            "review_plan": review_flag,
            "assumptions": new_assumptions,
        }
        if run_notes:
            update["run_notes"] = run_notes
        return update

    return intake
