"""Thin Streamlit UI adapter for Talent Market Scout (U1 functional baseline)."""
from __future__ import annotations

import uuid

import streamlit as st

from scout.agent.nodes.execute_tool_calls import APPROXIMATE_REPLAY_NOTE
from scout.infra.llm_gateway import BudgetExceeded, LLMOutputError, LLMUnavailable
from scout.runner import resume_run, start_run
from scout.ui_helpers import (
    ScoutUIResources,
    build_ui_resources,
    format_adzuna_quota_text,
    format_node_status,
    format_run_notes_markdown,
    prepare_download_payloads,
    verify_passcode,
)

st.set_page_config(page_title="Talent Market Scout", layout="centered")


@st.cache_resource
def _get_resources() -> ScoutUIResources:
    return build_ui_resources()


def _init_session() -> None:
    st.session_state.setdefault("thread_id", str(uuid.uuid4()))
    st.session_state.setdefault("run_count", 0)
    st.session_state.setdefault("last_result", None)
    st.session_state.setdefault("last_error", None)


def _execute_pipeline(
    res: ScoutUIResources,
    *,
    raw_request: str | None = None,
    answers: list[str] | None = None,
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
                new_tid = str(uuid.uuid4())
                st.session_state["thread_id"] = new_tid
                st.session_state["run_count"] += 1
                outcome = start_run(
                    res.graph,
                    raw_request or "",
                    thread_id=new_tid,
                    on_node_update=_on_update,
                    max_concurrency=res.settings.analyse_max_concurrency,
                )
            st.session_state["last_result"] = outcome
            label = "Clarification needed" if outcome.interrupted else "Analysis complete"
            status_box.update(label=label, state="complete", expanded=False)
        except (BudgetExceeded, LLMOutputError, LLMUnavailable) as exc:
            st.session_state["last_error"] = str(exc)
            status_box.update(label="Run stopped", state="error", expanded=True)


def main() -> None:
    _init_session()
    res = _get_resources()
    cfg = res.settings

    st.title("Talent Market Scout")
    st.caption("Evidence-backed hiring market intelligence from real job postings.")

    with st.sidebar:
        st.subheader("Runtime Limits")
        st.text(f"Jobs mode: {cfg.jobs_mode}")
        st.text(f"Adzuna calls: {format_adzuna_quota_text(res.call_budget)}")
        st.text(f"Session runs: {st.session_state['run_count']} / {cfg.app_max_runs}")
        entered_code = ""
        if cfg.app_passcode and cfg.app_passcode.get_secret_value():
            entered_code = st.text_input("Passcode", type="password", key="passcode_input")

    authorized = verify_passcode(cfg, entered_code)
    if not authorized:
        st.warning("Enter the configured access passcode in the sidebar to run analyses.")

    limit_reached = st.session_state["run_count"] >= cfg.app_max_runs
    with st.form("scout_request_form"):
        raw_request = st.text_input(
            "Hiring request",
            placeholder="e.g. Data Analyst, Bangalore  or  Engineer, Texas",
        )
        submitted = st.form_submit_button(
            "Run analysis",
            type="primary",
            disabled=(not authorized or limit_reached),
        )

    if submitted:
        cleaned = raw_request.strip()
        if not cleaned:
            st.error("Please enter a role and location before starting a run.")
        else:
            _execute_pipeline(res, raw_request=cleaned)

    if st.session_state["last_error"]:
        st.error(f"Run error: {st.session_state['last_error']}")

    result = st.session_state.get("last_result")
    if result is not None and result.interrupted:
        round_label = f" (Round {result.round})" if result.round else ""
        st.subheader(f"Clarify Search Target{round_label}")
        with st.form("clarify_form"):
            answers = [
                st.text_input(q, key=f"clarify_{result.thread_id}_{result.round}_{idx}")
                for idx, q in enumerate(result.questions)
            ]
            resumed = st.form_submit_button("Continue analysis", type="primary")
        if resumed:
            _execute_pipeline(res, answers=answers)
            st.rerun()

    elif result is not None and not result.interrupted:
        brief = result.state.get("brief")
        notes = list(result.state.get("run_notes") or [])
        if APPROXIMATE_REPLAY_NOTE in notes or (
            brief and APPROXIMATE_REPLAY_NOTE in brief.run_notes.notes
        ):
            st.warning(APPROXIMATE_REPLAY_NOTE)

        brief_json, brief_md, evidence_md = prepare_download_payloads(result.state)
        col1, col2 = st.columns(2)
        with col1:
            st.download_button(
                "Download brief.md",
                data=brief_md,
                file_name="brief.md",
                mime="text/markdown",
            )
        with col2:
            st.download_button(
                "Download brief.json",
                data=brief_json,
                file_name="brief.json",
                mime="application/json",
            )

        with st.expander("Brief (Markdown)", expanded=True):
            st.markdown(brief_md)
        if brief is not None:
            with st.expander("Run Notes & Caveats"):
                st.markdown(format_run_notes_markdown(brief))
        if evidence_md:
            with st.expander("Evidence Citations"):
                st.markdown(evidence_md)


if __name__ == "__main__":
    main()
