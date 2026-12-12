"""Terminal CLI adapter for Talent Market Scout (presentation only)."""
from __future__ import annotations

import argparse
import logging
import sys

from langgraph.checkpoint.memory import MemorySaver

from scout.agent.graph import GraphDeps, build_graph
from scout.config import get_settings
from scout.infra.jobs.adzuna import AdzunaProvider
from scout.infra.jobs.cache import AdzunaCallBudget, AdzunaDiskCache
from scout.infra.jobs.fixture import FixtureProvider
from scout.infra.llm_gateway import BudgetExceeded, LLMGateway, LLMOutputError, LLMUnavailable
from scout.runner import resume_run, start_run


def _build_default_graph(*, offline: bool):
    settings = get_settings()
    if offline:
        provider = FixtureProvider(description_max_chars=settings.description_max_chars)
    else:
        app_id = settings.adzuna_app_id.get_secret_value() if settings.adzuna_app_id else ""
        app_key = settings.adzuna_app_key.get_secret_value() if settings.adzuna_app_key else ""
        provider = AdzunaProvider(
            app_id=app_id,
            app_key=app_key,
            base_url=settings.adzuna_base_url,
            timeout_seconds=settings.adzuna_timeout_seconds,
            retries=settings.adzuna_provider_retries,
            mode=settings.jobs_mode,
            use_cache=settings.jobs_cache,
            disk_cache=AdzunaDiskCache(settings.cache_dir),
            call_budget=AdzunaCallBudget(settings.cache_dir, settings.adzuna_call_cap),
            description_max_chars=settings.description_max_chars,
        )
    deps = GraphDeps(
        settings=settings,
        llm_gateway=LLMGateway(settings),
        jobs_provider=provider,
    )
    return build_graph(deps, checkpointer=MemorySaver())


def _print_summary(state: dict) -> None:
    req = state.get("request")
    print("\n=== Scout Result (Phase 1) ===")
    print(f"Status: {state.get('status', 'unknown')}")
    if req is not None:
        print(
            f"Resolved Request: role={req.role!r}, location={req.location!r}, "
            f"country_code={req.country_code!r}, seniority={req.seniority!r}, "
            f"work_mode={req.work_mode!r}, currency={req.currency!r}"
        )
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
    args = parser.parse_args(argv)

    raw_request = args.request
    if not raw_request:
        raw_request = input("Enter hiring request (role, location, optional details): ").strip()
    if not raw_request:
        print("Hiring request cannot be empty.", file=sys.stderr)
        return 1

    graph = _build_default_graph(offline=args.offline)
    try:
        result = start_run(graph, raw_request)
        while result.interrupted:
            round_label = f" (round {result.round})" if result.round else ""
            print(f"\nClarifying questions{round_label}:")
            answers: list[str] = []
            for idx, question in enumerate(result.questions, 1):
                print(f"  {idx}. {question}")
                answers.append(input(f"  Answer {idx}: ").strip())
            result = resume_run(graph, result.thread_id, answers)
    except (BudgetExceeded, LLMOutputError, LLMUnavailable) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    _print_summary(result.state)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
