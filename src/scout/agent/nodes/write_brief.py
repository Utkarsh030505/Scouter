"""Brief-generation node: structured LLM draft, validation, grounding check, and fallback."""
from __future__ import annotations

import math
import re
from typing import Any

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage

from scout.agent.prompts import build_write_brief_messages
from scout.agent.state import ScoutState
from scout.config import Settings
from scout.domain.schemas import (
    BriefDraft,
    EvidencePosting,
    HiringOutlook,
    HiringRequest,
    Insight,
    MarketBrief,
    MarketStats,
    MetricKey,
    Posting,
    Recommendations,
    RunNotes,
    SalaryBand,
)
from scout.infra.llm_gateway import BudgetExceeded, LLMOutputError, LLMUnavailable
from scout.render import render_brief_markdown

_SCALE_FACTORS = {
    "k": 1_000.0,
    "m": 1_000_000.0,
    "lakh": 100_000.0,
    "lakhs": 100_000.0,
    "lac": 100_000.0,
    "l": 100_000.0,
    "crore": 10_000_000.0,
    "crores": 10_000_000.0,
    "cr": 10_000_000.0,
}
_P_PERCENTILE_RE = re.compile(r"\b[Pp](?:25|50|75)\b")
_NUMBER_TOKEN_RE = re.compile(
    r"(?<![A-Za-z0-9_])"
    r"(\d[\d,]*(?:\.\d+)?)"
    r"\s*(%|k|m|lakhs?|lac|crores?|cr|l(?=\b))?"
    r"(?![A-Za-z0-9_])",
    re.I,
)


def round_salary(value: float) -> float:
    """Round annual pay figures sensibly for brief presentation."""
    if value >= 10_000:
        return float(round(value, -3))
    if value >= 1_000:
        return float(round(value, -2))
    return float(round(value))


def _allowed_numeric_values(
    stats: MarketStats, *, fetched_count: int, unique_count: int
) -> set[float]:
    d = stats.demand
    s = stats.salary
    values: set[float] = {
        float(d.relevant_count),
        float(d.total_analysed),
        float(fetched_count),
        float(unique_count),
        float(stats.unanalysed_count),
        float(stats.failed_batches),
        float(s.n_disclosed),
        float(s.predicted_excluded),
        float(s.outliers_dropped),
        float(s.floor_dropped),
        float(s.tukey_dropped),
        7.0,
        30.0,
        500.0,
    }
    for cnt in d.total_matches_by_query.values():
        values.add(float(cnt))
    for emp in d.top_employers:
        values.add(float(emp.count))
    for title in d.top_titles:
        values.add(float(title.count))
    if d.median_age_days is not None:
        values.update({d.median_age_days, float(round(d.median_age_days))})
    for prop in (d.share_last_7_days, d.share_last_30_days, s.disclosure_share):
        pct = prop * 100.0
        values.update({prop, pct, round(pct, 1), float(round(pct))})
    for val in (s.median, s.p25, s.p75):
        if val is not None:
            rounded = round_salary(val)
            values.update({val, rounded, float(round(val))})
    for sk in stats.top_skills:
        pct = sk.share * 100.0
        values.update({float(sk.n_postings), sk.share, pct, round(pct, 1), float(round(pct))})
    for count in stats.postings_behind.values():
        values.add(float(count))
    return values


def _matches_allowed(candidate: float, allowed: set[float]) -> bool:
    for ref in allowed:
        if ref == 0 and candidate == 0:
            return True
        tol = max(1.0, abs(ref) * 0.02) if abs(ref) >= 100 else 0.6
        if math.isclose(candidate, ref, abs_tol=tol):
            return True
    return False


def check_numeric_grounding(
    draft: BriefDraft,
    stats: MarketStats,
    *,
    fetched_count: int,
    unique_count: int,
) -> list[str]:
    """Warn (never fail) if numbers in prose do not match computed stats."""
    allowed = _allowed_numeric_values(
        stats, fetched_count=fetched_count, unique_count=unique_count
    )
    texts = [draft.summary, draft.outlook_reason, *(i.statement for i in draft.insights)]
    warnings: list[str] = []
    seen_warned: set[str] = set()

    for text in texts:
        cleaned = _P_PERCENTILE_RE.sub(" ", text)
        for match in _NUMBER_TOKEN_RE.finditer(cleaned):
            raw_num = match.group(1)
            suffix = (match.group(2) or "").lower()
            raw_token = match.group(0).strip()
            try:
                base_val = float(raw_num.replace(",", ""))
            except ValueError:
                continue
            scale = _SCALE_FACTORS.get(suffix, 1.0)
            scaled_val = base_val * scale
            if _matches_allowed(scaled_val, allowed) or (
                scale != 1.0 and _matches_allowed(base_val, allowed)
            ):
                continue
            if raw_token not in seen_warned:
                seen_warned.add(raw_token)
                warnings.append(
                    f"Grounding warning: number {raw_token!r} in brief prose "
                    "was not found in computed MarketStats."
                )
    return warnings


