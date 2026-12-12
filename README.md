# Talent Market Scout

A human-in-the-loop LangGraph agent that turns a hiring request (role, location, optional details) into an evidence-backed market brief (JSON and Markdown).

> **Status:** Phase 0 complete (scaffold, `config.py`, and smoke tests verified).

## Setup

1. Create a virtual environment and install dependencies (Python 3.11+, verified on Python 3.14.6):

   ```powershell
   python -m venv .venv
   .\.venv\Scripts\python.exe -m pip install -e ".[dev]"
   ```

2. Copy `.env.example` to `.env` and fill in your API keys:
   - `GEMINI_API_KEY` (Google AI Studio key; default model `gemini-3.5-flash-lite`)
   - `ADZUNA_APP_ID` and `ADZUNA_APP_KEY` (Adzuna Jobs API)
   - Note: `config.py` enforces explicit per-node thinking levels (`medium` default) and pending-activation Adzuna caps (`MAX_API_CALLS_PER_RUN=4`, `ADZUNA_CALL_CAP=17`, `JOBS_MODE=replay`) by default.

## Usage

Phase 0 smoke tests (run once after setting `.env`; Adzuna responses are recorded in `.cache/adzuna/` and replayed on subsequent runs):

```powershell
.\.venv\Scripts\python.exe scripts/smoke_llm.py
.\.venv\Scripts\python.exe scripts/smoke_jobs.py
```

Lint and offline test suite:

```powershell
.\.venv\Scripts\python.exe -m ruff check .
.\.venv\Scripts\python.exe -m pytest
```

CLI and Streamlit UI usage will be documented as Phases 1–6 are completed.

## Project Documentation

- [ARCHITECTURE.md](ARCHITECTURE.md) — LangGraph design, state schema, routing, and layering
- [TRADEOFFS.md](TRADEOFFS.md) — Numbered engineering decisions and known limitations
- [SECURITY.md](SECURITY.md) — Secrets handling, prompt-injection posture, and quota protections
- [TESTING.md](TESTING.md) — Offline unit/graph testing strategy and opt-in live tests
- [CHANGELOG.md](CHANGELOG.md) — Phase-by-phase change history
