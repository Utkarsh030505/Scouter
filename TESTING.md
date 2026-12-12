# Testing Strategy

> **Status:** Phase 0 baseline (`pytest` collection verified with 0 tests yet; `ruff` clean).

## Test Pyramid

- **Default (`pytest`)**: Offline only (`-m 'not live'`). Uses deterministic fakes and fixtures with zero network or LLM calls.
- **Unit tests (`tests/unit/`)**: Pure domain analytics, schemas, routing functions, state reducers, and row mapping.
- **Graph tests (`tests/graph/`)**: End-to-end `StateGraph` execution with fake LLM + `FixtureProvider` + `MemorySaver`, verifying `interrupt()` / `Command(resume=...)` and failure/fallback paths.
- **Live tests (`pytest -m live`)**: Opt-in smoke and sample-run verification against real Gemini and Adzuna APIs.
- **Phase 0 smoke scripts**: `scripts/smoke_llm.py` and `scripts/smoke_jobs.py` (with recording cache in `.cache/adzuna/` so Adzuna queries are never fetched twice).

## Running Tests & Lint

```powershell
.\.venv\Scripts\python.exe -m pytest
.\.venv\Scripts\python.exe -m ruff check .
```