def _allowed_metric_keys(stats: MarketStats) -> list[MetricKey]:
    keys: list[MetricKey] = ["volume", "recency", "employers", "pay_disclosure"]
    if not stats.salary.insufficient_pay_data:
        keys.append("salary_range")
    if stats.top_skills:
        keys.append("skills_top")
    return keys


def _validate_draft(
    draft: BriefDraft,
    *,
    allowed_keys: set[MetricKey],
    allowed_titles: list[str],
) -> str:
    """Validate metric keys and suggested title against computed stats; return canonical title."""
    for ins in draft.insights:
        if ins.metric_key not in allowed_keys:
            raise ValueError(
                f"Insight metric_key {ins.metric_key!r} is not valid for available stats "
                f"{sorted(allowed_keys)}."
            )
    if allowed_titles:
        title_map = {t.lower(): t for t in allowed_titles}
        picked = draft.suggested_title.strip().lower()
        if picked not in title_map:
            raise ValueError(
                f"suggested_title {draft.suggested_title!r} must be chosen from "
                f"top_titles {allowed_titles}."
            )
        return title_map[picked]
    return draft.suggested_title.strip()


def _build_fallback_brief_draft(
    request: HiringRequest,
    stats: MarketStats,
    *,
    allowed_titles: list[str],
) -> BriefDraft:
    from scout.domain.schemas import InsightDraft

    d = stats.demand
    s = stats.salary
    title = allowed_titles[0] if allowed_titles else request.role

    if s.insufficient_pay_data:
        pay_sentence = (
            f"Salary disclosure is limited ({s.n_disclosed} of {d.relevant_count} relevant "
            f"postings, {s.disclosure_share:.0%}), so no reliable pay band can be reported."
        )
    else:
        pay_sentence = (
            f"Employer-disclosed annual pay ({s.n_disclosed} postings, "
            f"{s.disclosure_share:.0%}) centres on {s.currency} {round_salary(s.median or 0):,.0f} "
            f"(P25 {round_salary(s.p25 or 0):,.0f} to P75 {round_salary(s.p75 or 0):,.0f})."
        )

    lead_skills = ", ".join(sk.skill for sk in stats.top_skills[:3]) or "none extracted"
    summary = (
        f"Analysis of {d.relevant_count} relevant postings out of {d.total_analysed} "
        f"reviewed for {request.role} in {request.location} shows {d.share_last_30_days:.0%} "
        f"posted within 30 days. {pay_sentence} Top observed snippet skills include {lead_skills}."
    )

    insights = [
        InsightDraft(
            metric_key="volume",
            statement=(
                f"{d.relevant_count} relevant postings were verified out of "
                f"{d.total_analysed} analysed postings."
            ),
        ),
        InsightDraft(
            metric_key="recency",
            statement=(
                f"{d.share_last_7_days:.0%} of dated postings appeared in the last 7 days "
                f"and {d.share_last_30_days:.0%} within 30 days."
            ),
        ),
        InsightDraft(
            metric_key="pay_disclosure",
            statement=(
                f"Pay was disclosed by employers in {s.n_disclosed} relevant postings "
                f"({s.disclosure_share:.0%})."
            ),
        ),
    ]
    if not s.insufficient_pay_data:
        insights.append(
            InsightDraft(
                metric_key="salary_range",
                statement=(
                    f"Disclosed annual median pay is {s.currency} "
                    f"{round_salary(s.median or 0):,.0f}."
                ),
            )
        )
    if stats.top_skills:
        top_sk = stats.top_skills[0]
        insights.append(
            InsightDraft(
                metric_key="skills_top",
                statement=(
                    f"{top_sk.skill} appears in {top_sk.n_postings} relevant postings "
                    f"({top_sk.share:.0%})."
                ),
            )
        )

    rating = "Competitive" if d.share_last_30_days >= 0.5 else "Favourable"
    if d.relevant_count < 10:
        rating = "Hard to fill"
    reason = (
        f"{d.relevant_count} relevant postings with {d.share_last_30_days:.0%} posted "
        "in the last 30 days."
    )
    return BriefDraft(
        summary=summary,
        insights=insights,
        suggested_title=title,
        outlook=rating,
        outlook_reason=reason,
    )


def _build_evidence_appendix(
    evidence: dict[MetricKey, list[str]], postings: list[Posting]
) -> list[EvidencePosting]:
    by_id = {p.id: p for p in postings}
    seen: set[str] = set()
    appendix: list[EvidencePosting] = []
    for ids in evidence.values():
        for pid in ids:
            if pid in seen:
                continue
            posting = by_id.get(pid)
            if posting is None:
                continue
            seen.add(pid)
            appendix.append(
                EvidencePosting(
                    id=posting.id,
                    title=posting.title,
                    company=posting.company,
                    url=posting.url,
                )
            )
    return appendix


