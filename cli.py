"""Terminal CLI adapter for Talent Market Scout (presentation only)."""
from __future__ import annotations

import argparse
import logging
import sys
import time
from typing import Any

from scout.agent.graph import GraphDeps, build_graph, make_checkpointer
from scout.config import JobsMode, get_settings
from scout.infra.jobs.adzuna import AdzunaProvider
from scout.infra.jobs.cache import AdzunaCallBudget, AdzunaDiskCache
from scout.infra.jobs.fixture import FixtureProvider
from scout.infra.llm_gateway import BudgetExceeded, LLMGateway, LLMOutputError, LLMUnavailable
from scout.runner import resume_run, start_run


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
            use_cache=True,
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
    elif node_name == "fetch_agent":
        ai_msg = update.get("fetch_ai_message")
        calls = getattr(ai_msg, "tool_calls", None) or []
        arg_keys = ("country", "what", "where", "page", "results_per_page", "max_days_old")
        summary = [
            {k: tc.get("args", {}).get(k) for k in arg_keys}
            for tc in calls
        ]
        print(
            f"  [fetch_agent] tool_calls={len(calls)} "
            f"parallel={len(calls) > 1} args={summary}"
        )
    elif node_name == "execute_tool_calls":
        raw = update.get("raw_fetched_count", 0)
        calls = update.get("api_calls_used", "?")
        errs = len(update.get("fetch_errors", []))
        print(f"  [execute_tool_calls] raw={raw} api_calls_used={calls} errors={errs}")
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
    elif node_name in ("report_stats", "insufficient"):
        print(f"  [{node_name}] status={update.get('status', '?')}")
    else:
        print(f"  [{node_name}]")


def _print_summary(state: dict[str, Any], *, elapsed_s: float) -> None:
    req = state.get("request")
    print(f"\n=== Scout Stats Summary ({elapsed_s:.1f}s) ===")
    print(f"Status: {state.get('status', 'unknown')}")
    if req is not None:
        print(
            f"Resolved Request: role={req.role!r}, location={req.location!r}, "
            f"country_code={req.country_code!r}, work_mode={req.work_mode!r}"
        )
    print(
        f"Fetch: fetched={state.get('raw_fetched_count', 0)}, "
        f"unique={len(state.get('postings', []))}, "
        f"prefilter_relevant={state.get('relevant_prefilter_count', 0)}, "
        f"attempts={state.get('fetch_attempts', 0)}, "
        f"calls_used={state.get('api_calls_used', 0)}, "
        f"errors={len(state.get('fetch_errors', []))}"
    )

    stats = state.get("stats")
    if stats is not None:
        d = stats.demand
        s = stats.salary
        print(
            f"Demand: relevant={d.relevant_count}/{d.total_analysed}, "
            f"unanalysed={stats.unanalysed_count}, failed_batches={stats.failed_batches}, "
            f"median_age_days={d.median_age_days}, "
            f"7d={d.share_last_7_days:.0%}, 30d={d.share_last_30_days:.0%}"
        )
        if d.top_employers:
            emps = ", ".join(f"{e.name} ({e.count})" for e in d.top_employers[:5])
            print(f"Top employers: {emps}")
        if s.insufficient_pay_data:
            print(
                f"Salary ({s.currency} annual): insufficient pay data "
                f"(disclosed={s.n_disclosed}, share={s.disclosure_share:.0%}, "
                f"predicted_excluded={s.predicted_excluded}, outliers_dropped={s.outliers_dropped})"
            )
        else:
            print(
                f"Salary ({s.currency} annual): n_disclosed={s.n_disclosed} "
                f"({s.disclosure_share:.0%}), median={s.median:,.0f}, "
                f"P25={s.p25:,.0f}, P75={s.p75:,.0f}, "
                f"predicted_excluded={s.predicted_excluded}, outliers_dropped={s.outliers_dropped}"
            )
        if stats.top_skills:
            print("Top skills:")
            for sk in stats.top_skills[:10]:
                print(f"  - {sk.skill}: {sk.n_postings} ({sk.share:.0%})")
        print(f"Confidence: {stats.confidence_by_metric}")

    qa_history = state.get("qa_history") or []
    if qa_history:
        print("\nClarifications:")
        for idx, pair in enumerate(qa_history, 1):
            print(f"  {idx}. Q: {pair.question}")
            print(f"     A: {pair.answer}")
    assumptions = state.get("assumptions") or []
    if assumptions:
        print("\nAssumptions:")
        for item in assumptions:
            print(f"  - {item}")
    errors = state.get("fetch_errors") or []
    if errors:
        print("\nFetch errors:")
        for err in errors:
            print(f"  - {err}")
    run_notes = state.get("run_notes") or []
    if run_notes:
        print("\nRun notes:")
        for note in run_notes:
            print(f"  - {note}")


def main(argv: list[str] | None = None) -> int:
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
    args = parser.parse_args(argv)

    raw_request = args.request
    if not raw_request:
        raw_request = input("Enter hiring request (role, location, optional details): ").strip()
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
                f"fetch_thinking={settings.thinking_fetch_agent}, "
                f"analyse_thinking={settings.thinking_analyse_batch}, "
                f"max_concurrency={max_concurrency})..."
            )
        else:
            print("Running Scout pipeline...")
        result = start_run(
            graph,
            raw_request,
            on_node_update=_print_node_progress,
            max_concurrency=max_concurrency,
        )
        while result.interrupted:
            round_label = f" (round {result.round})" if result.round else ""
            print(f"\nClarifying questions{round_label}:")
            answers: list[str] = []
            for idx, question in enumerate(result.questions, 1):
                print(f"  {idx}. {question}")
                answers.append(input(f"  Answer {idx}: ").strip())
            result = resume_run(
                graph,
                result.thread_id,
                answers,
                on_node_update=_print_node_progress,
                max_concurrency=max_concurrency,
            )
    except (BudgetExceeded, LLMOutputError, LLMUnavailable) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    elapsed_s = time.perf_counter() - started
    _print_summary(result.state, elapsed_s=elapsed_s)
    if gateway is not None:
        print(
            f"\nLLM run stats: calls={gateway.calls_used}, "
            f"repair_retries={gateway.repair_retries}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
