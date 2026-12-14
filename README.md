# Talent Market Scout

A human-in-the-loop LangGraph agent that turns a hiring request (role, location, optional details) into an evidence-backed market brief (JSON, Markdown, and Streamlit UI).

> **Status:** `v1.2.0` (`main` — Streamlit Community Cloud live deployment ready, building on `v1.1.0` B1/B3 HITL and `v1.0.0`) — CLI (`cli.py`), LangGraph HITL pipeline (`scout.agent`) with checkpointer-driven clarify & opt-in search plan review, Streamlit UI (`app.py`), Section 16 edge-case hardening, recorded samples (`samples/`), and technical docs ([docs/WRITEUP.md](docs/WRITEUP.md), [docs/INTERVIEW_NOTES.md](docs/INTERVIEW_NOTES.md), [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md)).

## Live Demo

- **Hosted UI URL:** `https://<your-app-slug>.streamlit.app` *(placeholder — deploy following [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md))*
- **Public live access (no passcode):** Configured with `DEPLOYED=true`, `ALLOW_PUBLIC_ACCESS=true`, `ALLOW_LIVE_JOBS=true`, `JOBS_MODE=live`, and empty `APP_PASSCODE` so reviewers can open and run searches directly with real **Gemini + Adzuna** results (leaving `ALLOW_PUBLIC_ACCESS=false` still fails closed when no passcode is set).
- **Usage protections & fallback view:** Protected by per-session `APP_MAX_RUNS` (default `5`), process-wide `APP_MAX_TOTAL_RUNS` (resetting whenever Streamlit Community Cloud restarts or sleeps), a ~20s per-session cooldown between searches (`APP_RUN_COOLDOWN_SECONDS=20`), a 500-character request limit, and strict secret/path error scrubbing. Whenever the total cap is exhausted or live data is unavailable, the page displays **`Sample results`** (**`Pre-generated sample, not live`**, 0 API calls). See [SECURITY.md](SECURITY.md) for key-isolation guidelines.

## Setup

1. Create a virtual environment and install dependencies (Python 3.11+, verified on Python 3.14.6):

   ```powershell
   python -m venv .venv
   # Runtime CLI + Streamlit UI:
   .\.venv\Scripts\python.exe -m pip install -e ".[ui]"
   # Or include pytest / ruff / respx for development & offline tests:
   .\.venv\Scripts\python.exe -m pip install -e ".[ui,dev]"
   ```

2. Copy `.env.example` to `.env` (a fresh clone with no `.cache/` directory creates `.cache/` automatically on demand):

   ```powershell
   Copy-Item .env.example .env
   ```

   **Required credentials for live/UI runs:** `GEMINI_API_KEY` (or `GOOGLE_API_KEY`) is always required when running the LLM pipeline (`cli.py` or `app.py`), while `ADZUNA_APP_ID` and `ADZUNA_APP_KEY` are required in `JOBS_MODE=live`. On a fresh clone (where `.cache/` is not committed), `JOBS_MODE=replay` requires first populating `.cache/adzuna/*.json` via a `JOBS_MODE=live` run (the offline `pytest` suite runs cleanly with zero `.env` and zero `.cache/`).

### Environment Variables Reference (`src/scout/config.py`)

