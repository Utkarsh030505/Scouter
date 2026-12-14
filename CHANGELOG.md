# Changelog

## [Unreleased] — Public Live Demo Mode, Cooldown & Sample Results View

- **Public Access Policy & Guards (`src/scout/config.py`, `src/scout/ui_helpers.py`, `app.py`, `.env.example`, `.streamlit/secrets.toml.example`):**
  - Added opt-in `ALLOW_PUBLIC_ACCESS` (default `false`): when `DEPLOYED=true`, `ALLOW_PUBLIC_ACCESS=true`, and `APP_PASSCODE` is empty, the search form opens publicly with no passcode barrier; setting `APP_PASSCODE` keeps the passcode gate active, and leaving `ALLOW_PUBLIC_ACCESS=false` continues refusing runs without a passcode.
  - Added `APP_RUN_COOLDOWN_SECONDS=20` (`cooldown_remaining_seconds`) enforcing a ~20s pause between per-session runs alongside `APP_MAX_RUNS`, `APP_MAX_TOTAL_RUNS`, 500-char request truncation/`max_chars`, and secret/path scrubbing.
- **Zero-API `Sample results` View (`src/scout/ui_helpers.py`, `app.py`):**
  - Added `load_pregenerated_samples()` and `_render_sample_results()` to display committed `samples/run_clear/brief.md` and `samples/run_ambiguous/brief.md` labeled **`Pre-generated sample, not live`** (with zero provider or LLM calls) whenever `APP_MAX_TOTAL_RUNS` is reached, live job data is unavailable, live credentials are missing, or a run error occurs so the UI never shows only an error.
- **Tests & Docs (`tests/unit/test_deployment_readiness.py`, `README.md`, `docs/DEPLOYMENT.md`, `SECURITY.md`, `TRADEOFFS.md`, `TESTING.md`):**
  - Added `AppTest` + unit coverage for public mode vs fail-closed default, passcode override, caps/20s cooldown/500-char limit in public mode, zero-call `Sample results` rendering, and sidebar runs-remaining/no-secret checks; updated docs and recorded `T-65`.

## [1.2.0] — 2026-12-14 Streamlit Community Cloud Live Deployment Readiness (`deploy/streamlit`)

- **Dependencies & Secrets (`requirements.txt`, `.gitignore`, `.streamlit/secrets.toml.example`, `.env.example`, `ui_helpers.py`, `app.py`):**
  - Added root [`requirements.txt`](requirements.txt) pinned identically to `pyproject.toml` runtime + `[ui]` dependencies plus `-e .`.
  - Added `.streamlit/secrets.toml` to `.gitignore`, created [`.streamlit/secrets.toml.example`](.streamlit/secrets.toml.example) structured for live deployment (`DEPLOYED`, `ALLOW_LIVE_JOBS`, `JOBS_MODE=live`, `APP_MAX_TOTAL_RUNS`), and added [`bridge_streamlit_secrets()`](src/scout/ui_helpers.py) so top-level `st.secrets` keys populate unset `os.environ` variables cleanly on Community Cloud before `Settings` loads.
- **Deployed-Live Guards, Process Cap & Demo Fallback (`config.py`, `ui_helpers.py`, `app.py`, `insufficient.py`):**
  - Added `DEPLOYED`, `ALLOW_LIVE_JOBS`, and thread-safe process-wide `APP_MAX_TOTAL_RUNS` (`try_claim_total_run`, `format_total_runs_text`) showing runs remaining in sidebar, refusing execution cleanly with `"This demo has reached its usage limit"` when exhausted, and documenting ephemeral restart resets.
  - Verified deployed-live path (`DEPLOYED=true`, `ALLOW_LIVE_JOBS=true`, `JOBS_MODE=live`) uses live `AdzunaProvider` + `LLMGateway` with mandatory `APP_PASSCODE` and `"Live data: Adzuna"` sidebar indicator; checks upfront that Gemini + Adzuna credentials exist without printing secret names, values, or paths.
  - Enhanced Adzuna outage/rate-limit failure UX (`"Live job data is temporarily unavailable. Please try again later."` distinct from genuine `"no results"`, zero tracebacks) plus deployed-only `"Show demo data"` fallback rerunning committed [`FixtureProvider`](src/scout/infra/jobs/fixture.py) samples clearly badged `"DEMO DATA, not live"`.
