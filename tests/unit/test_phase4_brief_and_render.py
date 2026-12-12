"""Unit tests for Phase 4 analytics additions, grounding check, render, and outputs."""
from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

from scout.agent.nodes.compute_stats import make_compute_stats_node
from scout.agent.nodes.write_brief import check_numeric_grounding, round_salary
from scout.config import Settings
from scout.domain.analytics.demand import compute_demand_stats, normalize_title
from scout.domain.schemas import (
    BatchAnalysis,
    BriefDraft,
    DemandStats,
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
from scout.render import render_brief_markdown
from scout.runner import write_brief_outputs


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
        total_matches_by_query={"Data Analyst | Bangalore | p1": 635},
    )
    assert demand.total_matches_label == "keyword matches, upper bound"
    assert demand.total_matches_by_query == {"Data Analyst | Bangalore | p1": 635}
    assert demand.top_titles[0] == TitleCount(title="Data Analyst", count=2)


def test_compute_stats_n_behind_definitions() -> None:
    now = datetime(2026, 12, 12, 12, 0, tzinfo=UTC)
    postings = [
        Posting(
            id=f"P{i}",
            title="Data Analyst",
            company="Acme" if i < 12 else None,
            created=now if i < 15 else None,
            salary_min=800_000 if i < 6 else None,
            salary_max=1_000_000 if i < 6 else None,
        )
        for i in range(20)
    ]
    batch_items = [
        PostingAnalysis(ref=f"P{i + 1}", relevant=True, skills=["SQL", "Python"])
        for i in range(20)
    ]
    node = make_compute_stats_node(Settings(_env_file=None))
    out = node(
        {
            "request": HiringRequest(role="Data Analyst", location="Bangalore", country_code="in"),
            "batches": [postings],
            "batch_results": [BatchAnalysis(batch_id=0, items=batch_items)],
            "postings": postings,
            "total_matches_by_query": {"Data Analyst | Bangalore | p1": 635},
        }
    )
    stats: MarketStats = out["stats"]
    assert stats.postings_behind["volume"] == 20
    assert stats.postings_behind["employers"] == 20
    assert stats.postings_behind["recency"] == 15
    assert stats.postings_behind["pay_disclosure"] == 20
    assert stats.postings_behind["salary_range"] == 6
    assert stats.postings_behind["skills_top"] == 20
    assert stats.confidence_by_metric["skills_top"] == "Medium"  # capped at Medium


def test_numeric_grounding_warns_only_on_invented_numbers() -> None:
    stats = MarketStats(
        demand=DemandStats(
            relevant_count=49,
            total_analysed=95,
            median_age_days=9.4,
            share_last_7_days=0.33,
            share_last_30_days=0.98,
            top_titles=[TitleCount(title="Data Analyst", count=18)],
            total_matches_by_query={"Data Analyst | Bangalore | p1": 635},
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
        postings_behind={"volume": 49, "salary_range": 6, "skills_top": 49},
    )

    grounded_draft = BriefDraft(
        summary=(
            "Out of 95 analysed postings (635 keyword matches), 49 were relevant and "
            "98% were posted in the last 30 days. Median annual pay is INR 12.75 lakh "
            "(P25 975,000 to P75 1,688,000) across 6 disclosed postings (12%)."
        ),
        insights=[
            InsightDraft(
                metric_key="skills_top",
                statement="SQL appeared in 13 postings (27%) across truncated 500-char snippets.",
            )
        ],
        suggested_title="Data Analyst",
        outlook="Competitive",
        outlook_reason="33% posted in the last 7 days across 49 relevant postings.",
    )
    assert (
        check_numeric_grounding(grounded_draft, stats, fetched_count=100, unique_count=95)
        == []
    )

    invented_draft = BriefDraft(
        summary="42% of 250 postings require Rust with median pay of 850,000.",
        insights=[
            InsightDraft(metric_key="volume", statement="49 relevant postings observed.")
        ],
        suggested_title="Data Analyst",
        outlook="Competitive",
        outlook_reason="49 relevant postings observed.",
    )
    warnings = check_numeric_grounding(
        invented_draft, stats, fetched_count=100, unique_count=95
    )
    assert len(warnings) == 3
    assert any("42%" in w for w in warnings)
    assert any("250" in w for w in warnings)
    assert any("850,000" in w for w in warnings)


def test_render_sections_and_json_roundtrip_and_outputs(tmp_path: Path) -> None:
    brief = MarketBrief(
        role="Data Analyst",
        location="Bangalore",
        country_code="in",
        status="ok",
        summary="49 relevant postings analysed.",
        insights=[
            Insight(
                statement="49 relevant postings observed.",
                metric_key="volume",
                confidence="High",
                postings_behind=49,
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
        ),
        hiring_outlook=HiringOutlook(
            rating="Competitive",
            reason="33% posted within 7 days.",
        ),
        stats=MarketStats(
            demand=DemandStats(
                relevant_count=49,
                total_analysed=95,
                total_matches_by_query={"Data Analyst | Bangalore | p1": 635},
                top_titles=[TitleCount(title="Data Analyst", count=18)],
            ),
            salary=SalaryStats(
                currency="INR",
                n_disclosed=6,
                disclosure_share=0.12,
                median=1_275_000.0,
                p25=975_000.0,
                p75=1_687_500.0,
                insufficient_pay_data=False,
            ),
        ),
        run_notes=RunNotes(
            qa_history=[QAPair(question="Which role?", answer="Data Analyst")],
            postings_fetched=100,
            postings_unique=95,
            postings_analysed=95,
            postings_relevant=49,
            total_matches_by_query={"Data Analyst | Bangalore | p1": 635},
        ),
        evidence={"volume": ["101"]},
        evidence_appendix=[
            EvidencePosting(
                id="101",
                title="Data Analyst",
                company="Acme",
                url="https://example.invalid/101",
            )
        ],
    )
    md = render_brief_markdown(brief)
    for heading in (
        "# Talent Market Brief:",
        "## Summary",
        "## Key Insights",
        "## Recommendations",
        "## Hiring Outlook",
        "## Market Metrics",
        "keyword matches, upper bound",
        "## Run Notes & Caveats",
        "## Evidence Map",
        "## Evidence Appendix",
    ):
        assert heading in md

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
    assert (out_dir / "questions.md").exists()
    assert "Data Analyst" in (out_dir / "questions.md").read_text(encoding="utf-8")
