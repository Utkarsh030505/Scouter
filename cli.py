"""Terminal CLI adapter for Talent Market Scout (presentation only)."""

from __future__ import annotations

import argparse
import logging
import sys
import time
from pathlib import Path
from typing import Any

from scout.agent.graph import GraphDeps, build_graph, make_checkpointer
from scout.agent.nodes.execute_tool_calls import APPROXIMATE_REPLAY_NOTE
from scout.config import JobsMode, get_settings
from scout.domain.schemas import PlanDecision, PlanEdit
from scout.infra.jobs.adzuna import AdzunaProvider
from scout.infra.jobs.cache import AdzunaCallBudget, AdzunaDiskCache
from scout.infra.jobs.fixture import FixtureProvider
from scout.infra.llm_gateway import BudgetExceeded, LLMGateway, LLMOutputError, LLMUnavailable
from scout.runner import (
    DEFAULT_INTERRUPT_KIND,
    RunResult,
    resume_run,
    start_run,
    write_brief_outputs,
)


def _build_default_graph(*, offline: bool, jobs_mode: JobsMode | None = None):
    settings = get_settings()
    if jobs_mode is not None:
        settings = settings.model_copy(update={"jobs_mode": jobs_mode})

    call_budget: AdzunaCallBudget | None = None
    if offline:
        provider = FixtureProvider(description_max_chars=settings.description_max_chars)
    else:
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
    return settings, gateway, build_graph(deps, checkpointer=make_checkpointer())


def _print_node_progress(node_name: str, update: dict[str, Any]) -> None:
    if node_name == "intake":
        req = update.get("request")
        clarify = update.get("needs_clarification")
        role = req.role if req else "?"
        country = req.country_code if req else "?"
        print(f"  [intake] role={role!r} country={country!r} needs_clarification={clarify}")
    elif node_name == "clarify":
        print(f"  [clarify] recorded {len(update.get('qa_history', []))} answer(s)")
    elif node_name == "plan_search":
        plan = update.get("plan")
        variants = len(plan.title_variants) if plan else 0
        days = plan.max_days_old if plan else "?"
        print(f"  [plan_search] variants={variants} max_days_old={days}")
    elif node_name == "review_plan":
        if update.get("status") == "cancelled":
            print("  [review_plan] cancelled by user")
        elif update.get("plan_review_error"):
            print(f"  [review_plan] invalid edit: {update['plan_review_error']}")
        elif update.get("plan_edits_note"):
            print(f"  [review_plan] {update['plan_edits_note']}")
        else:
            print("  [review_plan] approved")
    elif node_name == "fetch_agent":
        ai_msg = update.get("fetch_ai_message")
        calls = getattr(ai_msg, "tool_calls", None) or []
        arg_keys = ("country", "what", "where", "page", "results_per_page", "max_days_old")
        summary = [{k: tc.get("args", {}).get(k) for k in arg_keys} for tc in calls]
        print(f"  [fetch_agent] tool_calls={len(calls)} parallel={len(calls) > 1} args={summary}")
    elif node_name == "execute_tool_calls":
        raw = update.get("raw_fetched_count", 0)
        calls = update.get("api_calls_used", "?")
        errs = len(update.get("fetch_errors", []))
        print(f"  [execute_tool_calls] raw={raw} api_calls_used={calls} errors={errs}")
        if APPROXIMATE_REPLAY_NOTE in (update.get("run_notes") or []):
            print(f"  WARNING: {APPROXIMATE_REPLAY_NOTE}")
    elif node_name == "assess":
        print(f"  [assess] prefilter_relevant={update.get('relevant_prefilter_count', 0)}")
    elif node_name == "broaden":
        print(f"  [broaden] attempt={update.get('fetch_attempts', '?')}")
    elif node_name == "plan_batches":
        batches = update.get("batches", [])
        total = sum(len(b) for b in batches)
        print(f"  [plan_batches] batches={len(batches)} postings={total}")
    elif node_name == "analyse_batch":
        res = (update.get("batch_results") or [None])[0]
        if res is not None:
            print(
                f"  [analyse_batch] batch={res.batch_id} items={len(res.items)} "
                f"unanalysed={len(res.unanalysed_refs)} failed={res.failed}"
            )
    elif node_name == "compute_stats":
        stats = update.get("stats")
        rel = stats.demand.relevant_count if stats else "?"
        print(f"  [compute_stats] relevant={rel}")
    elif node_name in ("write_brief", "insufficient"):
        print(f"  [{node_name}] status={update.get('status', '?')}")
    else:
        print(f"  [{node_name}]")


