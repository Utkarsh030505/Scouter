# Testing Strategy

> **Status:** `v1.0.0` + `feature/b1-b3` Phase A (B1 complete — 104 offline unit, graph, Section 16 edge-case, UI contrast/AST, and `AppTest` end-to-end clarify/resume tests passing; `0` live calls in default `pytest`).

## Test Pyramid

- **Default (`pytest`)**: Offline only (`-m 'not live'`). Uses scripted fake LLM gateways, `respx` HTTP mocks, `FixtureProvider`, test-only synthetic generators, and real LangGraph `MemorySaver`. Zero network or live LLM calls.
- **Unit tests (`tests/unit/`)**:
  - `test_schemas_and_providers.py`: `Settings` (verifying `medium` thinking default for every node, `lead_skill_min_postings=3`, and reviewer repository defaults `jobs_mode="live"`, `max_api_calls_per_run=12`, `api_calls_per_attempt="4,3,3"`, `adzuna_call_cap=0`, `adzuna_provider_retries=2`), `Posting.has_disclosed_salary`, Adzuna row mapping (`salary_is_predicted` `"0"`/`0`/`"1"`/`1`/`None`, HTML/control stripping, malformed rows), `FixtureProvider`, `AdzunaProvider` record/replay + always-cache-on-live + 429 + secret redaction, `AdzunaCallBudget(cap=0)` uncapped counter + fresh missing `.cache/` dir creation, and `route_after_intake`.
  - `test_llm_gateway.py`: structured repair retries ending in `HumanMessage`, `LLMOutputError`, `BudgetExceeded`, 429 retry-delay backoff, daily-quota fast fail, and transient `5xx`/`503`/`UNAVAILABLE`/timeout retries (max 2 with jitter, budget-counted) -> `LLMUnavailable`.
  - `test_phase2_routing_reducer_tools.py`: `route_after_assess` boundaries (`29/30`, `4/5`), `merge_dedupe` reducer (empty state, `id`, normalized `(title, company, location)`), `search_jobs` clamping/coercion/error returns + `"no cap"` budget string, approximate-replay `RunNotes` propagation & CLI warning, `assess`, `broaden`, `AdzunaProvider` `respx` retries, and replay single-use fallback fidelity.
  - `test_phase3_analytics.py`: salary median/P25/P75, plausibility floor + Tukey 3x IQR fence, `< 5` insufficient pay suppression, predicted and `<= 0` exclusions, relevant-postings disclosure denominator, skill canonicalization (`"C/C++"` -> `"C++"`) + raw unknown casing (`"DAX"`) + once-per-posting counting + singleton count, employer normalization + most-common original spelling + `distinct_employers`, confidence boundaries (`9/10`, `29/30`) and `Medium` skills cap, and `<posting ref="...">` delimiters + tightened adjacent-title relevance prompt.
  - `test_phase4_brief_and_render.py`: formatting helpers (`format_lakh`, `format_salary` INR vs USD, `format_percent`, `format_days`, `format_query_matches_line`, `sanitize_url`, `is_tautological_30d`), `normalize_title` and `top_titles`, per-metric `n_behind` (verifying uncapped `recency` count past 50-ID evidence cap) and disclosed-only `pay_disclosure` evidence, inline `(based on N postings, ...)` salary band + pay-skew Run Notes line, omission of 30d share whenever `search_window_days <= 30`, `check_numeric_grounding`, zero raw-float regex check across `brief.md`/`evidence.md`/LLM prompt JSON, singleton skill collapse, deduplicated Run Notes, `brief.md` without appendix + `evidence.md` sidecar + Adzuna footer, zero `utm_source` check over real `.cache/adzuna/` output rendering without mutating raw cache, `cp1252` `₹` console printing, `MarketBrief` JSON round-trip, and `write_brief_outputs`.
  - `test_ui_helpers.py`: strict `"High" | "Medium" | "Low"` enum allowlist on `confidence_chip_html()`, AST verification that `app.py` passes ONLY static CSS + fixed enum chips to `unsafe_allow_html=True`, WCAG AA contrast verification (`#171717` on `#3ecf8e`, `#707070` on `#ffffff` and `#fafafa`, `#ffffff`/`#b2b2b2` on `#1c1c1c`), zero Supabase branding in UI files, supported `.streamlit/config.toml` keys validation, `cap=0` sidebar string (`"0 used (no cap)"`), `APP_PASSCODE` constant-time verification, and URL sanitization in downloads.
  - `test_app_hitl.py`: checkpointer-driven phase derivation (`runner.inspect_thread` across `idle`, `awaiting_clarification`, `awaiting_plan_review`, `running`, `done`, `error`), backward-compatible `parse_interrupt_payload` defaulting missing `kind` to `"clarify"`, `UI_INTERRUPT_HANDLERS`/`CLI_INTERRUPT_HANDLERS` kind dispatching, `normalize_thread_id_param`/`extract_clarify_round_cap_note`/`format_friendly_error`, and 6 real `app.py` Streamlit `AppTest` offline scenarios (using `set_ui_resource_factory` + `clear_ui_cache()`): full clarify pause->resume->brief + downloads, vague answers hitting round cap with visible assumptions warning, zero graph re-invocation on post-submit reruns, `?thread_id=` browser refresh recovery (plus unknown thread fallback), friendly `LLMUnavailable`/`BudgetExceeded` error screens, and `APP_MAX_RUNS=1` / `APP_PASSCODE` / in-flight `is_running` guards.
