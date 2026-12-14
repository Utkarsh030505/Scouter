"""Pure formatting and LLM-safe display helpers (no I/O or LLM imports)."""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any
from urllib.parse import quote, quote_plus, urlsplit, urlunsplit

if TYPE_CHECKING:
    from scout.domain.schemas import MarketStats


_WIN_PATH_RE = re.compile(r"[A-Za-z]:\\[^\s'\"<>]+")
_POSIX_PATH_RE = re.compile(r"(?<!\S)/(?:home|Users|app|mount|srv|tmp|var|etc|opt|mnt)/[^\s'\"<>]+")
_QUERY_STR_RE = re.compile(r"\?[^\s'\"<>]+")
_CREDENTIAL_PARAM_RE = re.compile(
    r"\b(?:app_id|app_key|api_key|passcode|token)=[^\s&'\"<>]+",
    re.I,
)


def scrub_sensitive_text(text: str, secrets: tuple[str, ...] = ()) -> str:
    """Redact secret values (raw + URL-encoded), query strings, and local paths from strings."""
    cleaned = text
    for secret in secrets:
        if secret:
            for variant in {secret, quote(secret, safe=""), quote_plus(secret)}:
                if variant:
                    cleaned = cleaned.replace(variant, "<REDACTED>")
    cleaned = _QUERY_STR_RE.sub("", cleaned)
    cleaned = _CREDENTIAL_PARAM_RE.sub("<REDACTED>", cleaned)
    cleaned = _WIN_PATH_RE.sub("<path>", cleaned)
    cleaned = _POSIX_PATH_RE.sub("<path>", cleaned)
    return cleaned


def sanitize_url(url: str | None) -> str | None:
    """Strip query strings and fragments (e.g. utm_source app IDs) from URLs."""
    if not url or not isinstance(url, str):
        return None
    stripped = url.strip()
    if not stripped:
        return None
    parts = urlsplit(stripped)
    if not parts.scheme or not parts.netloc:
        return stripped.split("?", 1)[0].split("#", 1)[0] or None
    return urlunsplit((parts.scheme, parts.netloc, parts.path, "", ""))


def round_salary(value: float) -> int:
    """Round annual pay figures sensibly for brief presentation."""
    if value >= 10_000:
        return int(round(value, -3))
    if value >= 1_000:
        return int(round(value, -2))
    return int(round(value))


def format_percent(proportion: float) -> str:
    """Format a 0..1 share as an integer percentage without decimals."""
    return f"{round(proportion * 100)}%"


def format_days(days: float | int) -> str:
    """Format a day count as a rounded integer day string."""
    whole = int(round(days))
    unit = "day" if whole == 1 else "days"
    return f"{whole} {unit}"


def format_lakh(amount: float | int) -> str:
    """Format an INR amount in lakhs (e.g. ₹12.75 lakh or ₹10 lakh)."""
    rounded = round_salary(float(amount))
    lakhs = rounded / 100_000.0
    text = f"{lakhs:.2f}".rstrip("0").rstrip(".")
    return f"₹{text} lakh"


def format_salary(amount: float | int, currency: str, *, include_period: bool = False) -> str:
    """Format an annual salary: INR as ₹X lakh (INR full) and others with commas."""
    rounded = round_salary(float(amount))
    code = currency.upper()
    period_suffix = " per year" if include_period else ""
    if code == "INR":
        return f"{format_lakh(rounded)}{period_suffix} (INR {rounded:,})"
    return f"{code} {rounded:,}{period_suffix}"


def format_salary_band(
    p25: float | int, median: float | int, p75: float | int, currency: str
) -> str:
    """Format P25 — Median — P75 salary band without raw decimals."""
    return (
        f"P25 {format_salary(p25, currency)} — "
        f"Median {format_salary(median, currency)} — "
        f"P75 {format_salary(p75, currency)}"
    )


def clean_query_matches(total_matches_by_query: dict[str, int]) -> dict[str, int]:
    """Collapse legacy 'what | where | pN' or query keys cleanly by role query label."""
    cleaned: dict[str, int] = {}
    for raw_key, count in total_matches_by_query.items():
        label = raw_key.split("|", 1)[0].strip() or raw_key.strip()
        if label in cleaned:
            cleaned[label] = max(cleaned[label], int(count))
        else:
            cleaned[label] = int(count)
    return cleaned


def format_query_matches_line(
    total_matches_by_query: dict[str, int],
    *,
    label: str = "keyword matches in the last 30 days, upper bound, do not add them together",
) -> str:
    """Format query match counts with an explicit non-additive upper-bound caveat."""
    cleaned = clean_query_matches(total_matches_by_query)
    if not cleaned:
        return "None recorded"
    pairs = "; ".join(f"{query}: {count:,}" for query, count in cleaned.items())
    return f"{pairs} ({label})"


def is_tautological_30d(share_last_30_days: float, search_window_days: int | None) -> bool:
    """True whenever the search window is <= 30 days, so last-30d share adds no signal."""
    del share_last_30_days  # kept in signature for caller compatibility
    if search_window_days is None:
        return False
    return search_window_days <= 30


