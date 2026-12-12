"""Deterministic demand, recency, title, and employer analytics."""
from __future__ import annotations

import re
import statistics
from collections import Counter
from datetime import UTC, datetime

from scout.domain.schemas import DemandStats, EmployerCount, Posting, TitleCount

_CORP_SUFFIX_RE = re.compile(
    r"\b(incorporated|inc|limited|ltd|private|pvt|llc|llp|corporation|corp|co|gmbh|plc)\b",
    re.I,
)
_PUNCT_RE = re.compile(r"[^a-z0-9\s]+")
_TITLE_NOISE_RE = re.compile(r"\([^)]*\)")
_TITLE_PUNCT_RE = re.compile(r"[^a-z0-9\s+#.-]+")
_WHITESPACE_RE = re.compile(r"\s+")
_ACRONYMS = frozenset({"ai", "bi", "ml", "qa", "it", "hr", "sql", "etl", "ui", "ux", "sre"})


def normalize_employer(name: str | None) -> str | None:
    """Lowercase, strip corporate suffixes and punctuation, and collapse whitespace."""
    if not name:
        return None
    cleaned = name.lower()
    cleaned = _PUNCT_RE.sub(" ", cleaned)
    cleaned = _CORP_SUFFIX_RE.sub(" ", cleaned)
    cleaned = _WHITESPACE_RE.sub(" ", cleaned).strip()
    return cleaned or None


def normalize_title(title: str | None) -> str | None:
    """Normalize a posting title for grouping into top_titles."""
    if not title:
        return None
    cleaned = _TITLE_NOISE_RE.sub(" ", title.lower())
    cleaned = _TITLE_PUNCT_RE.sub(" ", cleaned)
    cleaned = _WHITESPACE_RE.sub(" ", cleaned).strip(" .-")
    if not cleaned:
        return None
    words = [
        word.upper() if word in _ACRONYMS else word.capitalize()
        for word in cleaned.split()
    ]
    return " ".join(words)


def compute_demand_stats(
    relevant_postings: list[Posting],
    *,
    total_analysed: int,
    total_matches_by_query: dict[str, int] | None = None,
    now: datetime | None = None,
    evidence_cap: int = 50,
) -> tuple[DemandStats, dict[str, list[str]]]:
    """Compute demand volume, recency shares, top titles, top employers, and evidence."""
    ref_now = now or datetime.now(UTC)
    if ref_now.tzinfo is None:
        ref_now = ref_now.replace(tzinfo=UTC)

    ages_days: list[float] = []
    recency_ids: list[str] = []
    employer_counts: Counter[str] = Counter()
    employer_ids: list[str] = []
    title_counts: Counter[str] = Counter()

    for posting in relevant_postings:
        if posting.created is not None:
            created = posting.created
            if created.tzinfo is None:
                created = created.replace(tzinfo=UTC)
            age = max(0.0, (ref_now - created).total_seconds() / 86_400.0)
            ages_days.append(age)
            recency_ids.append(posting.id)
        norm_emp = normalize_employer(posting.company)
        if norm_emp:
            employer_counts[norm_emp] += 1
            employer_ids.append(posting.id)
        norm_title = normalize_title(posting.title)
        if norm_title:
            title_counts[norm_title] += 1

    median_age: float | None = None
    share_7 = 0.0
    share_30 = 0.0
    if ages_days:
        median_age = round(statistics.median(ages_days), 1)
        n_dated = len(ages_days)
        share_7 = round(sum(1 for age in ages_days if age <= 7.0) / n_dated, 4)
        share_30 = round(sum(1 for age in ages_days if age <= 30.0) / n_dated, 4)

    sorted_employers = sorted(
        employer_counts.items(), key=lambda pair: (-pair[1], pair[0])
    )[:10]
    top_employers = [
        EmployerCount(name=name, count=count) for name, count in sorted_employers
    ]

    sorted_titles = sorted(
        title_counts.items(), key=lambda pair: (-pair[1], pair[0])
    )[:5]
    top_titles = [
        TitleCount(title=title, count=count) for title, count in sorted_titles
    ]

    stats = DemandStats(
        relevant_count=len(relevant_postings),
        total_analysed=total_analysed,
        median_age_days=median_age,
        share_last_7_days=share_7,
        share_last_30_days=share_30,
        top_employers=top_employers,
        top_titles=top_titles,
        total_matches_by_query=dict(total_matches_by_query or {}),
    )
    evidence = {
        "volume": [p.id for p in relevant_postings[:evidence_cap]],
        "recency": recency_ids[:evidence_cap],
        "employers": employer_ids[:evidence_cap],
    }
    return stats, evidence
