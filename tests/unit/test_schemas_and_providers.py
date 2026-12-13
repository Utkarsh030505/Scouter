"""Unit tests for Phase 1 schemas, routing, FixtureProvider, and AdzunaProvider."""
from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest
import respx

from scout.agent.routing import route_after_intake
from scout.config import Settings
from scout.domain.schemas import HiringRequest, Posting
from scout.infra.jobs.adzuna import AdzunaProvider, map_adzuna_response
from scout.infra.jobs.base import ProviderError, ProviderRateLimited
from scout.infra.jobs.cache import AdzunaCallBudget, AdzunaDiskCache
from scout.infra.jobs.fixture import FixtureProvider


def test_config_explicit_thinking_levels_and_repo_defaults() -> None:
    settings = Settings(_env_file=None)
    levels = settings.thinking_by_node
    assert set(levels) == {
        "intake",
        "plan_search",
        "fetch_agent",
        "analyse_batch",
        "write_brief",
    }
    assert all(level == "medium" for level in levels.values())
    assert settings.lead_skill_min_postings == 3
    assert settings.jobs_mode == "live"
    assert settings.max_api_calls_per_run == 12
    assert settings.api_calls_per_attempt == "4,3,3"
    assert settings.adzuna_call_cap == 0
    assert settings.adzuna_provider_retries == 2
    assert settings.app_max_runs == 5


def test_uncapped_adzuna_budget_and_fresh_missing_cache_dir(tmp_path: Path) -> None:
    fresh_cache = tmp_path / "missing_parent" / ".cache"
    assert not fresh_cache.exists()
    budget = AdzunaCallBudget(fresh_cache, cap=0)
    assert budget.is_capped is False
    assert budget.used() == 0
    assert budget.remaining() is None
    budget.ensure_available()
    assert budget.record_call() is None
    assert budget.record_call() is None
    assert budget.used() == 2
    budget.ensure_available()
    disk = AdzunaDiskCache(fresh_cache)
    assert disk.load_country_page_fallback("in", 1) is None


@pytest.mark.parametrize(
    ("predicted", "smin", "smax", "expected"),
    [
        (False, 800000.0, 1000000.0, True),
        (False, 800000.0, None, True),
        (False, None, 1000000.0, True),
        (False, 0.0, 0.0, False),
        (False, None, None, False),
        (True, 800000.0, 1000000.0, False),
    ],
)
def test_posting_has_disclosed_salary(
    predicted: bool, smin: float | None, smax: float | None, expected: bool
) -> None:
    posting = Posting(
        id="1",
        title="Data Analyst",
        salary_min=smin,
        salary_max=smax,
        salary_is_predicted=predicted,
    )
    assert posting.has_disclosed_salary is expected


@pytest.mark.parametrize(
    ("raw_flag", "expected_predicted"),
    [("0", False), (0, False), ("1", True), (1, True), (None, False)],
)
def test_map_adzuna_response_row_mapping(
    raw_flag: object, expected_predicted: bool
) -> None:
    payload = {
        "count": 3,
        "results": [
            {
                "id": "101",
                "title": "<b>Senior</b> Data Analyst\x00",
                "company": {"display_name": "Acme &amp; Co"},
                "location": {"display_name": "Bangalore"},
                "created": "2026-11-06T08:53:55Z",
                "salary_min": 0,
                "salary_max": 900000,
                "salary_is_predicted": raw_flag,
                "description": "<p>SQL &amp; Python</p>\n\trequired",
                "redirect_url": "https://example.invalid/101",
            },
            {"id": "", "title": "Missing ID"},
            {"id": "102", "title": "   "},
        ],
    }
    result = map_adzuna_response(payload)
    assert result.count == 3
    assert result.skipped_malformed == 2
    assert len(result.postings) == 1
    p = result.postings[0]
    assert p.title == "Senior Data Analyst"
    assert p.company == "Acme & Co"
    assert p.salary_min is None
    assert p.salary_max == 900000.0
    assert p.salary_is_predicted is expected_predicted
    assert p.description == "SQL & Python required"
    assert p.has_disclosed_salary is (not expected_predicted)


