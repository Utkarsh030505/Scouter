"""Record-and-replay disk cache and call counter for Adzuna responses.

Every live Adzuna response is saved under `.cache/adzuna/` and counted in
`.cache/adzuna_calls.json` so the pending-activation 25-call cap is protected.
"""

from __future__ import annotations

import hashlib
import json
import logging
import threading
from pathlib import Path
from typing import Any

from scout.infra.jobs.base import ProviderRateLimited

logger = logging.getLogger(__name__)


def request_params_hash(params: dict[str, Any]) -> str:
    """Return a short deterministic hash of normalized search parameters."""
    canonical = {k: v for k, v in params.items() if v is not None}
    encoded = json.dumps(canonical, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()[:16]


class AdzunaCallBudget:
    """Persistent counter optionally enforcing ADZUNA_CALL_CAP (0 = uncapped)."""

    def __init__(self, cache_dir: Path, cap: int) -> None:
        self._counter_path = cache_dir / "adzuna_calls.json"
        self._cap = max(0, int(cap))
        self._lock = threading.Lock()
        self._memory_used = 0

    @property
    def cap(self) -> int:
        return self._cap

    @property
    def is_capped(self) -> bool:
        return self._cap > 0

    def _read_used_unlocked(self) -> int:
        try:
            if not self._counter_path.exists():
                return self._memory_used
            data = json.loads(self._counter_path.read_text(encoding="utf-8"))
            disk_val = max(0, int(data.get("live_calls_used", 0)))
            self._memory_used = max(self._memory_used, disk_val)
            return self._memory_used
        except (OSError, ValueError, TypeError) as exc:
            logger.warning(
                "Unable to read Adzuna call counter (%s); using in-memory count.",
                type(exc).__name__,
            )
            return self._memory_used

    def used(self) -> int:
        with self._lock:
            return self._read_used_unlocked()

    def remaining(self) -> int | None:
        if not self.is_capped:
            return None
        return max(0, self._cap - self.used())

    def ensure_available(self) -> None:
        used = self.used()
        if self.is_capped and used >= self._cap:
            raise ProviderRateLimited(
                f"Adzuna live call cap reached ({used}/{self._cap}); "
                "use JOBS_MODE=replay or Fixtures."
            )

    def record_call(self) -> int | None:
        """Increment counter and return remaining calls before cap (None if uncapped)."""
        with self._lock:
            new_used = self._read_used_unlocked() + 1
            self._memory_used = new_used
            try:
                self._counter_path.parent.mkdir(parents=True, exist_ok=True)
                self._counter_path.write_text(
                    json.dumps({"live_calls_used": new_used, "cap": self._cap}, indent=2),
                    encoding="utf-8",
                )
            except OSError as exc:
                logger.warning(
                    "Unable to persist Adzuna call counter (%s); keeping in-memory count.",
                    type(exc).__name__,
                )
            if not self.is_capped:
                return None
            return max(0, self._cap - new_used)


class AdzunaDiskCache:
    """Record-and-replay cache storing raw Adzuna payloads under `.cache/adzuna/`."""

    def __init__(self, cache_dir: Path) -> None:
        self._dir = cache_dir / "adzuna"

    def _file_for(self, params: dict[str, Any]) -> Path:
        country = str(params.get("country", "unknown")).lower()
        page = int(params.get("page", 1))
        digest = request_params_hash(params)
        return self._dir / f"{country}_p{page}_{digest}.json"

    def load_exact(
        self,
        params: dict[str, Any],
        *,
        exclude_paths: set[Path] | None = None,
    ) -> tuple[dict[str, Any], Path] | None:
        path = self._file_for(params)
        try:
            if not path.exists():
                return None
            resolved = path.resolve()
            if exclude_paths and resolved in exclude_paths:
                return None
            record = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError, TypeError) as exc:
            logger.warning("Unable to read Adzuna disk cache (%s).", type(exc).__name__)
            return None
        return record.get("response", record), resolved

    def load_country_page_fallback(
        self,
        country: str,
        page: int,
        *,
        what: str | None = None,
        exclude_paths: set[Path] | None = None,
    ) -> tuple[dict[str, Any], Path] | None:
        """Fallback in replay mode: pick an unserved file for country/page, preferring `what`."""
        try:
            if not self._dir.exists():
                return None
            prefix = f"{country.lower()}_p{int(page)}_"
            matches = sorted(self._dir.glob(f"{prefix}*.json"))
        except OSError as exc:
            logger.warning("Unable to scan Adzuna disk cache (%s).", type(exc).__name__)
            return None
        if not matches:
            return None

        excluded = exclude_paths or set()
        candidates: list[tuple[Path, dict[str, Any]]] = []
        for path in matches:
            try:
                resolved = path.resolve()
                if resolved in excluded:
                    continue
                record = json.loads(path.read_text(encoding="utf-8"))
                candidates.append((resolved, record))
            except (OSError, ValueError, TypeError) as exc:
                logger.warning("Skipping unreadable cached Adzuna file (%s).", type(exc).__name__)
                continue

        if not candidates:
            return None

        target_what = (what or "").strip().lower()
        if target_what:
            target_tokens = set(target_what.split())

            def _score(item: tuple[Path, dict[str, Any]]) -> tuple[int, int, float]:
                resolved, record = item
                rec_what = str((record.get("query") or {}).get("what", "")).strip().lower()
                exact_match = 1 if rec_what == target_what else 0
                overlap = len(target_tokens & set(rec_what.split())) if rec_what else 0
                return (exact_match, overlap, resolved.stat().st_mtime)

            candidates.sort(key=_score, reverse=True)
        else:
            candidates.sort(key=lambda item: item[0].stat().st_mtime, reverse=True)

        resolved, record = candidates[0]
        return record.get("response", record), resolved

    def save(self, params: dict[str, Any], response: dict[str, Any]) -> Path | None:
        try:
            self._dir.mkdir(parents=True, exist_ok=True)
            path = self._file_for(params)
            path.write_text(
                json.dumps({"query": params, "response": response}, indent=2),
                encoding="utf-8",
            )
            return path
        except OSError as exc:
            logger.warning(
                "Unable to persist Adzuna disk cache (%s); continuing without disk write.",
                type(exc).__name__,
            )
            return None
