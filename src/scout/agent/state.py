"""LangGraph state schema and reducers for Talent Market Scout."""
from __future__ import annotations

from operator import add
from typing import Annotated, Literal, TypedDict

from scout.domain.schemas import HiringRequest, QAPair


class ScoutState(TypedDict, total=False):
    """Shared state passed across the Scout StateGraph."""

    # --- intake ---
    raw_request: str  # written by runner/caller, read by intake
    request: HiringRequest  # written by intake, read by plan_search and terminal nodes
    needs_clarification: bool  # written by intake, read by route_after_intake
    questions: list[str]  # written by intake, read by clarify and runner/UI
    qa_history: Annotated[list[QAPair], add]  # appended by clarify, read by intake and run notes
    clarify_rounds: int  # initialized by runner, incremented by clarify, read by intake/routing
    assumptions: Annotated[list[str], add]  # appended by intake, read by terminal/run notes

    # --- output & notes ---
    status: Literal["ok", "degraded", "insufficient_data"]  # written by terminal node, read by UI
    run_notes: Annotated[list[str], add]  # appended by nodes, read by terminal node/UI
