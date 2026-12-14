"""Offline fixture-backed JobsProvider for tests and `--offline` CLI runs."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from scout.infra.jobs.adzuna import map_adzuna_response
from scout.infra.jobs.base import ProviderError, SearchResult

_DEFAULT_FIXTURES_DIR = Path(__file__).resolve().parents[4] / "tests" / "fixtures"


class FixtureProvider:
    """Serves trimmed raw Adzuna JSON fixtures from disk without network I/O."""

    def __init__(
        self,
        fixtures_dir: Path | None = None,
        *,
        country_files: dict[str, Path] | None = None,
        description_max_chars: int = 600,
    ) -> None:
        self._description_max_chars = description_max_chars
        if country_files is not None:
            self._country_files = {k.lower(): v for k, v in country_files.items()}
        else:
            root = fixtures_dir or _DEFAULT_FIXTURES_DIR
            self._country_files = {
                "in": root / "adzuna_in_sample.json",
                "us": root / "adzuna_us_sample.json",
            }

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
        country_key = country.strip().lower()
        path = self._country_files.get(country_key)
        if path is None or not path.exists():
            raise ProviderError(f"No fixture file configured for country={country_key!r}.")
        payload: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
        # Support both raw Adzuna response dicts and {"query": ..., "response": ...} wrappers
        if "response" in payload and "results" not in payload:
            payload = payload["response"]
        result = map_adzuna_response(
            payload,
            description_max_chars=self._description_max_chars,
            replayed_from_cache=True,
        )
        start = max(0, (page - 1) * results_per_page)
        end = start + results_per_page
        sliced = result.postings[start:end]
        return SearchResult(
            count=result.count,
            postings=sliced,
            skipped_malformed=result.skipped_malformed,
            replayed_from_cache=True,
        )