def test_fixture_provider_loads_in_and_us_samples() -> None:
    provider = FixtureProvider(Path("tests/fixtures"))
    in_res = provider.search(country="in", what="Data Analyst", where="Bangalore")
    us_res = provider.search(country="us", what="Software Engineer", where="Texas")
    assert len(in_res.postings) == 6
    assert len(us_res.postings) == 6
    assert any(p.salary_is_predicted for p in us_res.postings)
    assert any(p.has_disclosed_salary for p in us_res.postings)


def test_adzuna_provider_live_records_and_replays(tmp_path: Path) -> None:
    sample = json.loads(Path("tests/fixtures/adzuna_in_sample.json").read_text(encoding="utf-8"))
    cache = AdzunaDiskCache(tmp_path)
    budget = AdzunaCallBudget(tmp_path, cap=2)

    with respx.mock(assert_all_called=True) as mock:
        route = mock.get("https://api.adzuna.com/v1/api/jobs/in/search/1").mock(
            return_value=httpx.Response(200, json=sample)
        )
        provider = AdzunaProvider(
            app_id="test_app_id",
            app_key="secret_app_key_value",
            mode="live",
            disk_cache=cache,
            call_budget=budget,
        )
        first = provider.search(country="in", what="Data Analyst", where="Bangalore")
        assert route.call_count == 1
        assert not first.replayed_from_cache
        assert budget.used() == 1

        # Second identical search replays from disk cache without hitting HTTP or budget
        second = provider.search(country="in", what="Data Analyst", where="Bangalore")
        assert route.call_count == 1
        assert second.replayed_from_cache
        assert budget.used() == 1


def test_adzuna_provider_redacts_secrets_and_handles_429(tmp_path: Path) -> None:
    provider = AdzunaProvider(
        app_id="my_secret_id",
        app_key="my_super_secret_key",
        mode="live",
    )
    with respx.mock() as mock:
        mock.get("https://api.adzuna.com/v1/api/jobs/in/search/1").mock(
            return_value=httpx.Response(429, headers={"Retry-After": "12"})
        )
        with pytest.raises(ProviderRateLimited) as exc_info:
            provider.search(country="in", what="Data Analyst", where="Bangalore")
        assert exc_info.value.retry_after == 12

    with respx.mock() as mock:
        mock.get("https://api.adzuna.com/v1/api/jobs/in/search/1").mock(
            side_effect=httpx.ConnectError(
                "failed GET https://api.adzuna.com?app_id=my_secret_id&app_key=my_super_secret_key"
            )
        )
        with pytest.raises(ProviderError) as err:
            provider.search(country="in", what="Data Analyst", where="Bangalore")
        assert "my_secret_id" not in str(err.value)
        assert "my_super_secret_key" not in str(err.value)


def test_live_mode_writes_cache_regardless_of_jobs_cache_env(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    sample = json.loads(Path("tests/fixtures/adzuna_in_sample.json").read_text(encoding="utf-8"))
    monkeypatch.setenv("JOBS_CACHE", "0")
    settings = Settings(_env_file=None, jobs_mode="live", cache_dir=tmp_path)
    transport = httpx.MockTransport(lambda request: httpx.Response(200, json=sample))

    provider = AdzunaProvider(
        app_id="fake_id",
        app_key="fake_key",
        mode=settings.jobs_mode,
        disk_cache=AdzunaDiskCache(settings.cache_dir),
        call_budget=AdzunaCallBudget(settings.cache_dir, settings.adzuna_call_cap),
        transport=transport,
    )
    res = provider.search(country="in", what="Data Analyst", where="Bangalore", max_days_old=30)
    assert not res.replayed_from_cache
    assert len(res.postings) == 6
    cached_files = list((tmp_path / "adzuna").glob("in_p1_*.json"))
    assert len(cached_files) == 1
    assert cached_files[0].stat().st_size > 0


def test_route_after_intake_branches() -> None:
    req = HiringRequest(role="Engineer", location="Texas", country_code="us")
    assert (
        route_after_intake(
            {
                "request": req,
                "needs_clarification": True,
                "questions": ["Which engineering field?"],
                "clarify_rounds": 0,
            }
        )
        == "clarify"
    )
    assert (
        route_after_intake(
            {
                "request": req,
                "needs_clarification": True,
                "questions": ["Which engineering field?"],
                "clarify_rounds": 2,
            }
        )
        == "plan_search"
    )
    assert (
        route_after_intake(
            {
                "request": req,
                "needs_clarification": False,
                "questions": [],
                "clarify_rounds": 0,
            }
        )
        == "plan_search"
    )
