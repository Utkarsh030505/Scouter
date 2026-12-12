"""Phase 2 stub terminal node for the analyse/plan_batches branch."""
from __future__ import annotations

from typing import Any

from scout.agent.state import ScoutState
from scout.config import Settings


def make_report_fetch_summary_node(settings: Settings):
    """Return Phase 2 fetch-summary stub (replaced by Phase 3 plan_batches)."""

    def report_fetch_summary(state: ScoutState) -> dict[str, Any]:
        postings = list(state.get("postings", []))
        raw_fetched = int(state.get("raw_fetched_count", len(postings)))
        unique_count = len(postings)
        relevant = int(state.get("relevant_prefilter_count", 0))
        attempts = int(state.get("fetch_attempts", 0))
        errors = list(state.get("fetch_errors", []))
        calls_used = int(state.get("api_calls_used", 0))

        notes: list[str] = []
        if (
            attempts >= settings.max_fetch_attempts
            and relevant < settings.min_relevant_postings
        ):
            notes.append(
                f"continued with {relevant} postings after {attempts} broadenings"
            )
        notes.append(
            f"Fetch summary: fetched={raw_fetched}, unique={unique_count}, "
            f"prefilter_relevant={relevant}, attempts={attempts}, "
            f"errors={len(errors)}, calls_used={calls_used}."
        )
        return {
            "status": "ok",
            "run_notes": notes,
        }

    return report_fetch_summary
