"""Unit, design-token, WCAG contrast, and security audit tests for Streamlit UI helpers."""
from __future__ import annotations

import ast
import tomllib
from pathlib import Path

import pytest
import streamlit.config as st_config

from scout.config import Settings
from scout.domain.schemas import (
    DemandStats,
    EmployerCount,
    EvidencePosting,
    HiringOutlook,
    Insight,
    MarketBrief,
    MarketStats,
    Recommendations,
    RunNotes,
    SalaryBand,
    SalaryStats,
    SkillCount,
    TitleCount,
)
from scout.infra.jobs.cache import AdzunaCallBudget
from scout.ui_helpers import (
    build_metrics_tables,
    confidence_chip_html,
    format_adzuna_quota_text,
    format_salary_recommendation,
    format_sample_basis,
    load_theme_css,
    prepare_download_payloads,
    verify_passcode,
)


def _srgb_channel(c: int) -> float:
    x = c / 255.0
    return x / 12.92 if x <= 0.03928 else ((x + 0.055) / 1.055) ** 2.4


def _relative_luminance(hex_color: str) -> float:
    clean = hex_color.lstrip("#")
    r, g, b = int(clean[0:2], 16), int(clean[2:4], 16), int(clean[4:6], 16)
    return (
        0.2126 * _srgb_channel(r)
        + 0.7152 * _srgb_channel(g)
        + 0.0722 * _srgb_channel(b)
    )


def _contrast_ratio(fg_hex: str, bg_hex: str) -> float:
    l1 = _relative_luminance(fg_hex)
    l2 = _relative_luminance(bg_hex)
    lighter, darker = max(l1, l2), min(l1, l2)
    return (lighter + 0.05) / (darker + 0.05)


def test_confidence_chip_html_allows_only_fixed_enum() -> None:
    high = confidence_chip_html("High")
    med = confidence_chip_html("Medium")
    low = confidence_chip_html("Low")
    assert "scout-chip-high" in high and "High confidence" in high
    assert "scout-chip-medium" in med and "Medium confidence" in med
    assert "scout-chip-low" in low and "Low confidence" in low

    for bad in ("high", "UNKNOWN", "<script>alert(1)</script>", "Low<img src=x>", ""):
        with pytest.raises(ValueError, match="Unsupported confidence"):
            confidence_chip_html(bad)


def test_app_py_uses_unsafe_allow_html_only_with_static_css_and_fixed_markup() -> None:
    src = Path("app.py").read_text(encoding="utf-8")
    tree = ast.parse(src)
    allowed_calls: list[str] = []

    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        has_unsafe_true = any(
            kw.arg == "unsafe_allow_html"
            and isinstance(kw.value, ast.Constant)
            and kw.value.value is True
            for kw in node.keywords
        )
        if not has_unsafe_true:
            continue
        # Inspect positional first arg passed to unsafe st.markdown(...)
        assert node.args, "Expected explicit first argument on unsafe_allow_html call."
        arg0 = ast.unparse(node.args[0])
        allowed_calls.append(arg0)
        is_allowed = (
            arg0 == "DARK_CARD_MARKER_HTML"
            or arg0 == "confidence_chip_html(ins.confidence)"
            or arg0 in {'f"<style>{css}</style>"', "f'<style>{css}</style>'"}
        )
        assert is_allowed, f"Forbidden dynamic unsafe_allow_html argument in app.py: {arg0}"

    assert len(allowed_calls) == 3
    assert "DARK_CARD_MARKER_HTML" in allowed_calls
    assert "confidence_chip_html(ins.confidence)" in allowed_calls
    assert load_theme_css().strip() != ""


def test_wcag_aa_contrast_and_no_supabase_branding_in_ui() -> None:
    assert _contrast_ratio("#171717", "#3ecf8e") >= 4.5  # emerald button dark label (~9.2:1)
    assert _contrast_ratio("#707070", "#ffffff") >= 4.5  # muted caption on white (~5.0:1)
    assert _contrast_ratio("#707070", "#fafafa") >= 4.5  # muted Low chip on soft bg (~4.8:1)
    assert _contrast_ratio("#ffffff", "#1c1c1c") >= 7.0  # dark card text (~17.0:1)
    assert _contrast_ratio("#b2b2b2", "#1c1c1c") >= 7.0  # dark card muted caveat (~8.4:1)

    ui_paths = [
        Path("app.py"),
        Path("src/scout/ui_helpers.py"),
        Path("assets/theme.css"),
        Path(".streamlit/config.toml"),
    ]
    for path in ui_paths:
        content = path.read_text(encoding="utf-8").lower()
        assert "supabase" not in content, f"Brand mark found in UI file {path}"


