# Testing Strategy

> **Status:** Phase 4b complete (73 offline unit and graph tests passing; 0 live calls in default `pytest`).

## Test Pyramid

- **Default (`pytest`)**: Offline only (`-m 'not live'`). Uses scripted fake LLM gateways, `respx` HTTP mocks, `FixtureProvider`, test-only synthetic generators, and real LangGraph `MemorySaver`. Zero network or live LLM calls.
- **Unit tests (`tests/unit/`)**:
  - `test_schemas_and_providers.py`: `Settings` (verifying `medium` thinking default for every node and `lead_skill_min_postings=3`), `Posting.has_disclosed_salary`, Adzuna row mapping (`salary_is_predicted` `"0"`/`0`/`"1"`/`1`/`None`, HTML/control stripping, malformed rows), `FixtureProvider`, `AdzunaProvider` record/replay + always-cache-on-live + 429 + secret redaction, `route_after_intake`.
  - `test_llm_gateway.py`: structured repair retries ending in `HumanMessage`, `LLMOutputError`, `BudgetExceeded`, 429 retry-delay backoff, daily-quota fast fail.
  - `test_phase2_routing_reducer_tools.py`: `route_after_assess` boundaries (`29/30`, `4/5`), `merge_dedupe` reducer (empty state, `id`, normalized `(title, company, location)`), `search_jobs` clamping/coercion/error returns, `assess`, `broaden`, `AdzunaProvider` `respx` retries, and replay single-use fallback fidelity.
  - `test_phase3_analytics.py`: salary median/P25/P75, plausibility floor + Tukey 3x IQR fence, `< 5` insufficient pay suppression, predicted and `<= 0` exclusions, relevant-postings disclosure denominator, skill canonicalization + raw unknown casing (`"DAX"`) + once-per-posting counting + singleton count, employer normalization + most-common original spelling + `distinct_employers`, confidence boundaries (`9/10`, `29/30`) and `Medium` skills cap, and `<posting ref="...">` delimiters + tightened adjacent-title relevance prompt.
  - `test_phase4_brief_and_render.py`: formatting helpers (`format_lakh`, `format_salary` INR vs USD, `format_percent`, `format_days`, `format_query_matches_line`), `normalize_title` and `top_titles`, per-metric `n_behind` and disclosed-only `pay_disclosure` evidence, `check_numeric_grounding` (raw and display forms, warning on invented), zero raw-float regex check across `brief.md`/`evidence.md`/LLM prompt JSON, singleton skill collapse, deduplicated Run Notes, `brief.md` without appendix + `evidence.md` sidecar creation, `MarketBrief` JSON round-trip, and `write_brief_outputs`.
- **Graph tests (`tests/graph/`)**:
  - `test_phase1_hitl.py`: clear path, `"Engineer, Texas"` `interrupt()` / `Command(resume=...)`, vague-answer round cap, `cli.py` interrupt loop.
  - `test_phase2_fetch_loop.py`: happy path multi-page fetch, no-tool-call fallback, extra-call allotment drop, 2x broadening then continuation, zero postings -> `insufficient_data`, partial tool error, `cli.py` node progress + final summary.
  - `test_phase3_batches.py`: 340 synthetic postings capped to 300 across 6 `Send` batches, failing batch degraded with unanalysed postings while remaining batches complete, hallucinated/omitted refs handled safely, mid-run `BudgetExceeded` graceful degradation, and local-currency no-FX assumption.
  - `test_phase4_brief_graph.py`: Python-computed confidence/`postings_behind` (incl. `skills_top` `min(named skills)` + `base_sample_size`) and `lead_skills` threshold (`>= 3` postings with `"thin evidence"` when `< 3` qualify), metric-matched `evidence["skills_top"]` and `evidence["pay_disclosure"]`, repair retries on invalid `metric_key`/unknown `skills_named`/one-signal `outlook_reason`/ungrounded `suggested_title`, fallback to `status="degraded"` on `LLMOutputError` and `BudgetExceeded`, forbidding `salary_range` when no pay data is disclosed, and `insufficient_data` path at `0` and `4` postings with 0 LLM calls.
  - `test_phase1_live.py` (`@pytest.mark.live`): opt-in live Gemini HITL check.
- **Fixtures & Synthetic Data (`tests/fixtures/`)**:
  - `adzuna_in_sample.json` and `adzuna_us_sample.json`: 6 hand-trimmed postings each from Phase 0 smoke cache.
  - `synthetic.py`: clearly labelled `SYNTHETIC` posting generator and `SyntheticJobsProvider`.

## Running Tests & Lint

```powershell
# Default offline suite (0 live API calls)
.\.venv\Scripts\python.exe -m pytest -v

# Opt-in live tests (uses real Gemini quota)
.\.venv\Scripts\python.exe -m pytest -m live -v

# Linter
.\.venv\Scripts\python.exe -m ruff check .
```
