"""Pure presentation and session-wiring helpers for the Streamlit UI (`app.py`)."""

from __future__ import annotations

import hmac
import math
import os
import re
import threading
import uuid
from collections.abc import Callable, MutableMapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from scout.agent.graph import GraphDeps, build_graph, make_checkpointer
from scout.agent.nodes.execute_tool_calls import APPROXIMATE_REPLAY_NOTE
from scout.config import Settings, get_settings
from scout.domain.formatting import (
    clean_query_matches,
    format_days,
    format_percent,
    format_salary_band,
    is_tautological_30d,
    sanitize_url,
    scrub_sensitive_text,
)
from scout.domain.schemas import (
    ConfidenceLevel,
    HiringRequest,
    Insight,
    MarketBrief,
    PlanDecision,
    PlanEdit,
    SearchPlan,
)
from scout.infra.jobs.adzuna import AdzunaProvider
from scout.infra.jobs.cache import AdzunaCallBudget, AdzunaDiskCache
from scout.infra.jobs.fixture import FixtureProvider
from scout.infra.llm_gateway import LLMGateway
from scout.render import render_evidence_markdown

_CONFIDENCE_CHIPS: dict[ConfidenceLevel, str] = {
    "High": '<span class="scout-chip scout-chip-high">High confidence</span>',
    "Medium": '<span class="scout-chip scout-chip-medium">Medium confidence</span>',
    "Low": '<span class="scout-chip scout-chip-low">Low confidence</span>',
}
_DEFAULT_CSS_PATH = Path(__file__).resolve().parents[2] / "assets" / "theme.css"
_REPO_ROOT = Path(__file__).resolve().parents[2]


def load_theme_css(path: Path | None = None) -> str:
    """Read our static UI stylesheet for one-time injection into Streamlit."""
    css_path = path or _DEFAULT_CSS_PATH
    if not css_path.exists():
        return ""
    return css_path.read_text(encoding="utf-8")


def confidence_chip_html(confidence: str) -> str:
    """Return fixed monochrome chip HTML strictly from the allowed enum (no interpolation)."""
    if confidence not in _CONFIDENCE_CHIPS:
        raise ValueError(f"Unsupported confidence level: {confidence!r}")
    return _CONFIDENCE_CHIPS[confidence]  # type: ignore[index]


def format_sample_basis(insight: Insight) -> str:
    """Format an insight's sample count in plain text (no floats)."""
    if insight.base_sample_size is not None and insight.base_sample_size != insight.postings_behind:
        return f"{insight.postings_behind} of {insight.base_sample_size} postings"
    return f"{insight.postings_behind} postings behind"


def format_salary_recommendation(brief: MarketBrief) -> str:
    """Format the Target Salary Band line cleanly for the Recommendations card."""
    sb = brief.recommendations.salary_band
    if sb is None:
        return "Insufficient disclosed pay data"
    band = format_salary_band(sb.p25, sb.median, sb.p75, sb.currency)
    n_disc = (
        sb.n_disclosed
        if sb.n_disclosed is not None
        else (brief.stats.salary.n_disclosed if brief.stats else None)
    )
    sb_conf = sb.confidence or (
        brief.stats.confidence_by_metric.get("salary_range") if brief.stats else None
    )
    if n_disc is not None and sb_conf is not None:
        return f"{band} (based on {n_disc} postings, {sb_conf} confidence)"
    if n_disc is not None:
        return f"{band} (based on {n_disc} postings)"
    return band


