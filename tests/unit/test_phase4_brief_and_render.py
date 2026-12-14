"""Unit tests for Phase 4/4b formatting, grounding, evidence, render, and outputs."""

from __future__ import annotations

import re
from datetime import UTC, datetime
from pathlib import Path

from scout.agent.nodes.compute_stats import make_compute_stats_node
from scout.agent.nodes.write_brief import (
    check_numeric_grounding,
    count_distinct_stat_signals,
    find_raw_decimal,
)
from scout.agent.prompts import build_write_brief_messages
from scout.config import Settings
from scout.domain.analytics.demand import compute_demand_stats, normalize_title
from scout.domain.formatting import (
    format_days,
    format_lakh,
    format_percent,
    format_query_matches_line,
    format_salary,
    format_salary_band,
    round_salary,
)
from scout.domain.schemas import (
    BatchAnalysis,
    BriefDraft,
    DemandStats,
    EmployerCount,
    EvidencePosting,
    HiringOutlook,
    HiringRequest,
    Insight,
    InsightDraft,
    MarketBrief,
    MarketStats,
    Posting,
    PostingAnalysis,
    QAPair,
    Recommendations,
    RunNotes,
    SalaryBand,
    SalaryStats,
    SkillCount,
    TitleCount,
)
from scout.render import render_brief_markdown, render_evidence_markdown
from scout.runner import write_brief_outputs


def _assert_no_raw_floats(text: str) -> None:
    """Assert rendered output contains no unformatted floats like 0.3137, 9.4, or 1275000.0."""
    assert not re.search(r"\b\d+\.0\b", text), f"Found trailing .0 float in:\n{text}"
    cleaned = re.sub(r"https?://\S+", " ", text)
    cleaned = re.sub(r"₹\d+(?:\.\d+)?\s+lakh\b", " ", cleaned, flags=re.I)
    match = re.search(r"\b\d+\.\d+\b", cleaned)
    assert match is None, f"Found unexpected decimal {match.group(0)!r} in:\n{text}"


def test_formatting_helpers_and_query_matches() -> None:
    assert format_lakh(1_275_000) == "₹12.75 lakh"
    assert format_lakh(1_000_000) == "₹10 lakh"
    assert format_salary(1_275_000.0, "INR") == "₹12.75 lakh (INR 1,275,000)"
    assert (
        format_salary(1_275_000.0, "INR", include_period=True)
        == "₹12.75 lakh per year (INR 1,275,000)"
    )
    assert format_salary(95_000.0, "USD") == "USD 95,000"
    assert format_percent(0.3137) == "31%"
    assert format_percent(0.1176) == "12%"
    assert format_days(9.4) == "9 days"
    assert format_days(1.2) == "1 day"
    assert (
        format_salary_band(975_000, 1_275_000, 1_687_500, "INR")
        == "P25 ₹9.75 lakh (INR 975,000) — Median ₹12.75 lakh (INR 1,275,000) — "
        "P75 ₹16.88 lakh (INR 1,688,000)"
    )
    assert (
        format_query_matches_line({"Data Analyst | Bangalore | p1": 213, "Business Analyst": 506})
        == "Data Analyst: 213; Business Analyst: 506 "
        "(keyword matches in the last 30 days, upper bound, do not add them together)"
    )


def test_normalize_title_and_top_titles_with_total_matches() -> None:
    assert normalize_title("Data Analyst (1)") == "Data Analyst"
    assert normalize_title("BI & SQL Analyst!!") == "BI SQL Analyst"
    postings = [
        Posting(id="1", title="Data Analyst (1)"),
        Posting(id="2", title="data analyst (2)"),
        Posting(id="3", title="Senior Data Analyst"),
        Posting(id="4", title="BI Analyst"),
    ]
    demand, _ = compute_demand_stats(
        postings,
        total_analysed=4,
        total_matches_by_query={"Data Analyst": 635},
    )
    assert "do not add them together" in demand.total_matches_label
    assert demand.total_matches_by_query == {"Data Analyst": 635}
    assert demand.top_titles[0] == TitleCount(title="Data Analyst", count=2)