def build_llm_stats_payload(
    stats: MarketStats,
    *,
    lead_skill_min_postings: int = 3,
    fetched_count: int | None = None,
    unique_count: int | None = None,
) -> dict[str, Any]:
    """Build a compact JSON-serializable stats dict with display strings and zero raw floats."""
    d = stats.demand
    s = stats.salary
    n_relevant = d.relevant_count
    cleaned_matches = clean_query_matches(d.total_matches_by_query)
    query_match_items = [
        {
            "query": query,
            "count": count,
            "display": f"{count:,} keyword matches for '{query}' (source-reported upper bound)",
        }
        for query, count in cleaned_matches.items()
    ]

    top_employers_payload = [
        {
            "name": emp.name,
            "count": emp.count,
            "share": format_percent(emp.count / n_relevant) if n_relevant > 0 else "0%",
            "display": (
                f"{emp.name} ({emp.count} of {n_relevant} sampled postings, "
                f"{format_percent(emp.count / n_relevant) if n_relevant > 0 else '0%'})"
            ),
        }
        for emp in d.top_employers
    ]
    top_employer_summary = top_employers_payload[0]["display"] if top_employers_payload else "None"
    if len(d.top_employers) >= 2 and n_relevant > 0:
        top2 = d.top_employers[:2]
        top2_count = top2[0].count + top2[1].count
        top2_share = format_percent(top2_count / n_relevant)
        top_2_employers_summary = (
            f"{top2[0].name} and {top2[1].name} together account for "
            f"{top2_count} of {n_relevant} sampled postings ({top2_share})"
        )
    elif len(d.top_employers) == 1 and n_relevant > 0:
        top1 = d.top_employers[0]
        top_2_employers_summary = (
            f"{top1.name} accounts for {top1.count} of {n_relevant} sampled postings "
            f"({format_percent(top1.count / n_relevant)})"
        )
    else:
        top_2_employers_summary = "None"

    salary_payload: dict[str, Any] = {
        "currency": s.currency,
        "period": s.period,
        "n_disclosed": s.n_disclosed,
        "disclosure_share": {
            "ratio": f"{s.n_disclosed} of {n_relevant}",
            "display": format_percent(s.disclosure_share),
        },
        "insufficient_pay_data": s.insufficient_pay_data,
        "predicted_excluded": s.predicted_excluded,
        "outliers_dropped": s.outliers_dropped,
    }
    if (
        not s.insufficient_pay_data
        and s.median is not None
        and s.p25 is not None
        and s.p75 is not None
    ):
        salary_payload["median_display"] = format_salary(s.median, s.currency, include_period=True)
        salary_payload["p25_display"] = format_salary(s.p25, s.currency)
        salary_payload["p75_display"] = format_salary(s.p75, s.currency)
        salary_payload["band_display"] = format_salary_band(s.p25, s.median, s.p75, s.currency)

    repeated_skills = [sk for sk in stats.top_skills if sk.n_postings >= 2]
    qualified_lead_skills = [
        sk.skill for sk in repeated_skills if sk.n_postings >= lead_skill_min_postings
    ][:5]

    demand_payload: dict[str, Any] = {
        "sample_analysed": d.total_analysed,
        "relevant_count": n_relevant,
        "distinct_employers": d.distinct_employers,
        "top_employer_summary": top_employer_summary,
        "top_2_employers_summary": top_2_employers_summary,
        "top_employers": top_employers_payload,
        "top_titles": [{"title": t.title, "count": t.count} for t in d.top_titles],
        "median_age_display": (
            format_days(d.median_age_days) if d.median_age_days is not None else "unknown"
        ),
        "search_window_days": d.search_window_days,
        "recency_7d": {"display": format_percent(d.share_last_7_days)},
        **(
            {}
            if is_tautological_30d(d.share_last_30_days, d.search_window_days)
            else {"recency_30d": {"display": format_percent(d.share_last_30_days)}}
        ),
        "query_matches": cleaned_matches,
        "query_match_summaries": query_match_items,
    }
    if fetched_count is not None:
        demand_payload["postings_fetched"] = fetched_count
    if unique_count is not None:
        demand_payload["postings_unique"] = unique_count

    conf_rank = {"Low": 0, "Medium": 1, "High": 2}
    active_conf = {
        k: v
        for k, v in stats.confidence_by_metric.items()
        if (k != "salary_range" or not s.insufficient_pay_data)
        and (k != "skills_top" or repeated_skills)
    }
    weakest_level = (
        min(active_conf.values(), key=lambda c: conf_rank.get(c, 2)) if active_conf else "Low"
    )
    weakest_metrics = [k for k, v in active_conf.items() if v == weakest_level]

    return {
        "demand": demand_payload,
        "salary": salary_payload,
        "weakest_confidence": {
            "level": weakest_level,
            "metrics": weakest_metrics,
        },
        "skills": {
            "base_sample_size": n_relevant,
            "repeated_skills": [
                {
                    "skill": sk.skill,
                    "n_postings": sk.n_postings,
                    "ratio": f"{sk.n_postings} of {n_relevant}",
                    "share_display": format_percent(sk.share),
                    "display": (
                        f"{sk.skill}: {sk.n_postings} of {n_relevant} ({format_percent(sk.share)})"
                    ),
                }
                for sk in repeated_skills
            ],
            "singleton_skills_count": stats.singleton_skills_count,
            "singleton_skills_display": (
                "1 other skill mentioned once"
                if stats.singleton_skills_count == 1
                else f"{stats.singleton_skills_count} other skills mentioned once"
            ),
            "qualified_lead_skills": qualified_lead_skills,
            "lead_skill_min_postings": lead_skill_min_postings,
            "thin_skill_evidence": len(qualified_lead_skills) < 3,
        },
        "confidence_by_metric": dict(stats.confidence_by_metric),
        "postings_behind": dict(stats.postings_behind),
    }