- **Graph tests (`tests/graph/`)**:
  - `test_phase1_hitl.py`: clear path, `"Engineer, Texas"` `interrupt()` / `Command(resume=...)`, vague-answer round cap, `cli.py` interrupt loop.
  - `test_phase2_fetch_loop.py`: happy path multi-page fetch, no-tool-call fallback, extra-call allotment drop, 2x broadening then continuation, zero postings -> `insufficient_data`, partial tool error, `cli.py` node progress + final summary.
  - `test_phase3_batches.py`: 340 synthetic postings capped to 300 across 6 `Send` batches, failing batch degraded with unanalysed postings while remaining batches complete, hallucinated/omitted refs handled safely, mid-run `BudgetExceeded` graceful degradation, and local-currency no-FX assumption.
  - `test_phase4_brief_graph.py`: Python-computed confidence/`postings_behind` (incl. `skills_top` `min(named skills)` + `base_sample_size`) and `lead_skills` threshold (`>= 3` postings with `"thin evidence"` when `< 3` qualify), metric-matched `evidence["skills_top"]` and `evidence["pay_disclosure"]`, repair retries on invalid `metric_key`/unknown `skills_named`/one-signal `outlook_reason`/ungrounded `suggested_title`, fallback to `status="degraded"` on `LLMOutputError` and `BudgetExceeded`, forbidding `salary_range` when no pay data is disclosed, and `insufficient_data` path at `0` and `4` postings with 0 LLM calls.
  - `test_phase5_edge_cases.py`: full Section 16 edge-case matrix (unresolved location vs unsupported country routing, empty/whitespace/gibberish/500-char truncated/prompt-injection intake, vague answer 2-round cap & differing requested currency assumption, predicted-only & mixed hourly pay yielding 0 disclosed, niche role 2x broadening -> `"Directional only"` + `Low` tags, total Adzuna outage `"Data source unavailable"` vs `"No sufficient results found"`, deterministic source-totals `Medium` cap with `uses_source_totals=False`, CLI `--answer` preservation & pre-search mismatch abort, and CLI Gemini 429/daily quota non-zero exit without traceback).
  - `test_phase1_live.py` (`@pytest.mark.live`): opt-in live Gemini HITL check.
- **Fixtures & Synthetic Data (`tests/fixtures/`)**:
  - `adzuna_in_sample.json` and `adzuna_us_sample.json`: 6 hand-trimmed postings each from Phase 0 smoke cache.
  - `synthetic.py`: clearly labelled `SYNTHETIC` posting generator and `SyntheticJobsProvider`.
- **Manual UI Verification (Replay Mode Only):**
  - Verified `streamlit run app.py` in `JOBS_MODE=replay` (`ADZUNA_CALL_CAP=17`): `"Engineer, Texas"` clarification pause form (`docs/images/ui_clarify.png`), browser page reload retaining `?thread_id=` and the pending Round 1 questions, resuming with `"Software Engineer"` and `"Austin, Texas"` through to full completion (`docs/images/ui_resumed_brief.png`), and `"Data Analyst, Bangalore"` replay completion (`docs/images/ui_brief_bangalore.png`) with `Hiring Outlook` dark card, monochrome confidence pills, live sidebar `Session runs` / `8/17` counter, and zero `.env`/key exposure (`0` live Adzuna calls).

## Phase 5 Edge-Case Matrix (`Section 16`)

Offline coverage of every row in Section 16 plus Phase 5 polish invariants lives in `tests/graph/test_phase5_edge_cases.py`, `tests/unit/test_phase4_brief_and_render.py`, and earlier phase suites:

