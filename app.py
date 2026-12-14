"""Thin Streamlit UI adapter for Talent Market Scout (presentation only)."""

from __future__ import annotations

import time
import uuid
from collections.abc import Callable
from typing import Any

import streamlit as st

from scout.agent.nodes.execute_tool_calls import APPROXIMATE_REPLAY_NOTE
from scout.agent.prompts import MAX_RAW_REQUEST_CHARS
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
    cooldown_remaining_seconds,
    extract_clarify_round_cap_note,
    extract_settings_secrets,
    format_adzuna_quota_text,
    format_friendly_error,
    format_node_status,
    format_run_notes_markdown,
    format_salary_recommendation,
    format_sample_basis,
    format_total_runs_text,
    get_ui_resource_factory,
    has_configured_passcode,
    has_deployed_live_credentials,
    is_adzuna_unavailable_failure,
    is_demo_thread,
    is_thread_in_flight,
    is_total_run_limit_reached,
    load_pregenerated_samples,
    load_theme_css,
    normalize_thread_id_param,
    prepare_download_payloads,
    release_thread_flight,
    requires_passcode_lockdown,
    run_demo_fixture_fallback,
    summarize_plan_changes,
    try_claim_total_run,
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
    res: ScoutUIResources,
    raw_request: str,
    *,
    max_total_runs: int = 0,
    cooldown_seconds: int = 20,
    review_plan: bool | None = None,
) -> None:
    """Start a fresh graph run guarded against duplicate submissions, cooldowns, and caps."""
    if (
        cooldown_remaining_seconds(
            st.session_state.get("last_run_at"), time.monotonic(), cooldown_seconds
        )
        > 0
    ):
        return
    tid = str(uuid.uuid4())
    if st.session_state.get("is_running") or not acquire_thread_flight(res, tid):
        return
    if not try_claim_total_run(res, max_total_runs):
        release_thread_flight(res, tid)
        st.warning("This demo has reached its usage limit")
        return
    bounded_request = raw_request.strip()[:MAX_RAW_REQUEST_CHARS]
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
                bounded_request,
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
            st.session_state["last_run_at"] = time.monotonic()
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
            st.session_state["last_run_at"] = time.monotonic()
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


def _render_brief_cards(brief: MarketBrief, *, is_demo: bool = False) -> None:
    heading = (
        f"## [DEMO DATA, not live] {brief.role} — {brief.location}"
        if is_demo
        else f"## {brief.role} — {brief.location}"
    )
    st.markdown(heading)
    status_prefix = "DEMO DATA, not live | " if is_demo else ""
    st.caption(
        f"{status_prefix}Status: {brief.status} | Country: {brief.country_code or 'unknown'}"
    )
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


def _execute_demo_fallback(res: ScoutUIResources, failed_state: dict[str, Any]) -> None:
    """Run committed sample fixtures when deployed live search fails and focus the new thread."""
    if st.session_state.get("is_running"):
        return
    st.session_state["is_running"] = True
    st.session_state["fallback_error"] = None
    with st.status("Loading committed demo data...", expanded=True) as status_box:

        def _on_update(node_name: str, update: dict[str, Any]) -> None:
            status_box.write(format_node_status(node_name, update))

        try:
            demo_tid = run_demo_fixture_fallback(res, failed_state, on_node_update=_on_update)
            st.session_state["thread_id"] = demo_tid
            st.query_params["thread_id"] = demo_tid
            status_box.update(label="Demo data ready", state="complete", expanded=False)
        except Exception as exc:
            secrets_tuple = extract_settings_secrets(res.settings)
            st.session_state["fallback_error"] = (
                st.session_state.get("thread_id") or "",
                format_friendly_error(exc, secrets_to_scrub=secrets_tuple),
            )
            status_box.update(label="Demo load stopped", state="error", expanded=True)
        finally:
            st.session_state["is_running"] = False


def _render_sample_results() -> None:
    """Render committed sample briefs directly from disk with zero provider or LLM calls."""
    samples = load_pregenerated_samples()
    if not samples:
        return
    st.markdown("## Sample results")
    st.info(
        "Pre-generated sample, not live — showing committed sample outputs from "
        "samples/ (0 API calls)."
    )
    tabs = st.tabs([item["label"] for item in samples])
    for tab, item in zip(tabs, samples, strict=True):
        with tab:
            st.caption("Pre-generated sample, not live")
            with st.container(border=True):
                if item["questions_markdown"]:
                    with st.expander("Clarifying Questions Exchanged"):
                        st.markdown(item["questions_markdown"])
                st.markdown(item["markdown"])