def _print_summary(state: dict[str, Any], *, out_dir: Path | None, elapsed_s: float) -> None:
    brief = state.get("brief")
    print(f"\n=== Scout Brief Complete ({elapsed_s:.1f}s) ===")
    print(f"Status: {state.get('status', 'unknown')}")
    if state.get("status") == "cancelled":
        print("Search cancelled by user before fetching postings (0 API calls used; no brief).")
        if out_dir is not None:
            print(f"Outputs saved to: {out_dir}")
        return
    if brief is not None:
        print(f"Target: {brief.role} — {brief.location}")
        print(f"Suggested Title: {brief.recommendations.suggested_title}")
        print(f"Outlook: {brief.hiring_outlook.rating} — {brief.hiring_outlook.reason}")
        print(
            f"Insights: {len(brief.insights)} | Evidence postings: {len(brief.evidence_appendix)}"
        )
        if brief.run_notes.degradations:
            print("Degradations / Warnings:")
            for deg in brief.run_notes.degradations:
                print(f"  - {deg}")
        if APPROXIMATE_REPLAY_NOTE in brief.run_notes.notes:
            print(f"WARNING: {APPROXIMATE_REPLAY_NOTE}")
    print(f"Outputs saved to: {out_dir}")


def _configure_console_encoding() -> None:
    """Reconfigure stdout/stderr to UTF-8 with replacement on Windows cp1252 consoles."""
    for stream in (sys.stdout, sys.stderr):
        reconf = getattr(stream, "reconfigure", None)
        if callable(reconf):
            try:
                reconf(encoding="utf-8", errors="replace")
            except (OSError, ValueError):
                pass


class _CliInterruptAbort(Exception):
    """Signals an intentional CLI abort from an interrupt handler."""

    def __init__(self, code: int) -> None:
        super().__init__(str(code))
        self.code = code


def _prompt_clarify_interrupt(
    result: RunResult,
    pending_answers: list[str] | None,
) -> list[str]:
    round_label = f" (round {result.round})" if result.round else ""
    print(f"\nClarifying questions{round_label}:")
    if pending_answers is not None:
        for idx, question in enumerate(result.questions, 1):
            print(f"  {idx}. {question}")
        if len(pending_answers) != len(result.questions):
            print(
                f"Error: expected {len(result.questions)} answer(s) for clarifying "
                f"questions{round_label}, got {len(pending_answers)} via --answer. "
                "Aborting before any job-search API call.",
                file=sys.stderr,
            )
            raise _CliInterruptAbort(1)
        answers = list(pending_answers)
        pending_answers.clear()
        for idx, ans in enumerate(answers, 1):
            print(f"  Answer {idx}: {ans}")
        return answers

    answers: list[str] = []
    for idx, question in enumerate(result.questions, 1):
        print(f"  {idx}. {question}")
        answers.append(input(f"  Answer {idx}: ").strip())
    return answers


def _prompt_plan_review_interrupt(
    result: RunResult,
    _pending_answers: list[str] | None = None,
    *,
    approve_plan: bool = False,
) -> PlanDecision | dict[str, Any]:
    payload = result.interrupt_payload or {}
    plan_obj = payload.get("plan")
    if hasattr(plan_obj, "model_dump"):
        plan_data = plan_obj.model_dump()
    elif isinstance(plan_obj, dict):
        plan_data = dict(plan_obj)
    else:
        plan_data = {
            "title_variants": [],
            "location_query": "",
            "max_days_old": 30,
            "target_postings": 150,
        }
    estimate = payload.get("estimate") or {}
    round_label = f" (round {result.round})" if result.round else ""
    print(f"\nSearch Plan Review{round_label}:")
    if payload.get("error"):
        print(f"  Error: {payload['error']}")
    print(f"  Title variants : {', '.join(plan_data.get('title_variants', []))}")
    print(f"  Location query : {plan_data.get('location_query', '')}")
    print(f"  Max days old   : {plan_data.get('max_days_old', 30)}")
    print(f"  Target postings: {plan_data.get('target_postings', 150)}")
    if plan_data.get("what_or") or plan_data.get("distance") is not None:
        print(
            f"  Read-only      : what_or={plan_data.get('what_or')}, "
            f"distance={plan_data.get('distance')}"
        )
    print(
        f"  Estimate       : {estimate.get('adzuna_calls', '?')} Adzuna call(s) "
        f"(per-attempt cap: {estimate.get('call_cap', '?')})"
    )

    if approve_plan:
        print("  Auto-approving search plan (--approve-plan).")
        return PlanDecision(action="approve", plan=None)

    choice = input("Choose [a]pprove / [e]dit / [c]ancel: ").strip().lower()
    if choice in {"", "a", "approve"}:
        return PlanDecision(action="approve", plan=None)
    if choice in {"c", "cancel"}:
        return PlanDecision(action="cancel", plan=None)
    if choice in {"e", "edit"}:
        cur_variants = ", ".join(plan_data.get("title_variants", []))
        cur_loc = str(plan_data.get("location_query", ""))
        cur_days = str(plan_data.get("max_days_old", 30))
        cur_target = str(plan_data.get("target_postings", 150))

        raw_variants = input(f"  Title variants (comma-separated) [{cur_variants}]: ").strip()
        raw_loc = input(f"  Location query [{cur_loc}]: ").strip()
        raw_days = input(f"  Max days old [{cur_days}]: ").strip()
        raw_target = input(f"  Target postings [{cur_target}]: ").strip()

        variants = (
            [v.strip() for v in raw_variants.split(",") if v.strip()]
            if raw_variants
            else list(plan_data.get("title_variants", []))
        )
        loc = raw_loc or cur_loc
        days_str = raw_days or cur_days
        target_str = raw_target or cur_target
        try:
            days_val = int(days_str)
            target_val = int(target_str)
        except ValueError:
            return {
                "action": "edit",
                "plan": {
                    "title_variants": variants,
                    "location_query": loc,
                    "max_days_old": days_str,
                    "target_postings": target_str,
                },
            }
        return PlanDecision(
            action="edit",
            plan=PlanEdit(
                title_variants=variants,
                location_query=loc,
                max_days_old=days_val,
                target_postings=target_val,
            ),
        )
    return {"action": choice}