def build_metrics_tables(brief: MarketBrief) -> dict[str, list[dict[str, Any]]]:
    """Build clean flat table rows for Market Metrics display in Streamlit."""
    if brief.stats is None:
        return {}
    d = brief.stats.demand
    s = brief.stats.salary
    denom = d.relevant_count
    age_disp = format_days(d.median_age_days) if d.median_age_days is not None else "unknown"
    summary_rows: list[dict[str, Any]] = [
        {
            "Metric": "Sampled Postings",
            "Value": f"{d.relevant_count} relevant of {d.total_analysed} analysed",
        },
        {"Metric": "Distinct Employers", "Value": str(d.distinct_employers)},
        {"Metric": "Median Posting Age", "Value": age_disp},
        {"Metric": "Posted in Last 7 Days", "Value": format_percent(d.share_last_7_days)},
    ]
    if not is_tautological_30d(d.share_last_30_days, d.search_window_days):
        summary_rows.append(
            {"Metric": "Posted in Last 30 Days", "Value": format_percent(d.share_last_30_days)}
        )
    pay_val = (
        f"Insufficient ({s.n_disclosed} of {denom}, {format_percent(s.disclosure_share)})"
        if s.insufficient_pay_data
        else (
            f"{s.n_disclosed} of {denom} ({format_percent(s.disclosure_share)}) — "
            f"{format_salary_band(s.p25 or 0, s.median or 0, s.p75 or 0, s.currency)}"
        )
    )
    summary_rows.append({"Metric": f"Compensation ({s.currency}, {s.period})", "Value": pay_val})

    query_rows = [
        {"Query": q, "Keyword Matches (Upper Bound)": f"{cnt:,}"}
        for q, cnt in clean_query_matches(d.total_matches_by_query).items()
    ]
    title_rows = [{"Normalized Title": t.title, "Count": t.count} for t in d.top_titles]
    employer_rows = [{"Employer": e.name, "Postings": e.count} for e in d.top_employers]
    skill_rows = [
        {
            "Skill": sk.skill,
            "Postings": f"{sk.n_postings} of {denom}",
            "Share": format_percent(sk.share),
        }
        for sk in brief.stats.top_skills
        if sk.n_postings >= 2
    ]
    return {
        "summary": summary_rows,
        "queries": query_rows,
        "titles": title_rows,
        "employers": employer_rows,
        "skills": skill_rows,
    }


@dataclass
class ScoutUIResources:
    """Cached graph and collaborator bundle held once per Streamlit runtime."""

    settings: Settings
    gateway: Any
    provider: Any
    call_budget: Any
    graph: Any
    total_runs: int = 0
    active_threads: set[str] = field(default_factory=set)
    demo_threads: set[str] = field(default_factory=set)
    _thread_lock: threading.Lock = field(default_factory=threading.Lock, repr=False, compare=False)


def acquire_thread_flight(resources: ScoutUIResources, thread_id: str | None) -> bool:
    """Claim the process-level in-flight lock for `thread_id` (False if already running)."""
    if not thread_id:
        return False
    with resources._thread_lock:
        if thread_id in resources.active_threads:
            return False
        resources.active_threads.add(thread_id)
        return True


def release_thread_flight(resources: ScoutUIResources, thread_id: str | None) -> None:
    """Release the process-level in-flight lock for `thread_id`."""
    if not thread_id:
        return
    with resources._thread_lock:
        resources.active_threads.discard(thread_id)


def is_thread_in_flight(resources: ScoutUIResources, thread_id: str | None) -> bool:
    """Return True if `thread_id` is actively executing in the current server process."""
    if not thread_id:
        return False
    with resources._thread_lock:
        return thread_id in resources.active_threads


def try_claim_total_run(resources: ScoutUIResources, max_total_runs: int) -> bool:
    """Atomically claim one slot against `APP_MAX_TOTAL_RUNS` (0 = unlimited)."""
    limit = max(0, int(max_total_runs))
    with resources._thread_lock:
        if limit > 0 and resources.total_runs >= limit:
            return False
        resources.total_runs += 1
        return True


def remaining_total_runs(resources: ScoutUIResources, max_total_runs: int) -> int | None:
    """Return remaining process-wide runs under `max_total_runs`, or `None` if unlimited."""
    limit = max(0, int(max_total_runs))
    if limit <= 0:
        return None
    with resources._thread_lock:
        return max(0, limit - resources.total_runs)


def is_total_run_limit_reached(resources: ScoutUIResources, max_total_runs: int) -> bool:
    """Return True once the process-wide `APP_MAX_TOTAL_RUNS` limit is reached."""
    rem = remaining_total_runs(resources, max_total_runs)
    return rem is not None and rem <= 0


def format_total_runs_text(resources: ScoutUIResources, max_total_runs: int) -> str:
    """Return sidebar status text showing process-wide runs remaining cleanly."""
    rem = remaining_total_runs(resources, max_total_runs)
    if rem is None:
        return "Demo runs remaining: unlimited"
    limit = max(0, int(max_total_runs))
    return f"Demo runs remaining: {rem} / {limit}"


