# Talent Market Scout

A human-in-the-loop LangGraph agent that turns a hiring request (role, location, optional details) into an evidence-backed market brief (JSON and Markdown).

> **Status:** Phase 1 complete (HITL `StateGraph`, `LLMGateway`, `AdzunaProvider`/`FixtureProvider`, `runner.py`, and `cli.py`).

## Setup

1. Create a virtual environment and install pinned dependencies (Python 3.11+, verified on Python 3.14.6):

   ```powershell
   python -m venv .venv
   .\.venv\Scripts\python.exe -m pip install -e ".[dev]"
   ```

2. Copy `.env.example` to `.env` and set your API keys:
   - `GEMINI_API_KEY` (Google AI Studio key; default model `gemini-3.5-flash-lite`)
   - `ADZUNA_APP_ID` and `ADZUNA_APP_KEY` (Adzuna Jobs API)
   - Key defaults in `config.py` and `.env.example`: explicit per-node thinking levels (`THINKING_*=medium`), pending-activation Adzuna protection (`MAX_API_CALLS_PER_RUN=4`, `ADZUNA_CALL_CAP=17`, `ADZUNA_PROVIDER_RETRIES=0`, `JOBS_MODE=replay`, `JOBS_CACHE=1`).

## Usage

Run the Phase 1 CLI (uses Gemini for intake; passes `--offline` to select `FixtureProvider` for jobs):

```powershell
# Clear request (runs straight through without pausing)
.\.venv\Scripts\python.exe cli.py "Data Analyst, Bangalore" --offline

# Ambiguous request (pauses with clarifying questions, then resumes on the same thread)
.\.venv\Scripts\python.exe cli.py "Engineer, Texas" --offline
```

Phase 0 smoke scripts:

```powershell
.\.venv\Scripts\python.exe scripts/smoke_llm.py
.\.venv\Scripts\python.exe scripts/smoke_jobs.py
```

Run lint and tests (offline by default):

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