def test_streamlit_config_toml_uses_supported_theme_keys() -> None:
    cfg = tomllib.loads(Path(".streamlit/config.toml").read_text(encoding="utf-8"))
    theme = cfg["theme"]
    supported = set(st_config.get_options_for_section("theme").keys())
    unknown = set(theme.keys()) - supported
    assert not unknown, f"Unsupported Streamlit theme keys: {unknown}"
    assert theme["primaryColor"] == "#3ecf8e"
    assert theme["backgroundColor"] == "#ffffff"
    assert theme["secondaryBackgroundColor"] == "#fafafa"
    assert theme["textColor"] == "#171717"
    assert theme["buttonRadius"] == "6px"
    assert max(theme["headingFontWeights"]) <= 500


def test_sidebar_quota_passcode_tables_and_url_sanitization(tmp_path: Path) -> None:
    uncapped = AdzunaCallBudget(tmp_path / "uncapped", cap=0)
    assert format_adzuna_quota_text(uncapped) == "0 used (no cap)"

    capped = AdzunaCallBudget(tmp_path / "capped", cap=17)
    capped.record_call()
    assert format_adzuna_quota_text(capped) == "1/17 used (16 remaining)"

    open_settings = Settings(_env_file=None, app_passcode=None)
    assert verify_passcode(open_settings, "") is True
    locked_settings = Settings(_env_file=None, app_passcode="secret-42")
    assert verify_passcode(locked_settings, "wrong") is False
    assert verify_passcode(locked_settings, "secret-42") is True

    brief = MarketBrief(
        role="Data Analyst",
        location="Bangalore",
        country_code="in",
        status="ok",
        summary="Sample summary.",
        insights=[
            Insight(
                statement="SQL in 16 of 67 sampled postings.",
                metric_key="skills_top",
                confidence="Medium",
                postings_behind=16,
                base_sample_size=67,
            )
        ],
        recommendations=Recommendations(
            suggested_title="Data Analyst",
            salary_band=SalaryBand(
                currency="INR",
                p25=750_000,
                median=950_000,
                p75=1_500_000,
                n_disclosed=23,
                confidence="Medium",
            ),
            lead_skills=["SQL"],
        ),
        hiring_outlook=HiringOutlook(rating="Competitive", reason="63 employers, 21% recent."),
        stats=MarketStats(
            demand=DemandStats(
                relevant_count=67,
                total_analysed=131,
                distinct_employers=63,
                search_window_days=30,
                median_age_days=23.0,
                share_last_7_days=0.21,
                share_last_30_days=0.58,
                top_employers=[EmployerCount(name="Acme", count=3)],
                top_titles=[TitleCount(title="Data Analyst", count=41)],
                total_matches_by_query={"Data Analyst": 213},
            ),
            salary=SalaryStats(
                currency="INR",
                n_disclosed=23,
                disclosure_share=0.34,
                p25=750_000.0,
                median=950_000.0,
                p75=1_500_000.0,
                insufficient_pay_data=False,
            ),
            top_skills=[SkillCount(skill="SQL", n_postings=16, share=0.24)],
            confidence_by_metric={"salary_range": "Medium"},
        ),
        run_notes=RunNotes(),
        evidence_appendix=[
            EvidencePosting(
                id="1",
                title="Data Analyst",
                company="Acme",
                url="https://www.adzuna.in/details/1?utm_source=SECRET123",
            )
        ],
    )
    assert format_sample_basis(brief.insights[0]) == "16 of 67 postings"
    assert "(based on 23 postings, Medium confidence)" in format_salary_recommendation(brief)
    tables = build_metrics_tables(brief)
    assert all(row["Metric"] != "Posted in Last 30 Days" for row in tables["summary"])
    j_str, _, ev_str = prepare_download_payloads({"brief": brief, "brief_markdown": "md"})
    assert "utm_source" not in j_str
    assert "utm_source" not in ev_str