def mark_demo_thread(resources: ScoutUIResources, thread_id: str | None) -> None:
    """Record a `thread_id` as a fixture-backed demo fallback run."""
    if not thread_id:
        return
    with resources._thread_lock:
        resources.demo_threads.add(thread_id)


def is_demo_thread(resources: ScoutUIResources, thread_id: str | None) -> bool:
    """Return True if `thread_id` was produced by the FixtureProvider demo fallback."""
    if not thread_id:
        return False
    with resources._thread_lock:
        return thread_id in resources.demo_threads


def bridge_streamlit_secrets(
    secrets: Any,
    *,
    environ: MutableMapping[str, str] | None = None,
) -> int:
    """Copy unset scalar keys from `st.secrets` into `os.environ` safely."""
    target = environ if environ is not None else os.environ
    if secrets is None:
        return 0
    try:
        keys = list(secrets.keys())
    except Exception:
        return 0
    populated = 0
    for key in keys:
        if not isinstance(key, str) or not key.strip():
            continue
        existing = target.get(key)
        if existing is not None and str(existing).strip():
            continue
        try:
            val = secrets[key]
        except Exception:
            continue
        if isinstance(val, bool):
            target[key] = "true" if val else "false"
            populated += 1
        elif isinstance(val, (str, int, float)):
            target[key] = str(val)
            populated += 1
    return populated


def apply_deployed_mode_policy(settings: Settings) -> Settings:
    """Force `jobs_mode='replay'` in deployed mode unless `allow_live_jobs=True`."""
    if settings.deployed and not settings.allow_live_jobs and settings.jobs_mode != "replay":
        return settings.model_copy(update={"jobs_mode": "replay"})
    return settings


def has_configured_passcode(settings: Settings) -> bool:
    """Return True only when a non-empty `APP_PASSCODE` is configured."""
    return bool(settings.app_passcode and settings.app_passcode.get_secret_value().strip())


def requires_passcode_lockdown(settings: Settings) -> bool:
    """Refuse deployed startup without APP_PASSCODE unless ALLOW_PUBLIC_ACCESS=true."""
    if not settings.deployed:
        return False
    return not has_configured_passcode(settings) and not settings.allow_public_access


def cooldown_remaining_seconds(last_run_at: float | None, now: float, cooldown_seconds: int) -> int:
    """Return whole seconds remaining before the next per-session run is permitted."""
    cooldown = max(0, int(cooldown_seconds))
    if last_run_at is None or cooldown <= 0:
        return 0
    elapsed = float(now) - float(last_run_at)
    if elapsed < 0 or elapsed >= cooldown:
        return 0
    return max(1, math.ceil(cooldown - elapsed))


def load_pregenerated_samples(repo_root: Path | None = None) -> list[dict[str, str]]:
    """Load committed Markdown samples locally without making any provider or LLM calls."""
    root = repo_root or _REPO_ROOT
    specs = [
        (
            "Data Analyst — Bangalore",
            root / "samples" / "run_clear" / "brief.md",
            None,
        ),
        (
            "Software Engineer — Austin, Texas",
            root / "samples" / "run_ambiguous" / "brief.md",
            root / "samples" / "run_ambiguous" / "questions.md",
        ),
    ]
    loaded: list[dict[str, str]] = []
    for label, brief_path, questions_path in specs:
        if not brief_path.is_file():
            continue
        questions_md = ""
        if questions_path is not None and questions_path.is_file():
            questions_md = questions_path.read_text(encoding="utf-8")
        loaded.append(
            {
                "label": label,
                "markdown": brief_path.read_text(encoding="utf-8"),
                "questions_markdown": questions_md,
            }
        )
    return loaded


def has_deployed_live_credentials(settings: Settings) -> bool:
    """Return True when Gemini key and Adzuna id+key are all non-empty."""
    required = (settings.gemini_api_key, settings.adzuna_app_id, settings.adzuna_app_key)
    return all(bool(item and item.get_secret_value().strip()) for item in required)


