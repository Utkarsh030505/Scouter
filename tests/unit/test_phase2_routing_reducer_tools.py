"""Unit tests for Phase 2 routing, merge_dedupe reducer, tool, assess, broaden, and retries."""

from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest
import respx
from tests.fixtures.synthetic import SyntheticJobsProvider, generate_synthetic_postings

from scout.agent.nodes.assess import count_prefilter_relevant, tokenize_title
from scout.agent.nodes.broaden import broaden
from scout.agent.routing import route_after_assess
from scout.agent.state import merge_dedupe
from scout.agent.tools import ToolRuntimeContext, make_search_jobs_tool
from scout.domain.schemas import HiringRequest, Posting, SearchPlan
from scout.infra.jobs.adzuna import AdzunaProvider
from scout.infra.jobs.base import ProviderError, ProviderRateLimited
from scout.infra.jobs.cache import AdzunaCallBudget, AdzunaDiskCache


@pytest.mark.parametrize(
    ("relevant", "attempts", "expected"),
    [
        (30, 0, "plan_batches"),
        (45, 1, "plan_batches"),
        (29, 0, "broaden"),
        (29, 1, "broaden"),
        (29, 2, "plan_batches"),
        (5, 2, "plan_batches"),
        (4, 2, "insufficient"),
        (0, 2, "insufficient"),
        (4, 0, "broaden"),
    ],
)
def test_route_after_assess_boundaries_and_branches(
    relevant: int, attempts: int, expected: str
) -> None:
    state = {"relevant_prefilter_count": relevant, "fetch_attempts": attempts}
    assert (
        route_after_assess(
            state,
            min_relevant_postings=30,
            min_postings_for_brief=5,
            max_fetch_attempts=2,
        )
        == expected
    )


def test_merge_dedupe_handles_empty_id_and_normalized_key() -> None:
    p1 = Posting(id="1", title="Data Analyst", company="Acme Inc.", location="Bangalore")
    p1_dup_id = Posting(id="1", title="Different", company="Other", location="Delhi")
    p2_dup_key = Posting(
        id="2",
        title="Data Analyst!",
        company="Acme   Inc",
        location="bangalore",
    )
    p3_unique = Posting(id="3", title="BI Analyst", company="Acme Inc", location="Bangalore")

    # Empty initial state (None and [])
    assert merge_dedupe(None, []) == []
    first = merge_dedupe(None, [p1, p1_dup_id])
    assert [p.id for p in first] == ["1"]

    second = merge_dedupe(first, [p2_dup_key, p3_unique])
    assert [p.id for p in second] == ["1", "3"]


def test_search_jobs_tool_clamps_coerces_and_formats_summary(tmp_path: Path) -> None:
    postings = generate_synthetic_postings(total=60, relevant_count=60)
    provider = SyntheticJobsProvider(postings)
    budget = AdzunaCallBudget(tmp_path, cap=17)
    ctx = ToolRuntimeContext(
        expected_country="in",
        max_api_calls=4,
        api_calls_used=0,
        seen_postings=[],
        call_budget=budget,
    )
    tool = make_search_jobs_tool(provider, ctx)

    msg = tool.invoke(
        {
            "name": "search_jobs",
            "args": {
                "country": "us",
                "what": "Data Analyst",
                "where": "Bangalore",
                "page": 0,
                "results_per_page": 200,
                "max_days_old": 30,
            },
            "id": "call_1",
            "type": "tool_call",
        }
    )
    assert provider.calls[0]["country"] == "in"
    assert provider.calls[0]["page"] == 1
    assert provider.calls[0]["results_per_page"] == 50
    assert any("Coerced search_jobs country" in n for n in ctx.run_notes)
    assert "50 results (of 60 total)" in msg.content
    assert "50 new after dedupe" in msg.content
    assert "live calls remaining: 17/17" in msg.content
    assert "replayed from cache" in msg.content
    assert len(msg.artifact) == 50

    # Uncapped budget (cap=0) reports live calls used with (no cap)
    uncapped_budget = AdzunaCallBudget(tmp_path / "uncapped", cap=0)
    ctx_uncapped = ToolRuntimeContext(
        expected_country="in",
        max_api_calls=4,
        call_budget=uncapped_budget,
    )
    tool_uncapped = make_search_jobs_tool(provider, ctx_uncapped)
    m_unc = tool_uncapped.invoke(
        {
            "name": "search_jobs",
            "args": {"country": "in", "what": "Data Analyst", "where": "Bangalore"},
            "id": "call_uncapped",
            "type": "tool_call",
        }
    )
    assert "live calls used: 0 (no cap)" in m_unc.content

    # Approximate replay sets used_approximate_replay + propagates note and CLI warning
    import cli

    from scout.agent.nodes.execute_tool_calls import (
        APPROXIMATE_REPLAY_NOTE,
        make_execute_tool_calls_node,
    )
    from scout.config import Settings
    from scout.infra.jobs.base import SearchResult

    class _ApproxProvider:
        def search(self, **kwargs: object) -> SearchResult:
            return SearchResult(
                count=10,
                postings=postings[:3],
                replayed_from_cache=True,
                approximate_cache_match=True,
            )

    from langchain_core.messages import AIMessage

    exec_node = make_execute_tool_calls_node(_ApproxProvider(), Settings(_env_file=None))
    exec_out = exec_node(
        {
            "request": HiringRequest(role="Data Analyst", location="Austin", country_code="us"),
            "plan": SearchPlan(title_variants=["Data Analyst"], location_query="Austin"),
            "fetch_ai_message": AIMessage(
                content="",
                tool_calls=[
                    {
                        "name": "search_jobs",
                        "args": {"country": "us", "what": "Data Analyst", "where": "Austin"},
                        "id": "approx1",
                        "type": "tool_call",
                    }
                ],
            ),
        }
    )
    assert APPROXIMATE_REPLAY_NOTE in exec_out["run_notes"]
    cli._print_node_progress("execute_tool_calls", exec_out)


