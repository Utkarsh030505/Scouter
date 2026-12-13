"""Test-only SYNTHETIC job posting generator (never used for live sample runs).

Produces deterministic synthetic SearchResult pages with controllable relevance
rates and multi-page slicing for offline unit and graph testing.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from scout.domain.schemas import Posting
from scout.infra.jobs.base import SearchResult


def generate_synthetic_postings(
    *,
    total: int,
    relevant_count: int,
    relevant_title: str = "Data Analyst",
    irrelevant_title: str = "Warehouse Associate",
    location: str = "Bangalore, Karnataka",
) -> list[Posting]:
    """Generate clearly labelled SYNTHETIC Posting objects for offline tests."""
    now = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)
    postings: list[Posting] = []
    for idx in range(total):
        is_rel = idx < relevant_count
        title = f"{relevant_title} ({idx + 1})" if is_rel else f"{irrelevant_title} ({idx + 1})"
        postings.append(
            Posting(
                id=f"SYNTHETIC-{idx + 1:04d}",
                title=title,
                company=f"SYNTHETIC Corp {(idx % 10) + 1}",
                location=location,
                created=now - timedelta(days=idx % 25),
                url=f"https://example.invalid/synthetic/{idx + 1}",
                salary_min=800000.0 if idx % 2 == 0 else None,
                salary_max=1200000.0 if idx % 2 == 0 else None,
                salary_is_predicted=(idx % 4 == 1),
                description=f"SYNTHETIC test posting #{idx + 1} for offline test verification.",
            )
        )
    return postings


class SyntheticJobsProvider:
    """Test-only JobsProvider serving paged SYNTHETIC postings or scripted errors."""

    def __init__(
        self,
        postings: list[Posting],
        *,
        error_on_calls: dict[int, Exception] | None = None,
    ) -> None:
        self._postings = list(postings)
        self._error_on_calls = dict(error_on_calls or {})
        self.calls: list[dict[str, object]] = []

    def search(
        self,
        *,
        country: str,
        what: str,
        where: str,
        page: int = 1,
        results_per_page: int = 50,
        max_days_old: int | None = None,
        what_or: str | None = None,
        distance: int | None = None,
    ) -> SearchResult:
        call_num = len(self.calls) + 1
        self.calls.append(
            {
                "country": country,
                "what": what,
                "where": where,
                "page": page,
                "results_per_page": results_per_page,
                "max_days_old": max_days_old,
                "what_or": what_or,
                "distance": distance,
            }
        )
        if call_num in self._error_on_calls:
            raise self._error_on_calls[call_num]

        start = max(0, (page - 1) * results_per_page)
        end = start + results_per_page
        return SearchResult(
            count=len(self._postings),
            postings=self._postings[start:end],
            replayed_from_cache=True,
        )
