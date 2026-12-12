# Testing Strategy

> **Status:** Phase 1 complete (24 offline unit and graph tests passing; opt-in live HITL test verified).

## Test Pyramid

- **Default (`pytest`)**: Offline only (`-m 'not live'`). Uses scripted fake LLM gateways, `respx` HTTP mocks, `FixtureProvider`, and real LangGraph `MemorySaver`. Zero network or live LLM calls.
- **Unit tests (`tests/unit/`)**:
  - `test_schemas_and_providers.py`: `Settings` per-node thinking levels, `Posting.has_disclosed_salary`, Adzuna row mapping (`salary_is_predicted` as `"0"`/`0`/`"1"`/`1`/`None`, HTML/control stripping, malformed rows), `FixtureProvider`, `AdzunaProvider` record/replay + 429 + secret redaction, and `route_after_intake` branches.
  - `test_llm_gateway.py`: structured-output repair retries ending in `HumanMessage`, `LLMOutputError` after 2 repairs, `BudgetExceeded`, 429 retry-delay backoff, and daily-quota fast fail (`LLMUnavailable`).
- **Graph tests (`tests/graph/`)**:
  - `test_phase1_hitl.py`: clear request (`"Data Analyst, Bangalore"`) runs straight through; ambiguous request (`"Engineer, Texas"`) pauses via `interrupt()`, resumes via `Command(resume=...)` on the same `thread_id`, and records `qa_history`; vague answers hit `clarify_rounds == 2` and proceed with a run note; `cli.py` interrupt loop end-to-end.
  - `test_phase1_live.py` (`@pytest.mark.live`): opt-in Gemini verification of both clear and ambiguous HITL paths.
- **Fixtures (`tests/fixtures/`)**:
  - `adzuna_in_sample.json` and `adzuna_us_sample.json`: 6 trimmed postings each, derived from Phase 0 cached smoke responses with tracking tokens and redirect query strings removed.

## Running Tests & Lint

```powershell
# Default offline suite (0 live API calls)
.\.venv\Scripts\python.exe -m pytest -v

# Opt-in live tests (uses real Gemini quota)
.\.venv\Scripts\python.exe -m pytest -m live -v

# Linter
.\.venv\Scripts\python.exe -m ruff check .
```
