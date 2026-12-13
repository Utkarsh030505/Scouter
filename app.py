"""Thin Streamlit UI adapter for Talent Market Scout (presentation only)."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from typing import Any

import streamlit as st

from scout.agent.nodes.execute_tool_calls import APPROXIMATE_REPLAY_NOTE
from scout.domain.schemas import MarketBrief, SearchPlan
from scout.runner import (
    DEFAULT_INTERRUPT_KIND,
    ThreadInspection,
    inspect_thread,
    resume_run,
    start_run,
)
from scout.ui_helpers import (
    ScoutUIResources,
    acquire_thread_flight,
    apply_deployed_mode_policy,
    bridge_streamlit_secrets,
    build_metrics_tables,
    build_plan_decision_from_inputs,
    build_ui_resources,
    confidence_chip_html,
    extract_clarify_round_cap_note,
    extract_settings_secrets,
    format_adzuna_quota_text,
    format_friendly_error,
    format_node_status,
    format_run_notes_markdown,
    format_salary_recommendation,
    format_sample_basis,
    get_ui_resource_factory,
    has_configured_passcode,
    is_thread_in_flight,
    load_theme_css,
    normalize_thread_id_param,
    prepare_download_payloads,
    release_thread_flight,
    summarize_plan_changes,
    verify_passcode,
)

st.set_page_config(page_title="Talent Market Scout", layout="centered")


@st.cache_resource
def _get_resources(
    _factory: Callable[[], ScoutUIResources] | None = None,
) -> ScoutUIResources:
    bridge_streamlit_secrets(getattr(st, "secrets", None))
    resolved = _factory or get_ui_resource_factory() or build_ui_resources
    return resolved()


def clear_ui_cache() -> None:
    """Clear cached UI resources across module and AppTest runners so tests start clean."""
    _get_resources.clear()
    st.cache_resource.clear()


def _sync_thread_id() -> str | None:
    """Resolve `active_thread_id` preferring `st.query_params`, falling back to `session_state`."""
    qp_tid = normalize_thread_id_param(st.query_params.get("thread_id"))
    ss_tid = normalize_thread_id_param(st.session_state.get("thread_id"))
    active = qp_tid or ss_tid
    if active:
        st.session_state["thread_id"] = active
    return active


def _execute_start(
    res: ScoutUIResources, raw_request: str, *, review_plan: bool | None = None
) -> None:
    """Start a fresh graph run guarded against duplicate submissions."""
    tid = str(uuid.uuid4())
    if st.session_state.get("is_running") or not acquire_thread_flight(res, tid):
        return
    st.session_state["is_running"] = True
    st.session_state["thread_id"] = tid
    st.query_params["thread_id"] = tid
    st.session_state["fallback_error"] = None
    st.session_state["run_count"] += 1

    with st.status("Running hiring market analysis...", expanded=True) as status_box:

        def _on_update(node_name: str, update: dict[str, Any]) -> None:
            status_box.write(format_node_status(node_name, update))

        try:
            if hasattr(res.gateway, "reset_run_counters"):
                res.gateway.reset_run_counters()
            if hasattr(res.provider, "reset_run_state"):
                res.provider.reset_run_state()
            outcome = start_run(
                res.graph,
                raw_request,
                thread_id=tid,
                review_plan=review_plan,
                on_node_update=_on_update,
                max_concurrency=res.settings.analyse_max_concurrency,
            )
            status_box.update(
                label="Input needed" if outcome.interrupted else "Analysis complete",
                state="complete",
                expanded=False,
            )
        except Exception as exc:
            secrets_tuple = extract_settings_secrets(res.settings)
            st.session_state["fallback_error"] = (
                tid,
                format_friendly_error(exc, secrets_to_scrub=secrets_tuple),
            )
            status_box.update(label="Run stopped", state="error", expanded=True)
        finally:
            release_thread_flight(res, tid)
            st.session_state["is_running"] = False


def _execute_resume(res: ScoutUIResources, thread_id: str, resume_value: Any) -> None:
    """Resume a paused graph thread guarded against process-wide duplicate submissions."""
    if st.session_state.get("is_running") or not acquire_thread_flight(res, thread_id):
        return
    st.session_state["is_running"] = True
    st.session_state["thread_id"] = thread_id
    st.query_params["thread_id"] = thread_id
    st.session_state["fallback_error"] = None

    with st.status("Resuming hiring market analysis...", expanded=True) as status_box:

        def _on_update(node_name: str, update: dict[str, Any]) -> None:
            status_box.write(format_node_status(node_name, update))

        try:
            outcome = resume_run(
                res.graph,
                thread_id,
                resume_value,
                on_node_update=_on_update,
                max_concurrency=res.settings.analyse_max_concurrency,
            )
            status_box.update(
                label="Further input needed" if outcome.interrupted else "Analysis complete",
                state="complete",
                expanded=False,
            )
        except Exception as exc:
            secrets_tuple = extract_settings_secrets(res.settings)
            st.session_state["fallback_error"] = (
                thread_id,
                format_friendly_error(exc, secrets_to_scrub=secrets_tuple),
            )
            status_box.update(label="Run stopped", state="error", expanded=True)
        finally:
            release_thread_flight(res, thread_id)
            st.session_state["is_running"] = False


def _render_clarify_interrupt(res: ScoutUIResources, inspection: ThreadInspection) -> None:
    """Render the clarification form for `kind='clarify'` interrupts."""
    round_label = f" (Round {inspection.round})" if inspection.round else ""
    with st.container(border=True, key="clarify_card"):
        st.markdown(f"### Clarify Search Target{round_label}")
        form_key = f"clarify_form_{inspection.thread_id}_{inspection.round or 0}"
        with st.form(form_key):
            answers = [
                st.text_input(
                    q,
                    key=f"clarify_{inspection.thread_id}_{inspection.round}_{i}",
                )
                for i, q in enumerate(inspection.questions)
            ]
            submitted_answers = st.form_submit_button(
                "Continue analysis",
                type="primary",
                disabled=bool(st.session_state.get("is_running")),
            )
        if submitted_answers:
            _execute_resume(res, inspection.thread_id, answers)
            st.rerun()


def _render_plan_review_interrupt(res: ScoutUIResources, inspection: ThreadInspection) -> None:
    """Render the editable search-plan review panel for `kind='plan_review'` interrupts."""
    payload = inspection.interrupt_payload or {}
    raw_plan = payload.get("plan")
    plan = (
        raw_plan
        if isinstance(raw_plan, SearchPlan)
        else SearchPlan.model_validate(raw_plan or {"title_variants": [""], "location_query": ""})
    )
    estimate = payload.get("estimate") or {}
    round_num = inspection.round or payload.get("round") or 1
    err_msg = payload.get("error")
    in_flight = bool(st.session_state.get("is_running")) or is_thread_in_flight(
        res, inspection.thread_id
    )

    with st.container(border=True, key="plan_review_card"):
        st.markdown(f"### Review Search Plan (Round {round_num})")
        st.caption(
            f"Estimated Adzuna calls: {estimate.get('adzuna_calls', '?')} "
            f"(per-attempt cap: {estimate.get('call_cap', '?')})"
        )
        if plan.what_or or plan.distance is not None:
            st.caption(f"Read-only filters: what_or={plan.what_or}, distance={plan.distance}")
        if err_msg:
            st.error(str(err_msg))

        key_prefix = f"{inspection.thread_id}_{round_num}"
        variants_str = st.text_input(
            "Title variants (comma-separated, max 4)",
            value=", ".join(plan.title_variants),
            key=f"plan_variants_{key_prefix}",
        )
        location_val = st.text_input(
            "Location query",
            value=plan.location_query,
            key=f"plan_location_{key_prefix}",
        )
        col_days, col_target = st.columns(2)
        with col_days:
            days_val = int(
                st.number_input(
                    "Max days old (1–365)",
                    value=int(plan.max_days_old),
                    step=1,
                    key=f"plan_days_{key_prefix}",
                )
            )
        with col_target:
            target_val = int(
                st.number_input(
                    "Target postings (min 10)",
                    value=int(plan.target_postings),
                    step=10,
                    key=f"plan_target_{key_prefix}",
                )
            )

        diff_lines = summarize_plan_changes(
            plan,
            title_variants_text=variants_str,
            location_query=location_val,
            max_days_old=days_val,
            target_postings=target_val,
        )
        if diff_lines:
            st.info("Planned changes:\n" + "\n".join(f"- {line}" for line in diff_lines))
        else:
            st.caption("No changes — will fetch using the generated plan above.")

        c_approve, c_cancel = st.columns(2)
        with c_approve:
            approve_clicked = st.button(
                "Approve and fetch",
                type="primary",
                disabled=in_flight,
                key=f"approve_plan_{key_prefix}",
            )
        with c_cancel:
            cancel_clicked = st.button(
                "Cancel run",
                type="secondary",
                disabled=in_flight,
                key=f"cancel_plan_{key_prefix}",
            )

        if approve_clicked:
            decision = build_plan_decision_from_inputs(
                plan,
                action="approve",
                title_variants_text=variants_str,
                location_query=location_val,
                max_days_old=days_val,
                target_postings=target_val,
            )
            _execute_resume(res, inspection.thread_id, decision)
            st.rerun()
        elif cancel_clicked:
            decision = build_plan_decision_from_inputs(
                plan,
                action="cancel",
                title_variants_text=variants_str,
                location_query=location_val,
                max_days_old=days_val,
                target_postings=target_val,
            )
            _execute_resume(res, inspection.thread_id, decision)
            st.rerun()


UI_INTERRUPT_HANDLERS: dict[str, Callable[[ScoutUIResources, ThreadInspection], None]] = {
    DEFAULT_INTERRUPT_KIND: _render_clarify_interrupt,
    "plan_review": _render_plan_review_interrupt,
}


def dispatch_ui_interrupt(res: ScoutUIResources, inspection: ThreadInspection) -> None:
    """Render an active interrupt using the registered handler for its `kind`."""
    kind = inspection.interrupt_kind or DEFAULT_INTERRUPT_KIND
    handler = UI_INTERRUPT_HANDLERS.get(kind)
    if handler is None:
        st.error(f"Unsupported pause kind '{kind}'. Start a new search to reset.")
        return
    handler(res, inspection)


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


def _render_completed_state(state: dict[str, Any]) -> None:
    """Render round-cap notes, cancelled state, replay notice, brief cards, and downloads."""
    if state.get("status") == "cancelled":
        st.markdown("## Search Cancelled")
        st.info(
            "Run cancelled by user during plan review before fetching job postings "
            "(0 Adzuna API calls used; no brief was generated)."
        )
        notes = list(state.get("run_notes") or [])
        if notes:
            with st.expander("Run Notes"):
                st.markdown("\n".join(f"- {note}" for note in notes))
        return

    cap_note, assumptions = extract_clarify_round_cap_note(state)
    if cap_note:
        note_parts = [cap_note]
        if assumptions:
            note_parts.append("Assumptions used: " + "; ".join(assumptions))
        st.warning("\n\n".join(note_parts))

    brief = state.get("brief")
    notes = list(state.get("run_notes") or [])
    approx_noted = APPROXIMATE_REPLAY_NOTE in notes or (
        isinstance(brief, MarketBrief) and APPROXIMATE_REPLAY_NOTE in brief.run_notes.notes
    )
    if approx_noted:
        st.info(APPROXIMATE_REPLAY_NOTE)
    if isinstance(brief, MarketBrief):
        _render_brief_cards(brief)

    brief_json, brief_md, evidence_md = prepare_download_payloads(state)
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


def main(resource_factory: Callable[[], ScoutUIResources] | None = None) -> None:
    """Render the Streamlit Talent Market Scout workspace."""
    css = load_theme_css()
    if css:
        st.markdown(f"<style>{css}</style>", unsafe_allow_html=True)
    st.session_state.setdefault("thread_id", None)
    st.session_state.setdefault("run_count", 0)
    st.session_state.setdefault("is_running", False)
    st.session_state.setdefault("fallback_error", None)

    bridge_streamlit_secrets(getattr(st, "secrets", None))
    res = _get_resources(resource_factory)
    cfg = apply_deployed_mode_policy(res.settings)
    secrets_tuple = extract_settings_secrets(cfg)
    st.title("Talent Market Scout")
    st.caption("Evidence-backed hiring briefs grounded in sampled Adzuna postings.")
    with st.sidebar:
        st.markdown("### Session & Quotas")
        st.text(f"Jobs mode: {cfg.jobs_mode}")
        st.text(f"Adzuna calls: {format_adzuna_quota_text(res.call_budget)}")
        st.text(f"Session runs: {st.session_state['run_count']} / {cfg.app_max_runs}")
        passcode_configured = has_configured_passcode(cfg)
        entered_code = (
            st.text_input("Passcode", type="password", key="passcode_input")
            if passcode_configured
            else ""
        )

    if cfg.deployed and cfg.jobs_mode == "replay":
        st.info(
            "Deployed in replay mode — searches use pre-recorded postings "
            "(0 live Adzuna API calls)."
        )

    if cfg.deployed and not passcode_configured:
        st.error(
            "Deployed mode requires APP_PASSCODE to be configured before starting analysis. "
            "Set APP_PASSCODE in Streamlit secrets."
        )
        st.caption("Job data from [Adzuna](https://www.adzuna.com)")
        return

    authorized = verify_passcode(cfg, entered_code)
    if not authorized:
        msg = (
            "Incorrect access passcode. Please try again."
            if entered_code
            else "Enter the configured access passcode in the sidebar to continue."
        )
        st.warning(msg)
        st.caption("Job data from [Adzuna](https://www.adzuna.com)")
        return

    active_thread_id = _sync_thread_id()
    is_running = bool(st.session_state.get("is_running")) or is_thread_in_flight(
        res, active_thread_id
    )
    inspection = inspect_thread(
        res.graph,
        active_thread_id,
        is_running=is_running,
    )
    is_awaiting_input = inspection.phase in {"awaiting_clarification", "awaiting_plan_review"}
    limit_reached = int(st.session_state["run_count"]) >= cfg.app_max_runs

    with st.form("scout_request_form"):
        raw_request = st.text_input(
            "Role and location",
            placeholder="e.g. Data Analyst, Bangalore or Engineer, Texas",
        )
        review_plan_enabled = st.checkbox(
            "Review search plan before fetching",
            value=bool(cfg.review_plan),
            key="review_plan_checkbox",
        )
        submitted = st.form_submit_button(
            "Run analysis",
            type="secondary" if is_awaiting_input else "primary",
            disabled=(not authorized or limit_reached or is_running),
        )
    if submitted:
        if not raw_request.strip():
            st.warning("Please enter a role and location before starting a run.")
        elif limit_reached:
            st.warning("Session run limit reached.")
        else:
            _execute_start(res, raw_request.strip(), review_plan=review_plan_enabled)
            st.rerun()

    fallback_error = st.session_state.get("fallback_error")
    fallback_for_thread = (
        fallback_error[1]
        if isinstance(fallback_error, tuple)
        and len(fallback_error) == 2
        and fallback_error[0] == active_thread_id
        else None
    )

    if inspection.phase == "error" or fallback_for_thread:
        err_text = (
            format_friendly_error(inspection.error_message, secrets_to_scrub=secrets_tuple)
            if inspection.phase == "error"
            else str(fallback_for_thread)
        )
        st.error(err_text)
    elif is_awaiting_input:
        dispatch_ui_interrupt(res, inspection)
    elif inspection.phase == "running":
        st.info("Analysis is currently running for this thread.")
    elif inspection.phase == "done":
        _render_completed_state(inspection.state)
    st.caption("Job data from [Adzuna](https://www.adzuna.com)")


if __name__ == "__main__":
    main()
