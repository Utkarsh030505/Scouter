# Changelog

All notable changes to Talent Market Scout are documented by build phase.

## [Unreleased]

### Phase 0 — Scaffold and smoke tests
- Initialized repository layout, `.gitignore`, `.env.example`, `pyproject.toml`, `src/scout/` package stubs, `tests/` and `samples/` directories, and all seven documentation baselines.
- Added `src/scout/config.py` (`pydantic-settings`) with explicit per-node `thinking_level` settings, Gemini/Adzuna rate and budget caps (including pending-activation Adzuna call cap `17` and `jobs_mode="replay"`), and analytics thresholds.
- Added `scripts/smoke_llm.py` and `scripts/smoke_jobs.py` (with `.cache/adzuna/` recording cache and `.cache/adzuna_calls.json` / `.cache/llm_calls.json` counters); verified Gemini (`gemini-3.5-flash-lite`, `thinking_level` param) and Adzuna (`in` and `us`, 50 results each).
- Recorded initial architectural and smoke-test decisions `T-01`–`T-05` in `TRADEOFFS.md`.
