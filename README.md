# Talent Market Scout

A human-in-the-loop LangGraph agent that turns a hiring request (role, location, optional details) into an evidence-backed market brief (JSON and Markdown).

> **Status:** Phase 2 complete (intake HITL loop, `plan_search`, bound `search_jobs` tool, `fetch_agent`, `execute_tool_calls` with `merge_dedupe`, `assess`, deterministic `broaden` ladder, and fetch summary / insufficient stubs).

## Setup

1. Create a virtual environment and install pinned dependencies (Python 3.11+, verified on Python 3.14.6):

   ```powershell
   python -m venv .venv
   .\.venv\Scripts\python.exe -m pip install -e ".[dev]"
   ```

2. Copy `.env.example` to `.env` and set your API keys:
   - `GEMINI_API_KEY` (Google AI Studio key; default model `gemini-3.5-flash-lite`)
   - `ADZUNA_APP_ID` and `ADZUNA_APP_KEY` (Adzuna Jobs API)
   - Explicit per-node thinking levels (`THINKING_*=medium`).

> [!WARNING]
> **Adzuna 25-call pending-activation cap:** While the Adzuna key is pending activation, `config.py` and `.env.example` default to `JOBS_MODE=replay`, `JOBS_CACHE=1`, `MAX_API_CALLS_PER_RUN=4`, `API_CALLS_PER_ATTEMPT=2,1,1`, `ADZUNA_CALL_CAP=17` (preserving 8 calls for live demo), and `ADZUNA_PROVIDER_RETRIES=0`. Keep `JOBS_MODE=replay` during development and testing so recorded `.cache/adzuna/` responses are reused without spending live calls.

## Usage

### CLI (`cli.py`)

```powershell
# Default replay mode (uses Gemini + recorded .cache/adzuna/ responses; 0 live Adzuna calls)
.\.venv\Scripts\python.exe cli.py "Data Analyst, Bangalore" --jobs-mode replay

# Offline mode (uses Gemini + trimmed tests/fixtures/ via FixtureProvider)
.\.venv\Scripts\python.exe cli.py "Data Analyst, Bangalore" --offline

# Ambiguous request (pauses with clarifying questions, then resumes on the same thread)
.\.venv\Scripts\python.exe cli.py "Engineer, Texas" --offline

# Single controlled live Adzuna run (spends up to MAX_API_CALLS_PER_RUN=4 live calls and records them)
.\.venv\Scripts\python.exe cli.py "Data Analyst, Bangalore" --jobs-mode live
```

### Phase 0 Smoke Scripts

```powershell
.\.venv\Scripts\python.exe scripts/smoke_llm.py
.\.venv\Scripts\python.exe scripts/smoke_jobs.py
```

### Lint & Tests (Offline by Default)

```powershell
.\.venv\Scripts\python.exe -m ruff check .
.\.venv\Scripts\python.exe -m pytest -v
```

## Project Documentation

- [ARCHITECTURE.md](ARCHITECTURE.md) — LangGraph design, state schema, routing, and layering
- [TRADEOFFS.md](TRADEOFFS.md) — Numbered engineering decisions and known limitations
- [SECURITY.md](SECURITY.md) — Secrets handling, prompt-injection posture, and quota protections
- [TESTING.md](TESTING.md) — Offline unit/graph testing strategy and opt-in live tests
- [CHANGELOG.md](CHANGELOG.md) — Phase-by-phase change history
