"""Phase 3 stub terminal node reporting MarketStats (replaced in Phase 4 by write_brief)."""
from __future__ import annotations

from typing import Any

from scout.agent.state import ScoutState


def report_stats(state: ScoutState) -> dict[str, Any]:
    """Set run status and record a compact MarketStats summary note."""
    stats = state["stats"]
    status = "degraded" if stats.failed_batches > 0 else "ok"
    sal = stats.salary
    pay_part = (
        "insufficient pay data"
        if sal.insufficient_pay_data
        else f"{sal.currency} median={sal.median:,.0f} (P25={sal.p25:,.0f}, P75={sal.p75:,.0f})"
    )
    top_3 = ", ".join(f"{s.skill} ({s.n_postings})" for s in stats.top_skills[:3]) or "none"
    note = (
        f"Stats summary: relevant={stats.demand.relevant_count}/{stats.demand.total_analysed}, "
        f"disclosed={sal.n_disclosed} ({sal.disclosure_share:.0%}), {pay_part}, "
        f"top_skills=[{top_3}], failed_batches={stats.failed_batches}."
    )
    return {
        "status": status,
        "run_notes": [note],
    }
