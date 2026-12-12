"""Intake node: parses the hiring request and identifies blocking ambiguities."""
from __future__ import annotations

from typing import Any

from scout.agent.prompts import build_intake_messages
from scout.agent.state import ScoutState
from scout.config import Settings
from scout.domain.schemas import IntakeResult


def make_intake_node(llm_gateway: Any, settings: Settings):
    """Return the intake node bound to an LLMGateway and Settings."""

    def intake(state: ScoutState) -> dict[str, Any]:
        raw_request = state["raw_request"]
        qa_history = list(state.get("qa_history", []))
        clarify_rounds = int(state.get("clarify_rounds", 0))
        existing_assumptions = set(state.get("assumptions", []))

        messages = build_intake_messages(
            raw_request,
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
        if request.country_code:
            request = request.model_copy(
                update={"country_code": request.country_code.strip().lower()}
            )

        questions = [q.strip() for q in result.questions if q.strip()][: settings.max_questions]
        needs_clarification = bool(result.needs_clarification and questions)
        run_notes: list[str] = []

        if clarify_rounds >= settings.max_clarify_rounds and needs_clarification:
            needs_clarification = False
            questions = []
            run_notes.append(
                f"Clarification round limit ({settings.max_clarify_rounds}) reached; "
                "proceeding with best-effort assumptions."
            )

        new_assumptions = [
            a.strip()
            for a in result.assumptions
            if a.strip() and a.strip() not in existing_assumptions
        ]

        update: dict[str, Any] = {
            "request": request,
            "needs_clarification": needs_clarification,
            "questions": questions,
            "assumptions": new_assumptions,
        }
        if run_notes:
            update["run_notes"] = run_notes
        return update

    return intake