| Variable (Alias) | Default | Description |
| --- | --- | --- |
| `GEMINI_API_KEY` (`GOOGLE_API_KEY`) | unset | Google AI Studio key for Gemini calls |
| `GEMINI_MODEL` | `gemini-3.5-flash-lite` | Gemini model ID used across LLM nodes |
| `GEMINI_MAX_RPM` | `12` | Client-side rate limiter cap (requests/min) |
| `MAX_LLM_CALLS_PER_RUN` | `20` | Hard per-run Gemini call ceiling (including repairs/retries) |
| `GEMINI_DAILY_WARN_THRESHOLD` | `400` | Daily call count threshold that logs a quota warning |
| `LLM_TIMEOUT_SECONDS` | `60.0` | Timeout per Gemini API call (seconds) |
| `THINKING_INTAKE`, `THINKING_PLAN_SEARCH`, `THINKING_FETCH_AGENT`, `THINKING_ANALYSE_BATCH`, `THINKING_WRITE_BRIEF` | `medium` | Explicit per-node Gemini thinking level (`minimal`, `low`, `medium`, `high`) |
| `ADZUNA_APP_ID`, `ADZUNA_APP_KEY` | unset | Adzuna Jobs API credentials (`required` when `JOBS_MODE=live`) |
| `ADZUNA_BASE_URL` | `https://api.adzuna.com/v1/api/jobs` | Base endpoint URL for Adzuna search requests |
| `ADZUNA_MAX_RPM` | `20` | Target Adzuna requests/min limit |
| `ADZUNA_TIMEOUT_SECONDS` | `15.0` | HTTP timeout per Adzuna request (seconds) |
| `JOBS_MODE` | `live` | `live` queries Adzuna & writes `.cache/adzuna/`; `replay` stays offline from `.cache/adzuna/` |
| `MAX_API_CALLS_PER_RUN` | `12` | Max Adzuna calls permitted within one run |
| `API_CALLS_PER_ATTEMPT` | `4,3,3` | Comma-separated call allotments per fetch attempt (initial, broaden 1, broaden 2) |
| `ADZUNA_CALL_CAP` | `0` | Lifetime live Adzuna call cap (`0` = uncapped; still tracks calls in `.cache/adzuna_calls.json`) |
| `ADZUNA_PROVIDER_RETRIES` | `2` | Retries on transient Adzuna timeouts/`5xx` errors |
| `APP_MAX_RUNS` | `5` | Maximum runs per Streamlit browser session |
| `APP_MAX_TOTAL_RUNS` | `0` | Process-wide run limit across sessions until app restart (`0` = unlimited) |
| `APP_RUN_COOLDOWN_SECONDS` | `20` | Minimum per-session pause between starting consecutive runs (seconds) |
| `ALLOW_PUBLIC_ACCESS` | `false` | Allows `DEPLOYED=true` access with empty `APP_PASSCODE` (default `false` keeps passcode mandatory) |
| `APP_PASSCODE` | unset | Optional constant-time access passcode protecting the Streamlit UI |
| `DEPLOYED` | `false` | Enables deployed-mode guards (passcode or `ALLOW_PUBLIC_ACCESS`; forces `JOBS_MODE=replay` unless `ALLOW_LIVE_JOBS=true`; enables sample/demo fallback UX) |
| `ALLOW_LIVE_JOBS` | `false` | Opt-in override allowing a `DEPLOYED=true` instance to execute live Adzuna calls (`JOBS_MODE=live`) |
| `CACHE_DIR` | `.cache` | Directory for Adzuna cache files and call counters |
| `REVIEW_PLAN` | `false` | Opt-in pause after `plan_search` to approve, edit, or cancel (`--review-plan` / UI checkbox) |
| `MAX_PLAN_REVIEW_ROUNDS` | `2` | Maximum invalid plan-review re-prompts before proceeding with last valid plan |
| `MAX_CLARIFY_ROUNDS` | `2` | Maximum clarification pause rounds before proceeding with assumptions |
| `MAX_QUESTIONS` | `3` | Maximum intake clarifying questions per round |
| `MAX_FETCH_ATTEMPTS` | `2` | Maximum automatic search broadening attempts |
| `MIN_RELEVANT_POSTINGS` | `30` | Prefilter relevance target to skip further broadening |
| `MIN_POSTINGS_FOR_BRIEF` | `5` | Minimum postings needed to generate a brief after max broadening |
| `DEFAULT_TARGET_POSTINGS` | `150` | Default initial `SearchPlan.target_postings` target |
| `RESULTS_PER_PAGE` | `50` | Page size requested from Adzuna (clamped `<= 50`) |
| `BATCH_SIZE` | `50` | Postings per `Send` batch in `analyse_batch` |
| `MAX_POSTINGS_ANALYSED` (`MAX_ANALYSE_POSTINGS`) | `300` | Newest-first cap on postings sent to batch analysis |
| `MAX_CONCURRENCY` (`ANALYSE_MAX_CONCURRENCY`) | `3` | Max concurrent `Send` workers for `analyse_batch` |
| `DESCRIPTION_MAX_CHARS` | `600` | Truncation length applied to ingested job snippets |
| `CONFIDENCE_LOW_BELOW` | `10` | Counts strictly below this tag insights as `Low` confidence |
| `CONFIDENCE_HIGH_MIN` | `30` | Counts at or above this (when uncapped) tag insights as `High` confidence |
| `LEAD_SKILL_MIN_POSTINGS` | `3` | Minimum relevant postings required for a skill in `recommendations.lead_skills` |
| `SALARY_CONSISTENCY_MAX_SPREAD` | `0.5` | Internal salary consistency spread threshold |
| `MIN_DISCLOSED_SALARIES` | `5` | Minimum disclosed salaries needed before reporting a salary band |
| `SALARY_PLAUSIBILITY_FLOORS` | `DEFAULT_SALARY_PLAUSIBILITY_FLOORS` | JSON mapping currency code -> annual plausibility floor (`INR: 120000`, `USD: 15000`, etc.) |

