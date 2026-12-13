"""Deterministic confidence rating helper for market metrics."""

from __future__ import annotations

from scout.domain.schemas import ConfidenceLevel

_RANK: dict[ConfidenceLevel, int] = {"Low": 0, "Medium": 1, "High": 2}


def compute_confidence(
    n_behind: int,
    *,
    consistent: bool = True,
    cap: ConfidenceLevel | None = None,
    low_below: int = 10,
    high_min: int = 30,
) -> ConfidenceLevel:
    """Rate metric reliability from sample size, spread consistency, and optional cap.

    Below 10 observations is anecdotal (Low); 30+ consistent observations provide a
    stable median/proportion (High); everything between is Medium, clamped to `cap`.
    """
    if n_behind < low_below:
        level: ConfidenceLevel = "Low"
    elif n_behind >= high_min and consistent:
        level = "High"
    else:
        level = "Medium"

    if cap is not None and _RANK[level] > _RANK[cap]:
        return cap
    return level