def extract_settings_secrets(settings: Settings) -> tuple[str, ...]:
    """Collect configured non-empty secret strings so error formatters can scrub them."""
    values: list[str] = []
    for secret_field in (
        settings.gemini_api_key,
        settings.adzuna_app_id,
        settings.adzuna_app_key,
        settings.app_passcode,
    ):
        if secret_field is not None:
            raw = secret_field.get_secret_value().strip()
            if raw:
                values.append(raw)
    return tuple(values)


def build_ui_resources() -> ScoutUIResources:
    """Construct settings, budget/cache provider, LLMGateway, and MemorySaver graph."""
    settings = apply_deployed_mode_policy(get_settings())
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


def format_adzuna_quota_text(call_budget: AdzunaCallBudget | None) -> str:
    """Return human-readable Adzuna call usage string without exposing keys."""
    if call_budget is None:
        return "0 used (no budget tracker)"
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
    if node_name == "review_plan":
        if update.get("status") == "cancelled":
            return "Plan review: cancelled by user"
        if update.get("plan_review_error"):
            return f"Plan review: re-prompting ({update['plan_review_error']})"
        if update.get("plan_edits_note"):
            return f"Plan review: {update['plan_edits_note']}"
        return "Plan review: search plan approved"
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
            f"Batching: {sum(len(b) for b in batches)} posting(s) across {len(batches)} batch(es)"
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


_THREAD_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_UI_RESOURCE_FACTORY: Callable[[], ScoutUIResources] | None = None


def set_ui_resource_factory(factory: Callable[[], ScoutUIResources] | None) -> None:
    """Register or clear the optional UI resource factory seam for offline tests."""
    global _UI_RESOURCE_FACTORY
    _UI_RESOURCE_FACTORY = factory


def get_ui_resource_factory() -> Callable[[], ScoutUIResources] | None:
    """Return the registered UI resource factory seam, if any."""
    return _UI_RESOURCE_FACTORY


def normalize_thread_id_param(raw_value: Any) -> str | None:
    """Validate and normalize a compact `thread_id` from query params or session state."""
    candidate = raw_value[0] if isinstance(raw_value, list) and raw_value else raw_value
    if not isinstance(candidate, str):
        return None
    cleaned = candidate.strip()
    if not _THREAD_ID_RE.fullmatch(cleaned):
        return None
    return cleaned


def extract_clarify_round_cap_note(state: dict[str, Any]) -> tuple[str | None, list[str]]:
    """Return `(round_cap_note, assumptions)` when the clarification round limit was hit."""
    brief = state.get("brief")
    notes: list[str] = [str(n) for n in (state.get("run_notes") or [])]
    assumptions: list[str] = [str(a) for a in (state.get("assumptions") or [])]
    if isinstance(brief, MarketBrief):
        notes.extend(brief.run_notes.notes)
        if not assumptions:
            assumptions = list(brief.run_notes.assumptions)
    cap_note = next(
        (
            note
            for note in notes
            if "clarification round limit" in note.lower()
            or "plan review error limit" in note.lower()
        ),
        None,
    )
    return cap_note, assumptions


_scrub_sensitive_text = scrub_sensitive_text


_ADZUNA_UNAVAILABLE_MARKERS = (
    "rate_limited",
    "429",
    "402",
    "403",
    "cap reached",
    "usage limit",
    "quota",
)


def is_adzuna_unavailable_failure(
    state: dict[str, Any],
    brief: MarketBrief | None = None,
) -> bool:
    """Return True when a run ended due to Adzuna rate/usage limits or total API failure."""
    status = str(state.get("status") or (brief.status if isinstance(brief, MarketBrief) else ""))
    if status != "insufficient_data":
        return False
    if isinstance(brief, MarketBrief):
        fetch_errors = list(brief.run_notes.fetch_errors)
        unique = int(brief.run_notes.postings_unique)
        summary = brief.summary.lower()
    else:
        fetch_errors = [str(e) for e in (state.get("fetch_errors") or [])]
        unique = len(state.get("postings") or [])
        summary = ""
    if summary.startswith("data source unavailable"):
        return True
    if unique == 0 and bool(fetch_errors):
        return True
    joined_errors = " ".join(fetch_errors).lower()
    return any(marker in joined_errors for marker in _ADZUNA_UNAVAILABLE_MARKERS)