def make_write_brief_node(llm_gateway: Any, settings: Settings):
    """Return the write_brief node assembling MarketBrief from MarketStats + LLM draft."""

    def write_brief(state: ScoutState) -> dict[str, Any]:
        request = state["request"]
        stats: MarketStats = state["stats"]
        postings = list(state.get("postings", []))
        fetched_count = int(state.get("raw_fetched_count", len(postings)))
        unique_count = len(postings)
        allowed_keys = _allowed_metric_keys(stats)
        allowed_key_set = set(allowed_keys)
        allowed_titles = [t.title for t in stats.demand.top_titles]

        messages: list[BaseMessage] = list(
            build_write_brief_messages(
                request,
                stats,
                allowed_metric_keys=allowed_keys,
                allowed_titles=allowed_titles,
            )
        )

        status: str = "degraded" if stats.failed_batches > 0 else "ok"
        degradations: list[str] = []
        if stats.failed_batches > 0:
            degradations.append(
                f"{stats.failed_batches} analysis batch(es) failed "
                f"({stats.unanalysed_count} posting(s) unanalysed)."
            )

        draft: BriefDraft | None = None
        canonical_title: str | None = None
        max_semantic_repairs = 2

        try:
            for attempt in range(max_semantic_repairs + 1):
                candidate = llm_gateway.structured(
                    BriefDraft,
                    messages,
                    thinking=settings.thinking_write_brief,
                )
                try:
                    canonical_title = _validate_draft(
                        candidate,
                        allowed_keys=allowed_key_set,
                        allowed_titles=allowed_titles,
                    )
                    draft = candidate
                    break
                except ValueError as val_err:
                    if attempt >= max_semantic_repairs:
                        raise LLMOutputError(str(val_err)) from val_err
                    messages.append(AIMessage(content=candidate.model_dump_json()))
                    messages.append(
                        HumanMessage(
                            content=(
                                f"Validation error: {val_err} Fix the fields and return "
                                "valid JSON matching the allowed metric_keys and top_titles."
                            )
                        )
                    )
        except (BudgetExceeded, LLMOutputError, LLMUnavailable) as exc:
            status = "degraded"
            degradations.append(f"Used deterministic fallback brief: {exc}")
            draft = _build_fallback_brief_draft(
                request, stats, allowed_titles=allowed_titles
            )
            canonical_title = draft.suggested_title

        assert draft is not None
        assert canonical_title is not None

        grounding_warnings = check_numeric_grounding(
            draft,
            stats,
            fetched_count=fetched_count,
            unique_count=unique_count,
        )
        degradations.extend(grounding_warnings)

        insights = [
            Insight(
                statement=ins.statement,
                metric_key=ins.metric_key,
                confidence=stats.confidence_by_metric[ins.metric_key],
                postings_behind=stats.postings_behind[ins.metric_key],
            )
            for ins in draft.insights
        ]

        salary_band: SalaryBand | None = None
        if not stats.salary.insufficient_pay_data:
            s = stats.salary
            salary_band = SalaryBand(
                currency=s.currency,
                p25=round_salary(s.p25 or 0.0),
                median=round_salary(s.median or 0.0),
                p75=round_salary(s.p75 or 0.0),
            )

        lead_skills = [sk.skill for sk in stats.top_skills[:5]]
        run_notes_list = list(state.get("run_notes", []))
        run_notes_list.extend(degradations)

        run_notes = RunNotes(
            qa_history=list(state.get("qa_history", [])),
            postings_fetched=fetched_count,
            postings_unique=unique_count,
            postings_analysed=stats.demand.total_analysed,
            postings_relevant=stats.demand.relevant_count,
            unanalysed_count=stats.unanalysed_count,
            failed_batches=stats.failed_batches,
            fetch_attempts=int(state.get("fetch_attempts", 0)),
            total_matches_by_query=dict(stats.demand.total_matches_by_query),
            predicted_salaries_excluded=stats.salary.predicted_excluded,
            outliers_dropped=stats.salary.outliers_dropped,
            assumptions=list(state.get("assumptions", [])),
            degradations=degradations,
            fetch_errors=list(state.get("fetch_errors", [])),
            notes=run_notes_list,
        )

        brief = MarketBrief(
            role=request.role,
            location=request.location,
            country_code=request.country_code,
            status=status,  # type: ignore[arg-type]
            summary=draft.summary,
            insights=insights,
            recommendations=Recommendations(
                suggested_title=canonical_title,
                salary_band=salary_band,
                lead_skills=lead_skills,
            ),
            hiring_outlook=HiringOutlook(
                rating=draft.outlook,
                reason=draft.outlook_reason,
            ),
            stats=stats,
            run_notes=run_notes,
            evidence=dict(stats.evidence),
            evidence_appendix=_build_evidence_appendix(stats.evidence, postings),
        )
        markdown = render_brief_markdown(brief)
        return {
            "status": status,
            "brief": brief,
            "brief_markdown": markdown,
            "run_notes": degradations,
        }

    return write_brief
