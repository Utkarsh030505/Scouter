"""Phase 1 stub plan_search node (full search planning implemented in Phase 2)."""
from __future__ import annotations

from typing import Any

from scout.agent.state import ScoutState


def plan_search(state: ScoutState) -> dict[str, Any]:
    """Record parsed request parameters until Phase 2 search planning is wired."""
    req = state["request"]
    return {
        "run_notes": [
            f"plan_search stub: {req.role} in {req.location} "
            f"(country={req.country_code or 'unknown'})"
        ]
    }
