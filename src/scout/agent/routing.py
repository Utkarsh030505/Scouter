"""Pure conditional-edge routing functions for the Scout StateGraph."""
from __future__ import annotations

from typing import Literal

from scout.agent.state import ScoutState


def route_after_intake(
    state: ScoutState, *, max_clarify_rounds: int = 2
) -> Literal["clarify", "plan_search"]:
    """Decide whether to pause for clarification or proceed to search planning."""
    needs = bool(state.get("needs_clarification"))
    rounds = int(state.get("clarify_rounds", 0))
    has_questions = bool(state.get("questions"))
    if needs and has_questions and rounds < max_clarify_rounds:
        return "clarify"
    return "plan_search"
