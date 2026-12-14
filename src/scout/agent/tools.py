"""LangChain @tool definitions for job retrieval with budget and arg validation."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

from langchain_core.tools import tool

from scout.agent.state import merge_dedupe
from scout.domain.formatting import scrub_sensitive_text
from scout.domain.schemas import Posting
from scout.infra.jobs.base import JobsProvider, ProviderError, ProviderRateLimited
from scout.infra.jobs.cache import AdzunaCallBudget


@dataclass
class ToolRuntimeContext:
    """Mutable per-run tool execution context injected into search_jobs."""

    expected_country: str | None = None
    max_api_calls: int = 4
    api_calls_used: int = 0
    seen_postings: list[Posting] = field(default_factory=list)
    call_budget: AdzunaCallBudget | None = None
    what_or: str | None = None
    distance: int | None = None
    run_notes: list[str] = field(default_factory=list)
    total_matches_by_query: dict[str, int] = field(default_factory=dict)
    used_approximate_replay: bool = False


def make_search_jobs_tool(provider: JobsProvider, context: ToolRuntimeContext):
    """Build the `search_jobs` tool bound to an injected JobsProvider and context."""

    @tool(response_format="content_and_artifact")
    def search_jobs(
        country: str,
        what: str,
        where: str,
        page: int = 1,
        results_per_page: int = 50,
        max_days_old: int | None = None,
    ) -> tuple[str, list[dict[str, Any]]]:
        """Search real job postings. Returns a short summary for the model and postings artifact."""
        effective_country = country.strip().lower()
        if context.expected_country:
            expected = context.expected_country.strip().lower()
            if effective_country != expected:
                context.run_notes.append(
                    f"Coerced search_jobs country from {country!r} to {expected!r} "
                    "to match request.country_code."
                )
                effective_country = expected

        clamped_page = max(1, int(page))
        clamped_rpp = min(max(1, int(results_per_page)), 50)
        clamped_days = max(1, int(max_days_old)) if max_days_old is not None else None

        if context.api_calls_used >= context.max_api_calls:
            payload = {
                "error": "budget_exhausted",
                "message": (
                    f"Run API call budget exhausted "
                    f"({context.api_calls_used}/{context.max_api_calls})."
                ),
            }
            return json.dumps(payload), []

        context.api_calls_used += 1
        try:
            result = provider.search(
                country=effective_country,
                what=what.strip(),
                where=where.strip(),
                page=clamped_page,
                results_per_page=clamped_rpp,
                max_days_old=clamped_days,
                what_or=context.what_or,
                distance=context.distance,
            )
        except ProviderRateLimited as exc:
            return (
                json.dumps(
                    {
                        "error": "rate_limited",
                        "retry_after": exc.retry_after,
                        "message": scrub_sensitive_text(str(exc)),
                    }
                ),
                [],
            )
        except ProviderError as exc:
            return (
                json.dumps(
                    {
                        "error": "provider_error",
                        "message": scrub_sensitive_text(str(exc)),
                    }
                ),
                [],
            )
        except Exception as exc:  # pragma: no cover - defensive tool safety net
            return (
                json.dumps(
                    {
                        "error": "unexpected_error",
                        "message": scrub_sensitive_text(f"{type(exc).__name__}: {exc}"),
                    }
                ),
                [],
            )

        before_count = len(context.seen_postings)
        merged = merge_dedupe(context.seen_postings, result.postings)
        new_after_dedupe = len(merged) - before_count
        context.seen_postings = merged
        query_label = what.strip()
        prev_count = context.total_matches_by_query.get(query_label, 0)
        context.total_matches_by_query[query_label] = max(prev_count, int(result.count))

        parts = [
            f"page {clamped_page} (what={what.strip()!r}): {len(result.postings)} results "
            f"(of {result.count} total), {new_after_dedupe} new after dedupe"
        ]
        if context.call_budget is not None:
            remaining = context.call_budget.remaining()
            if remaining is None:
                parts.append(f"live calls used: {context.call_budget.used()} (no cap)")
            else:
                parts.append(f"live calls remaining: {remaining}/{context.call_budget.cap}")
        if result.approximate_cache_match:
            context.used_approximate_replay = True
            parts.append("replayed from cache (approximate match)")
        elif result.replayed_from_cache:
            parts.append("replayed from cache")

        summary = "; ".join(parts)
        artifacts = [posting.model_dump(mode="json") for posting in result.postings]
        return summary, artifacts

    return search_jobs
