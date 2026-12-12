# Changelog

All notable changes to Talent Market Scout are documented by build phase.

## [Unreleased]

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