def test_compute_stats_n_behind_evidence_and_singleton_collapse() -> None:
    now = datetime(2026, 12, 12, 12, 0, tzinfo=UTC)
    postings = [
        Posting(
            id=f"P{i}",
            title="Data Analyst",
            company="Eurofins GSC IT DC" if i < 12 else "Other Co",
            created=now if i < 15 else None,
            salary_min=800_000 if i < 6 else None,
            salary_max=1_000_000 if i < 6 else None,
        )
        for i in range(20)
    ]
    batch_items = [
        PostingAnalysis(
            ref=f"P{i + 1}",
            relevant=True,
            skills=(["SQL", "DAX"] if i < 3 else ["SQL"])
            + (["UniqueToolA"] if i == 0 else [])
            + (["UniqueToolB"] if i == 1 else []),
        )
        for i in range(20)
    ]
    node = make_compute_stats_node(Settings(_env_file=None))
    out = node(
        {
            "request": HiringRequest(role="Data Analyst", location="Bangalore", country_code="in"),
            "batches": [postings],
            "batch_results": [BatchAnalysis(batch_id=0, items=batch_items)],
            "postings": postings,
            "total_matches_by_query": {"Data Analyst": 635},
        }
    )
    stats: MarketStats = out["stats"]
    assert stats.postings_behind["volume"] == 20
    assert stats.postings_behind["employers"] == 20
    assert stats.postings_behind["recency"] == 15
    assert stats.postings_behind["pay_disclosure"] == 20
    assert stats.postings_behind["salary_range"] == 6
    assert stats.postings_behind["skills_top"] == 20
    assert stats.confidence_by_metric["skills_top"] == "Medium"
    assert [s.skill for s in stats.top_skills] == ["SQL", "DAX"]
    assert stats.singleton_skills_count == 2
    assert stats.demand.distinct_employers == 2
    assert stats.demand.top_employers[0].name == "Eurofins GSC IT DC"
    # P1-3: pay_disclosure evidence must match disclosed-pay postings only (P0..P5)
    assert stats.evidence["pay_disclosure"] == [f"P{i}" for i in range(6)]
    assert stats.evidence["salary_range"] == [f"P{i}" for i in range(6)]
    assert len(stats.evidence["volume"]) == 20
    assert len(stats.evidence["employers"]) == 20


