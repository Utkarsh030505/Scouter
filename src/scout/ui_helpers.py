"""Pure presentation and session-wiring helpers for the Streamlit UI (`app.py`)."""
from __future__ import annotations

import hmac
from dataclasses import dataclass
from typing import Any

from scout.agent.graph import GraphDeps, build_graph, make_checkpointer
from scout.agent.nodes.execute_tool_calls import APPROXIMATE_REPLAY_NOTE
from scout.config import Settings, get_settings
from scout.domain.formatting import sanitize_url
from scout.domain.schemas import MarketBrief
from scout.infra.jobs.adzuna import AdzunaProvider
from scout.infra.jobs.cache import AdzunaCallBudget, AdzunaDiskCache
from scout.infra.llm_gateway import LLMGateway
from scout.render import render_evidence_markdown


@dataclass
class ScoutUIResources:
    """Cached graph and collaborator bundle held once per Streamlit runtime."""

    settings: Settings
    gateway: LLMGateway
    provider: AdzunaProvider
    call_budget: AdzunaCallBudget
    graph: Any


def build_ui_resources() -> ScoutUIResources:
    """Construct settings, budget/cache provider, LLMGateway, and MemorySaver graph."""
    settings = get_settings()
    app_id = settings.adzuna_app_id.get_secret_value() if settings.adzuna_app_id else ""
    app_key = settings.adzuna_app_key.get_secret_value() if settings.adzuna_app_key else ""
    call_budget = AdzunaCallBudget(settings.cache_dir, settings.adzuna_call_cap)
    provider = AdzunaProvider(
        app_id=app_id,
        app_key=app_key,
        base_url=settings.adzuna_base_url,
        timeout_seconds=settings.adzuna_timeout_seconds,
        retries=settings.adzuna_provider_retries,
        mode=settings.jobs_mode,
        disk_cache=AdzunaDiskCache(settings.cache_dir),
        call_budget=call_budget,
        description_max_chars=settings.description_max_chars,
    )
    gateway = LLMGateway(settings)
    deps = GraphDeps(
        settings=settings,
        llm_gateway=gateway,
        jobs_provider=provider,
        call_budget=call_budget,
    )
    graph = build_graph(deps, checkpointer=make_checkpointer())
    return ScoutUIResources(
        settings=settings,
        gateway=gateway,
        provider=provider,
        call_budget=call_budget,
        graph=graph,
    )


def verify_passcode(settings: Settings, entered: str) -> bool:
    """Constant-time check against APP_PASSCODE (True when passcode is unset)."""
    secret = settings.app_passcode.get_secret_value() if settings.app_passcode else ""
    if not secret:
        return True
    return hmac.compare_digest(entered, secret)


def format_adzuna_quota_text(call_budget: AdzunaCallBudget) -> str:
    """Return human-readable Adzuna call usage string without exposing keys."""
    used = call_budget.used()
    remaining = call_budget.remaining()
    if remaining is None:
        return f"{used} used (no cap)"
    return f"{used}/{call_budget.cap} used ({remaining} remaining)"


