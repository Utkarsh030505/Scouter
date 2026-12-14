# Talent Market Scout — Technical Write-Up

> *Core `v1.0.0` technical write-up. Subsequent releases added end-to-end UI HITL & opt-in search plan review (`v1.1.0`, see [INTERVIEW_NOTES.md](INTERVIEW_NOTES.md)) and live Streamlit Community Cloud deployment readiness (`v1.2.0`, see [DEPLOYMENT.md](DEPLOYMENT.md)).*

**Talent Market Scout** is a human-in-the-loop LangGraph application that converts a free-form hiring request (`"Data Analyst, Bangalore"`, `"Engineer, Texas"`) into an evidence-backed JSON + Markdown market brief grounded in live or cached Adzuna job postings.

## 1. Architecture (`StateGraph` & Strict Layering)

```
START ─▶ intake ─┬─(needs_clarification & rounds < 2)─▶ clarify (interrupt) ─▶ intake
                 ├─(unsupported ISO country)──────────▶ insufficient ─▶ END
                 └─(clear or round limit reached)─────▶ plan_search ─▶ fetch_agent ─▶ execute_tool_calls ─▶ assess
                                                                          ▲                                  │
                                                                          └────── broaden (max 2) ◀──────────┤
                                                                                                             ├─(>=30 or 2x & >=5)─▶ plan_batches ─▶ [Send analyse_batch x N] ─▶ compute_stats ─▶ write_brief ─▶ END
                                                                                                             └─(2x & <5)──────────▶ insufficient ─▶ END
```

- **Strict inward dependencies:** `domain/` (Pydantic v2 schemas, formatting, pure `demand`/`salary`/`skills`/`confidence` analytics) imports zero I/O or LangGraph. `infra/` isolates `LLMGateway` (12 RPM client-side limiter, per-run budget, repair/transient retries, daily counter) and `JobsProvider` (`AdzunaProvider` record-replay cache + `FixtureProvider`). `agent/` owns `ScoutState` (deduping postings by `id` + normalized `(title, company, location)` via `merge_dedupe`, fanning in parallel `Send` batches via `add`), pure routing, prompts, and node factories injected via `GraphDeps`. `cli.py` and `app.py` (`Streamlit`) are thin adapters over `scout.runner`.
- **LLM for language, Python for numbers:** Gemini handles intake disambiguation, query planning, `<posting>` relevance/skill tagging, and prose synthesis; Python computes every median, quantile, outlier fence, percentage, confidence tag, evidence ID list, URL sanitization, and Markdown render — falling back deterministically to `status="degraded"` if Gemini output fails validation twice or exhausts budget.

## 2. Human-in-the-Loop Pause & Resume

When `intake` detects an ambiguous role (`"Engineer"`), broad region (`"Texas"`), unresolvable geography, or gibberish, `route_after_intake` routes to `clarify`, which runs **zero side effects before `interrupt({"questions": ..., "round": ...})`**. Both adapters preserve the same `thread_id` backed by `MemorySaver` (`JsonPlusSerializer` allowlisting `scout.domain.schemas` models):

- **CLI (`cli.py`):** prints up to 3 questions (interactive `input()` or repeatable `--answer` flags that abort pre-search on count mismatch) and calls `runner.resume_run(graph, thread_id, answers)`.
- **UI (`app.py`):** caches the compiled graph (`@st.cache_resource`), renders one `st.text_input` per question inside a form while keeping session `thread_id`, and resumes on `"Continue analysis"`. After `2` clarification rounds (`MAX_CLARIFY_ROUNDS=2`), `intake` resolves ambiguity with logged assumptions so runs never loop indefinitely.

## 3. Known Failure Modes & Limitations

- **Snippet-only skill extraction:** Adzuna search descriptions are truncated at ~500 characters, making skill frequencies strict lower bounds (and capping `skills_top` confidence at `Medium` with explicit `LEAD_SKILL_MIN_POSTINGS=3` thin-evidence notes).
- **Sample-dependent LLM relevance:** Classification of adjacent titles (`"Business Analyst"`) depends on snippet phrasing and can vary slightly across Gemini runs even on identical cached postings.
- **Disclosing minority & no FX conversion:** `salary_is_predicted` values and sub-floor hourly/monthly rates (plus Tukey 3x IQR outliers) are excluded; pay bands summarize only the disclosing subset (which may skew toward larger employers) in local Adzuna currency with zero FX conversion.
- **Non-random top-ranked pages & source counts:** Fetching 50-result search pages captures top-ranked relevance slices rather than uniform random samples; `total_matches_by_query` figures are source-reported upper bounds, cannot be summed across overlapping queries, and cap insights at `Medium`.
- **Demand-side-only outlook & replay approximation:** `HiringOutlook` excludes candidate supply data. In `--jobs-mode replay`, stochastic query variations fall back to distinct same-country/page cache entries with an explicit warning (`"Some results were replayed from cache..."`).
- **Single-model & in-memory state coupling:** Depends on `gemini-3.5-flash-lite` (serialized at ~5s intervals by the 12 RPM limiter even under `Send` `MAX_CONCURRENCY=3`) and Adzuna; `MemorySaver` state clears on server restart.

## 4. What's Next

1. Replace `MemorySaver` with a SQLite/Postgres LangGraph checkpointer so interrupted clarification sessions survive process restarts.
2. Fetch full posting descriptions (or ATS pages with opt-in user allowlists) to lift `skills_top` out of the ~500-char snippet bottleneck.
3. Add an optional pre-search `plan_search -> approval` interrupt slot and multi-run trend persistence once full Adzuna API quota is activated.