def test_numeric_grounding_accepts_raw_and_display_warns_on_invented() -> None:
    stats = MarketStats(
        demand=DemandStats(
            relevant_count=49,
            total_analysed=95,
            distinct_employers=41,
            median_age_days=9.4,
            share_last_7_days=0.3137,
            share_last_30_days=0.9804,
            top_employers=[EmployerCount(name="Eurofins GSC IT DC", count=3)],
            top_titles=[TitleCount(title="Data Analyst", count=18)],
            total_matches_by_query={"Data Analyst": 635},
        ),
        salary=SalaryStats(
            currency="INR",
            n_disclosed=6,
            disclosure_share=0.122,
            median=1_275_000.0,
            p25=975_000.0,
            p75=1_687_500.0,
            insufficient_pay_data=False,
        ),
        top_skills=[SkillCount(skill="SQL", n_postings=13, share=0.265)],
        singleton_skills_count=11,
        postings_behind={"volume": 49, "salary_range": 6, "skills_top": 13},
    )

    display_draft = BriefDraft(
        summary=(
            "In a sample of 95 postings from the last 30 days (635 keyword matches), 49 were "
            "relevant across 41 distinct employers. Median pay is ₹12.75 lakh per year "
            "(INR 1,275,000) across 6 disclosed postings (12%)."
        ),
        insights=[
            InsightDraft(
                metric_key="skills_top",
                skills_named=["SQL"],
                statement="SQL appeared in 13 of 49 postings (27%) across 500-char snippets.",
            )
        ],
        suggested_title="Data Analyst",
        outlook="Competitive",
        outlook_reason=(
            "31% posted in the last 7 days with a median age of 9 days across 41 employers."
        ),
    )
    assert check_numeric_grounding(display_draft, stats, fetched_count=100, unique_count=95) == []
    # Raw forms must also be accepted by grounding check
    raw_draft = BriefDraft(
        summary="0.3137 posted in 7 days, median age 9.4 days, median pay 1275000.0 INR.",
        insights=[InsightDraft(metric_key="volume", statement="49 relevant postings.")],
        suggested_title="Data Analyst",
        outlook="Competitive",
        outlook_reason="49 postings and 0.9804 within 30 days.",
    )
    assert check_numeric_grounding(raw_draft, stats, fetched_count=100, unique_count=95) == []

    # Check LLM stats JSON contains no raw decimals at all
    msgs = build_write_brief_messages(
        HiringRequest(role="Data Analyst", location="Bangalore", country_code="in"),
        stats,
        allowed_metric_keys=[
            "volume",
            "recency",
            "employers",
            "pay_disclosure",
            "salary_range",
            "skills_top",
        ],
        allowed_titles=["Data Analyst"],
    )
    _assert_no_raw_floats(str(msgs[-1].content))

    invented_draft = BriefDraft(
        summary="42% of 250 postings require Rust with median pay of 850,000.",
        insights=[InsightDraft(metric_key="volume", statement="49 relevant postings observed.")],
        suggested_title="Data Analyst",
        outlook="Competitive",
        outlook_reason="49 relevant postings across 41 employers.",
    )
    warnings = check_numeric_grounding(invented_draft, stats, fetched_count=100, unique_count=95)
    assert len(warnings) == 3
    assert any("42%" in w for w in warnings)
    assert any("250" in w for w in warnings)
    assert any("850,000" in w for w in warnings)

    assert find_raw_decimal("With 0.3137 posted") == "0.3137"
    assert find_raw_decimal("Median ₹12.75 lakh per year") is None
    assert count_distinct_stat_signals("With 31% in the last 7 days, hiring is fast.") == 1
    assert count_distinct_stat_signals("Median is ₹12.75 lakh (INR 1,275,000).") == 1
    assert count_distinct_stat_signals("31% in the last 7 days across 41 employers.") == 2


