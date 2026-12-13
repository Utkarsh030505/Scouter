"""Thin Streamlit UI adapter for Talent Market Scout (presentation only)."""

from __future__ import annotations

import uuid

import streamlit as st

from scout.agent.nodes.execute_tool_calls import APPROXIMATE_REPLAY_NOTE
from scout.domain.schemas import MarketBrief
from scout.infra.llm_gateway import BudgetExceeded, LLMOutputError, LLMUnavailable
from scout.runner import resume_run, start_run
from scout.ui_helpers import (
    ScoutUIResources,
    build_metrics_tables,
    build_ui_resources,
    confidence_chip_html,
    format_adzuna_quota_text,
    format_node_status,
    format_run_notes_markdown,
    format_salary_recommendation,
    format_sample_basis,
    load_theme_css,
    prepare_download_payloads,
    verify_passcode,
)

st.set_page_config(page_title="Talent Market Scout", layout="centered")


@st.cache_resource
def _get_resources() -> ScoutUIResources:
    return build_ui_resources()


def _execute(
    res: ScoutUIResources, *, raw_request: str | None = None, answers: list[str] | None = None
) -> None:
    st.session_state["last_error"] = None
    with st.status("Running hiring market analysis...", expanded=True) as status_box:

        def _on_update(node_name: str, update: dict) -> None:
            status_box.write(format_node_status(node_name, update))

        try:
            if answers is not None:
                outcome = resume_run(
                    res.graph,
                    st.session_state["thread_id"],
                    answers,
                    on_node_update=_on_update,
                    max_concurrency=res.settings.analyse_max_concurrency,
                )
            else:
                res.gateway.reset_run_counters()
                res.provider.reset_run_state()
                tid = str(uuid.uuid4())
                st.session_state["thread_id"] = tid
                st.session_state["run_count"] += 1
                outcome = start_run(
                    res.graph,
                    raw_request or "",
                    thread_id=tid,
                    on_node_update=_on_update,
                    max_concurrency=res.settings.analyse_max_concurrency,
                )
            st.session_state["last_result"] = outcome
            status_box.update(
                label="Clarification needed" if outcome.interrupted else "Analysis complete",
                state="complete",
                expanded=False,
            )
        except (BudgetExceeded, LLMOutputError, LLMUnavailable) as exc:
            st.session_state["last_error"] = str(exc)
            status_box.update(label="Run stopped", state="error", expanded=True)


def _render_brief_cards(brief: MarketBrief) -> None:
    st.markdown(f"## {brief.role} — {brief.location}")
    st.caption(f"Status: {brief.status} | Country: {brief.country_code or 'unknown'}")
    with st.container(border=True, key="summary_card"):
        st.markdown("### Summary")
        st.markdown(brief.summary)
    with st.container(border=True, key="outlook_dark_card"):
        st.markdown(f"### Hiring Outlook — {brief.hiring_outlook.rating}")
        st.markdown(brief.hiring_outlook.reason)
        st.caption(brief.run_notes.outlook_caveat)
    if brief.insights:
        with st.container(border=True, key="insights_card"):
            st.markdown("### Key Insights")
            for ins in brief.insights:
                st.markdown(ins.statement)
                st.markdown(confidence_chip_html(ins.confidence), unsafe_allow_html=True)
                st.caption(f"{ins.metric_key} | {format_sample_basis(ins)}")
    rec = brief.recommendations
    with st.container(border=True, key="recommendations_card"):
        st.markdown("### Recommendations")
        st.markdown(f"**Suggested Title:** {rec.suggested_title}")
        st.markdown(f"**Target Salary Band:** {format_salary_recommendation(brief)}")
        lead_text = ", ".join(rec.lead_skills) if rec.lead_skills else "None above threshold"
        st.markdown(f"**Lead Skills:** {lead_text}")
        if rec.lead_skills_note:
            st.caption(rec.lead_skills_note)
    tables = build_metrics_tables(brief)
    if tables:
        with st.container(border=True, key="metrics_card"):
            st.markdown("### Market Metrics")
            st.table(tables["summary"])
            col_a, col_b = st.columns(2)
            with col_a:
                if tables["employers"]:
                    st.markdown("**Top Employers**")
                    st.table(tables["employers"][:5])
            with col_b:
                if tables["titles"]:
                    st.markdown("**Top Normalized Titles**")
                    st.table(tables["titles"])
            if tables["skills"]:
                st.markdown("**Top Skills (once per posting)**")
                st.table(tables["skills"])
            if tables["queries"]:
                st.markdown("**Adzuna Query Matches**")
                st.table(tables["queries"])
                st.caption(
                    "Keyword matches in the last 30 days (upper bounds; do not add together)."
                )


