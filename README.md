# Talent Market Scout

A human-in-the-loop LangGraph agent that turns a hiring request (role, location, optional details) into an evidence-backed market brief (JSON and Markdown).

> **Status:** Phase 5 complete — CLI, LangGraph agent pipeline, Section 16 edge-case hardening, and recorded sample runs ready; Streamlit UI (`app.py`) in Phase 6. (client-ready 1–2 page `brief.md`, `evidence.md` sidecar, display-only formatting with zero raw decimals, multi-stat outlook, evidence-matched `skills_top` confidence, and unified `medium` thinking defaults).

## Setup

1. Create a virtual environment and install pinned dependencies (Python 3.11+, verified on Python 3.14.6):

   ```powershell
   python -m venv .venv
   .\.venv\Scripts\python.exe -m pip install -e ".[dev]"
   ```

2. Copy `.env.example` to `.env` and set your API keys:
   - `GEMINI_API_KEY` (Google AI Studio key; default model `gemini-3.5-flash-lite`)
   - `ADZUNA_APP_ID` and `ADZUNA_APP_KEY` (Adzuna Jobs API)
   - Explicit per-node thinking levels (`THINKING_INTAKE`, `THINKING_PLAN_SEARCH`, `THINKING_FETCH_AGENT`, `THINKING_ANALYSE_BATCH`, `THINKING_WRITE_BRIEF` all default to `medium`).
   - Batch and brief controls: `MAX_POSTINGS_ANALYSED=300`, `MAX_CONCURRENCY=3`, `LEAD_SKILL_MIN_POSTINGS=3`.

> [!WARNING]
> **Adzuna 25-call pending-activation cap:** While the Adzuna key is pending activation, `config.py` and `.env.example` default to `JOBS_MODE=replay`, `MAX_API_CALLS_PER_RUN=4`, `API_CALLS_PER_ATTEMPT=2,1,1`, `ADZUNA_CALL_CAP=17` (preserving 8 calls for live demo), and `ADZUNA_PROVIDER_RETRIES=0`. Keep `JOBS_MODE=replay` during development and testing so recorded `.cache/adzuna/` responses are reused without spending live calls. Whenever `--jobs-mode live` is run, responses are automatically written to `.cache/adzuna/` for subsequent replay.

> [!NOTE]
> **Throughput:** The client-side `InMemoryRateLimiter` caps Gemini calls at 12 RPM (`0.2` RPS, 80% of the 15 RPM free-tier limit). Even though `Send` fans out `analyse_batch` workers concurrently (`MAX_CONCURRENCY=3`), the rate limiter serializes outbound Gemini requests at ~5s intervals, so a typical run takes ~30–60 seconds depending on batch count.

## CLI Flags & Usage

### CLI (`cli.py`)

```powershell
# Default replay mode (uses Gemini + recorded .cache/adzuna/ responses; 0 live Adzuna calls)
.\.venv\Scripts\python.exe cli.py "Data Analyst, Bangalore" --jobs-mode replay

# Non-interactive clarification with repeatable --answer flags
.\.venv\Scripts\python.exe cli.py "Engineer, Texas" --jobs-mode replay --answer "Software Engineer" --answer "Austin, Texas" --out outputs\my_run

# Offline mode (uses Gemini + trimmed tests/fixtures/ via FixtureProvider)
.\.venv\Scripts\python.exe cli.py "Data Analyst, Bangalore" --offline

# Interactive ambiguous request (pauses with clarifying questions, then resumes on the same thread)
.\.venv\Scripts\python.exe cli.py "Engineer, Texas" --offline
```

**CLI Flags & Outputs:**
- `--offline`: Force `FixtureProvider` (trimmed `tests/fixtures/` files; 0 Adzuna network or cache access).
- `--jobs-mode {live,replay}`: Override `JOBS_MODE` (`replay` reads `.cache/adzuna/`; `live` queries Adzuna and always records responses to `.cache/adzuna/`).
- `--answer TEXT`: Supply non-interactive clarification answers (repeatable, e.g. `--answer "Software Engineer" --answer "Austin, Texas"`). Omit to answer interactively. If the count differs from the clarifying questions asked, the CLI prints the questions and aborts before making any job-search call.
- `--out PATH`: Write outputs into `PATH` instead of `outputs/<YYYYMMDD_HHMMSS>/` (git-ignored except `samples/`).
- **Written files (all UTF-8 encoded with tracking query params stripped from posting URLs; console `stdout`/`stderr` also reconfigured to UTF-8 with replacement on Windows):**
  - `brief.json`: Validated `MarketBrief` JSON (`model_dump_json(indent=2)`) including `stats`, `run_notes`, per-metric `evidence` posting IDs, and `evidence_appendix` (`id`, `title`, `company`, `url`).
  - `brief.md`: Compact 1–2 page deterministically rendered Markdown brief with formatted display values (INR lakhs with bracketed full INR, integer percentages/days, original employer spellings, repeated skills + singleton collapse, no inline appendix table, and pointer to `evidence.md` plus Adzuna footer).
  - `evidence.md`: Sidecar Markdown appendix containing the per-metric `evidence` ID lists and full `Posting Citations` table with sanitized URLs.
  - `questions.md`: Written when clarification questions were asked during the run.

### Lint & Tests (Offline by Default)

```powershell
.\.venv\Scripts\python.exe -m ruff check .
.\.venv\Scripts\python.exe -m pytest -v
```

## Sample Outputs

See [samples/README.md](samples/README.md) for committed end-to-end sample outputs:
- [samples/run_clear/](samples/run_clear/) — `"Data Analyst, Bangalore"` (`in` replay, zero clarifying questions, `₹14.5 lakh` median INR pay, `SQL`/`Python` lead skills with thin-evidence note)
- [samples/run_ambiguous/](samples/run_ambiguous/) — `"Engineer, Texas"` (`us` live HITL pause captured in [questions.md](samples/run_ambiguous/questions.md), `76` predicted salaries excluded, `USD 169,050` / displayed `USD 169,000` median pay)

## Project Documentation

- [ARCHITECTURE.md](ARCHITECTURE.md) — LangGraph design, state schema, routing, and layering
- [TRADEOFFS.md](TRADEOFFS.md) — Numbered engineering decisions and known limitations
- [SECURITY.md](SECURITY.md) — Secrets handling, prompt-injection posture, and quota protections
- [TESTING.md](TESTING.md) — Offline unit/graph testing strategy and opt-in live tests
- [CHANGELOG.md](CHANGELOG.md) — Phase-by-phase change history

## Attribution

Job data from [Adzuna](https://www.adzuna.com).