def test_render_brief_no_raw_floats_no_appendix_and_writes_evidence_md(tmp_path: Path) -> None:
    brief = MarketBrief(
        role="Data Analyst",
        location="Bangalore",
        country_code="in",
        status="ok",
        summary=(
            "In a sample of 95 postings from the last 30 days, 51 were true Data Analyst roles."
        ),
        insights=[
            Insight(
                statement="SQL appears in 5 of 51 postings (10%) and Python in 3 of 51 (6%).",
                metric_key="skills_top",
                confidence="Low",
                postings_behind=3,
                base_sample_size=51,
                skills_named=["SQL", "Python"],
            )
        ],
        recommendations=Recommendations(
            suggested_title="Data Analyst",
            salary_band=SalaryBand(
                currency="INR",
                p25=round_salary(975_000.0),
                median=round_salary(1_275_000.0),
                p75=round_salary(1_687_500.0),
            ),
            lead_skills=["SQL", "Python"],
            lead_skills_note=(
                "Thin evidence: only 2 skill(s) met the minimum 3-posting threshold (not padded)."
            ),
        ),
        hiring_outlook=HiringOutlook(
            rating="Competitive",
            reason="31% posted within 7 days across 41 distinct employers.",
        ),
        stats=MarketStats(
            demand=DemandStats(
                relevant_count=51,
                total_analysed=95,
                distinct_employers=41,
                median_age_days=9.4,
                share_last_7_days=0.3137,
                share_last_30_days=0.9804,
                top_employers=[EmployerCount(name="Eurofins GSC IT DC", count=3)],
                total_matches_by_query={"Data Analyst": 213, "Business Analyst": 506},
                top_titles=[TitleCount(title="Data Analyst", count=14)],
            ),
            salary=SalaryStats(
                currency="INR",
                n_disclosed=6,
                disclosure_share=0.1176,
                median=1_275_000.0,
                p25=975_000.0,
                p75=1_687_500.0,
                insufficient_pay_data=False,
            ),
            top_skills=[
                SkillCount(skill="SQL", n_postings=5, share=0.098),
                SkillCount(skill="DAX", n_postings=1, share=0.0196),
            ],
            singleton_skills_count=10,
            confidence_by_metric={"salary_range": "Low"},
        ),
        run_notes=RunNotes(
            qa_history=[QAPair(question="Which role?", answer="Data Analyst")],
            postings_fetched=100,
            postings_unique=95,
            postings_analysed=95,
            postings_relevant=51,
            total_matches_by_query={"Data Analyst": 213, "Business Analyst": 506},
            notes=[
                "Skills caveat: extracted from truncated ~500-char snippets.",
                "Adzuna total matches (keyword matches, upper bound): Data Analyst=213",
            ],
        ),
        evidence={"skills_top": ["101"]},
        evidence_appendix=[
            EvidencePosting(
                id="101",
                title="Data Analyst",
                company="Eurofins GSC IT DC",
                url="https://example.invalid/101",
            )
        ],
    )
    md = render_brief_markdown(brief)
    ev_md = render_evidence_markdown(brief)

    _assert_no_raw_floats(md)
    _assert_no_raw_floats(ev_md)
    for required in (
        "# Talent Market Brief:",
        "## Summary",
        "## Key Insights",
        "3 of 51 postings",
        "## Recommendations",
        "₹12.75 lakh (INR 1,275,000)",
        "P75 ₹16.88 lakh (INR 1,688,000) (based on 6 postings, Low confidence)",
        "Thin evidence",
        "## Hiring Outlook",
        "## Market Metrics",
        "median age 9 days",
        "Eurofins GSC IT DC (3)",
        "41 distinct",
        (
            "Data Analyst: 213; Business Analyst: 506 "
            "(keyword matches in the last 30 days, upper bound, do not add them together)"
        ),
        "SQL: 5 of 51 (10%)",
        "11 other skills mentioned once",
        "## Run Notes & Caveats",
        "Pay statistics reflect only the share of postings that disclose pay, "
        "which may skew to larger employers.",
        "## Evidence",
        "[evidence.md](evidence.md)",
    ):
        assert required in md
    assert "## Evidence Appendix" not in md
    assert "DAX:" not in md  # collapsed into singletons
    assert md.count("Skills Caveat") == 1
    assert "Adzuna Query Matches" in md and md.count("Business Analyst: 506") == 1
    assert "## Evidence Appendix" not in brief.summary
    assert "| ID | Title | Company | URL |" in ev_md

    round_tripped = MarketBrief.model_validate_json(brief.model_dump_json(indent=2))
    assert round_tripped == brief

    out_dir = write_brief_outputs(
        {
            "brief": brief,
            "brief_markdown": md,
            "qa_history": brief.run_notes.qa_history,
        },
        tmp_path / "run_out",
    )
    assert (out_dir / "brief.json").exists()
    assert (out_dir / "brief.md").exists()
    assert (out_dir / "evidence.md").exists()
    assert (out_dir / "questions.md").exists()
    assert "## Evidence Appendix" not in (out_dir / "brief.md").read_text(encoding="utf-8")
    assert "https://example.invalid/101" in (out_dir / "evidence.md").read_text(encoding="utf-8")
    assert "Job data from [Adzuna](https://www.adzuna.com)" in md


