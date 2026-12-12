"""Insufficient-data terminal node when postings stay below minimum threshold."""
from __future__ import annotations

from typing import Any

from scout.agent.state import ScoutState


def insufficient(state: ScoutState) -> dict[str, Any]:
    """Return an honest insufficient_data status with suggestions to broaden scope."""
    req = state.get("request")
    relevant = int(state.get("relevant_prefilter_count", 0))
    unique = len(state.get("postings", []))
    role = req.role if req else "the requested role"
    location = req.location if req else "the target location"
    return {
        "status": "insufficient_data",
        "run_notes": [
            f"Insufficient data: found {relevant} prefilter-relevant postings "
            f"({unique} unique) for {role!r} in {location!r} after broadening. "
            "Try a broader job title, a larger metro/region, or a wider country scope."
        ],
    }