def _render_completed_state(res: ScoutUIResources, cfg: Any, inspection: ThreadInspection) -> None:
    """Render round-cap notes, failures/demo fallback, brief cards, and downloads."""
    state = inspection.state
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
    brief_notes = list(brief.run_notes.notes) if isinstance(brief, MarketBrief) else []
    all_notes = [*notes, *brief_notes]
    is_demo = is_demo_thread(res, inspection.thread_id) or any(
        "demo data, not live" in n.lower() for n in all_notes
    )

    if is_adzuna_unavailable_failure(state, brief):
        st.error("Live job data is temporarily unavailable. Please try again later.")
        total_exhausted = is_total_run_limit_reached(res, cfg.app_max_total_runs)
        if cfg.deployed and not total_exhausted and has_deployed_live_credentials(cfg):
            if st.button(
                "Show demo data",
                type="secondary",
                disabled=bool(st.session_state.get("is_running")),
                key=f"show_demo_{inspection.thread_id}",
            ):
                _execute_demo_fallback(res, state)
                st.rerun()
        _render_sample_results()
        return

    if is_demo:
        st.warning("DEMO DATA, not live — showing committed sample job fixtures.")

    approx_noted = APPROXIMATE_REPLAY_NOTE in all_notes and not is_demo
    if approx_noted:
        st.info(APPROXIMATE_REPLAY_NOTE)
    if isinstance(brief, MarketBrief):
        _render_brief_cards(brief, is_demo=is_demo)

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
    st.session_state.setdefault("last_run_at", None)

    bridge_streamlit_secrets(getattr(st, "secrets", None))
    res = _get_resources(resource_factory)
    cfg = apply_deployed_mode_policy(res.settings)
    secrets_tuple = extract_settings_secrets(cfg)
    st.title("Talent Market Scout")
    st.caption("Evidence-backed hiring briefs grounded in sampled Adzuna postings.")
    with st.sidebar:
        st.markdown("### Session & Quotas")
        st.text(f"Jobs mode: {cfg.jobs_mode}")
        if cfg.jobs_mode == "live":
            st.text("Live data: Adzuna")
        st.text(f"Adzuna calls: {format_adzuna_quota_text(res.call_budget)}")
        st.text(f"Session runs: {st.session_state['run_count']} / {cfg.app_max_runs}")
        st.text(format_total_runs_text(res, cfg.app_max_total_runs))
        if cfg.deployed or cfg.app_max_total_runs > 0:
            st.caption("Process counters reset when the app restarts.")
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

    if requires_passcode_lockdown(cfg):
        st.error(
            "Deployed mode requires APP_PASSCODE to be configured before starting analysis "
            "(unless ALLOW_PUBLIC_ACCESS=true is explicitly set)."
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

    missing_live_creds = (
        cfg.deployed and cfg.jobs_mode == "live" and not has_deployed_live_credentials(cfg)
    )
    if missing_live_creds:
        st.error(
            "Required API credentials are missing for live mode. "
            "Configure deployment secrets before starting a run."
        )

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
    total_limit_reached = is_total_run_limit_reached(res, cfg.app_max_total_runs)
    cooldown_rem = cooldown_remaining_seconds(
        st.session_state.get("last_run_at"),
        time.monotonic(),
        cfg.app_run_cooldown_seconds,
    )
    if total_limit_reached:
        st.warning("This demo has reached its usage limit")
    elif (
        cooldown_rem > 0
        and not limit_reached
        and not missing_live_creds
        and not is_running
        and not is_awaiting_input
    ):
        st.info(
            f"Please wait {cooldown_rem}s before starting another search "
            f"({cfg.app_run_cooldown_seconds}s per-session pause)."
        )

    with st.form("scout_request_form"):
        raw_request = st.text_input(
            "Role and location",
            placeholder="e.g. Data Analyst, Bangalore or Engineer, Texas",
            max_chars=MAX_RAW_REQUEST_CHARS,
        )
        review_plan_enabled = st.checkbox(
            "Review search plan before fetching",
            value=bool(cfg.review_plan),
            key="review_plan_checkbox",
        )
        submitted = st.form_submit_button(
            "Run analysis",
            type="secondary" if is_awaiting_input else "primary",
            disabled=(
                not authorized
                or missing_live_creds
                or limit_reached
                or total_limit_reached
                or cooldown_rem > 0
                or is_running
            ),
        )
    if submitted:
        if missing_live_creds:
            st.error(
                "Required API credentials are missing for live mode. "
                "Configure deployment secrets before starting a run."
            )
        elif not raw_request.strip():
            st.warning("Please enter a role and location before starting a run.")
        elif total_limit_reached:
            st.warning("This demo has reached its usage limit")
        elif limit_reached:
            st.warning("Session run limit reached.")
        elif cooldown_rem > 0:
            st.info(f"Please wait {cooldown_rem}s before starting another search.")
        else:
            _execute_start(
                res,
                raw_request.strip(),
                max_total_runs=cfg.app_max_total_runs,
                cooldown_seconds=cfg.app_run_cooldown_seconds,
                review_plan=review_plan_enabled,
            )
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
        _render_sample_results()
    elif is_awaiting_input:
        dispatch_ui_interrupt(res, inspection)
    elif inspection.phase == "running":
        st.info("Analysis is currently running for this thread.")
    elif inspection.phase == "done":
        _render_completed_state(res, cfg, inspection)
    elif total_limit_reached or missing_live_creds or limit_reached:
        _render_sample_results()
    st.caption("Job data from [Adzuna](https://www.adzuna.com)")


if __name__ == "__main__":
    main()