CLI_INTERRUPT_HANDLERS = {
    DEFAULT_INTERRUPT_KIND: _prompt_clarify_interrupt,
    "plan_review": _prompt_plan_review_interrupt,
}


def main(argv: list[str] | None = None) -> int:
    _configure_console_encoding()
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(name)s: %(message)s")
    parser = argparse.ArgumentParser(description="Talent Market Scout CLI")
    parser.add_argument(
        "request",
        nargs="?",
        help="Hiring request (e.g. 'Data Analyst, Bangalore')",
    )
    parser.add_argument(
        "--offline",
        action="store_true",
        help="Use offline FixtureProvider for jobs data instead of Adzuna.",
    )
    parser.add_argument(
        "--jobs-mode",
        choices=["live", "replay"],
        default=None,
        help="Override JOBS_MODE for AdzunaProvider (default from .env/config).",
    )
    parser.add_argument(
        "--out",
        type=Path,
        default=None,
        help=(
            "Directory to save brief.json, brief.md, evidence.md, and questions.md "
            "(default outputs/<ts>/)."
        ),
    )
    parser.add_argument(
        "--answer",
        action="append",
        dest="answers",
        default=None,
        help=(
            "Provide a clarification answer non-interactively (repeat once per question, e.g. "
            "--answer 'Software Engineer' --answer 'Austin, Texas')."
        ),
    )
    parser.add_argument(
        "--review-plan",
        action="store_true",
        default=None,
        help="Pause after plan_search to approve, edit, or cancel the search plan.",
    )
    parser.add_argument(
        "--approve-plan",
        action="store_true",
        help="Automatically approve the search plan when a plan_review pause occurs.",
    )
    args = parser.parse_args(argv)

    raw_request = args.request
    if raw_request is None:
        raw_request = input("Enter hiring request (role, location, optional details): ").strip()
    else:
        raw_request = raw_request.strip()
    if not raw_request:
        print("Hiring request cannot be empty.", file=sys.stderr)
        return 1

    graph_bundle = _build_default_graph(offline=args.offline, jobs_mode=args.jobs_mode)
    if isinstance(graph_bundle, tuple) and len(graph_bundle) == 3:
        settings, gateway, graph = graph_bundle
        max_concurrency = settings.analyse_max_concurrency
    elif isinstance(graph_bundle, tuple):
        settings, graph = graph_bundle
        gateway = None
        max_concurrency = settings.analyse_max_concurrency
    else:
        settings, gateway, graph = None, None, graph_bundle
        max_concurrency = 3

    started = time.perf_counter()
    try:
        if settings is not None:
            mode_label = "fixture" if args.offline else settings.jobs_mode
            print(
                f"Running Scout pipeline (jobs_mode={mode_label}, "
                f"thinking={settings.thinking_by_node}, "
                f"max_concurrency={max_concurrency})..."
            )
        else:
            print("Running Scout pipeline...")
        result = start_run(
            graph,
            raw_request,
            review_plan=args.review_plan,
            on_node_update=_print_node_progress,
            max_concurrency=max_concurrency,
        )
        pending_answers = list(args.answers) if args.answers is not None else None
        while result.interrupted:
            kind = result.interrupt_kind or DEFAULT_INTERRUPT_KIND
            handler = CLI_INTERRUPT_HANDLERS.get(kind)
            if handler is None:
                print(
                    f"Error: unsupported interrupt kind {kind!r}.",
                    file=sys.stderr,
                )
                return 1
            try:
                if kind == "plan_review":
                    resume_value = handler(
                        result,
                        pending_answers,
                        approve_plan=bool(args.approve_plan),
                    )
                else:
                    resume_value = handler(result, pending_answers)
            except _CliInterruptAbort as exc:
                return exc.code
            result = resume_run(
                graph,
                result.thread_id,
                resume_value,
                on_node_update=_print_node_progress,
                max_concurrency=max_concurrency,
            )
    except (BudgetExceeded, LLMOutputError, LLMUnavailable) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    out_dir: Path | None = None
    if result.state.get("status") != "cancelled" or result.state.get("qa_history"):
        out_dir = write_brief_outputs(result.state, args.out)
    elapsed_s = time.perf_counter() - started
    _print_summary(result.state, out_dir=out_dir, elapsed_s=elapsed_s)
    if gateway is not None:
        print(f"LLM run stats: calls={gateway.calls_used}, repair_retries={gateway.repair_retries}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
