"""Brief-generation node: structured LLM draft, validation, grounding check, and fallback."""
from __future__ import annotations

import math
import re
from typing import Any

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage

from scout.agent.prompts import build_write_brief_messages
from scout.agent.state import ScoutState
from scout.config import Settings
from scout.domain.analytics.confidence import compute_confidence
from scout.domain.analytics.skills import canonicalize_skill, collect_skill_posting_ids
from scout.domain.formatting import (
    clean_query_matches,
    format_days,
    format_percent,
    format_salary,
    format_salary_band,
    is_tautological_30d,
    round_salary,
    sanitize_url,
)
from scout.domain.schemas import (
    BriefDraft,
    EvidencePosting,
    HiringOutlook,
    HiringRequest,
    Insight,
    InsightDraft,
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
_TIME_WINDOW_RE = re.compile(
    r"\b(?:(?:in|over|within)\s+(?:the\s+)?)?(?:last|past|within)\s+\d+\s+days?\b"
    r"|\b\d+-day\b"
    r"|\b\d+-char(?:acter)?s?\b"
    r"|\btop\s+\d+\b",
    re.I,
)
_URL_RE = re.compile(r"https?://\S+")
_LAKH_SPAN_RE = re.compile(
    r"\b\d+(?:\.\d+)?(?:\s*(?:-|–|to)\s*₹?\s*\d+(?:\.\d+)?)?\s*(?:lakhs?|lac|crores?)\b",
    re.I,
)
_NUMBER_TOKEN_RE = re.compile(
    r"(?<![A-Za-z0-9_])"
    r"(\d[\d,]*(?:\.\d+)?)"
    r"\s*(%|k|m|lakhs?|lac|crores?|cr|l(?=\b))?"
    r"(?![A-Za-z0-9_])",
    re.I,
)


def _allowed_numeric_values(
    stats: MarketStats,
    *,
    fetched_count: int,
    unique_count: int,
    lead_skill_min_postings: int = 3,
) -> set[float]:
    d = stats.demand
    s = stats.salary
    values: set[float] = {
        float(d.relevant_count),
        float(d.total_analysed),
        float(d.distinct_employers),
        float(stats.singleton_skills_count),
        float(lead_skill_min_postings),
        float(fetched_count),
        float(unique_count),
        float(stats.unanalysed_count),
        float(stats.failed_batches),
        float(s.n_disclosed),
        float(s.predicted_excluded),
        float(s.outliers_dropped),
        float(s.floor_dropped),
        float(s.tukey_dropped),
        2.0,
        3.0,
        7.0,
        30.0,
        500.0,
    }
    for cnt in clean_query_matches(d.total_matches_by_query).values():
        values.add(float(cnt))
    for emp in d.top_employers:
        values.add(float(emp.count))
        if d.relevant_count > 0:
            prop = emp.count / d.relevant_count
            pct = prop * 100.0
            values.update({prop, pct, round(pct, 1), float(round(pct))})
    if len(d.top_employers) >= 2:
        top2_count = d.top_employers[0].count + d.top_employers[1].count
        values.add(float(top2_count))
        if d.relevant_count > 0:
            top2_prop = top2_count / d.relevant_count
            top2_pct = top2_prop * 100.0
            values.update({top2_prop, top2_pct, round(top2_pct, 1), float(round(top2_pct))})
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
            values.update({float(val), float(rounded), float(round(val))})
            if s.currency.upper() == "INR":
                values.add(round(rounded / 100_000.0, 2))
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
    lead_skill_min_postings: int = 3,
) -> list[str]:
    """Warn (never fail) if numbers in prose do not match raw or display stats."""
    allowed = _allowed_numeric_values(
        stats,
        fetched_count=fetched_count,
        unique_count=unique_count,
        lead_skill_min_postings=lead_skill_min_postings,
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


def find_raw_decimal(text: str) -> str | None:
    """Detect forbidden unformatted decimal floats (e.g. 0.3137, 9.4, 1275000.0)."""
    stripped = _URL_RE.sub(" ", text)
    stripped = _LAKH_SPAN_RE.sub(" ", stripped)
    match = re.search(r"\b\d+\.\d+\b", stripped)
    return match.group(0) if match else None


def count_distinct_stat_signals(reason: str, *, currency: str = "INR") -> int:
    """Count distinct measured statistical signals in an outlook_reason string."""
    cleaned = _URL_RE.sub(" ", reason)
    cleaned = _P_PERCENTILE_RE.sub(" ", cleaned)
    cleaned = _TIME_WINDOW_RE.sub(" ", cleaned)
    seen_money: set[float] = set()
    seen_pct: set[float] = set()
    count_signals = 0
    code = currency.upper()

    for match in _NUMBER_TOKEN_RE.finditer(cleaned):
        raw_num = match.group(1)
        suffix = (match.group(2) or "").lower()
        try:
            base_val = float(raw_num.replace(",", ""))
        except ValueError:
            continue
        scale = _SCALE_FACTORS.get(suffix, 1.0)
        val = round(base_val * scale, 4)
        context_slice = cleaned[max(0, match.start() - 12) : match.end() + 12]
        if suffix == "%":
            if val not in seen_pct:
                seen_pct.add(val)
                count_signals += 1
        elif (
            suffix in {"lakh", "lakhs", "lac", "l", "crore", "crores", "cr"}
            or "₹" in context_slice
            or code in context_slice.upper()
            or val >= 10_000
        ):
            if val not in seen_money:
                seen_money.add(val)
                count_signals += 1
        else:
            count_signals += 1
    return count_signals


def _allowed_metric_keys(stats: MarketStats) -> list[MetricKey]:
    keys: list[MetricKey] = ["volume", "recency", "employers", "pay_disclosure"]
    if not stats.salary.insufficient_pay_data:
        keys.append("salary_range")
    if stats.top_skills:
        keys.append("skills_top")
    return keys


def _rephrase_query_matches(total_matches_by_query: dict[str, int]) -> str:
    """Rephrase query match totals concisely for prose without pasting the full caveat."""
    cleaned = clean_query_matches(total_matches_by_query)
    if not cleaned:
        return "no source-reported keyword match counts recorded"
    parts = [f"{cnt:,} keyword matches for '{query}'" for query, cnt in cleaned.items()]
    if len(parts) == 1:
        return f"Adzuna reports {parts[0]} (upper bound)"
    return "Adzuna reports " + " and ".join(parts) + " (upper bounds)"


def insight_rests_on_source_totals(ins: InsightDraft, stats: MarketStats) -> bool:
    """Deterministically detect whether an insight relies on Adzuna source-reported totals."""
    if ins.uses_source_totals:
        return True
    cleaned = clean_query_matches(stats.demand.total_matches_by_query)
    if not cleaned:
        return False
    lowered = ins.statement.lower()
    if any(
        marker in lowered
        for marker in (
            "keyword match",
            "total match",
            "source-reported",
            "upper bound",
            "adzuna report",
        )
    ):
        return True
    sample_nums = {stats.demand.relevant_count, stats.demand.total_analysed}
    for cnt in cleaned.values():
        if cnt in sample_nums:
            continue
        for token in {str(cnt), f"{cnt:,}"}:
            if re.search(rf"(?<!\d){re.escape(token)}(?!\d)", ins.statement):
                return True
    return False


def _validate_draft(
    draft: BriefDraft,
    *,
    stats: MarketStats,
    allowed_keys: set[MetricKey],
    allowed_titles: list[str],
) -> tuple[str, dict[int, list[str]]]:
    """Validate metric keys, titles, named skills, formatting, and multi-stat outlook."""
    repeated_map = {sk.skill.lower(): sk.skill for sk in stats.top_skills}
    resolved_skills_by_idx: dict[int, list[str]] = {}

    for idx, ins in enumerate(draft.insights):
        if ins.metric_key not in allowed_keys:
            raise ValueError(
                f"Insight metric_key {ins.metric_key!r} is not valid for available stats "
                f"{sorted(allowed_keys)}."
            )
        if "do not add them together" in ins.statement.lower():
            raise ValueError(
                "Rephrase keyword match numbers naturally; do not paste the Market Metrics caveat."
            )
        if any(
            phrase in ins.statement.lower()
            for phrase in ("leading the market", "lead the market", "of the market", "market share")
        ):
            raise ValueError(
                "Describe shares strictly as 'of the sampled postings', never 'of the market' "
                "or 'leading the market'."
            )
        bad_dec = find_raw_decimal(ins.statement)
        if bad_dec is not None:
            raise ValueError(
                f"Insight statement contains raw decimal {bad_dec!r}; use display strings only."
            )
        if ins.metric_key == "skills_top":
            if not repeated_map:
                raise ValueError(
                    "skills_top insight cannot be emitted when no repeated skills exist in stats."
                )
            if not ins.skills_named:
                raise ValueError(
                    "skills_top insight must populate `skills_named` from stats repeated_skills: "
                    f"{sorted(repeated_map.values())}."
                )
            canonical_named: list[str] = []
            for raw_name in ins.skills_named:
                cand = canonicalize_skill(raw_name)
                hit = repeated_map.get(cand.lower()) or repeated_map.get(raw_name.strip().lower())
                if hit is None:
                    raise ValueError(
                        f"skills_named entry {raw_name!r} is not in repeated stats skills "
                        f"{sorted(repeated_map.values())}."
                    )
                if hit not in canonical_named:
                    canonical_named.append(hit)
            resolved_skills_by_idx[idx] = canonical_named

    for label, text in (("summary", draft.summary), ("outlook_reason", draft.outlook_reason)):
        lowered = text.lower()
        if label == "summary" and "do not add them together" in lowered:
            raise ValueError(
                "Rephrase keyword match numbers in summary; do not paste the caveat string."
            )
        if any(
            phrase in lowered
            for phrase in ("leading the market", "lead the market", "of the market", "market share")
        ):
            raise ValueError(
                f"{label} must frame shares strictly as 'of the sampled postings', never "
                "'of the market' or 'leading the market'."
            )
        bad_dec = find_raw_decimal(text)
        if bad_dec is not None:
            raise ValueError(
                f"{label} contains raw decimal {bad_dec!r}; quote display strings only."
            )

    if count_distinct_stat_signals(draft.outlook_reason, currency=stats.salary.currency) < 2:
        raise ValueError(
            "outlook_reason must combine at least two distinct statistics from MarketStats "
            "(for example recency share plus distinct employers or pay disclosure share)."
        )

    if allowed_titles:
        title_map = {t.lower(): t for t in allowed_titles}
        picked = draft.suggested_title.strip().lower()
        if picked not in title_map:
            raise ValueError(
                f"suggested_title {draft.suggested_title!r} must be chosen from "
                f"top_titles {allowed_titles}."
            )
        return title_map[picked], resolved_skills_by_idx
    return draft.suggested_title.strip(), resolved_skills_by_idx


def _build_fallback_brief_draft(
    request: HiringRequest,
    stats: MarketStats,
    *,
    allowed_titles: list[str],
    lead_skill_min_postings: int = 3,
) -> BriefDraft:
    d = stats.demand
    s = stats.salary
    title = allowed_titles[0] if allowed_titles else request.role
    matches_prose = _rephrase_query_matches(d.total_matches_by_query)
    pct_7d = format_percent(d.share_last_7_days)
    pct_30d = format_percent(d.share_last_30_days)
    pct_pay = format_percent(s.disclosure_share)
    age_disp = format_days(d.median_age_days) if d.median_age_days is not None else "unknown"

    if s.insufficient_pay_data:
        pay_sentence = (
            f"Salary disclosure is limited ({s.n_disclosed} of {d.relevant_count} relevant "
            f"postings, {pct_pay}), so no reliable pay band can be reported."
        )
    else:
        band_disp = format_salary_band(s.p25 or 0, s.median or 0, s.p75 or 0, s.currency)
        pay_sentence = (
            f"Pay was disclosed in {s.n_disclosed} of {d.relevant_count} postings ({pct_pay}), "
            f"with an annual range of {band_disp}."
        )

    qualified = [
        sk.skill for sk in stats.top_skills if sk.n_postings >= lead_skill_min_postings
    ][:5]
    if len(qualified) >= 3:
        skills_phrase = ", ".join(qualified)
    elif qualified:
        skills_phrase = (
            f"{', '.join(qualified)} (thin skills evidence — Low confidence)"
        )
    else:
        skills_phrase = "none above threshold (thin skills evidence — Low confidence)"

    conf_notes: list[str] = []
    if s.n_disclosed < 10 and not s.insufficient_pay_data:
        conf_notes.append(f"disclosed pay sample confidence is Low ({s.n_disclosed} postings)")
    if len(qualified) < 3:
        conf_notes.append("skills evidence is thin (Low confidence)")
    weakest_clause = (
        f" Overall caveat: {'; '.join(conf_notes)}."
        if conf_notes
        else ""
    )

    summary = (
        f"In a sample of {d.total_analysed} postings from the last {d.search_window_days} days "
        f"for {request.role} in {request.location}, {d.relevant_count} were true matches, while "
        f"{matches_prose}. {pay_sentence} Lead concrete skills include "
        f"{skills_phrase}.{weakest_clause}"
    )

    recency_stmt = f"Hiring activity is fresh, with {pct_7d} posted in the last 7 days"
    if not is_tautological_30d(d.share_last_30_days, d.search_window_days):
        recency_stmt += f", {pct_30d} within 30 days,"
    recency_stmt += f" and a median posting age of {age_disp}."

    insights: list[InsightDraft] = [
        InsightDraft(
            metric_key="volume",
            uses_source_totals=bool(d.total_matches_by_query),
            statement=(
                f"{d.relevant_count} of {d.total_analysed} reviewed postings were relevant; "
                f"{matches_prose}."
            ),
        ),
        InsightDraft(
            metric_key="pay_disclosure",
            statement=(
                f"Only {s.n_disclosed} of {d.relevant_count} relevant postings ({pct_pay}) "
                "disclose pay, meaning transparent salary bands can differentiate a job ad."
            ),
        ),
        InsightDraft(
            metric_key="recency",
            statement=recency_stmt,
        ),
    ]
    if len(d.top_employers) >= 2:
        top1, top2 = d.top_employers[0], d.top_employers[1]
        top2_count = top1.count + top2.count
        top2_pct = format_percent(top2_count / d.relevant_count) if d.relevant_count else "0%"
        insights.append(
            InsightDraft(
                metric_key="employers",
                statement=(
                    f"Demand spans {d.distinct_employers} distinct employers; the top two "
                    f"({top1.name} and {top2.name}) account for {top2_count} of "
                    f"{d.relevant_count} sampled postings ({top2_pct})."
                ),
            )
        )
    elif d.top_employers:
        top_emp = d.top_employers[0]
        top_emp_pct = format_percent(top_emp.count / d.relevant_count) if d.relevant_count else "0%"
        insights.append(
            InsightDraft(
                metric_key="employers",
                statement=(
                    f"Demand spans {d.distinct_employers} distinct employers, with "
                    f"{top_emp.name} accounting for {top_emp.count} of {d.relevant_count} "
                    f"sampled postings ({top_emp_pct})."
                ),
            )
        )
    if not s.insufficient_pay_data and s.median is not None:
        median_disp = format_salary(s.median, s.currency, include_period=True)
        insights.append(
            InsightDraft(
                metric_key="salary_range",
                statement=(
                    f"Disclosed annual pay centres on {median_disp} "
                    f"({s.n_disclosed} disclosed postings)."
                ),
            )
        )
    if stats.top_skills:
        named = [sk.skill for sk in stats.top_skills[:2]]
        parts = [
            f"{sk.skill} ({sk.n_postings} of {d.relevant_count}, {format_percent(sk.share)})"
            for sk in stats.top_skills[:2]
        ]
        thin_note = " — thin evidence overall" if len(qualified) < 3 else ""
        insights.append(
            InsightDraft(
                metric_key="skills_top",
                skills_named=named,
                statement=(
                    f"Top repeated snippet skills include {', '.join(parts)} across "
                    f"500-character snippets{thin_note}."
                ),
            )
        )

    rating = "Competitive" if d.share_last_30_days >= 0.5 else "Favourable"
    if d.relevant_count < 10:
        rating = "Hard to fill"
    reason = (
        f"With {pct_7d} posted in the last 7 days across {d.distinct_employers} distinct "
        f"employers and {pct_pay} disclosing pay, competition is {rating.lower()}."
    )
    return BriefDraft(
        summary=summary,
        insights=insights[:6],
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
                    url=sanitize_url(posting.url),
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
                lead_skill_min_postings=settings.lead_skill_min_postings,
                fetched_count=fetched_count,
                unique_count=unique_count,
            )
        )

        status: str = "degraded" if stats.failed_batches > 0 else "ok"
        degradations: list[str] = []
        if stats.failed_batches > 0:
            degradations.append(
                f"{stats.failed_batches} analysis batch(es) failed "
                f"({stats.unanalysed_count} posting(s) unanalysed)."
            )
        if (
            int(state.get("fetch_attempts", 0)) >= settings.max_fetch_attempts
            and stats.demand.relevant_count < settings.min_relevant_postings
        ):
            degradations.append(
                "Directional only: fewer than 30 prefilter-relevant postings remained after "
                f"{state.get('fetch_attempts', 0)} broadenings."
            )

        draft: BriefDraft | None = None
        canonical_title: str | None = None
        resolved_skills_by_idx: dict[int, list[str]] = {}
        max_semantic_repairs = 2

        try:
            for attempt in range(max_semantic_repairs + 1):
                candidate = llm_gateway.structured(
                    BriefDraft,
                    messages,
                    thinking=settings.thinking_write_brief,
                )
                try:
                    canonical_title, resolved_skills_by_idx = _validate_draft(
                        candidate,
                        stats=stats,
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
                                "valid JSON matching the allowed metric_keys, top_titles, "
                                "canonical repeated skills, and display-only formatting."
                            )
                        )
                    )
        except (BudgetExceeded, LLMOutputError, LLMUnavailable) as exc:
            status = "degraded"
            degradations.append(f"Used deterministic fallback brief: {exc}")
            draft = _build_fallback_brief_draft(
                request,
                stats,
                allowed_titles=allowed_titles,
                lead_skill_min_postings=settings.lead_skill_min_postings,
            )
            canonical_title = draft.suggested_title
            resolved_skills_by_idx = {
                idx: list(ins.skills_named)
                for idx, ins in enumerate(draft.insights)
                if ins.metric_key == "skills_top" and ins.skills_named
            }

        assert draft is not None
        assert canonical_title is not None

        grounding_warnings = check_numeric_grounding(
            draft,
            stats,
            fetched_count=fetched_count,
            unique_count=unique_count,
            lead_skill_min_postings=settings.lead_skill_min_postings,
        )
        degradations.extend(grounding_warnings)

        skill_counts_map = {sk.skill: sk.n_postings for sk in stats.top_skills}
        all_named_skills: list[str] = []
        insights: list[Insight] = []

        for idx, ins in enumerate(draft.insights):
            if ins.metric_key == "skills_top":
                named = resolved_skills_by_idx.get(idx) or list(ins.skills_named)
                for s_name in named:
                    if s_name not in all_named_skills:
                        all_named_skills.append(s_name)
                if named and all(s_name in skill_counts_map for s_name in named):
                    min_cnt = min(skill_counts_map[s_name] for s_name in named)
                else:
                    min_cnt = stats.postings_behind.get("skills_top", stats.demand.relevant_count)
                conf = compute_confidence(
                    min_cnt,
                    cap="Medium",
                    low_below=settings.confidence_low_below,
                    high_min=settings.confidence_high_min,
                )
                insights.append(
                    Insight(
                        statement=ins.statement,
                        metric_key=ins.metric_key,
                        confidence=conf,
                        postings_behind=min_cnt,
                        base_sample_size=stats.demand.relevant_count,
                        skills_named=named,
                    )
                )
            else:
                if ins.metric_key == "recency":
                    raw_rec = stats.postings_behind.get("recency")
                    if stats.demand.dated_count is not None and stats.demand.dated_count > 0:
                        behind_count = stats.demand.dated_count
                    elif (
                        raw_rec == 50
                        and len(stats.evidence.get("recency", [])) == 50
                        and stats.demand.relevant_count > 50
                    ):
                        behind_count = stats.demand.relevant_count
                    else:
                        behind_count = (
                            raw_rec if raw_rec is not None else stats.demand.relevant_count
                        )
                    base_sample = stats.demand.relevant_count
                else:
                    behind_count = stats.postings_behind[ins.metric_key]
                    base_sample = stats.demand.relevant_count
                conf = stats.confidence_by_metric[ins.metric_key]
                if insight_rests_on_source_totals(ins, stats) and conf == "High":
                    conf = "Medium"
                insights.append(
                    Insight(
                        statement=ins.statement,
                        metric_key=ins.metric_key,
                        confidence=conf,
                        postings_behind=behind_count,
                        base_sample_size=base_sample,
                    )
                )

        evidence: dict[MetricKey, list[str]] = dict(stats.evidence)
        batches = list(state.get("batches", []))
        batch_results = list(state.get("batch_results", []))
        if all_named_skills and batches and batch_results:
            matched_skill_ids = collect_skill_posting_ids(
                all_named_skills, batches, batch_results, cap=50
            )
            if matched_skill_ids:
                evidence["skills_top"] = matched_skill_ids

        final_stats = stats.model_copy(update={"evidence": evidence})

        salary_band: SalaryBand | None = None
        if not stats.salary.insufficient_pay_data:
            s = stats.salary
            salary_band = SalaryBand(
                currency=s.currency,
                p25=round_salary(s.p25 or 0.0),
                median=round_salary(s.median or 0.0),
                p75=round_salary(s.p75 or 0.0),
                n_disclosed=s.n_disclosed,
                confidence=stats.confidence_by_metric.get("salary_range"),
            )

        lead_skills = [
            sk.skill
            for sk in stats.top_skills
            if sk.n_postings >= settings.lead_skill_min_postings
        ][:5]
        lead_skills_note: str | None = None
        if len(lead_skills) < 3:
            lead_skills_note = (
                f"Thin evidence: only {len(lead_skills)} skill(s) met the minimum "
                f"{settings.lead_skill_min_postings}-posting threshold (not padded)."
                if lead_skills
                else (
                    "Thin evidence: no skills met the minimum "
                    f"{settings.lead_skill_min_postings}-posting threshold."
                )
            )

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
            total_matches_by_query=clean_query_matches(stats.demand.total_matches_by_query),
            total_matches_label=stats.demand.total_matches_label,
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
                lead_skills_note=lead_skills_note,
            ),
            hiring_outlook=HiringOutlook(
                rating=draft.outlook,
                reason=draft.outlook_reason,
            ),
            stats=final_stats,
            run_notes=run_notes,
            evidence=evidence,
            evidence_appendix=_build_evidence_appendix(evidence, postings),
        )
        markdown = render_brief_markdown(brief)
        return {
            "status": status,
            "brief": brief,
            "brief_markdown": markdown,
            "run_notes": degradations,
        }

    return write_brief