### Adzuna Configuration Profiles

- **Repository / Reviewer Defaults (active in `config.py` and `.env.example`):** suited for a normal activated Adzuna API key:
  - `JOBS_MODE=live`, `MAX_API_CALLS_PER_RUN=12`, `API_CALLS_PER_ATTEMPT=4,3,3`, `ADZUNA_CALL_CAP=0` (uncapped; still logs usage to `.cache/adzuna_calls.json`), `ADZUNA_PROVIDER_RETRIES=2`.
- **Strict Profile (commented in `.env.example`):** suited for a pending-activation key capped at 25 total test calls:
  - `JOBS_MODE=replay`, `MAX_API_CALLS_PER_RUN=4`, `API_CALLS_PER_ATTEMPT=2,1,1`, `ADZUNA_CALL_CAP=17`, `ADZUNA_PROVIDER_RETRIES=0`. Whenever `JOBS_MODE=live` fetches pages, responses save under `.cache/adzuna/` for subsequent replay (when an exact query hash misses, replay uses approximate matching and logs a warning).

> [!NOTE]
> **Throughput:** The client-side `InMemoryRateLimiter` caps Gemini calls at `GEMINI_MAX_RPM=12` (`0.2` RPS). Although `Send` fans out `analyse_batch` workers concurrently (`MAX_CONCURRENCY=3`), outbound Gemini calls serialize at ~5s intervals (~30–60s per run).

## Running the CLI & Web UI

### Web UI (`app.py`)

```powershell
.\.venv\Scripts\python.exe -m streamlit run app.py
```

The UI caches the compiled `StateGraph` + `MemorySaver` via `st.cache_resource`, derives screen phase directly from checkpointer snapshots (`inspect_thread`), persists `thread_id` in `st.query_params` so refreshing the browser tab resumes the active run within the same server session, guards active threads with a process-level per-`thread_id` lock (`acquire_thread_flight`), dispatches `clarify` and optional `plan_review` (`Review search plan before fetching`) pauses by `kind`, streams node updates via `st.status`, renders styled summary/insight/dark-outlook/metric cards, shows `Run Notes & Caveats` and `evidence.md` in expanders, and provides `brief.md` / `brief.json` downloads. Run headless with `.\.venv\Scripts\python.exe -m streamlit run app.py --server.headless true`.

| Clarification Form (HITL Pause) | Search Plan Review (Opt-In Pause) | Resumed Replay Brief | Clear Replay Brief |
| --- | --- | --- | --- |
| ![Clarification pause UI](docs/images/ui_clarify.png) | ![Plan review UI](docs/images/ui_plan_review.png) | ![Resumed brief UI](docs/images/ui_resumed_brief.png) | ![Brief cards UI](docs/images/ui_brief_bangalore.png) |

### CLI (`cli.py`)

```powershell
# Inspect flags
.\.venv\Scripts\python.exe cli.py --help

# Live run (or override to replay against .cache/adzuna/ without live Adzuna calls)
.\.venv\Scripts\python.exe cli.py "Data Analyst, Bangalore" --jobs-mode replay

# Save outputs to a custom folder
.\.venv\Scripts\python.exe cli.py "Data Analyst, Bangalore" --jobs-mode replay --out outputs\my_run

# Non-interactive clarification using repeatable --answer flags
.\.venv\Scripts\python.exe cli.py "Engineer, Texas" --jobs-mode replay --answer "Software Engineer" --answer "Austin, Texas" --out outputs\my_run

# Pause after plan_search to approve/edit/cancel interactively (or auto-approve cleanly)
.\.venv\Scripts\python.exe cli.py "Data Analyst, Bangalore" --jobs-mode replay --review-plan
.\.venv\Scripts\python.exe cli.py "Data Analyst, Bangalore" --jobs-mode replay --review-plan --approve-plan

# Fixture mode (0 Adzuna network or cache access; still uses GEMINI_API_KEY for LLM calls)
.\.venv\Scripts\python.exe cli.py "Data Analyst, Bangalore" --offline
```

