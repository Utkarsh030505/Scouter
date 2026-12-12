# Changelog

All notable changes to Talent Market Scout are documented by build phase.

## [Unreleased]

### Phase 2 — Plan, tool calling, fetch, sufficiency loop
- Added `API_CALLS_PER_ATTEMPT` (`2,1,1`) and `call_allotment_for_attempt` in `src/scout/config.py` and `.env.example`, and added `SearchPlan` schema in `src/scout/domain/schemas.py`.
- Added `LLMGateway.tool_call` (`bind_tools`) in `src/scout/infra/llm_gateway.py`.
- Implemented `merge_dedupe` state reducer (`id` + normalized `(title, company, location)`) and Phase 2 `ScoutState` fields in `src/scout/agent/state.py`.
- Implemented `@tool(response_format="content_and_artifact") search_jobs` in `src/scout/agent/tools.py` with injected provider, argument clamping, `request.country_code` coercion, run-budget enforcement, and structured JSON error returns.
- Implemented `plan_search`, single-turn `fetch_agent` (with deterministic fallback), `execute_tool_calls`, `assess`, 2-rung `broaden`, `route_after_assess`, and Phase 2 terminal stubs (`report_fetch_summary`, `insufficient`), plus node-level progress streaming in `runner.py` and `cli.py`.
- Added synthetic test generator (`tests/fixtures/synthetic.py`), Phase 2 unit and offline graph tests (`tests/unit/test_phase2_routing_reducer_tools.py`, `tests/graph/test_phase2_fetch_loop.py`), and verified 1 live run (`Data Analyst, Bangalore`: 2 Adzuna calls -> 100 fetched, 92 unique, 50 relevant) + 1 replay run (`0` additional live calls).
- Updated `ARCHITECTURE.md`, `README.md`, `TESTING.md`, full `SECURITY.md`, and `TRADEOFFS.md` (`T-12`–`T-18`).

### Phase 1 — Skeleton plus human-in-the-loop
- Implemented core domain schemas (`HiringRequest`, `IntakeResult`, `QAPair`, `Posting`) in `src/scout/domain/schemas.py`.
- Implemented `JobsProvider` Protocol, `AdzunaProvider`, `FixtureProvider`, and `AdzunaDiskCache`/`AdzunaCallBudget` in `src/scout/infra/jobs/`, plus trimmed `in`/`us` fixtures in `tests/fixtures/`.
- Implemented `LLMGateway` in `src/scout/infra/llm_gateway.py` with shared `InMemoryRateLimiter` (12 RPM), `max_llm_calls_per_run`, `.cache/llm_calls.json` daily counter, up to 2 `HumanMessage`-terminated repair retries, and 429/daily-quota handling.
- Implemented `ScoutState`, intake prompts, `intake`, zero-side-effect `clarify` (`interrupt()`), stub `plan_search`, stub `report_request`, `route_after_intake`, `build_graph` with `MemorySaver`, `runner.py`, and `cli.py`.
- Pinned dependency versions in `pyproject.toml` and synced `.env.example` with `config.py` defaults.
- Added 24 offline unit/graph tests and 1 opt-in live HITL test; updated `ARCHITECTURE.md`, `README.md`, `TESTING.md`, and `TRADEOFFS.md` (`T-06`–`T-11`).

### Phase 0 — Scaffold and smoke tests
- Initialized repository layout, `.gitignore`, `.env.example`, `pyproject.toml`, `src/scout/` package stubs, `tests/` and `samples/` directories, and all seven documentation baselines.
- Added `src/scout/config.py` (`pydantic-settings`) with explicit per-node `thinking_level` settings, Gemini/Adzuna rate and budget caps (including pending-activation Adzuna call cap `17` and `jobs_mode="replay"`), and analytics thresholds.
- Added `scripts/smoke_llm.py` and `scripts/smoke_jobs.py` (with `.cache/adzuna/` recording cache and `.cache/adzuna_calls.json` / `.cache/llm_calls.json` counters); verified Gemini (`gemini-3.5-flash-lite`, `thinking_level` param) and Adzuna (`in` and `us`, 50 results each).
- Recorded initial architectural and smoke-test decisions `T-01`–`T-05` in `TRADEOFFS.md`.
