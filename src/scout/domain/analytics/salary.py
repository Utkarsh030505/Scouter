"""Deterministic compensation analytics with floor and Tukey outlier filtering."""

from __future__ import annotations

import statistics

from scout.domain.schemas import Posting, SalaryStats


def _posting_midpoint(posting: Posting) -> float | None:
    if not posting.has_disclosed_salary:
        return None
    smin = posting.salary_min if posting.salary_min and posting.salary_min > 0 else None
    smax = posting.salary_max if posting.salary_max and posting.salary_max > 0 else None
    if smin is not None and smax is not None:
        return (smin + smax) / 2.0
    return smin if smin is not None else smax


def compute_salary_stats(
    relevant_postings: list[Posting],
    *,
    currency: str,
    plausibility_floor: float,
    min_disclosed: int = 5,
    consistency_max_spread: float = 0.5,
    evidence_cap: int = 50,
) -> tuple[SalaryStats, list[str], bool]:
    """Compute annual salary distribution excluding predicted pay and outliers."""
    predicted_excluded = sum(
        1
        for p in relevant_postings
        if p.salary_is_predicted
        and (
            (p.salary_min is not None and p.salary_min > 0)
            or (p.salary_max is not None and p.salary_max > 0)
        )
    )

    candidates: list[tuple[str, float]] = []
    for posting in relevant_postings:
        midpoint = _posting_midpoint(posting)
        if midpoint is not None:
            candidates.append((posting.id, midpoint))

    after_floor = [(pid, val) for pid, val in candidates if val >= plausibility_floor]
    floor_dropped = len(candidates) - len(after_floor)

    tukey_dropped = 0
    clean = list(after_floor)
    if len(after_floor) >= 4:
        values = [val for _, val in after_floor]
        q1, _, q3 = statistics.quantiles(values, n=4)
        iqr = q3 - q1
        if iqr > 0:
            lower = q1 - 3.0 * iqr
            upper = q3 + 3.0 * iqr
            clean = [(pid, val) for pid, val in after_floor if lower <= val <= upper]
            tukey_dropped = len(after_floor) - len(clean)

    n_disclosed = len(clean)
    n_relevant = len(relevant_postings)
    disclosure_share = round(n_disclosed / n_relevant, 4) if n_relevant > 0 else 0.0
    evidence_ids = [pid for pid, _ in clean[:evidence_cap]]

    if n_disclosed < min_disclosed:
        return (
            SalaryStats(
                currency=currency,
                n_disclosed=n_disclosed,
                disclosure_share=disclosure_share,
                predicted_excluded=predicted_excluded,
                outliers_dropped=floor_dropped + tukey_dropped,
                floor_dropped=floor_dropped,
                tukey_dropped=tukey_dropped,
                insufficient_pay_data=True,
            ),
            evidence_ids,
            False,
        )

    clean_values = [val for _, val in clean]
    median_val = round(statistics.median(clean_values), 2)
    p25, _, p75 = statistics.quantiles(clean_values, n=4)
    p25_r = round(p25, 2)
    p75_r = round(p75, 2)
    spread_ratio = ((p75_r - p25_r) / median_val) if median_val > 0 else float("inf")
    consistent = spread_ratio <= consistency_max_spread

    return (
        SalaryStats(
            currency=currency,
            n_disclosed=n_disclosed,
            disclosure_share=disclosure_share,
            median=median_val,
            p25=p25_r,
            p75=p75_r,
            predicted_excluded=predicted_excluded,
            outliers_dropped=floor_dropped + tukey_dropped,
            floor_dropped=floor_dropped,
            tukey_dropped=tukey_dropped,
            insufficient_pay_data=False,
        ),
        evidence_ids,
        consistent,
    )