- **Cloud Filesystem & Log/UI Secret Scrubbing (`cache.py`, `adzuna.py`, `llm_gateway.py`, `tools.py`, `formatting.py`, `fixture.py`):**
  - Shared [`scrub_sensitive_text()`](src/scout/domain/formatting.py), silenced `httpx`/`httpcore` `INFO` URL logging, and attached `_RedactingLogFilter` on `httpx`/`httpcore`/`scout` loggers so raw/URL-encoded secrets, query strings, and local file paths never surface in UI errors or logs.
  - Hardened `AdzunaCallBudget`, `AdzunaDiskCache`, and `_record_daily_call` to degrade gracefully to in-memory counting with path-free warnings when `.cache/` is absent or unwritable.
- **Documentation & Verification (`docs/DEPLOYMENT.md`, `README.md`, `SECURITY.md`, `TRADEOFFS.md`, `TESTING.md`, `tests/unit/test_deployment_readiness.py`):**
  - Updated [`docs/DEPLOYMENT.md`](docs/DEPLOYMENT.md), `README.md`, `SECURITY.md`, `TRADEOFFS.md` (`T-61`–`T-64`), and `TESTING.md`, and expanded `test_deployment_readiness.py` across all deployed-live guards, caps, cloud filesystem fallbacks, demo recovery, and `httpx` log/exception scrubbing.

## [1.1.0] — 2026-12-14 (Stretch Items B1 & B3: Web UI HITL Clarification & Search-Plan Review)

- **B1 — Checkpointer-driven UI & Interrupt Dispatcher (`clarify.py`, `runner.py`, `ui_helpers.py`, `app.py`, `cli.py`):**
  - Added `ThreadInspection` and `inspect_thread(graph, thread_id)` to derive UI phase (`idle`, `awaiting_clarification`, `awaiting_plan_review`, `running`, `done`, `error`) strictly from `graph.get_state(config)` snapshots rather than parallel `session_state` flags.
  - Added validated `thread_id` persistence in `st.query_params` (`normalize_thread_id_param`) so refreshing a browser tab in the same server process recovers pending forms or completed briefs, gated behind `APP_PASSCODE` when configured.
  - Added process-level per-`thread_id` flight locking (`ScoutUIResources.active_threads`, `acquire_thread_flight`, `release_thread_flight`, `is_thread_in_flight`) paired with session `is_running` guards, friendly error mapping (`format_friendly_error`), and visible round-cap assumptions warnings (`extract_clarify_round_cap_note`).
  - Tagged `clarify` interrupts with `"kind": "clarify"` (backward-compatible default when `"kind"` is absent) and routed pauses via `UI_INTERRUPT_HANDLERS` and `CLI_INTERRUPT_HANDLERS`.
  - Exposed `set_ui_resource_factory` + `clear_ui_cache()` (`st.cache_resource.clear()`) seam and added offline Streamlit `AppTest` end-to-end HITL & refresh recovery tests in `tests/unit/test_app_hitl.py`.
