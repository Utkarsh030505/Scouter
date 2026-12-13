"""Deterministic Markdown renderers for MarketBrief and its evidence sidecar."""
from __future__ import annotations

from scout.domain.formatting import (
    format_days,
    format_percent,
    format_query_matches_line,
    format_salary_band,
    is_tautological_30d,
    sanitize_url,
)
from scout.domain.schemas import MarketBrief


def _format_insight_provenance(
    metric_key: str,
    confidence: str,
    postings_behind: int,
    base_sample_size: int | None,
) -> str:
    if base_sample_size is not None and base_sample_size != postings_behind:
        sample_part = f"{postings_behind} of {base_sample_size} postings"
    else:
        sample_part = f"{postings_behind} postings behind"
    return f"*({metric_key} | Confidence: {confidence} | {sample_part})*"


def render_brief_markdown(brief: MarketBrief) -> str:
    """Render a compact 1-2 page MarketBrief in Markdown with zero raw decimals."""
    lines: list[str] = [
        f"# Talent Market Brief: {brief.role} — {brief.location}",
        "",
        f"- **Status:** `{brief.status}` | **Country:** `{brief.country_code or 'unknown'}`",
        "",
        "## Summary",
        "",
        brief.summary,
        "",
    ]

    if brief.insights:
        lines.extend(["## Key Insights", ""])
        for ins in brief.insights:
            prov = _format_insight_provenance(
                ins.metric_key, ins.confidence, ins.postings_behind, ins.base_sample_size
            )
            lines.append(f"- {ins.statement} {prov}")
        lines.append("")

    rec = brief.recommendations
    lines.extend(["## Recommendations", ""])
    lines.append(f"- **Suggested Title:** {rec.suggested_title}")
    if rec.salary_band is not None:
        sb = rec.salary_band
        n_disc = (
            sb.n_disclosed
            if sb.n_disclosed is not None
            else (brief.stats.salary.n_disclosed if brief.stats else None)
        )
        sb_conf = sb.confidence or (
            brief.stats.confidence_by_metric.get("salary_range") if brief.stats else None
        )
        if n_disc is not None and sb_conf is not None:
            basis_suffix = f" (based on {n_disc} postings, {sb_conf} confidence)"
        elif n_disc is not None:
            basis_suffix = f" (based on {n_disc} postings)"
        else:
            basis_suffix = ""
        lines.append(
            f"- **Target Salary Band ({sb.currency}, {sb.period}):** "
            f"{format_salary_band(sb.p25, sb.median, sb.p75, sb.currency)}{basis_suffix}"
        )
    else:
        lines.append("- **Target Salary Band:** Insufficient disclosed pay data")

    if rec.lead_skills:
        skills_str = ", ".join(rec.lead_skills)
        if rec.lead_skills_note:
            lines.append(f"- **Lead Skills:** {skills_str} — *{rec.lead_skills_note}*")
        else:
            lines.append(f"- **Lead Skills:** {skills_str}")
    else:
        note = rec.lead_skills_note or "Thin evidence — no skills met minimum threshold"
        lines.append(f"- **Lead Skills:** None ({note})")
    lines.append("")

    lines.extend(["## Hiring Outlook", ""])
    lines.append(f"- **Rating:** {brief.hiring_outlook.rating}")
    lines.append(f"- **Reason:** {brief.hiring_outlook.reason}")
    lines.append("")

    if brief.stats is not None:
        d = brief.stats.demand
        s = brief.stats.salary
        denom = d.relevant_count
        lines.extend(["## Market Metrics", ""])
        age_disp = format_days(d.median_age_days) if d.median_age_days is not None else "unknown"
        recency_parts = [f"posted in last 7d: {format_percent(d.share_last_7_days)}"]
        if not is_tautological_30d(d.share_last_30_days, d.search_window_days):
            recency_parts.append(f"last 30d: {format_percent(d.share_last_30_days)}")
        lines.append(
            f"- **Demand & Recency:** {d.relevant_count} relevant of {d.total_analysed} "
            f"analysed; median age {age_disp}; {', '.join(recency_parts)}"
        )
        if d.total_matches_by_query:
            matches_line = format_query_matches_line(
                d.total_matches_by_query, label=d.total_matches_label
            )
            lines.append(f"- **Adzuna Query Matches:** {matches_line}")
        if d.top_titles:
            titles_fmt = ", ".join(f"{t.title} ({t.count})" for t in d.top_titles)
            lines.append(f"- **Top Normalized Titles:** {titles_fmt}")
        if d.top_employers:
            emp_fmt = ", ".join(f"{e.name} ({e.count})" for e in d.top_employers)
            emp_prefix = (
                f"**Top Employers ({d.distinct_employers} distinct):**"
                if d.distinct_employers
                else "**Top Employers:**"
            )
            lines.append(f"- {emp_prefix} {emp_fmt}")
        if s.insufficient_pay_data:
            lines.append(
                f"- **Compensation ({s.currency}, {s.period}):** Insufficient disclosed pay data "
                f"({s.n_disclosed} of {denom}, {format_percent(s.disclosure_share)})"
            )
        else:
            band_disp = format_salary_band(s.p25 or 0, s.median or 0, s.p75 or 0, s.currency)
            lines.append(
                f"- **Compensation ({s.currency}, {s.period}):** "
                f"{s.n_disclosed} of {denom} disclosed ({format_percent(s.disclosure_share)}); "
                f"{band_disp}"
            )

        repeated_skills = [sk for sk in brief.stats.top_skills if sk.n_postings >= 2]
        collapsed_from_list = sum(1 for sk in brief.stats.top_skills if sk.n_postings == 1)
        singletons = brief.stats.singleton_skills_count + collapsed_from_list
        if repeated_skills or singletons > 0:
            lines.append("- **Top Skills (once per posting):**")
            for sk in repeated_skills:
                lines.append(
                    f"  - {sk.skill}: {sk.n_postings} of {denom} ({format_percent(sk.share)})"
                )
            if singletons > 0:
                unit = "skill" if singletons == 1 else "skills"
                lines.append(f"  - {singletons} other {unit} mentioned once")
        lines.append("")

    rn = brief.run_notes
    lines.extend(["## Run Notes & Caveats", ""])
    lines.append(
        f"- **Pipeline Counts:** fetched={rn.postings_fetched}, "
        f"unique={rn.postings_unique}, analysed={rn.postings_analysed}, "
        f"relevant={rn.postings_relevant}, unanalysed={rn.unanalysed_count}, "
        f"failed_batches={rn.failed_batches}, fetch_attempts={rn.fetch_attempts}"
    )
    if brief.stats is None and rn.total_matches_by_query:
        lines.append(
            f"- **Adzuna Query Matches:** "
            f"{format_query_matches_line(rn.total_matches_by_query, label=rn.total_matches_label)}"
        )
    lines.append(
        f"- **Pay Filters:** predicted_salaries_excluded={rn.predicted_salaries_excluded}, "
        f"outliers_dropped={rn.outliers_dropped}"
    )
    lines.append(f"- **Outlook Caveat:** {rn.outlook_caveat}")
    lines.append(f"- **Pay Caveat:** {rn.pay_caveat}")
    lines.append(f"- **Skills Caveat:** {rn.snippet_caveat}")
    if rn.qa_history:
        lines.append("- **Clarifications (Q&A):**")
        for idx, pair in enumerate(rn.qa_history, 1):
            lines.append(f"  {idx}. Q: {pair.question} — A: {pair.answer}")
    if rn.assumptions:
        lines.append("- **Assumptions:**")
        for item in rn.assumptions:
            lines.append(f"  - {item}")
    if rn.fetch_errors:
        lines.append("- **Fetch Errors:**")
        for err in rn.fetch_errors:
            lines.append(f"  - {err}")
    if rn.degradations:
        lines.append("- **Degradations & Grounding Warnings:**")
        for deg in rn.degradations:
            lines.append(f"  - {deg}")

    filtered_notes: list[str] = []
    seen_notes: set[str] = set()
    for note in rn.notes:
        lowered = note.lower()
        if lowered.startswith("skills caveat:") or lowered.startswith("adzuna total matches"):
            continue
        if note not in seen_notes:
            seen_notes.add(note)
            filtered_notes.append(note)
    if filtered_notes:
        lines.append("- **Processing Notes:**")
        for note in filtered_notes:
            lines.append(f"  - {note}")
    lines.append("")

    if brief.evidence or brief.evidence_appendix:
        lines.extend(["## Evidence", ""])
        if brief.evidence:
            counts_summary = ", ".join(
                f"`{key}`={len(ids)}" for key, ids in brief.evidence.items()
            )
            lines.append(f"- **Evidence counts by metric:** {counts_summary}")
        lines.append(
            f"- Full evidence table ({len(brief.evidence_appendix)} postings) is saved in "
            "[evidence.md](evidence.md) and `brief.json`."
        )
        lines.append("")

    lines.extend(["---", "", "Job data from [Adzuna](https://www.adzuna.com)", ""])

    return "\n".join(lines)


def render_evidence_markdown(brief: MarketBrief) -> str:
    """Render metric evidence IDs and the full EvidencePosting table to `evidence.md`."""
    lines: list[str] = [
        f"# Evidence Appendix: {brief.role} — {brief.location}",
        "",
        f"- **Brief status:** `{brief.status}`",
        "",
    ]

    if brief.evidence:
        lines.extend(["## Evidence Map", ""])
        for key, ids in brief.evidence.items():
            lines.append(f"- `{key}` ({len(ids)} posting(s)): {', '.join(ids) if ids else 'none'}")
        lines.append("")

    lines.extend(["## Posting Citations", ""])
    if brief.evidence_appendix:
        lines.extend(
            [
                "| ID | Title | Company | URL |",
                "|---|---|---|---|",
            ]
        )
        for item in brief.evidence_appendix:
            safe_title = item.title.replace("|", "/")
            safe_company = (item.company or "Unknown").replace("|", "/")
            safe_url = sanitize_url(item.url) or "n/a"
            lines.append(f"| {item.id} | {safe_title} | {safe_company} | {safe_url} |")
        lines.append("")
    else:
        lines.append("No posting citations recorded for this run.")
        lines.append("")

    return "\n".join(lines)
