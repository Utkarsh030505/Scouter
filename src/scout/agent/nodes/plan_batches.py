"""Batch planning node: sorts newest first, caps postings, and chunks into batches."""
from __future__ import annotations

from datetime import UTC
from typing import Any

from scout.agent.state import ScoutState
from scout.config import Settings
from scout.domain.schemas import Posting


def _sort_key(posting: Posting) -> tuple[int, float]:
    if posting.created is None:
        return (0, 0.0)
    dt = posting.created if posting.created.tzinfo else posting.created.replace(tzinfo=UTC)
    return (1, dt.timestamp())


def make_plan_batches_node(settings: Settings):
    """Return the plan_batches node bounded by MAX_POSTINGS_ANALYSED and BATCH_SIZE."""

    def plan_batches(state: ScoutState) -> dict[str, Any]:
        postings = list(state.get("postings", []))
        attempts = int(state.get("fetch_attempts", 0))
        relevant = int(state.get("relevant_prefilter_count", 0))

        sorted_postings = sorted(postings, key=_sort_key, reverse=True)
        cap = settings.max_analyse_postings
        capped = sorted_postings[:cap]

        run_notes: list[str] = []
        if (
            attempts >= settings.max_fetch_attempts
            and relevant < settings.min_relevant_postings
        ):
            run_notes.append(
                f"Directional only: continued with {relevant} postings after {attempts} "
                f"broadenings (below target {settings.min_relevant_postings})."
            )
        if len(sorted_postings) > cap:
            run_notes.append(
                f"Capped analysed postings at {cap} of {len(sorted_postings)} "
                "unique postings (newest first)."
            )

        batch_size = max(1, settings.batch_size)
        batches = [
            capped[i : i + batch_size] for i in range(0, len(capped), batch_size)
        ]

        update: dict[str, Any] = {"batches": batches}
        if run_notes:
            update["run_notes"] = run_notes
        return update

    return plan_batches
