"""Adzuna Jobs API provider with sanitization, budget protection, and record-replay."""

from __future__ import annotations

import html
import logging
import re
from datetime import datetime
from pathlib import Path
from typing import Any

import httpx
from tenacity import retry, retry_if_exception_type, stop_after_attempt, wait_exponential

from scout.domain.formatting import sanitize_url, scrub_sensitive_text
from scout.infra.jobs.base import ProviderError, ProviderRateLimited, SearchResult
from scout.infra.jobs.cache import AdzunaCallBudget, AdzunaDiskCache

logger = logging.getLogger(__name__)


class _RedactingLogFilter(logging.Filter):
    """Scrub secrets, query strings, and local file paths from emitted log records."""

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            rendered = record.getMessage()
            scrubbed = scrub_sensitive_text(rendered)
            if scrubbed != rendered:
                record.msg = scrubbed
                record.args = ()
        except Exception:
            pass
        return True


def _install_log_guards() -> None:
    """Keep httpx/httpcore quiet below WARNING and attach redaction filters."""
    guard = _RedactingLogFilter()
    for name in ("httpx", "httpcore"):
        net_logger = logging.getLogger(name)
        net_logger.setLevel(logging.WARNING)
        if not any(isinstance(f, _RedactingLogFilter) for f in net_logger.filters):
            net_logger.addFilter(guard)
    scout_logger = logging.getLogger("scout")
    if not any(isinstance(f, _RedactingLogFilter) for f in scout_logger.filters):
        scout_logger.addFilter(guard)


_install_log_guards()

_HTML_TAG_RE = re.compile(r"<[^>]+>")
_CONTROL_CHAR_RE = re.compile(r"[\x00-\x1f\x7f]")
_WHITESPACE_RE = re.compile(r"\s+")


def clean_text(value: Any, *, max_chars: int | None = None) -> str:
    """Strip HTML tags/control chars, collapse whitespace, and optionally truncate."""
    if value is None:
        return ""
    text = html.unescape(str(value))
    text = _HTML_TAG_RE.sub(" ", text)
    text = _CONTROL_CHAR_RE.sub(" ", text)
    text = _WHITESPACE_RE.sub(" ", text).strip()
    if max_chars is not None and len(text) > max_chars:
        return text[:max_chars].rstrip()
    return text


