"""Deterministic Markdown renderer for MarketBrief."""
from __future__ import annotations

from scout.domain.schemas import MarketBrief


def render_brief_markdown(brief: MarketBrief) -> str:
    """Render a MarketBrief into readable Markdown without calling an LLM."""
    lines: list[str] = [
        f"# Talent Market Brief: {brief.role} — {brief.location}",
        "",
        f"- **Status:** `{brief.status}`",
        f"- **Country:** `{brief.country_code or 'unknown'}`",
        "",
        "## Summary",
        "",
        brief.summary,
        "",
    ]

    if brief.insights:
        lines.extend(["## Key Insights", ""])
        for ins in brief.insights:
            lines.append(
                f"- {ins.statement} "
                f"*({ins.metric_key} | Confidence: {ins.confidence} | "
                f"{ins.postings_behind} postings behind)*"
            )
        lines.append("")

    rec = brief.recommendations
    lines.extend(["## Recommendations", ""])
    lines.append(f"- **Suggested Title:** {rec.suggested_title}")
    if rec.salary_band is not None:
        sb = rec.salary_band
        lines.append(
            f"- **Target Salary Band ({sb.currency}, {sb.period}):** "
            f"P25 {sb.p25:,.0f} — Median {sb.median:,.0f} — P75 {sb.p75:,.0f}"
        )
    else:
        lines.append("- **Target Salary Band:** Insufficient disclosed pay data")
    skills_str = ", ".join(rec.lead_skills) if rec.lead_skills else "None identified"
    lines.append(f"- **Lead Skills:** {skills_str}")
    lines.append("")

    lines.extend(["## Hiring Outlook", ""])
    lines.append(f"- **Rating:** {brief.hiring_outlook.rating}")
    lines.append(f"- **Reason:** {brief.hiring_outlook.reason}")
    lines.append("")

    if brief.stats is not None:
        d = brief.stats.demand
        s = brief.stats.salary
        lines.extend(["## Market Metrics", ""])
        lines.append(
            f"- **Demand & Recency:** {d.relevant_count} relevant postings "
            f"of {d.total_analysed} analysed; median age "
            f"{d.median_age_days if d.median_age_days is not None else 'n/a'} days; "
            f"posted in last 7d: {d.share_last_7_days:.0%}, last 30d: {d.share_last_30_days:.0%}"
        )
        if d.total_matches_by_query:
            matches_fmt = "; ".join(
                f"`{q}`: {cnt:,}" for q, cnt in d.total_matches_by_query.items()
            )
            lines.append(f"- **Adzuna Total Matches ({d.total_matches_label}):** {matches_fmt}")
        if d.top_titles:
            titles_fmt = ", ".join(f"{t.title} ({t.count})" for t in d.top_titles)
            lines.append(f"- **Top Normalized Titles:** {titles_fmt}")
        if d.top_employers:
            emp_fmt = ", ".join(f"{e.name} ({e.count})" for e in d.top_employers)
            lines.append(f"- **Top Employers:** {emp_fmt}")
        if s.insufficient_pay_data:
            lines.append(
                f"- **Compensation ({s.currency} {s.period}):** Insufficient pay data "
                f"(n_disclosed={s.n_disclosed}, disclosure_share={s.disclosure_share:.0%})"
            )
        else:
            lines.append(
                f"- **Compensation ({s.currency} {s.period}):** "
                f"n_disclosed={s.n_disclosed} ({s.disclosure_share:.0%}), "
                f"P25={s.p25:,.0f}, Median={s.median:,.0f}, P75={s.p75:,.0f}"
            )
        if brief.stats.top_skills:
            lines.append("- **Top Skills (once per posting):**")
            for sk in brief.stats.top_skills:
                lines.append(f"  - {sk.skill}: {sk.n_postings} ({sk.share:.0%})")
        lines.append("")

    rn = brief.run_notes
    lines.extend(["## Run Notes & Caveats", ""])
    lines.append(
        f"- **Pipeline Counts:** fetched={rn.postings_fetched}, "
        f"unique={rn.postings_unique}, analysed={rn.postings_analysed}, "
        f"relevant={rn.postings_relevant}, unanalysed={rn.unanalysed_count}, "
        f"failed_batches={rn.failed_batches}, fetch_attempts={rn.fetch_attempts}"
    )
    if rn.total_matches_by_query:
        matches_fmt = ", ".join(
            f"{q}={cnt:,}" for q, cnt in rn.total_matches_by_query.items()
        )
        lines.append(f"- **Query Match Totals ({rn.total_matches_label}):** {matches_fmt}")
    lines.append(
        f"- **Pay Filters:** predicted_salaries_excluded={rn.predicted_salaries_excluded}, "
        f"outliers_dropped={rn.outliers_dropped}"
    )
    lines.append(f"- **Outlook Caveat:** {rn.outlook_caveat}")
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
    if rn.notes:
        lines.append("- **Notes:**")
        for note in rn.notes:
            lines.append(f"  - {note}")
    lines.append("")

    if brief.evidence:
        lines.extend(["## Evidence Map", ""])
        for key, ids in brief.evidence.items():
            lines.append(f"- `{key}`: {len(ids)} posting(s)")
        lines.append("")

    if brief.evidence_appendix:
        lines.extend(
            [
                "## Evidence Appendix",
                "",
                "| ID | Title | Company | URL |",
                "|---|---|---|---|",
            ]
        )
        for item in brief.evidence_appendix:
            safe_title = item.title.replace("|", "/")
            safe_company = (item.company or "Unknown").replace("|", "/")
            safe_url = item.url or "n/a"
            lines.append(f"| {item.id} | {safe_title} | {safe_company} | {safe_url} |")
        lines.append("")

    return "\n".join(lines)