def test_search_jobs_tool_budget_and_error_handling() -> None:
    postings = generate_synthetic_postings(total=5, relevant_count=5)
    provider = SyntheticJobsProvider(
        postings,
        error_on_calls={
            1: ProviderRateLimited("rate limited", retry_after=15),
            2: ProviderError("upstream 500"),
        },
    )
    ctx = ToolRuntimeContext(expected_country="in", max_api_calls=2)
    tool = make_search_jobs_tool(provider, ctx)

    m1 = tool.invoke(
        {
            "name": "search_jobs",
            "args": {"country": "in", "what": "Data Analyst", "where": "Bangalore"},
            "id": "c1",
            "type": "tool_call",
        }
    )
    e1 = json.loads(m1.content)
    assert e1["error"] == "rate_limited"
    assert e1["retry_after"] == 15
    assert m1.artifact == []

    m2 = tool.invoke(
        {
            "name": "search_jobs",
            "args": {"country": "in", "what": "Data Analyst", "where": "Bangalore"},
            "id": "c2",
            "type": "tool_call",
        }
    )
    e2 = json.loads(m2.content)
    assert e2["error"] == "provider_error"
    assert m2.artifact == []

    # Third call hits budget limit without invoking provider
    m3 = tool.invoke(
        {
            "name": "search_jobs",
            "args": {"country": "in", "what": "Data Analyst", "where": "Bangalore"},
            "id": "c3",
            "type": "tool_call",
        }
    )
    e3 = json.loads(m3.content)
    assert e3["error"] == "budget_exhausted"
    assert m3.artifact == []
    assert len(provider.calls) == 2


def test_assess_token_matching_and_plural_stripping() -> None:
    assert tokenize_title("Senior Data Analysts (SQL)") == {"senior", "data", "analyst", "sql"}
    postings = [
        Posting(id="1", title="Senior Data Analysts - Bangalore"),
        Posting(id="2", title="Business Intelligence Analyst"),
        Posting(id="3", title="Office Manager"),
    ]
    assert count_prefilter_relevant(postings, ["Data Analyst", "BI Analyst"]) == 1
    assert count_prefilter_relevant(postings, ["Data Analyst", "Intelligence Analyst"]) == 2


def test_broaden_two_rung_ladder() -> None:
    req = HiringRequest(role="Senior Data Analyst", location="Austin, Texas", country_code="us")
    plan = SearchPlan(
        title_variants=["Senior Data Analyst"],
        location_query="Austin, Texas",
        max_days_old=30,
        target_postings=150,
    )
    step1 = broaden({"request": req, "plan": plan, "fetch_attempts": 0})
    assert step1["fetch_attempts"] == 1
    assert step1["plan"].max_days_old == 90

    step2 = broaden({"request": req, "plan": step1["plan"], "fetch_attempts": 1})
    assert step2["fetch_attempts"] == 2
    assert step2["plan"].title_variants == ["Data Analyst"]
    assert step2["plan"].location_query == "Texas"
    assert step2["plan"].what_or == "data analyst"
    assert step2["plan"].distance == 50