def _parse_salary(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        num = float(value)
    except (TypeError, ValueError):
        return None
    return num if num > 0 else None


def _parse_datetime(value: Any) -> datetime | None:
    if not value or not isinstance(value, str):
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def _redact(text: str, secrets: tuple[str, ...]) -> str:
    return scrub_sensitive_text(text, secrets)


def map_adzuna_response(
    payload: dict[str, Any],
    *,
    description_max_chars: int = 600,
    replayed_from_cache: bool = False,
    approximate_cache_match: bool = False,
) -> SearchResult:
    """Convert raw Adzuna JSON response into normalized Posting objects."""
    from scout.domain.schemas import Posting

    raw_results = payload.get("results")
    if not isinstance(raw_results, list):
        raise ProviderError("Malformed Adzuna payload: 'results' must be a list.")

    postings: list[Posting] = []
    skipped = 0
    for row in raw_results:
        if not isinstance(row, dict):
            skipped += 1
            continue
        raw_id = row.get("id")
        raw_title = row.get("title")
        if raw_id in (None, "") or not str(raw_title or "").strip():
            skipped += 1
            continue

        company_obj = row.get("company")
        location_obj = row.get("location")
        company = (
            clean_text(company_obj.get("display_name")) or None
            if isinstance(company_obj, dict)
            else None
        )
        location = (
            clean_text(location_obj.get("display_name")) or None
            if isinstance(location_obj, dict)
            else None
        )

        postings.append(
            Posting(
                id=str(raw_id),
                title=clean_text(raw_title),
                company=company,
                location=location,
                created=_parse_datetime(row.get("created")),
                url=sanitize_url(str(row["redirect_url"])) if row.get("redirect_url") else None,
                salary_min=_parse_salary(row.get("salary_min")),
                salary_max=_parse_salary(row.get("salary_max")),
                salary_is_predicted=str(row.get("salary_is_predicted", "0")) == "1",
                description=clean_text(row.get("description"), max_chars=description_max_chars),
            )
        )

    raw_count = payload.get("count", len(postings))
    try:
        total_count = int(raw_count)
    except (TypeError, ValueError):
        total_count = len(postings)

    return SearchResult(
        count=total_count,
        postings=postings,
        skipped_malformed=skipped,
        replayed_from_cache=replayed_from_cache,
        approximate_cache_match=approximate_cache_match,
    )


class _RetryableServerError(ProviderError):
    """Internal marker for transient 5xx responses eligible for tenacity retry."""


class AdzunaProvider:
    """JobsProvider backed by Adzuna HTTP API with disk cache and call cap."""

    def __init__(
        self,
        *,
        app_id: str,
        app_key: str,
        base_url: str = "https://api.adzuna.com/v1/api/jobs",
        timeout_seconds: float = 15.0,
        retries: int = 0,
        mode: str = "replay",
        disk_cache: AdzunaDiskCache | None = None,
        call_budget: AdzunaCallBudget | None = None,
        description_max_chars: int = 600,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self._app_id = app_id
        self._app_key = app_key
        self._base_url = base_url.rstrip("/")
        self._timeout = timeout_seconds
        self._retries = max(0, retries)
        self._mode = mode
        self._cache = disk_cache
        self._budget = call_budget
        self._description_max_chars = description_max_chars
        self._transport = transport
        self._served_cache_paths: set[Path] = set()

    def reset_run_state(self) -> None:
        """Clear per-run served cache tracking before a fresh run in a cached provider."""
        self._served_cache_paths.clear()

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
        country_clean = country.strip().lower()
        capped_rpp = min(max(1, results_per_page), 50)
        cache_key_params: dict[str, Any] = {
            "country": country_clean,
            "what": what,
            "where": where,
            "page": page,
            "results_per_page": capped_rpp,
            "max_days_old": max_days_old,
            "what_or": what_or,
            "distance": distance,
        }

        if self._cache is not None:
            exact = self._cache.load_exact(cache_key_params)
            if exact is not None:
                cached_payload, cache_path = exact
                self._served_cache_paths.add(cache_path)
                logger.info("Adzuna cache hit for country=%s page=%d", country_clean, page)
                return map_adzuna_response(
                    cached_payload,
                    description_max_chars=self._description_max_chars,
                    replayed_from_cache=True,
                )

        if self._mode == "replay":
            if self._cache is not None:
                fallback = self._cache.load_country_page_fallback(
                    country_clean,
                    page,
                    what=what,
                    exclude_paths=self._served_cache_paths,
                )
                if fallback is not None:
                    fallback_payload, cache_path = fallback
                    self._served_cache_paths.add(cache_path)
                    logger.info(
                        "Adzuna approximate cache replay for country=%s page=%d file=%s",
                        country_clean,
                        page,
                        cache_path.name,
                    )
                    return map_adzuna_response(
                        fallback_payload,
                        description_max_chars=self._description_max_chars,
                        replayed_from_cache=True,
                        approximate_cache_match=True,
                    )
            raise ProviderError(
                f"Replay mode enabled and no unserved cached Adzuna response found for "
                f"country={country_clean}, page={page}."
            )

        if self._budget is not None:
            self._budget.ensure_available()

        if not self._app_id or not self._app_key:
            raise ProviderError("ADZUNA_APP_ID and ADZUNA_APP_KEY are required in live mode.")

        payload = self._fetch_live(country_clean, cache_key_params)

        if self._budget is not None:
            remaining = self._budget.record_call()
            if remaining is None:
                logger.info(
                    "Adzuna live call recorded; total used: %d (no cap)",
                    self._budget.used(),
                )
                print(f"Adzuna live calls used: {self._budget.used()} (no cap)")
            else:
                logger.info("Adzuna live call recorded; remaining before cap: %d", remaining)
                print(f"Adzuna live calls remaining before cap: {remaining}")

        if self._cache is not None:
            saved_path = self._cache.save(cache_key_params, payload)
            if saved_path is not None:
                self._served_cache_paths.add(saved_path.resolve())

        return map_adzuna_response(payload, description_max_chars=self._description_max_chars)

    def _fetch_live(self, country: str, query_params: dict[str, Any]) -> dict[str, Any]:
        page = int(query_params["page"])
        url = f"{self._base_url}/{country}/search/{page}"
        params: dict[str, Any] = {
            "app_id": self._app_id,
            "app_key": self._app_key,
            "what": query_params["what"],
            "where": query_params["where"],
            "results_per_page": query_params["results_per_page"],
        }
        for opt in ("max_days_old", "what_or", "distance"):
            if query_params.get(opt) is not None:
                params[opt] = query_params[opt]

        secrets = (self._app_id, self._app_key)

        @retry(
            retry=retry_if_exception_type((httpx.TimeoutException, _RetryableServerError)),
            stop=stop_after_attempt(1 + self._retries),
            wait=wait_exponential(multiplier=1, min=1, max=4),
            reraise=True,
        )
        def _send() -> dict[str, Any]:
            with httpx.Client(timeout=self._timeout, transport=self._transport) as client:
                response = client.get(url, params=params)

            if response.status_code == 429:
                retry_after_raw = response.headers.get("Retry-After")
                retry_after = (
                    int(retry_after_raw) if retry_after_raw and retry_after_raw.isdigit() else None
                )
                raise ProviderRateLimited(
                    f"Adzuna HTTP 429 rate limited for country={country}",
                    retry_after=retry_after,
                )
            if response.status_code >= 500:
                raise _RetryableServerError(
                    f"Adzuna HTTP {response.status_code} for country={country}"
                )
            if response.status_code >= 400:
                raise ProviderError(f"Adzuna HTTP {response.status_code} for country={country}")
            try:
                data = response.json()
            except ValueError as exc:
                raise ProviderError("Adzuna returned invalid JSON.") from exc
            if not isinstance(data, dict):
                raise ProviderError("Adzuna returned unexpected non-object JSON.")
            return data

        try:
            return _send()
        except ProviderError:
            raise
        except httpx.HTTPError as exc:
            raise ProviderError(f"Adzuna request failed: {_redact(str(exc), secrets)}") from None
