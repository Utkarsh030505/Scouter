"""Phase 0 smoke test for the Adzuna Jobs API with recording cache.

Makes at most two live calls (`in` and `us`, 50 results each), records raw
responses to `.cache/adzuna/<hash>.json`, and replays from cache if run again
so the 25-call pending-activation budget is never spent twice.
"""
from __future__ import annotations

import hashlib
import json
import statistics
from pathlib import Path
from typing import Any

import httpx

from scout.config import get_settings

SMOKE_QUERIES = [
    {
        "country": "in",
        "what": "Data Analyst",
        "where": "Bangalore",
        "page": 1,
        "results_per_page": 50,
    },
    {
        "country": "us",
        "what": "Software Engineer",
        "where": "Texas",
        "page": 1,
        "results_per_page": 50,
    },
]


def _request_hash(params: dict[str, Any]) -> str:
    payload = json.dumps(params, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


def _load_call_count(counter_path: Path) -> int:
    if not counter_path.exists():
        return 0
    data = json.loads(counter_path.read_text(encoding="utf-8"))
    return int(data.get("live_calls_used", 0))


def _save_call_count(counter_path: Path, count: int, cap: int) -> None:
    counter_path.parent.mkdir(parents=True, exist_ok=True)
    counter_path.write_text(
        json.dumps({"live_calls_used": count, "cap": cap}, indent=2),
        encoding="utf-8",
    )


def _fetch_or_replay(
    *,
    query: dict[str, Any],
    base_url: str,
    app_id: str,
    app_key: str,
    cache_dir: Path,
    call_cap: int,
    timeout: float,
) -> tuple[dict[str, Any], bool]:
    """Return raw JSON payload and whether it came from a live API call."""
    adzuna_cache_dir = cache_dir / "adzuna"
    adzuna_cache_dir.mkdir(parents=True, exist_ok=True)
    cache_name = f"{query['country']}_p{query['page']}_{_request_hash(query)}.json"
    cache_file = adzuna_cache_dir / cache_name

    if cache_file.exists():
        cached = json.loads(cache_file.read_text(encoding="utf-8"))
        return cached["response"], False

    counter_path = cache_dir / "adzuna_calls.json"
    used = _load_call_count(counter_path)
    if used >= call_cap:
        raise RuntimeError(
            f"Adzuna live call cap reached ({used}/{call_cap}); refusing live request."
        )

    url = f"{base_url.rstrip('/')}/{query['country']}/search/{query['page']}"
    params = {
        "app_id": app_id,
        "app_key": app_key,
        "what": query["what"],
        "where": query["where"],
        "results_per_page": query["results_per_page"],
    }
    try:
        with httpx.Client(timeout=timeout) as client:
            resp = client.get(url, params=params)
            resp.raise_for_status()
            payload = resp.json()
    except httpx.HTTPError as exc:
        # Redact credentials from any URL appearing in httpx exception text
        msg = str(exc).replace(app_id, "<REDACTED>").replace(app_key, "<REDACTED>")
        raise RuntimeError(f"Adzuna HTTP error for {query['country']}: {msg}") from None

    _save_call_count(counter_path, used + 1, call_cap)
    cache_file.write_text(
        json.dumps({"query": query, "response": payload}, indent=2),
        encoding="utf-8",
    )
    return payload, True


def _summarise_country(query: dict[str, Any], payload: dict[str, Any], was_live: bool) -> None:
    results = payload.get("results", [])
    top_keys = sorted(payload.keys())
    item_keys = sorted({k for item in results for k in item.keys()})
    company_keys = sorted(
        {
            k
            for item in results
            if isinstance(item.get("company"), dict)
            for k in item["company"].keys()
        }
    )
    location_keys = sorted(
        {
            k
            for item in results
            if isinstance(item.get("location"), dict)
            for k in item["location"].keys()
        }
    )

    desc_lengths = [len(str(item.get("description") or "")) for item in results]
    ellipsis_count = sum(
        1
        for item in results
        if str(item.get("description") or "").rstrip().endswith(("...", "…"))
    )

    predicted_raw_counts: dict[str, int] = {}
    predicted_true = 0
    has_salary_value = 0
    disclosed_salary = 0
    for item in results:
        raw_val = item.get("salary_is_predicted")
        label = f"{type(raw_val).__name__}:{raw_val!r}"
        predicted_raw_counts[label] = predicted_raw_counts.get(label, 0) + 1
        is_pred = str(raw_val) == "1"
        if is_pred:
            predicted_true += 1
        smin = item.get("salary_min") or 0
        smax = item.get("salary_max") or 0
        if (isinstance(smin, (int, float)) and smin > 0) or (
            isinstance(smax, (int, float)) and smax > 0
        ):
            has_salary_value += 1
            if not is_pred:
                disclosed_salary += 1

    print(f"\n--- Adzuna [{query['country']}] ({query['what']} / {query['where']}) ---")
    print(f"Source: {'LIVE (recorded to cache)' if was_live else 'CACHED REPLAY'}")
    print(f"Total count reported: {payload.get('count')} | Returned results: {len(results)}")
    print(f"Top-level keys: {top_keys}")
    print(f"Posting keys: {item_keys}")
    print(f"Company keys: {company_keys} | Location keys: {location_keys}")
    if desc_lengths:
        print(
            f"Description length (chars): min={min(desc_lengths)}, "
            f"median={statistics.median(desc_lengths):.1f}, max={max(desc_lengths)}, "
            f"ends_with_ellipsis={ellipsis_count}/{len(results)}"
        )
    print(f"salary_is_predicted raw value/type counts: {predicted_raw_counts}")
    print(
        f"salary_is_predicted==1: {predicted_true}/{len(results)} | "
        f"any salary>0: {has_salary_value}/{len(results)} | "
        f"disclosed (salary>0 & not predicted): {disclosed_salary}/{len(results)}"
    )


def main() -> None:
    settings = get_settings()
    if (
        settings.adzuna_app_id is None
        or settings.adzuna_app_key is None
        or not settings.adzuna_app_id.get_secret_value()
        or not settings.adzuna_app_key.get_secret_value()
    ):
        raise SystemExit("ADZUNA_APP_ID and ADZUNA_APP_KEY must be set in .env or environment.")

    app_id = settings.adzuna_app_id.get_secret_value()
    app_key = settings.adzuna_app_key.get_secret_value()

    print("=== Adzuna Jobs Smoke Test ===")
    for query in SMOKE_QUERIES:
        payload, was_live = _fetch_or_replay(
            query=query,
            base_url=settings.adzuna_base_url,
            app_id=app_id,
            app_key=app_key,
            cache_dir=settings.cache_dir,
            call_cap=settings.adzuna_call_cap,
            timeout=settings.adzuna_timeout_seconds,
        )
        _summarise_country(query, payload, was_live)

    used = _load_call_count(settings.cache_dir / "adzuna_calls.json")
    print(
        f"\nAdzuna live calls used: {used}/{settings.adzuna_call_cap} "
        f"(remaining before cap: {settings.adzuna_call_cap - used})"
    )


if __name__ == "__main__":
    main()