- **B3 — Opt-In Search-Plan Review Node (`config.py`, `.env.example`, `schemas.py`, `state.py`, `intake.py`, `review_plan.py`, `routing.py`, `graph.py`, `prompts.py`):**
  - Added `REVIEW_PLAN` (default `false`) and `max_plan_review_rounds=2` in `Settings`/`.env.example`, CLI flags `--review-plan` & `--approve-plan`, and Streamlit checkbox `"Review search plan before fetching"`; `intake` copies `review_plan` into state so routing is deterministic.
  - Added `PlanEdit` and `PlanDecision` schemas (`allowed_msgpack_modules` registered in `make_checkpointer()`'s `JsonPlusSerializer`).
  - Implemented `review_plan` with `interrupt({"kind": "plan_review", ...})` strictly as Statement 1 (zero pre-interrupt side effects), validating/sanitizing untrusted strings (`title_variants`, `location_query`), checking bounds (`max_days_old` 1..365, `target_postings >= 10`), clamping `target_postings` against the per-attempt API cap with a note, looping back via `route_after_plan_review` up to 2 rounds on invalid edits before last-valid fallback, recording edits once in `run_notes` & `assumptions`, and cleanly ending on `cancel` (`status="cancelled"`, zero fetch calls, no brief).
  - Isolated edited search strings into `<search_terms>` / `<search_where>` inside `HumanMessage` (`build_fetch_agent_messages`) and verified full offline coverage in `tests/graph/test_phase_b3_plan_review.py` + `tests/unit/test_app_hitl.py` (`117` passing offline tests).
- **Manual Replay Verification & Docs:**
  - Verified both full clarify resume (`docs/images/ui_resumed_brief.png`) and plan-review `target_postings 150 -> 80` (`docs/images/ui_plan_review.png`) flows in `JOBS_MODE=replay` (`0` live Adzuna calls; counter `8/17`); added `docs/INTERVIEW_NOTES.md` and updated `README.md`, `ARCHITECTURE.md`, `SECURITY.md`, `TESTING.md`, and `TRADEOFFS.md` (`T-52`–`T-60`).

## [1.0.0] — 2026-12-13 (Phase 6 — Hardening, Streamlit UI, Write-Up & Release)

- **Hardening (`llm_gateway.py`, `cache.py`, `tools.py`, `execute_tool_calls.py`, `cli.py`, `config.py`, `.env.example`):**
  - Retried transient Gemini `5xx`/`503`/`UNAVAILABLE`/timeout failures up to 2 times with exponential backoff and jitter (counted against `max_llm_calls_per_run` and protected by `_DAILY_COUNTER_LOCK` in `.cache/llm_calls.json`).
  - Propagated approximate cache replay matches into `RunNotes` (`"Some results were replayed from cache and may not match the requested location"`) and prominent CLI/UI warnings.
  - Updated repository defaults for normal reviewers (`JOBS_MODE=live`, `MAX_API_CALLS_PER_RUN=12`, `API_CALLS_PER_ATTEMPT=4,3,3`, `ADZUNA_CALL_CAP=0` uncapped with ongoing counter tracking, `ADZUNA_PROVIDER_RETRIES=2`), moved the 25-call cap settings to a commented `STRICT PROFILE` section in `.env.example`, and verified `.cache/` auto-creation on fresh clones.
- **Brief & Analytics Polish (`demand.py`, `compute_stats.py`, `write_brief.py`, `render.py`, `formatting.py`, `prompts.py`, `skill_aliases.json`):**
  - Fixed `recency` `postings_behind` (`DemandStats.dated_count`) so recency reflects the full dated sample rather than the 50-ID `evidence["recency"]` cap.
  - Added `"c/c++": "C++"` skill alias, omitted last-30d recency whenever `search_window_days <= 30`, added inline `(based on N postings, <Confidence> confidence)` on `Target Salary Band` + pay-skew `Run Notes` caveat, enforced `"of the sampled postings"` framing + top-2 employer concentration share + weakest relevant confidence in `Summary`.
  - Regenerated `samples/run_clear/` in replay mode (`0` live Adzuna calls) and deterministically updated `samples/run_ambiguous/brief.md` from its live commit `6f72303` JSON.
- **Streamlit UI (`app.py`, `src/scout/ui_helpers.py`, `.streamlit/config.toml`, `assets/theme.css`):**
  - Built thin (~160-line) Streamlit adapter with `@st.cache_resource` graph + `MemorySaver`, per-run budget/replay reset, session `thread_id` clarification form, `st.status` progress streaming, `APP_MAX_RUNS` / `APP_PASSCODE` sidebar controls, styled light cards + `#1c1c1c` dark `Hiring Outlook` card + single `#3ecf8e` CTA, strictly static/enum `unsafe_allow_html` guard (`tests/unit/test_ui_helpers.py`), and WCAG AA verified contrast.
- **Docs, Write-Up & Release (`docs/WRITEUP.md`, `README.md`, `ARCHITECTURE.md`, `SECURITY.md`, `TESTING.md`, `TRADEOFFS.md`):**
  - Added `docs/WRITEUP.md`, `TRADEOFFS.md` entries `T-47`–`T-51` + `Known Limitations`, git-ignored `DESIGN-supabase.md`, verified fresh-clone stranger install/offline test run, and tagged `v1.0.0`.

## Phase 5 — Edge Cases, Polish & Samples

- **Display, prose, and Adzuna attribution polish (`formatting.py`, `write_brief.py`, `render.py`, `runner.py`):**
  - Enforced prompt + Python post-processing so `MarketStats` keyword-match caveats appear once in `Market Metrics`, summaries/insights rephrase source counts cleanly, and tautological `"last 30d: 100%"` recency is omitted when `search_window_days <= 30`.
  - Added deterministic source-totals confidence capping (`insight_rests_on_source_totals`) so any insight resting on Adzuna keyword totals is capped at `Medium` even when the model omits `uses_source_totals`, plus a source-reported caveat in `Run Notes`.
  - Added `sanitize_url()` to strip tracking query parameters (`?utm_source=<app_id>`) from `redirect_url` both at Adzuna mapping (`adzuna.py`) and defensively during output writes (`render.py`, `runner.py`, `write_brief.py`) while leaving raw `.cache/` responses untouched.
  - Appended `Job data from [Adzuna](https://www.adzuna.com)` footer in `brief.md`.
- **Windows console & non-interactive clarification (`cli.py`):**
  - Reconfigured `stdout`/`stderr` to UTF-8 with `errors="replace"` at CLI startup so `"₹"` renders cleanly on Windows `cp1252` consoles without raising.
  - Added repeatable `--answer` flag for automated runs while preserving positional requests and aborting before any job-search API call when the answer count differs from the clarifying questions asked.
  - Added clean non-zero CLI exits without tracebacks for whitespace-only requests and Gemini `429`/daily-quota exhaustion.
- **Section 16 edge-case hardening (`intake.py`, `routing.py`, `insufficient.py`, `plan_batches.py`, `prompts.py`):**
  - Normalized control chars, wrapped requests in `<user_request>` delimiters, truncated inputs > 500 chars with a `Run Notes` warning, kept unresolved locations on `clarify`, and routed explicitly unsupported ISO countries directly to `insufficient` (with supported-country guidance).
  - Separated `"Data source unavailable"` from `"No sufficient results found"` in `insufficient` and marked `< 30` broadened runs `"Directional only"`.
- **Tests & Sample Runs:**
  - Added `tests/graph/test_phase5_edge_cases.py` covering every Section 16 edge case (`95%` combined coverage across `domain/`, `routing.py`, and `write_brief.py`).
  - Added committed samples under `samples/run_clear/` (`"Data Analyst, Bangalore"` replay) and `samples/run_ambiguous/` (`"Engineer, Texas"` live run + `questions.md`, `8/17` live cap).


All notable changes to Talent Market Scout are documented by build phase.

## Pre-v1.0.0 Build History (Phases 0–4b)

### Phase 4b — Brief quality, formatting, evidence accuracy, and config alignment
- Added pure display formatters (`src/scout/domain/formatting.py`) and updated `build_write_brief_messages` + `render.py` so neither the LLM prompt JSON nor rendered Markdown prints raw decimals/floats (`0.3137` -> `31%`, `9.3` -> `9 days`, INR as `₹12.75 lakh (INR 1,275,000)`, other currencies with thousand separators, clean non-additive query labels `"Data Analyst: 213; Business Analyst: 506 (keyword matches in the last 30 days, upper bound, do not add them together)"`).
- Updated `demand.py` and `skills.py` to preserve most common original employer spellings (`Eurofins GSC IT DC`) + `distinct_employers`, keep raw casing on unknown skills (`DAX`), collapse single-mention skills into `"N other skills mentioned once"` while listing `>= 2` posting skills with `"5 of 35 (14%)"` shares.
- Moved the posting citations table out of `brief.md` into sidecar `evidence.md` (`render_evidence_markdown` + `runner.write_brief_outputs`), added a one-line pointer in `brief.md`, and eliminated duplicate `Skills Caveat` and query match lines in Run Notes.
- Matched `evidence` sets to claims (`pay_disclosure` and `salary_range` -> disclosed postings; `skills_top` -> postings mentioning `skills_named`; `volume`/`employers`/`recency` -> relevant postings), required `InsightDraft.skills_named` on `skills_top` (`postings_behind = min` named count, separate `base_sample_size`), and enforced `LEAD_SKILL_MIN_POSTINGS=3` (`thin evidence` note when `< 3` qualify).
- Tightened `ANALYSE_BATCH_SYSTEM_PROMPT` relevance criteria for adjacent titles, enriched `WRITE_BRIEF_SYSTEM_PROMPT` (`summary` sample context, 5–6 plain insights, `>= 2`-signal `outlook_reason` enforced in `_validate_draft`), and aligned all `THINKING_*` defaults to `"medium"` in `src/scout/config.py` and `.env.example`.
- Expanded offline unit/graph tests to `73` passing tests and verified `Data Analyst, Bangalore` replay (`relevant=35/95`, `calls=6, repair_retries=0`, `0` grounding warnings, `0` Adzuna live calls, concise 59-line `brief.md` + `evidence.md`).
- Updated `README.md`, `ARCHITECTURE.md`, `TESTING.md`, and `TRADEOFFS.md` (`T-37`–`T-41`, updating `T-21`, `T-31`, `T-35`, `T-36`).

### Phase 4 — Structured brief, grounding, render, and insufficient-data result
- Completed Step 0 replay-cache reliability fix: removed `JOBS_CACHE` env gating from `.env.example`, `src/scout/config.py`, `src/scout/infra/jobs/adzuna.py`, and `cli.py` so `--jobs-mode live` always writes to `.cache/adzuna/`; added offline always-writes-cache test and re-recorded 2 clear `in` sample files (`6/17` live calls used, `unique=95` verified twice in replay).
- Added volume honesty and title normalization (`DemandStats.total_matches_by_query`, `total_matches_label="keyword matches, upper bound"`, and normalized `top_titles` top 5) in `src/scout/domain/schemas.py`, `src/scout/domain/analytics/demand.py`, `src/scout/agent/tools.py`, and `src/scout/agent/nodes/execute_tool_calls.py`.
- Updated `compute_stats` (`src/scout/agent/nodes/compute_stats.py`) with explicit per-metric `postings_behind` (`n_behind`) definitions and refined `ANALYSE_BATCH_SYSTEM_PROMPT` (`src/scout/agent/prompts.py`) to extract concrete tools/technologies/methods rather than broad category labels.
- Added Phase 4 brief schemas (`InsightDraft`, `BriefDraft`, `Insight`, `SalaryBand`, `Recommendations`, `HiringOutlook`, `RunNotes`, `EvidencePosting`, `MarketBrief`) in `src/scout/domain/schemas.py` and updated `ScoutState` / `make_checkpointer()` in `src/scout/agent/state.py` and `src/scout/agent/graph.py`.
- Implemented `write_brief` (`src/scout/agent/nodes/write_brief.py`), `insufficient` (`src/scout/agent/nodes/insufficient.py`), deterministic Markdown renderer `render_brief_markdown` (`src/scout/render.py`), and `write_brief_outputs` + `--out` CLI flag (`src/scout/runner.py`, `cli.py`) saving `brief.json`, `brief.md`, and optional `questions.md` to `outputs/<timestamp>/`.
- Added 9 offline Phase 4 unit/graph tests (`tests/unit/test_phase4_brief_and_render.py`, `tests/graph/test_phase4_brief_graph.py`) bringing the offline suite to 71 tests; verified end-to-end replay run (`Data Analyst, Bangalore`: `calls=6, repair_retries=0`, `0` grounding warnings, `0` Adzuna live calls).
- Updated `ARCHITECTURE.md`, `README.md`, `TESTING.md`, `SECURITY.md`, and `TRADEOFFS.md` (`T-27`–`T-36`).

### Phase 3 — Analytics and batch analysis
- Fixed replay cache fidelity (`AdzunaDiskCache` and `AdzunaProvider`): approximate `(country, page)` fallback now serves each cached file at most once per run (preferring matching `what`, else any unserved file, else error string), and live responses always record to `.cache/adzuna/` when `disk_cache` is attached.
- Added Phase 3 schemas (`PostingAnalysis`, `BatchAnalysisResponse`, `BatchAnalysis`, `DemandStats`, `SalaryStats`, `SkillCount`, `EmployerCount`, `MarketStats`) in `src/scout/domain/schemas.py`.
- Implemented pure deterministic analytics in `src/scout/domain/analytics/`: `demand.py` (recency, top 10 normalized employers), `salary.py` (predicted exclusion, per-currency plausibility floor + Tukey 3x IQR fence, `<5` suppression), `skills.py` + `skill_aliases.json` (~120 aliases, once-per-posting counting), and `confidence.py` (`9/10` and `29/30` boundaries, `Medium` skills cap).
- Configured `THINKING_ANALYSE_BATCH=minimal`, `MAX_POSTINGS_ANALYSED=300`, `MAX_CONCURRENCY=3`, and commented `DEFAULT_SALARY_PLAUSIBILITY_FLOORS` in `src/scout/config.py`, `.env.example`, and `pyproject.toml`.
- Implemented `plan_batches` (newest first, cap 300, chunk 50), `route_batches` (`Send` fan-out), `analyse_batch` (`<posting ref="...">` delimiters, zero tools, `ref` allowlisting, non-fatal batch error handling), `compute_stats`, and `report_stats` stub in `src/scout/agent/` and `cli.py`.
- Added Phase 3 unit and batch graph tests (`tests/unit/test_phase3_analytics.py`, `tests/graph/test_phase3_batches.py`) plus replay-fidelity test; verified `--jobs-mode replay` run (`44` relevant, `22` disclosed INR median `925,000`, `0` repair retries, `0` Adzuna live calls).
- Updated `ARCHITECTURE.md`, `README.md`, `SECURITY.md`, `TESTING.md`, and `TRADEOFFS.md` (`T-19`–`T-26`).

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
