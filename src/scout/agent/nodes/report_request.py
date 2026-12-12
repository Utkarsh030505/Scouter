"""Phase 1 stub terminal node printing the resolved hiring request."""
from __future__ import annotations

from typing import Any

from scout.agent.state import ScoutState


def report_request(state: ScoutState) -> dict[str, Any]:
    """Terminal Phase 1 node that marks status ok and records a completion note."""
    req = state["request"]
    note = (
        f"Phase 1 complete for {req.role!r} in {req.location!r} "
        f"(country={req.country_code or 'unknown'}, work_mode={req.work_mode})."
    )
    return {
        "status": "ok",
        "run_notes": [note],
    }