def build_demo_request(failed_state: dict[str, Any]) -> tuple[str, str | None]:
    """Select a fixture-compatible hiring request matching the user's failed query when possible."""
    req = failed_state.get("request")
    raw = str(failed_state.get("raw_request") or "").strip()
    if isinstance(req, HiringRequest):
        cc = (req.country_code or "").strip().lower()
        role_lower = req.role.lower()
        if cc == "us" and any(k in role_lower for k in ("software", "engineer", "developer")):
            return f"{req.role}, {req.location}", None
        if cc == "in" and "analyst" in role_lower:
            return f"{req.role}, {req.location}", None
        if cc == "us":
            return (
                "Software Engineer, Austin, Texas",
                (
                    "Sample demo fixtures cover US Software Engineer roles "
                    f"(substituted for {req.role})."
                ),
            )
        return (
            "Data Analyst, Bangalore",
            f"Sample demo fixtures cover Bangalore Data Analyst and US Software Engineer "
            f"roles (substituted for {req.role}, {req.location}).",
        )
    low = raw.lower()
    if any(tok in low for tok in ("texas", "austin", "software", "engineer", "us")):
        return "Software Engineer, Austin, Texas", None
    return "Data Analyst, Bangalore", None


def run_demo_fixture_fallback(
    resources: ScoutUIResources,
    failed_state: dict[str, Any],
    *,
    on_node_update: Callable[[str, dict[str, Any]], None] | None = None,
) -> str:
    """Rerun with committed FixtureProvider and return the checkpointed demo `thread_id`."""
    from scout.runner import resume_run, start_run

    demo_provider = FixtureProvider(
        description_max_chars=resources.settings.description_max_chars,
    )
    demo_settings = resources.settings.model_copy(
        update={"jobs_mode": "replay", "review_plan": False}
    )
    checkpointer = getattr(resources.graph, "checkpointer", None) or make_checkpointer()
    demo_graph = build_graph(
        GraphDeps(
            settings=demo_settings,
            llm_gateway=resources.gateway,
            jobs_provider=demo_provider,
            call_budget=None,
        ),
        checkpointer=checkpointer,
    )
    if hasattr(resources.gateway, "reset_run_counters"):
        resources.gateway.reset_run_counters()

    demo_request, substitution_note = build_demo_request(failed_state)
    demo_tid = f"demo-{uuid.uuid4().hex[:12]}"
    demo_notes = ["DEMO DATA, not live: rendered from committed sample fixtures."]
    if substitution_note:
        demo_notes.append(substitution_note)

    outcome = start_run(
        demo_graph,
        demo_request,
        thread_id=demo_tid,
        review_plan=False,
        on_node_update=on_node_update,
        max_concurrency=resources.settings.analyse_max_concurrency,
    )
    req = failed_state.get("request")
    if outcome.interrupted and outcome.questions:
        answer_hint = (
            f"{req.role}, {req.location}"
            if isinstance(req, HiringRequest)
            else "Data Analyst, Bangalore"
        )
        outcome = resume_run(
            demo_graph,
            demo_tid,
            [answer_hint for _ in outcome.questions],
            on_node_update=on_node_update,
            max_concurrency=resources.settings.analyse_max_concurrency,
        )
    config = {"configurable": {"thread_id": demo_tid}}
    patch: dict[str, Any] = {"run_notes": demo_notes}
    brief = outcome.state.get("brief")
    if isinstance(brief, MarketBrief):
        updated_notes = [*brief.run_notes.notes, *demo_notes]
        updated_brief = brief.model_copy(
            update={
                "run_notes": brief.run_notes.model_copy(update={"notes": updated_notes}),
            }
        )
        patch["brief"] = updated_brief
    demo_graph.update_state(config, patch)
    mark_demo_thread(resources, demo_tid)
    return demo_tid


