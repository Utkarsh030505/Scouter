# Testing Strategy

> **Status:** Phase 2 complete (45 offline unit and graph tests passing; 0 live calls in default `pytest`).

## Test Pyramid

- **Default (`pytest`)**: Offline only (`-m 'not live'`). Uses scripted fake LLM gateways, `respx` HTTP mocks, `FixtureProvider`, test-only synthetic generators, and real LangGraph `MemorySaver`. Zero network or live LLM calls.
- **Unit tests (`tests/unit/`)**:
  - `test_schemas_and_providers.py`: `Settings` per-node thinking levels, `Posting.has_disclosed_salary`, Adzuna row mapping (`salary_is_predicted` as `"0"`/`0`/`"1"`/`1`/`None`, HTML/control stripping, malformed rows), `FixtureProvider`, `AdzunaProvider` record/replay + 429 + secret redaction, and `route_after_intake`.
  - `test_llm_gateway.py`: structured-output repair retries ending in `HumanMessage`, `LLMOutputError` after 2 repairs, `BudgetExceeded`, 429 retry-delay backoff, and daily-quota fast fail (`LLMUnavailable`).
  - `test_phase2_routing_reducer_tools.py`: `route_after_assess` branches and exact boundaries (`29/30` and `4/5`), `merge_dedupe` reducer (empty initial state, `id` dedupe, normalized `(title, company, location)` dedupe), `search_jobs` tool (clamping `results_per_page <= 50` and `page >= 1`, country coercion + run note, budget exhaustion and provider errors returning JSON strings with empty artifacts), `assess` title token matching (`plural 's'` stripping), `broaden` 2-rung ladder, and `AdzunaProvider` `respx` retries (`timeout`, `502 -> 200`, invalid JSON, `429` without `Retry-After`).
- **Graph tests (`tests/graph/`)**:
  - `test_phase1_hitl.py`: clear path, `"Engineer, Texas"` `interrupt()` / `Command(resume=...)`, vague-answer round cap, and `cli.py` interrupt loop.
  - `test_phase2_fetch_loop.py`: happy path parallel multi-page fetch (`>= 30` relevant), `fetch_agent` zero-tool-call deterministic fallback, extra-tool-call allotment dropping, exact 2x broadening then continuation with `"continued with 10 postings after 2 broadenings"` note, zero postings -> `insufficient_data` without crashing, partial tool error completing with partial postings, and `cli.py` node progress + fetch summary.
  - `test_phase1_live.py` (`@pytest.mark.live`): opt-in live Gemini HITL check.
- **Fixtures & Synthetic Data (`tests/fixtures/`)**:
  - `adzuna_in_sample.json` and `adzuna_us_sample.json`: 6 hand-trimmed postings each from Phase 0 smoke cache.
  - `synthetic.py`: clearly labelled `SYNTHETIC` posting generator and `SyntheticJobsProvider` for multi-page and relevance-rate tests offline.

## Running Tests & Lint

```powershell
# Default offline suite (0 live API calls)
.\.venv\Scripts\python.exe -m pytest -v

# Opt-in live tests (uses real Gemini quota)
.\.venv\Scripts\python.exe -m pytest -m live -v

# Linter
.\.venv\Scripts\python.exe -m ruff check .
```