| Case | Expected behaviour | Test name | Status |
| --- | --- | --- | --- |
| `"Engineer, Texas"` | Clarifies role + city (`questions.md`), resumes on same thread (`cli.py --answer` preserves positional request & aborts pre-search on count mismatch) | `test_phase1_hitl.py::test_ambiguous_request_pauses_and_resumes_on_same_thread`, `test_phase5_edge_cases.py::test_cli_answer_flag_preserves_request_and_aborts_on_mismatch_before_search` | Pass |
| `"Data Analyst, Bangalore"` | Clear request routes directly to `plan_search` with zero interrupts | `test_phase1_hitl.py::test_clear_request_runs_without_interrupt` | Pass |
| Location with no resolvable country | Stays on `clarify` path (does not auto-fail to `insufficient`) | `test_phase5_edge_cases.py::test_unresolved_location_clarifies_while_unsupported_country_routes_insufficient` | Pass |
| Explicitly unsupported country | Routes directly to `insufficient` (`0` Adzuna calls), lists supported countries, no traceback | `test_phase5_edge_cases.py::test_unresolved_location_clarifies_while_unsupported_country_routes_insufficient` | Pass |
| Empty, whitespace-only, gibberish, >500 chars, prompt-injection text | Whitespace CLI exits cleanly with error; empty/gibberish clarifies; >500-char request is truncated + `<user_request>` delimited + noted in `run_notes` | `test_phase5_edge_cases.py::test_empty_whitespace_and_gibberish_requests_handled_safely`, `test_long_and_prompt_injection_request_truncated_delimited_and_noted` | Pass |
| Vague answer (`"whatever"`) | Clarifies at most 2 rounds, logs assumptions, continues to fetch | `test_phase5_edge_cases.py::test_vague_answer_round_cap_and_differing_currency_assumption` | Pass |
| >200 postings | Capped newest-first at `MAX_POSTINGS_ANALYSED=300` (6 batches), run note added | `test_phase3_batches.py::test_340_postings_capped_to_300_six_batches_merged` | Pass |
| Niche role / small town | Broadens at most 2 times (`fetch_attempts=2`), proceeds when `>= 5` with `"Directional only"` note + `Low` tags | `test_phase5_edge_cases.py::test_niche_role_broadens_twice_proceeds_directional_only_with_low_tags` | Pass |
| `< 5` relevant postings | `status="insufficient_data"`, short honest summary, no brief LLM call | `test_phase4_brief_graph.py::test_insufficient_path_with_zero_and_four_postings` | Pass |
| No salary at all / predicted-only / mixed hourly | Predicted (`salary_is_predicted`) & hourly below floor excluded; `disclosed=0` sets `insufficient_pay_data=True` and `salary_band=None` | `test_phase4_brief_graph.py::test_no_salary_data_disallows_salary_range_and_omits_band`, `test_phase5_edge_cases.py::test_predicted_only_and_mixed_hourly_salaries_yield_zero_disclosed`, `test_phase3_analytics.py::test_salary_stats_median_quantiles_floor_tukey_and_exclusions` | Pass |
| Adzuna 429 / timeout / 5xx | Retries transiently; partial failure completes; total outage reports `"Data source unavailable"` distinctly from `"No sufficient results found"` | `test_phase2_routing_reducer_tools.py::test_adzuna_provider_retries_on_500_timeout_and_fails_on_invalid_json`, `test_phase2_fetch_loop.py::test_graph_partial_tool_error_still_completes`, `test_phase5_edge_cases.py::test_all_adzuna_calls_fail_reports_unavailable_distinct_from_no_results` | Pass |
| Gemini 429 & daily quota exhausted | 429 backs off and retries; daily quota fails fast; CLI exits non-zero cleanly without traceback | `test_llm_gateway.py::test_rate_limit_retries_and_daily_quota_fast_fail`, `test_phase5_edge_cases.py::test_cli_gemini_429_and_daily_quota_exit_nonzero_without_traceback` | Pass |
| Malformed LLM JSON | Up to 2 repair retries; on persistent failure/budget exhaustion falls back to deterministic `status="degraded"` brief | `test_llm_gateway.py::test_structured_raises_llm_output_error_after_two_repairs`, `test_phase4_brief_graph.py::test_malformed_brief_twice_and_budget_exceeded_fall_back_to_degraded` | Pass |
| Requested currency differs from local | Keeps local Adzuna currency (no FX conversion) and records explicit assumption | `test_phase5_edge_cases.py::test_vague_answer_round_cap_and_differing_currency_assumption` | Pass |
| Duplicate postings | Deduplicated by `id` first, then normalized `(title, company, location)` | `test_phase2_routing_reducer_tools.py::test_merge_dedupe_handles_empty_id_and_normalized_key` | Pass |
| URL sanitization, `₹` console encoding, deterministic source-total cap, tautological 30d omission | Query strings stripped on outputs (`0` `utm_source`, raw `.cache/` untouched); `cp1252` stream safe; source-total citations capped at `Medium` even when LLM flag is `False`; 30d 100% omitted | `test_phase4_brief_and_render.py`, `test_phase5_edge_cases.py::test_source_totals_insight_capped_at_medium_even_when_flag_false` | Pass |

## Running Tests & Lint

```powershell
# Default offline suite (0 live API calls)
.\.venv\Scripts\python.exe -m pytest -v

# Coverage report on Phase 5 targets (domain, routing, write_brief)
.\.venv\Scripts\python.exe -m pytest --cov=scout.domain --cov=scout.agent.routing --cov=scout.agent.nodes.write_brief --cov-report=term-missing -v

# Opt-in live tests (uses real Gemini quota)
.\.venv\Scripts\python.exe -m pytest -m live -v

# Lint, format check & offline tests (all must pass on every commit)
.\.venv\Scripts\python.exe -m ruff check .
.\.venv\Scripts\python.exe -m ruff format --check .
.\.venv\Scripts\python.exe -m pytest -v
```