def test_omit_30d_share_when_window_le_30_and_footer() -> None:
    brief = MarketBrief(
        role="Data Analyst",
        location="Bangalore",
        country_code="in",
        status="ok",
        summary=(
            "In a sample of 35 postings, 35 matched. "
            "Adzuna reports 213 keyword matches for 'Data Analyst' (upper bound)."
        ),
        insights=[
            Insight(
                statement="35 postings verified in sample.",
                metric_key="volume",
                confidence="High",
                postings_behind=35,
            )
        ],
        recommendations=Recommendations(suggested_title="Data Analyst"),
        hiring_outlook=HiringOutlook(
            rating="Competitive",
            reason="35 postings with 37% in the last 7 days across 30 employers.",
        ),
        stats=MarketStats(
            demand=DemandStats(
                relevant_count=35,
                total_analysed=95,
                distinct_employers=30,
                search_window_days=30,
                median_age_days=9.0,
                share_last_7_days=0.3714,
                share_last_30_days=0.85,
            ),
            salary=SalaryStats(currency="INR", n_disclosed=0, disclosure_share=0.0),
        ),
        run_notes=RunNotes(),
    )
    md_30 = render_brief_markdown(brief)
    assert "last 30d:" not in md_30
    assert "posted in last 7d: 37%" in md_30
    assert "Job data from [Adzuna](https://www.adzuna.com)" in md_30

    # When broadened (window > 30d), last-30d share is informative and preserved
    broadened_brief = brief.model_copy(
        update={
            "stats": brief.stats.model_copy(  # type: ignore[union-attr]
                update={
                    "demand": brief.stats.demand.model_copy(  # type: ignore[union-attr]
                        update={"search_window_days": 90}
                    )
                }
            )
        }
    )
    assert "last 30d: 85%" in render_brief_markdown(broadened_brief)


def test_recency_postings_behind_not_capped_at_50_evidence_ids() -> None:
    from tests.graph.test_phase4_brief_graph import ScriptedPhase4LLMGateway

    from scout.agent.nodes.write_brief import make_write_brief_node

    now = datetime(2026, 12, 12, 12, 0, tzinfo=UTC)
    postings = [
        Posting(
            id=f"REC{i}",
            title="Software Engineer",
            company=f"Company {i % 20}",
            created=now,
            salary_min=150_000 if i < 12 else None,
            salary_max=180_000 if i < 12 else None,
        )
        for i in range(72)
    ]
    batch_items = [
        PostingAnalysis(ref=f"P{i + 1}", relevant=True, skills=["Python", "Java"])
        for i in range(72)
    ]
    stats_out = make_compute_stats_node(Settings(_env_file=None))(
        {
            "request": HiringRequest(
                role="Software Engineer", location="Austin, TX", country_code="us"
            ),
            "batches": [postings],
            "batch_results": [BatchAnalysis(batch_id=0, items=batch_items)],
            "postings": postings,
        }
    )
    stats: MarketStats = stats_out["stats"]
    assert len(stats.evidence["recency"]) == 50
    assert stats.postings_behind["recency"] == 72

    draft = BriefDraft(
        summary=(
            "In a sample of 72 postings, 72 were relevant. Disclosed pay spans USD 150,000 to "
            "USD 180,000, and top skills include Python and Java."
        ),
        insights=[
            InsightDraft(metric_key="recency", statement="All 72 sampled postings are fresh."),
            InsightDraft(
                metric_key="employers",
                statement=(
                    "Hiring spans 20 distinct employers; top two account for 8 of 72 "
                    "sampled postings (11%)."
                ),
            ),
        ],
        suggested_title="Software Engineer",
        outlook="Competitive",
        outlook_reason="72 sampled postings across 20 distinct employers with 100% posted in 7d.",
    )
    wb_node = make_write_brief_node(
        ScriptedPhase4LLMGateway(brief_responses=[draft]), Settings(_env_file=None)
    )
    wb_out = wb_node(
        {
            "request": HiringRequest(
                role="Software Engineer", location="Austin, TX", country_code="us"
            ),
            "stats": stats,
            "postings": postings,
            "raw_fetched_count": 72,
        }
    )
    brief: MarketBrief = wb_out["brief"]
    rec_insight = next(i for i in brief.insights if i.metric_key == "recency")
    assert rec_insight.postings_behind == 72
    assert "72 postings behind" in wb_out["brief_markdown"]
    assert "based on 12 postings, Medium confidence" in wb_out["brief_markdown"]


