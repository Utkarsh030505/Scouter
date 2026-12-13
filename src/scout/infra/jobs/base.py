"""Provider protocol and result container for job search backends."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from scout.domain.schemas import Posting


@dataclass(frozen=True)
class SearchResult:
    """Normalized search page returned by any JobsProvider."""

    count: int
    postings: list[Posting]
    skipped_malformed: int = 0
    replayed_from_cache: bool = False
    approximate_cache_match: bool = False


class ProviderError(RuntimeError):
    """Base error raised by a JobsProvider implementation."""


class ProviderRateLimited(ProviderError):
    """Raised when the upstream jobs API returns HTTP 429 or hits a cap."""

    def __init__(self, message: str, retry_after: int | None = None) -> None:
        super().__init__(message)
        self.retry_after = retry_after


class JobsProvider(Protocol):
    """Abstraction over Adzuna live/cached API and offline test fixtures."""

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
        """Fetch one page of normalized job postings for a hiring query."""
        ...
