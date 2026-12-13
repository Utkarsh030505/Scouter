# Talent Market Scout

A human-in-the-loop LangGraph agent that turns a hiring request (role, location, optional details) into an evidence-backed market brief (JSON, Markdown, and Streamlit UI).

> **Status:** `v1.1.0-dev` (B1 + B3 complete on `feature/b1-b3`) — CLI (`cli.py`), LangGraph HITL pipeline (`scout.agent`) with checkpointer-driven clarify & opt-in search plan review, Streamlit UI (`app.py`), Section 16 edge-case hardening, recorded samples (`samples/`), and technical docs ([docs/WRITEUP.md](docs/WRITEUP.md), [docs/INTERVIEW_NOTES.md](docs/INTERVIEW_NOTES.md)).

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

   Configure your credentials in `.env`:
   - `GEMINI_API_KEY` (Google AI Studio key; default model `gemini-3.5-flash-lite`)
   - `ADZUNA_APP_ID` and `ADZUNA_APP_KEY` (Adzuna Jobs API)
   - Per-node thinking defaults: `THINKING_INTAKE`, `THINKING_PLAN_SEARCH`, `THINKING_FETCH_AGENT`, `THINKING_ANALYSE_BATCH`, `THINKING_WRITE_BRIEF` (`medium`)
   - Batch & skill thresholds: `MAX_POSTINGS_ANALYSED=300`, `MAX_CONCURRENCY=3`, `LEAD_SKILL_MIN_POSTINGS=3`
   - UI session controls & optional HITL gates: `APP_MAX_RUNS=5` (per browser session), `APP_PASSCODE=` (optional), `REVIEW_PLAN=false` (opt-in pause after `plan_search` to approve, edit, or cancel)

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

The UI caches the compiled `StateGraph` + `MemorySaver` via `st.cache_resource`, derives screen phase directly from checkpointer snapshots (`inspect_thread`), persists `thread_id` in `st.query_params` so refreshing the browser tab resumes the active run within the same server session, guards active threads with a process-level per-`thread_id` lock (`acquire_thread_flight`), dispatches `clarify` and optional `plan_review` (`Review search plan before fetching`) pauses by `kind`, streams node updates via `st.status`, renders styled summary/insight/dark-outlook/metric cards, shows `Run Notes & Caveats` and `evidence.md` in expanders, and provides `brief.md` / `brief.json` downloads.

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

- [docs/WRITEUP.md](docs/WRITEUP.md) — 1-page architecture, HITL, failure modes, and next steps write-up
- [docs/INTERVIEW_NOTES.md](docs/INTERVIEW_NOTES.md) — Walkthrough of B1 (UI HITL clarify) and B3 (search-plan review) seams, tests, and trade-offs
- [ARCHITECTURE.md](ARCHITECTURE.md) — LangGraph design, state schema, routing, and layering
- [TRADEOFFS.md](TRADEOFFS.md) — Numbered engineering decisions (`T-01`–`T-60`) and Known Limitations
- [SECURITY.md](SECURITY.md) — Secrets handling, prompt-injection isolation, UI security, and quota protections
- [TESTING.md](TESTING.md) — Offline unit/graph testing strategy, Section 16 matrix, and opt-in live tests
- [CHANGELOG.md](CHANGELOG.md) — Phase-by-phase and `v1.0.0` release history

## Attribution

- Job data from [Adzuna](https://www.adzuna.com).
- UI design language inspired by Supabase, via [awesome-design-md](https://github.com/VoltAgent/awesome-design-md) (MIT License). Not affiliated with Supabase.
