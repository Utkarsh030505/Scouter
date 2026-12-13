"""Compute-stats node: joins batch results and runs deterministic domain analytics."""

from __future__ import annotations

from typing import Any

from scout.agent.state import ScoutState
from scout.config import COUNTRY_CURRENCY, Settings
from scout.domain.analytics.confidence import compute_confidence
from scout.domain.analytics.demand import compute_demand_stats
from scout.domain.analytics.salary import compute_salary_stats
from scout.domain.analytics.skills import compute_skill_stats
from scout.domain.schemas import (
    BatchAnalysis,
    ConfidenceLevel,
    MarketStats,
    MetricKey,
    Posting,
)


def make_compute_stats_node(settings: Settings):
    """Return the compute_stats node driven purely by deterministic domain analytics."""

    def compute_stats(state: ScoutState) -> dict[str, Any]:
        request = state["request"]
        batches: list[list[Posting]] = list(state.get("batches", []))
        batch_results: list[BatchAnalysis] = sorted(
            state.get("batch_results", []), key=lambda b: b.batch_id
        )
        all_unique_postings = list(state.get("postings", []))
        total_matches_by_query = dict(state.get("total_matches_by_query", {}))

        by_batch_id: dict[int, BatchAnalysis] = {b.batch_id: b for b in batch_results}

        relevant_postings: list[Posting] = []
        seen_relevant_ids: set[str] = set()
        raw_skills_by_id: dict[str, list[str]] = {}
        total_batched = 0
        unanalysed_count = 0
        failed_batches = 0

        for batch_id, batch in enumerate(batches):
            total_batched += len(batch)
            ref_to_posting = {f"P{idx + 1}": p for idx, p in enumerate(batch)}
            analysis = by_batch_id.get(batch_id)
            if analysis is None:
                failed_batches += 1
                unanalysed_count += len(batch)
                continue
            if analysis.failed:
                failed_batches += 1
            unanalysed_count += len(analysis.unanalysed_refs)
            for item in analysis.items:
                posting = ref_to_posting.get(item.ref)
                if posting is None:
                    continue
                if item.relevant and posting.id not in seen_relevant_ids:
                    seen_relevant_ids.add(posting.id)
                    relevant_postings.append(posting)
                    raw_skills_by_id[posting.id] = list(item.skills)

        country_code = (request.country_code or "").lower()
        local_currency = COUNTRY_CURRENCY.get(country_code, "USD")
        floor = settings.salary_plausibility_floors.get(local_currency, 10_000.0)

        plan = state.get("plan")
        days_window = plan.max_days_old if plan is not None else 30
        matches_label = (
            f"keyword matches in the last {days_window} days, upper bound, do not add them together"
            if days_window
            else "keyword matches, upper bound, do not add them together"
        )

        demand_stats, demand_ev = compute_demand_stats(
            relevant_postings,
            total_analysed=total_batched,
            total_matches_by_query=total_matches_by_query,
            total_matches_label=matches_label,
            search_window_days=days_window or 30,
        )
        salary_stats, salary_ev, salary_consistent = compute_salary_stats(
            relevant_postings,
            currency=local_currency,
            plausibility_floor=floor,
            min_disclosed=settings.min_disclosed_salaries,
            consistency_max_spread=settings.salary_consistency_max_spread,
        )
        observed_variants: dict[str, set[str]] = {}
        skill_posting_ids: dict[str, list[str]] = {}
        singleton_count_out: list[int] = [0]
        top_skills, skills_ev = compute_skill_stats(
            relevant_postings,
            raw_skills_by_id,
            min_postings=2,
            observed_variants=observed_variants,
            skill_posting_ids=skill_posting_ids,
            singleton_count_out=singleton_count_out,
        )
        singleton_skills_count = singleton_count_out[0] if singleton_count_out else 0

        low_b = settings.confidence_low_below
        high_m = settings.confidence_high_min
        n_relevant = demand_stats.relevant_count
        # Use uncapped dated_count so recency sample size reflects all relevant dated postings,
        # never the 50-ID evidence cap.
        n_dated = (
            demand_stats.dated_count
            if demand_stats.dated_count is not None and demand_stats.dated_count > 0
            else n_relevant
        )

        # n_behind definitions:
        # - volume & employers: relevant postings
        # - recency, pay_disclosure: full dated/relevant sample size (not capped at 50)
        # - salary_range: disclosed postings
        # - skills_top: refined per skills_named in write_brief (fallback: base)
        postings_behind: dict[MetricKey, int] = {
            "volume": n_relevant,
            "recency": n_dated,
            "employers": n_relevant,
            "pay_disclosure": n_relevant,
            "salary_range": salary_stats.n_disclosed,
            "skills_top": n_relevant,
        }
        confidence_by_metric: dict[MetricKey, ConfidenceLevel] = {
            "volume": compute_confidence(
                postings_behind["volume"], low_below=low_b, high_min=high_m
            ),
            "recency": compute_confidence(
                postings_behind["recency"], low_below=low_b, high_min=high_m
            ),
            "employers": compute_confidence(
                postings_behind["employers"], low_below=low_b, high_min=high_m
            ),
            "pay_disclosure": compute_confidence(
                postings_behind["pay_disclosure"], low_below=low_b, high_min=high_m
            ),
            "salary_range": compute_confidence(
                postings_behind["salary_range"],
                consistent=salary_consistent,
                low_below=low_b,
                high_min=high_m,
            ),
            # Skills come from ~500-char snippets only, so cap confidence at Medium.
            "skills_top": compute_confidence(
                postings_behind["skills_top"],
                cap="Medium",
                low_below=low_b,
                high_min=high_m,
            ),
        }

        # Default skills_top evidence targets repeated top skills (lead skills preferred)
        lead_ids: list[str] = []
        seen_lead_ids: set[str] = set()
        seed_skills = [
            sk.skill for sk in top_skills if sk.n_postings >= settings.lead_skill_min_postings
        ][:5] or [sk.skill for sk in top_skills[:5]]
        for name in seed_skills:
            for pid in skill_posting_ids.get(name, []):
                if pid not in seen_lead_ids:
                    seen_lead_ids.add(pid)
                    lead_ids.append(pid)

        evidence: dict[MetricKey, list[str]] = {
            "volume": demand_ev["volume"][:50],
            "recency": demand_ev["recency"][:50],
            "employers": demand_ev["employers"][:50],
            "pay_disclosure": salary_ev[:50],
            "salary_range": salary_ev[:50],
            "skills_top": (lead_ids or skills_ev)[:50],
        }

        stats = MarketStats(
            demand=demand_stats,
            salary=salary_stats,
            top_skills=top_skills,
            singleton_skills_count=singleton_skills_count,
            confidence_by_metric=confidence_by_metric,
            postings_behind=postings_behind,
            evidence=evidence,
            unanalysed_count=unanalysed_count,
            failed_batches=failed_batches,
        )

        run_notes = [
            f"Postings analysed: {n_relevant} relevant of "
            f"{total_batched} batched ({len(all_unique_postings)} unique fetched; "
            f"unanalysed={unanalysed_count}).",
            f"Predicted salaries excluded from pay statistics: {salary_stats.predicted_excluded}.",
            f"Salary outliers dropped: {salary_stats.outliers_dropped} "
            f"(below_floor={salary_stats.floor_dropped}, "
            f"tukey_3x_iqr={salary_stats.tukey_dropped}).",
        ]
        if total_matches_by_query:
            run_notes.append(
                "Adzuna total match counts are source-reported keyword totals and cannot be "
                "traced to individual postings."
            )
        if failed_batches > 0:
            run_notes.append(
                f"Failed analysis batches: {failed_batches} "
                f"({unanalysed_count} posting(s) marked unanalysed)."
            )
        merged_examples = [
            f"{sk.skill} <- {sorted(observed_variants.get(sk.skill, set()))}"
            for sk in top_skills
            if len(observed_variants.get(sk.skill, set())) > 1
        ][:5]
        if merged_examples:
            run_notes.append(f"Merged skill variants: {'; '.join(merged_examples)}.")

        new_assumptions: list[str] = []
        existing_assumptions = set(state.get("assumptions", []))
        if request.currency and request.currency.strip().upper() != local_currency:
            currency_note = (
                f"Requested currency {request.currency.upper()} differs from local "
                f"{local_currency}; reporting annual {local_currency} without FX conversion."
            )
            run_notes.append(currency_note)
            if currency_note not in existing_assumptions:
                new_assumptions.append(currency_note)

        update: dict[str, Any] = {"stats": stats, "run_notes": run_notes}
        if new_assumptions:
            update["assumptions"] = new_assumptions
        return update

    return compute_stats