**CLI Flags & Written Files:**
- `--offline`: Force `FixtureProvider` (trimmed `tests/fixtures/` files; `0` Adzuna network/cache access; requires `GEMINI_API_KEY`).
- `--jobs-mode {live,replay}`: Override `JOBS_MODE`.
- `--answer TEXT`: Repeatable non-interactive clarification answer; aborts pre-search if the answer count mismatches intake questions.
- `--review-plan`: Opt in for this run to pause after `plan_search` (`approve`, `edit`, or `cancel` before fetching).
- `--approve-plan`: Non-interactively approve the generated search plan when a `plan_review` interrupt occurs.
- `--out PATH`: Write outputs to `PATH` instead of `outputs/<YYYYMMDD_HHMMSS>/` (git-ignored except `samples/`).
- Outputs (`brief.json`, `brief.md`, `evidence.md`, and optional `questions.md`) are UTF-8 encoded with tracking query parameters (`?utm_source=...`) stripped from posting URLs. On Windows `cp1252` terminals, `cli.py` reconfigures `stdout`/`stderr` to UTF-8 with `errors="replace"` so `₹` prints cleanly.

### Offline Tests & Lint

```powershell
# Default offline pytest suite (0 live API calls)
.\.venv\Scripts\python.exe -m pytest -v

# Linter & formatting check
.\.venv\Scripts\python.exe -m ruff check .
.\.venv\Scripts\python.exe -m ruff format --check .
```

## Sample Outputs

See [samples/README.md](samples/README.md) for committed sample outputs:
- [samples/run_clear/](samples/run_clear/) — `"Data Analyst, Bangalore"` (`in` replay, `67` relevant of `131` analysed, `23` disclosed `₹7.5 lakh`–`₹15 lakh` / median `₹9.5 lakh`, lead skills `SQL`, `Python`, `Excel`, `Power BI`, `Hive`)
- [samples/run_ambiguous/](samples/run_ambiguous/) — `"Engineer, Texas"` (`us` live capture at commit `6f72303` with HITL Q&A in [questions.md](samples/run_ambiguous/questions.md), `76` predicted salaries excluded, `USD 150,000`–`USD 188,000` / median `USD 169,000`)

## Known Limitations

- Extracted skills come from truncated ~500-character snippets (strict lower bound; `skills_top` capped at `Medium`).
- LLM adjacent-title relevance filtering can vary slightly between runs on identical cached snippets.
- Salary bands reflect only the disclosing minority (excluding `salary_is_predicted` and hourly/monthly leaks) and do not perform FX conversion across currencies.
- Top-ranked search pages are not uniform random samples; Adzuna query match totals are source-reported upper bounds (not additive).
- Hiring outlook reflects demand-side posting data only; `--jobs-mode replay` is approximate when query wording changes; `MemorySaver` resets on process restart. See [TRADEOFFS.md](TRADEOFFS.md) (`Known Limitations`) and [docs/WRITEUP.md](docs/WRITEUP.md).

## Project Documentation

- [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md) — Streamlit Community Cloud deployment, secrets bridging, quota policy, key rotation, and takedown guide
- [docs/WRITEUP.md](docs/WRITEUP.md) — 1-page architecture, HITL, failure modes, and next steps write-up
- [docs/INTERVIEW_NOTES.md](docs/INTERVIEW_NOTES.md) — Walkthrough of B1 (UI HITL clarify) and B3 (search-plan review) seams, tests, and trade-offs
- [ARCHITECTURE.md](ARCHITECTURE.md) — LangGraph design, state schema, routing, and layering
- [TRADEOFFS.md](TRADEOFFS.md) — Numbered engineering decisions (`T-01`–`T-65`) and Known Limitations
- [SECURITY.md](SECURITY.md) — Secrets handling, prompt-injection isolation, UI security, and quota protections
- [TESTING.md](TESTING.md) — Offline unit/graph testing strategy, Section 16 matrix, and opt-in live tests
- [CHANGELOG.md](CHANGELOG.md) — Phase-by-phase and `v1.0.0`–`v1.2.0` release history

## Attribution

- Job data from [Adzuna](https://www.adzuna.com).
- UI design language inspired by Supabase, via [awesome-design-md](https://github.com/VoltAgent/awesome-design-md) (MIT License). Not affiliated with Supabase.