def main() -> None:
    css = load_theme_css()
    if css:
        st.markdown(f"<style>{css}</style>", unsafe_allow_html=True)
    defaults = {
        "thread_id": str(uuid.uuid4()),
        "run_count": 0,
        "last_result": None,
        "last_error": None,
    }
    for k, v in defaults.items():
        st.session_state.setdefault(k, v)
    res = _get_resources()
    cfg = res.settings
    st.title("Talent Market Scout")
    st.caption("Evidence-backed hiring briefs grounded in sampled Adzuna postings.")
    with st.sidebar:
        st.markdown("### Session & Quotas")
        st.text(f"Jobs mode: {cfg.jobs_mode}")
        adzuna_slot = st.empty()
        adzuna_slot.text(f"Adzuna calls: {format_adzuna_quota_text(res.call_budget)}")
        runs_slot = st.empty()
        runs_slot.text(f"Session runs: {st.session_state['run_count']} / {cfg.app_max_runs}")
        entered_code = (
            st.text_input("Passcode", type="password", key="passcode_input")
            if cfg.app_passcode and cfg.app_passcode.get_secret_value()
            else ""
        )
    authorized = verify_passcode(cfg, entered_code)
    if not authorized:
        st.warning("Enter the configured access passcode in the sidebar to continue.")
    limit_reached = st.session_state["run_count"] >= cfg.app_max_runs
    result = st.session_state.get("last_result")
    has_interrupt = bool(result is not None and result.interrupted)
    with st.form("scout_request_form"):
        raw_request = st.text_input(
            "Role and location",
            placeholder="e.g. Data Analyst, Bangalore or Engineer, Texas",
        )
        submitted = st.form_submit_button(
            "Run analysis",
            type="secondary" if has_interrupt else "primary",
            disabled=(not authorized or limit_reached),
        )
    if submitted:
        if not raw_request.strip():
            st.warning("Please enter a role and location before starting a run.")
        else:
            _execute(res, raw_request=raw_request.strip())
            adzuna_slot.text(f"Adzuna calls: {format_adzuna_quota_text(res.call_budget)}")
            runs_slot.text(f"Session runs: {st.session_state['run_count']} / {cfg.app_max_runs}")
            if st.session_state.get("last_result") and st.session_state["last_result"].interrupted:
                st.rerun()
            result = st.session_state.get("last_result")
            has_interrupt = bool(result is not None and result.interrupted)
    if st.session_state["last_error"]:
        st.warning(f"Run error: {st.session_state['last_error']}")
    if has_interrupt and result is not None:
        round_label = f" (Round {result.round})" if result.round else ""
        with st.container(border=True, key="clarify_card"):
            st.markdown(f"### Clarify Search Target{round_label}")
            with st.form("clarify_form"):
                answers = [
                    st.text_input(q, key=f"clarify_{result.thread_id}_{result.round}_{i}")
                    for i, q in enumerate(result.questions)
                ]
                if st.form_submit_button("Continue analysis", type="primary"):
                    _execute(res, answers=answers)
                    st.rerun()
    elif result is not None and not result.interrupted:
        brief = result.state.get("brief")
        notes = list(result.state.get("run_notes") or [])
        approx_noted = APPROXIMATE_REPLAY_NOTE in notes or (
            isinstance(brief, MarketBrief) and APPROXIMATE_REPLAY_NOTE in brief.run_notes.notes
        )
        if approx_noted:
            st.info(APPROXIMATE_REPLAY_NOTE)
        if isinstance(brief, MarketBrief):
            _render_brief_cards(brief)
        brief_json, brief_md, evidence_md = prepare_download_payloads(result.state)
        c1, c2 = st.columns(2)
        with c1:
            st.download_button(
                "Download brief.md",
                data=brief_md,
                file_name="brief.md",
                mime="text/markdown",
            )
        with c2:
            st.download_button(
                "Download brief.json",
                data=brief_json,
                file_name="brief.json",
                mime="application/json",
            )
        if isinstance(brief, MarketBrief):
            with st.expander("Run Notes & Caveats"):
                st.markdown(format_run_notes_markdown(brief))
        if brief_md:
            with st.expander("Full Brief (Markdown)"):
                st.markdown(brief_md)
        if evidence_md:
            with st.expander("Evidence Citations"):
                st.markdown(evidence_md)
        st.caption("Job data from [Adzuna](https://www.adzuna.com)")


if __name__ == "__main__":
    main()