def format_friendly_error(
    error: str | Exception | None,
    *,
    secrets_to_scrub: tuple[str, ...] = (),
) -> str:
    """Map raw graph/provider/LLM errors to a safe UI message without paths, keys, or traces."""
    raw = str(error or "").strip()
    exc_type = type(error).__name__ if isinstance(error, BaseException) else ""
    lowered = f"{exc_type} {raw}".lower()
    if "gemini_api_key" in lowered or "google_api_key" in lowered:
        return (
            "Required LLM credentials are missing. "
            "Configure GEMINI_API_KEY in secrets or .env before starting a run."
        )
    if (
        "adzuna_app_id" in lowered
        or "adzuna_app_key" in lowered
        or "required in live mode" in lowered
    ):
        return (
            "Required Adzuna credentials are missing for live mode. "
            "Configure ADZUNA_APP_ID and ADZUNA_APP_KEY or switch to replay mode."
        )
    if "adzuna" in lowered and any(
        marker in lowered
        for marker in ("429", "rate limit", "rate_limited", "cap reached", "usage")
    ):
        return "Live job data is temporarily unavailable. Please try again later."
    if "budgetexceeded" in lowered or "budget" in lowered or "quota" in lowered or "429" in lowered:
        return (
            "LLM call budget or daily quota was reached before completing the analysis. "
            "Please wait for quota reset or raise the configured budget before retrying."
        )
    if (
        "llmunavailable" in lowered
        or "temporarily unavailable" in lowered
        or "503" in lowered
        or "timeout" in lowered
    ):
        return (
            "The language model service is temporarily unavailable or timed out. "
            "Please try running your request again in a moment."
        )
    if "llmoutputerror" in lowered or "invalid structured output" in lowered:
        return (
            "The language model returned invalid structured output after repair retries. "
            "Please try running your request again."
        )
    if "adzuna" in lowered or "job search" in lowered or "jobs provider" in lowered:
        return (
            "The job data provider failed during search. "
            "Please verify your mode/cache settings and try again."
        )
    if not raw:
        return "An unexpected error occurred during execution. Please try starting a new search."
    cleaned = _scrub_sensitive_text(raw.splitlines()[0].strip().strip("\"'"), secrets_to_scrub)
    if len(cleaned) > 240:
        cleaned = cleaned[:237].rstrip() + "..."
    return f"Run could not complete cleanly: {cleaned}"


def parse_title_variants_csv(raw_text: str) -> list[str]:
    """Split comma-separated title variant text cleanly into stripped strings."""
    return [part.strip() for part in raw_text.split(",") if part.strip()]


def _coerce_search_plan(raw_plan: SearchPlan | dict[str, Any]) -> SearchPlan:
    if isinstance(raw_plan, SearchPlan):
        return raw_plan
    return SearchPlan.model_validate(raw_plan)


def summarize_plan_changes(
    original: SearchPlan | dict[str, Any],
    *,
    title_variants_text: str,
    location_query: str,
    max_days_old: int,
    target_postings: int,
) -> list[str]:
    """Return human-readable summary lines describing pending edits against `original`."""
    plan = _coerce_search_plan(original)
    edited_variants = parse_title_variants_csv(title_variants_text)
    edited_location = location_query.strip()
    changes: list[str] = []
    if edited_variants != plan.title_variants:
        changes.append(f"Title variants: {plan.title_variants} -> {edited_variants}")
    if edited_location != plan.location_query:
        changes.append(f"Location query: {plan.location_query!r} -> {edited_location!r}")
    if int(max_days_old) != plan.max_days_old:
        changes.append(f"Max days old: {plan.max_days_old} -> {int(max_days_old)}")
    if int(target_postings) != plan.target_postings:
        changes.append(f"Target postings: {plan.target_postings} -> {int(target_postings)}")
    return changes


def build_plan_decision_from_inputs(
    original: SearchPlan | dict[str, Any],
    *,
    action: str,
    title_variants_text: str,
    location_query: str,
    max_days_old: int,
    target_postings: int,
) -> PlanDecision:
    """Build a typed `PlanDecision` from UI/form values (`approve`, `edit`, or `cancel`)."""
    if action == "cancel":
        return PlanDecision(action="cancel", plan=None)
    changes = summarize_plan_changes(
        original,
        title_variants_text=title_variants_text,
        location_query=location_query,
        max_days_old=max_days_old,
        target_postings=target_postings,
    )
    if not changes:
        return PlanDecision(action="approve", plan=None)
    return PlanDecision(
        action="edit",
        plan=PlanEdit(
            title_variants=parse_title_variants_csv(title_variants_text),
            location_query=location_query.strip(),
            max_days_old=int(max_days_old),
            target_postings=int(target_postings),
        ),
    )