def test_adzuna_provider_retries_on_500_timeout_and_fails_on_invalid_json() -> None:
    sample = json.loads(Path("tests/fixtures/adzuna_in_sample.json").read_text(encoding="utf-8"))
    provider = AdzunaProvider(
        app_id="id",
        app_key="key",
        mode="live",
        retries=2,
    )

    with respx.mock() as mock:
        route = mock.get("https://api.adzuna.com/v1/api/jobs/in/search/1").mock(
            side_effect=[
                httpx.ReadTimeout("timed out"),
                httpx.Response(502),
                httpx.Response(200, json=sample),
            ]
        )
        res = provider.search(country="in", what="Data Analyst", where="Bangalore")
        assert route.call_count == 3
        assert len(res.postings) == 6

    with respx.mock() as mock:
        mock.get("https://api.adzuna.com/v1/api/jobs/in/search/1").mock(
            return_value=httpx.Response(200, content=b"not-json")
        )
        with pytest.raises(ProviderError, match="invalid JSON"):
            provider.search(country="in", what="Data Analyst", where="Bangalore")

    with respx.mock() as mock:
        mock.get("https://api.adzuna.com/v1/api/jobs/in/search/1").mock(
            return_value=httpx.Response(429)
        )
        with pytest.raises(ProviderRateLimited) as exc_info:
            provider.search(country="in", what="Data Analyst", where="Bangalore")
        assert exc_info.value.retry_after is None


def test_replay_fallback_serves_each_cached_page_at_most_once(tmp_path: Path) -> None:
    cache = AdzunaDiskCache(tmp_path)
    p1_params = {
        "country": "in",
        "what": "Data Analyst",
        "where": "Bangalore",
        "page": 1,
        "results_per_page": 50,
    }
    p2_params = {
        "country": "in",
        "what": "Business Data Analyst",
        "where": "Bangalore",
        "page": 1,
        "results_per_page": 50,
    }
    cache.save(
        p1_params,
        {"count": 2, "results": [{"id": "A1", "title": "Data Analyst"}]},
    )
    cache.save(
        p2_params,
        {"count": 2, "results": [{"id": "B1", "title": "Business Data Analyst"}]},
    )

    provider = AdzunaProvider(
        app_id="",
        app_key="",
        mode="replay",
        disk_cache=cache,
    )
    ctx = ToolRuntimeContext(expected_country="in", max_api_calls=4)
    tool = make_search_jobs_tool(provider, ctx)

    # Call 1 misses exact cache (max_days_old=30) -> prefers matching `what`
    m1 = tool.invoke(
        {
            "name": "search_jobs",
            "args": {
                "country": "in",
                "what": "Business Data Analyst",
                "where": "Bangalore",
                "page": 1,
                "max_days_old": 30,
            },
            "id": "r1",
            "type": "tool_call",
        }
    )
    # Call 2 misses exact cache and `what` -> must get the OTHER unserved file, never B1 again
    m2 = tool.invoke(
        {
            "name": "search_jobs",
            "args": {
                "country": "in",
                "what": "Junior Data Analyst",
                "where": "Bangalore",
                "page": 1,
                "max_days_old": 30,
            },
            "id": "r2",
            "type": "tool_call",
        }
    )
    # Third miss has no unserved pages left -> structured error string, empty artifact
    m3 = tool.invoke(
        {
            "name": "search_jobs",
            "args": {
                "country": "in",
                "what": "Analytics Engineer",
                "where": "Bangalore",
                "page": 1,
                "max_days_old": 30,
            },
            "id": "r3",
            "type": "tool_call",
        }
    )

    ids_1 = {item["id"] for item in m1.artifact}
    ids_2 = {item["id"] for item in m2.artifact}
    assert ids_1 == {"B1"}  # preferred matching `what`
    assert ids_2 == {"A1"}  # second call got distinct unserved file, never B1 twice
    assert json.loads(m3.content)["error"] == "provider_error"
    assert m3.artifact == []