def format_node_status(node_name: str, update: dict[str, Any]) -> str:
    """Format a single node progress line for Streamlit `st.status`."""
    if node_name == "intake":
        req = update.get("request")
        role = req.role if req else "?"
        country = req.country_code if req else "?"
        clarify = update.get("needs_clarification")
        return f"Intake: role={role}, country={country}, needs_clarification={clarify}"
    if node_name == "clarify":
        return f"Clarification: recorded {len(update.get('qa_history', []))} answer(s)"
    if node_name == "plan_search":
        plan = update.get("plan")
        variants = len(plan.title_variants) if plan else 0
        return f"Search plan: {variants} title variant(s)"
    if node_name == "fetch_agent":
        ai_msg = update.get("fetch_ai_message")
        calls = len(getattr(ai_msg, "tool_calls", None) or [])
        return f"Fetch planner: queued {calls} tool call(s)"
    if node_name == "execute_tool_calls":
        raw = update.get("raw_fetched_count", 0)
        errs = len(update.get("fetch_errors", []))
        approx = APPROXIMATE_REPLAY_NOTE in (update.get("run_notes") or [])
        suffix = " (approximate cache replay)" if approx else ""
        return f"Job search: fetched {raw} raw posting(s), errors={errs}{suffix}"
    if node_name == "assess":
        return f"Sufficiency check: {update.get('relevant_prefilter_count', 0)} prefilter match(es)"
    if node_name == "broaden":
        return f"Broadening search: attempt {update.get('fetch_attempts', '?')}"
    if node_name == "plan_batches":
        batches = update.get("batches", [])
        return (
            f"Batching: {sum(len(b) for b in batches)} posting(s) "
            f"across {len(batches)} batch(es)"
        )
    if node_name == "analyse_batch":
        res = (update.get("batch_results") or [None])[0]
        if res is not None:
            return (
                f"Analysed batch {res.batch_id + 1}: "
                f"{len(res.items)} item(s), unanalysed={len(res.unanalysed_refs)}"
            )
    if node_name == "compute_stats":
        stats = update.get("stats")
        rel = stats.demand.relevant_count if stats else "?"
        return f"Analytics: {rel} relevant posting(s) quantified"
    if node_name in ("write_brief", "insufficient"):
        return f"Brief synthesis ({node_name}): status={update.get('status', '?')}"
    return f"Completed step: {node_name}"


def prepare_download_payloads(state: dict[str, Any]) -> tuple[str, str, str]:
    """Return sanitized `(brief_json_str, brief_md_str, evidence_md_str)` for UI downloads."""
    brief = state.get("brief")
    brief_md = str(state.get("brief_markdown") or "")
    if isinstance(brief, MarketBrief):
        sanitized_appendix = [
            item.model_copy(update={"url": sanitize_url(item.url)})
            for item in brief.evidence_appendix
        ]
        safe_brief = brief.model_copy(update={"evidence_appendix": sanitized_appendix})
        return (
            safe_brief.model_dump_json(indent=2),
            brief_md,
            render_evidence_markdown(safe_brief),
        )
    return ("{}", brief_md, "")


def format_run_notes_markdown(brief: MarketBrief) -> str:
    """Format RunNotes fields cleanly as Markdown for UI expander display."""
    rn = brief.run_notes
    lines = [
        f"- **Pipeline Counts:** fetched={rn.postings_fetched}, unique={rn.postings_unique}, "
        f"analysed={rn.postings_analysed}, relevant={rn.postings_relevant}, "
        f"unanalysed={rn.unanalysed_count}, failed_batches={rn.failed_batches}, "
        f"fetch_attempts={rn.fetch_attempts}",
        f"- **Pay Filters:** predicted_excluded={rn.predicted_salaries_excluded}, "
        f"outliers_dropped={rn.outliers_dropped}",
        f"- **Outlook Caveat:** {rn.outlook_caveat}",
        f"- **Pay Caveat:** {rn.pay_caveat}",
        f"- **Skills Caveat:** {rn.snippet_caveat}",
    ]
    if rn.qa_history:
        lines.append("- **Clarifications:**")
        for idx, pair in enumerate(rn.qa_history, 1):
            lines.append(f"  {idx}. {pair.question} -> {pair.answer}")
    if rn.assumptions:
        lines.append("- **Assumptions:**")
        lines.extend(f"  - {item}" for item in rn.assumptions)
    if rn.degradations:
        lines.append("- **Degradations & Warnings:**")
        lines.extend(f"  - {item}" for item in rn.degradations)
    if rn.fetch_errors:
        lines.append("- **Fetch Errors:**")
        lines.extend(f"  - {item}" for item in rn.fetch_errors)
    seen: set[str] = set()
    notes_unique = [n for n in rn.notes if not (n in seen or seen.add(n))]  # type: ignore[func-returns-value]
    if notes_unique:
        lines.append("- **Processing Notes:**")
        lines.extend(f"  - {item}" for item in notes_unique)
    return "\n".join(lines)