def test_sanitize_url_and_real_recorded_cache_strips_utm_source(tmp_path: Path) -> None:
    from scout.domain.formatting import sanitize_url
    from scout.infra.jobs.adzuna import map_adzuna_response

    assert (
        sanitize_url("https://www.adzuna.in/details/1234?utm_medium=api&utm_source=APP99#top")
        == "https://www.adzuna.in/details/1234"
    )
    assert sanitize_url(None) is None

    # Mapping strips utm_source AND write_brief_outputs sanitizes defensive appendix URLs
    sample_payload = {
        "count": 10,
        "results": [
            {
                "id": "555",
                "title": "Data Analyst",
                "company": {"display_name": "Acme"},
                "redirect_url": "https://www.adzuna.in/details/555?utm_medium=api&utm_source=APP99",
            }
        ],
    }
    mapped = map_adzuna_response(sample_payload)
    assert mapped.postings[0].url == "https://www.adzuna.in/details/555"

    # Also test against REAL recorded cache files on disk (without mutating raw cache files)
    real_cache_dir = Path(".cache/adzuna")
    cache_files = sorted(real_cache_dir.glob("*.json")) if real_cache_dir.is_dir() else []
    checked_non_empty = 0
    for cache_path in cache_files:
        raw_before = cache_path.read_text(encoding="utf-8")
        payload = __import__("json").loads(raw_before)
        response_payload = payload.get("response", payload)
        res = map_adzuna_response(response_payload)
        if not res.postings:
            assert cache_path.read_text(encoding="utf-8") == raw_before
            continue
        checked_non_empty += 1
        for posting in res.postings:
            assert posting.url is None or "utm_source" not in posting.url
            assert posting.url is None or "?" not in posting.url

        # Write outputs through runner and confirm zero utm_source anywhere + raw cache untouched
        appendix = [
            EvidencePosting(
                id=res.postings[0].id,
                title=res.postings[0].title,
                company=res.postings[0].company,
                url="https://www.adzuna.in/details/999?utm_medium=api&utm_source=LEAKCHECK",
            )
        ]
        brief = MarketBrief(
            role="Data Analyst",
            location="Bangalore",
            country_code="in",
            status="ok",
            summary="In a sample of 50 postings, 10 matched.",
            insights=[],
            recommendations=Recommendations(suggested_title="Data Analyst"),
            hiring_outlook=HiringOutlook(
                rating="Competitive", reason="10 postings across 8 employers."
            ),
            run_notes=RunNotes(),
            evidence={"volume": [res.postings[0].id]},
            evidence_appendix=appendix,
        )
        out_dir = write_brief_outputs(
            {"brief": brief, "brief_markdown": render_brief_markdown(brief)},
            tmp_path / cache_path.stem,
        )
        for out_name in ("brief.json", "brief.md", "evidence.md"):
            content = (out_dir / out_name).read_text(encoding="utf-8")
            assert "utm_source" not in content
        assert cache_path.read_text(encoding="utf-8") == raw_before
    if cache_files:
        assert checked_non_empty >= 1


def test_windows_cp1252_console_reconfigure_prints_rupee_without_raising(monkeypatch) -> None:
    import io
    import sys

    import cli

    raw_buf = io.BytesIO()
    cp_stream = io.TextIOWrapper(raw_buf, encoding="cp1252", errors="strict")
    monkeypatch.setattr(sys, "stdout", cp_stream)
    monkeypatch.setattr(sys, "stderr", io.TextIOWrapper(io.BytesIO(), encoding="cp1252"))
    cli._configure_console_encoding()
    print("Target Salary Band: ₹12.75 lakh (INR 1,275,000)")
    cp_stream.flush()
    written = raw_buf.getvalue().decode("utf-8")
    assert "₹12.75 lakh" in written
