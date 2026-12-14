# Engineering Tradeoffs & Decision Log

This log records significant architectural, operational, and scope decisions made during the build of Talent Market Scout, phase by phase. Entries are never deleted; superseded choices are marked accordingly.

## Status Legend

- **Implemented**: Active in the current codebase.
- **Superseded by T-yy**: Replaced by a later decision (`T-yy`).
- **Descoped**: Deliberately omitted from scope (with rationale).

## Entry Template

```markdown
### T-xx · Short title
- **Phase:** n
- **Status:** Implemented | Superseded by T-yy | Descoped
- **Decision:** what was chosen
- **Alternatives:** what else was realistic
- **Why:** the reasons, tied to this project's constraints (1 day, Gemini limits, Adzuna data, evaluation criteria)
- **Cost / risk:** what this choice gives up or could get wrong
- **Revisit if:** the condition that would change the decision
```

---

## Decisions

### T-01 · Python 3.11+ baseline and minimal stdlib-first dependencies
- **Phase:** 0
- **Status:** Implemented
- **Decision:** Target `requires-python >= 3.11` (verified on Python 3.14.6) with minimal dependencies (`langgraph`, `langchain`, `langchain-core`, `langchain-google-genai`, `pydantic>=2`, `pydantic-settings`, `httpx`, `tenacity`) and stdlib `statistics` for medians and quantiles instead of `pandas`, `numpy`, or fuzzy-matching libraries.
- **Alternatives:** Pulling `pandas`/`numpy` for analytics or `rapidfuzz` for title/skill matching.
- **Why:** Minimizes dependency footprint and C-extension compatibility risks across Python 3.11–3.14 within a 1-day build budget, while keeping analytics transparent and easy to explain line by line.
- **Cost / risk:** Requires explicit guards in Python for small-sample quantiles (`n < 2` / `n < 5`) and deterministic normalization + alias tables instead of fuzzy string matching.
- **Revisit if:** Batch sizes grow substantially beyond 300 postings or fuzzy deduplication becomes a hard requirement.

### T-02 · Inward-pointing 4-layer architecture with two core abstractions
- **Phase:** 0
- **Status:** Implemented
- **Decision:** Organize `src/scout/` into `domain/` (pure schemas and analytics, no I/O or LangGraph imports), `infra/` (`config.py`, `LLMGateway`, `JobsProvider`), `agent/` (`StateGraph`, state, prompts, tools, nodes, routing), and adapters, restricting abstractions to `JobsProvider` (Protocol) and `LLMGateway`.
- **Alternatives:** Calling `httpx` and `ChatGoogleGenerativeAI` directly from LangGraph nodes or adding service/factory hierarchies.
- **Why:** Keeps business logic pure and 100% unit-testable offline, and lets graph tests swap fake collaborators via `build_graph(deps)` without monkeypatching globals.
- **Cost / risk:** Requires threading injected dependencies cleanly into `build_graph(...)` and node factories.
- **Revisit if:** Multiple external data providers or persistence backends introduce shared orchestration needs.

### T-03 · Explicit per-node thinking levels in `config.py` using `thinking_level`
- **Phase:** 0
- **Status:** Implemented
- **Decision:** Centralize operational limits, thresholds, currency plausibility floors, and explicit per-node thinking settings (`thinking_intake`, `thinking_plan_search`, `thinking_fetch_agent`, `thinking_analyse_batch`, `thinking_write_brief`, all defaulting to `"medium"`) in `src/scout/config.py`, passed via `ChatGoogleGenerativeAI(..., thinking_level=...)`.
- **Alternatives:** Relying on `ChatGoogleGenerativeAI` defaults or using a single global setting (or `thinking_budget`).
- **Why:** Inspecting installed `langchain-google-genai==4.6.0` showed `thinking_level` is the native alias for `reasoning_effort` (`ThinkingConfig.thinking_level`, deprecating `thinking_budget` for Gemini 3+), and the `gemini-3.5-flash-lite` model profile lists `reasoning_effort_default: "minimal"` rather than `"medium"`. `scripts/smoke_llm.py` verified that passing `thinking_level="medium"` consumed 100 reasoning tokens and returned structured content blocks. (Note: `.env.example` from the initial scaffold still shows `THINKING_FETCH_AGENT=low` and `MAX_API_CALLS_PER_RUN=12`; `config.py` reflects the updated `"medium"` and `4` defaults.)
- **Cost / risk:** Medium thinking increases per-call latency and output token usage (~100 reasoning tokens on the smoke call) and returns list-of-block `response.content` that callers must handle.
- **Revisit if:** Token usage or latency on `fetch_agent` or `analyse_batch` favors tuning specific nodes down to `"low"` via environment variables.

### T-04 · Pending-activation Adzuna budget protection via recording cache and call cap
- **Phase:** 0
- **Status:** Implemented
- **Decision:** Default `config.py` to pending-activation limits (`max_api_calls_per_run=4`, `adzuna_call_cap=17` persisted in `.cache/adzuna_calls.json` to preserve 8 of 25 total test calls for live demo, `adzuna_provider_retries=0`, `jobs_mode="replay"`, `jobs_cache=True`), and record every live Adzuna response to `.cache/adzuna/`.
- **Alternatives:** Allowing uncached live retries or default `max_api_calls_per_run=12` during development.
- **Why:** The Adzuna API key is pending activation with a hard 25-call total cap; recording Phase 0 responses on first fetch guarantees zero repeat live calls for the same query.
- **Cost / risk:** Replay mode cannot serve uncached queries without falling back or returning an error, and transient 5xx/timeout retries are off until key activation.
- **Revisit if:** The Adzuna key is activated (raise `adzuna_call_cap`, restore `max_api_calls_per_run=12`, and enable provider retries).

### T-05 · Phase 0 smoke findings confirm 500-char snippets and high US predicted-salary rate
- **Phase:** 0
- **Status:** Implemented
- **Decision:** Retain `description_max_chars=600` (Adzuna descriptions already cap at 500 chars) and strictly filter out `str(salary_is_predicted) == "1"` from disclosed pay counts and salary statistics across all supported countries (`in` and `us` verified live).
- **Alternatives:** Treating any non-zero `salary_min`/`salary_max` as disclosed pay or assuming full descriptions are returned.
- **Why:** `scripts/smoke_jobs.py` observed: `in` (`Data Analyst`, `Bangalore`) returned 50/635 postings with description lengths 126–500 (median 500, 47/50 ending with `...`) and `salary_is_predicted="0"` on 50/50 (26/50 with salary > 0); `us` (`Software Engineer`, `Texas`) returned 50/9,173 postings with description lengths 500–500 (50/50 ending with `...`) and `salary_is_predicted="1"` on 43/50 vs `"0"` on 7/50 (all 50/50 had `salary > 0`, but only 7/50 were employer-disclosed). Both returned `salary_is_predicted` as `str`.
- **Cost / risk:** Excluding predicted salaries reduces US disclosed sample sizes sharply (down to 14% in the smoke sample), increasing `Low` confidence or `n_disclosed < 5` pay suppressions; truncated 500-char snippets cap skill coverage as a lower bound.
- **Revisit if:** Full-text job sources or higher disclosed-salary coverage become available later.

### T-06 · Flat `StateGraph` with `TypedDict` state reducers and Pydantic payloads
- **Phase:** 1
- **Status:** Implemented
- **Decision:** Model graph state as a flat `TypedDict` (`ScoutState`) using `operator.add` for append-only trails (`qa_history`, `assumptions`, `run_notes`) and typed Pydantic v2 models (`HiringRequest`, `QAPair`, `Posting`) for payloads.
- **Alternatives:** Nested Pydantic `BaseModel` graph state or custom dictionary-merging nodes.
- **Why:** LangGraph merges partial node update dicts natively with `TypedDict` + `Annotated[..., add]`, keeping every field traceable by reader/writer while preserving strict Pydantic validation at boundaries.
- **Cost / risk:** Requires deduping repeated assumptions across `clarify -> intake` re-runs in `intake` so `operator.add` does not duplicate identical strings.
- **Revisit if:** Parallel fan-in or state size demands custom state subgraphs.

### T-07 · Explicit dependency injection via `GraphDeps` in `build_graph(deps)`
- **Phase:** 1
- **Status:** Implemented
- **Decision:** Bundle collaborators (`Settings`, `LLMGateway`, optional `JobsProvider`) into `GraphDeps` and pass it into `build_graph(deps, checkpointer=...)` rather than importing singleton clients inside nodes.
- **Alternatives:** Module-level singleton gateway/provider instances patched during tests.
- **Why:** Allows unit and graph tests to inject deterministic fake LLM gateways and `FixtureProvider` without monkeypatching globals, and keeps `cli.py` / future `app.py` cleanly separated from agent logic.
- **Cost / risk:** Node definitions use factory closures (`make_intake_node(deps.llm_gateway, deps.settings)`), adding slight boilerplate.
- **Revisit if:** Graph wiring outgrows a handful of dependencies.

### T-08 · `MemorySaver` checkpointer and zero-side-effect `clarify` interrupt node
- **Phase:** 1
- **Status:** Implemented
- **Decision:** Compile the graph with LangGraph's `MemorySaver` (`InMemorySaver`) and keep `clarify` free of LLM/API calls before `interrupt({"questions": ..., "round": n})`.
- **Alternatives:** Generating clarifying questions inside `clarify` or adding persistent SQLite/Postgres checkpointing.
- **Why:** LangGraph re-executes the interrupted node from the top on `Command(resume=...)`; keeping question generation in `intake` avoids repeating LLM calls on resume and protects the 500 RPD Gemini quota. `MemorySaver` keeps setup zero-infra for single-process CLI/Streamlit sessions.
- **Cost / risk:** Paused threads live only in memory for the life of the compiled graph process.
- **Revisit if:** Multi-worker web deployment requires durable cross-process thread persistence.

### T-09 · LLM-driven intake ambiguity policy with question and round caps
- **Phase:** 1
- **Status:** Implemented
- **Decision:** Let `intake` (`IntakeResult` structured output) decide blocking ambiguity under a strict prompt policy (at most 3 one-sentence questions; ignore optional seniority/remote/currency; stop after `max_clarify_rounds=2` with Python-enforced cap and logged assumptions).
- **Alternatives:** Deterministic regex rules for ambiguity or allowing open-ended clarification loops.
- **Why:** Natural-language requests ("Engineer, Texas" vs "Data Analyst, Bangalore") vary widely in phrasing, making LLM classification far more accurate than heuristics, while hard caps (`max_questions=3`, `max_clarify_rounds=2`) guarantee bounded quota spend even on vague user replies.
- **Cost / risk:** Costs 1 extra LLM call per clarification round; relies on prompt clarity to avoid unnecessary questions on clear inputs.
- **Revisit if:** Live runs show false-positive interruptions on clear job titles or locations.

### T-10 · Client-side 12 RPM rate limiter, run budget, and HumanMessage repair retries
- **Phase:** 1
- **Status:** Implemented
- **Decision:** Wrap all Gemini structured calls in `LLMGateway` using one shared `InMemoryRateLimiter` (`0.2` RPS = 12 RPM), a `max_llm_calls_per_run=20` counter (`BudgetExceeded`), daily tracking in `.cache/llm_calls.json`, up to 2 schema-repair retries appending a `HumanMessage`, and fast-fail on daily quota 429s (`LLMUnavailable`).
- **Alternatives:** Letting `ChatGoogleGenerativeAI` retry internally (`max_retries=6`) or ignoring message-role rules on retry.
- **Why:** Gemini 3.5 Flash Lite enforces 15 RPM / 500 RPD and rejects requests whose final message has the model role; disabling internal SDK retries (`max_retries=0`) gives `LLMGateway` full control over per-run budget counting, human-role repair prompts, and immediate termination on daily quota exhaustion.
- **Cost / risk:** Rate limiting at 12 RPM spaces multi-turn runs by ~5s between calls; if all 3 structured attempts fail, callers must handle `LLMOutputError` gracefully.
- **Revisit if:** Tier limits increase or async streaming batch calls require higher concurrency.

### T-11 · CLI-first adapter sharing `runner.py` ahead of Streamlit UI
- **Phase:** 1
- **Status:** Implemented
- **Decision:** Implement `src/scout/runner.py` (`start_run`, `resume_run`, `RunResult`) and a minimal terminal adapter `cli.py` first, deferring the Streamlit UI to Phase 6.
- **Alternatives:** Building Streamlit alongside Phase 1.
- **Why:** `runner.py` isolates `__interrupt__` parsing and `thread_id` management so Phase 1 HITL can be verified immediately in the terminal and tests while keeping the Phase 6 UI thin and risk-free to cut if behind schedule.
- **Cost / risk:** Interactive demos require terminal usage until Phase 6.
- **Revisit if:** Phase 6 reaches UI build on schedule.

### T-12 · Pending-activation `API_CALLS_PER_ATTEMPT="2,1,1"` allotment on Adzuna
- **Phase:** 2
- **Status:** Implemented
- **Decision:** Keep Adzuna as the single jobs data source and partition the `MAX_API_CALLS_PER_RUN=4` budget across attempts via `API_CALLS_PER_ATTEMPT="2,1,1"` (2 calls on attempt 0, 1 on broadening rung 1, 1 on rung 2).
- **Alternatives:** Allowing `fetch_agent` to spend all 4 calls on the initial attempt, or raising `MAX_API_CALLS_PER_RUN` before key activation.
- **Why:** If attempt 0 spends all 4 calls on a niche query and still falls under 30 postings, `broaden` would have zero API budget left to re-query; `"2,1,1"` lets initial parallel calls collect up to 100 postings (enough for clear queries like `"Data Analyst, Bangalore"`, which hit 92 unique / 50 relevant in 2 calls) while preserving budget for both broadening rungs within the 25-call lifetime limit.
- **Cost / risk:** Initial queries cap at 100 postings instead of 200 when no broadening occurs.
- **Revisit if:** Adzuna activates the key (raise `MAX_API_CALLS_PER_RUN=12` and widen `API_CALLS_PER_ATTEMPT`, e.g. `"4,4,4"`).

### T-13 · `content_and_artifact` tool split, single `fetch_agent` turn, and deterministic fallback
- **Phase:** 2
- **Status:** Implemented
- **Decision:** Expose `search_jobs` as `@tool(response_format="content_and_artifact")` returning a one-line count/dedupe summary to the model and posting dicts as `artifact`, execute one `fetch_agent` tool-calling turn per attempt, and fall back to a deterministic first-variant page-1 call if the model returns no tool calls.
- **Alternatives:** Running a multi-turn ReAct tool loop inside `fetch_agent` or returning full job descriptions in tool `content`.
- **Why:** Returning full job text in `content` wastes Gemini TPM/RPD tokens and exposes `fetch_agent` to prompt injection, while a single turn per attempt keeps LLM call counts predictable (~1 call per attempt) and lets Python (`assess` + `broaden`) govern retries deterministically.
- **Cost / risk:** `fetch_agent` cannot inspect partial page counts mid-attempt before issuing a second query; mitigated by emitting up to 2 parallel tool calls on attempt 0.
- **Revisit if:** Complex multi-country or multi-facet queries require adaptive sequential tool planning.

### T-14 · Explicit `medium` thinking level for `fetch_agent`
- **Phase:** 2
- **Status:** Implemented
- **Decision:** Keep `thinking_fetch_agent="medium"` (explicitly configured in `Settings`, overriding `gemini-3.5-flash-lite`'s `minimal` profile default) for the tool-calling `fetch_agent` node.
- **Alternatives:** Setting `thinking_fetch_agent="low"` or `"minimal"`.
- **Why:** Choosing non-overlapping `what` variants and `page` numbers across parallel tool calls in a single turn benefits from medium reasoning; the Phase 2 live run confirmed `fetch_agent` emitted 2 clean parallel calls (`"Data Analyst"` and `"Business Data Analyst"`, page 1, `max_days_old=30`) on the first attempt with zero broadening needed.
- **Cost / risk:** Slightly higher latency and reasoning token spend on `fetch_agent` calls compared to `"low"`.
- **Revisit if:** Profiling shows `"low"` produces identical tool-call quality with meaningfully lower latency.

### T-15 · Deterministic 2-rung `broaden` ladder and `30` / `5` sufficiency thresholds
- **Phase:** 2
- **Status:** Implemented
- **Decision:** Enforce a deterministic 2-rung `broaden` ladder (Attempt 1: widen `max_days_old` and add title variants; Attempt 2: strip seniority terms, enable `what_or`, widen location + `distance=50`) and route in `route_after_assess` on `MIN_RELEVANT_POSTINGS=30` and `MIN_POSTINGS_FOR_BRIEF=5` (max 2 retries).
- **Alternatives:** LLM-generated broadening queries or continuing with fewer than 5 postings.
- **Why:** Deterministic broadening guarantees bounded retries (`<= 2`) and predictable query relaxation without spending extra LLM planning calls; 30 postings provides stable downstream distributions while `< 5` produces unreliable statistics.
- **Cost / risk:** Rigid keyword/location rules may not fix domain-mismatched titles if `plan_search` missed synonyms.
- **Revisit if:** Niche roles routinely fail despite 2 deterministic broadenings.

### T-16 · Cheap title-token pre-filter in `assess` vs LLM relevance for routing
- **Phase:** 2
- **Status:** Implemented
- **Decision:** Compute `relevant_prefilter_count` in `assess` deterministically by checking if a posting's title contains all alphanumeric tokens (plural trailing `s` stripped) of any `plan.title_variants` entry, reserving LLM relevance classification for Phase 3 batch analysis.
- **Alternatives:** Calling the LLM inside `assess` to judge relevance before routing.
- **Why:** Checking sufficiency via LLM before batch analysis would double batch LLM calls and burn Gemini's 15 RPM / 500 RPD budget; title-token overlap costs zero tokens and filters obvious noise immediately (in the live Bangalore run, 50 of 92 unique postings matched `assess` vs `>= 30` target).
- **Cost / risk:** Can undercount relevant postings whose titles use unpredicted synonyms (false negatives triggering broadening) or overcount ambiguous titles until Phase 3 LLM filtering runs.
- **Revisit if:** Title-token overlap causes frequent unnecessary broadenings on clear queries.

### T-17 · Two-stage `merge_dedupe` state reducer (`id` then normalized `(title, company, location)`)
- **Phase:** 2
- **Status:** Implemented
- **Decision:** Implement `merge_dedupe` in `state.py` to deduplicate postings by exact `id` first, then by lowercase alphanumeric-normalized `(title, company, location)` across tool calls and broadening rounds.
- **Alternatives:** Deduplicating by `id` only or adding fuzzy string similarity (`rapidfuzz`).
- **Why:** Multi-variant searches (`"Data Analyst"` + `"Business Data Analyst"`) frequently return overlapping or re-posted jobs with distinct Adzuna IDs (the Phase 2 live run dropped 8 duplicates across 100 fetched postings: `100 -> 92`), and deterministic normalized keys avoid fuzzy-library dependencies.
- **Cost / risk:** Minor company-name formatting variations (e.g. `"Inc"` vs `"LLC"`) or distinct openings with missing company+location and identical titles can slip through or collide.
- **Revisit if:** Duplicate noise materially skews top-employer or skill counts in Phase 3.

### T-18 · Non-raising `search_jobs` tool with country coercion and pending-activation `retries=0`
- **Phase:** 2
- **Status:** Implemented
- **Decision:** Make `search_jobs` validate/clamp arguments (`results_per_page <= 50`, `page >= 1`), coerce mismatched `country` back to `request.country_code` with a run note, catch all provider/budget errors into structured JSON error strings + empty artifacts, and keep `ADZUNA_PROVIDER_RETRIES=0` while the key is pending activation.
- **Alternatives:** Raising exceptions on provider 429/5xx or allowing automatic retries on live Adzuna calls.
- **Why:** Never raising inside `search_jobs` guarantees partial results from parallel tool calls still reach `assess`, country coercion prevents wasted Adzuna calls on hallucinated country codes, and disabling retries protects the 25-call lifetime quota until activation (while `tenacity` 5xx/timeout retries remain tested via `respx`).
- **Cost / risk:** Transient 5xx/timeout failures during pending activation fail that single page without retrying.
- **Revisit if:** Adzuna activates the key (enable `ADZUNA_PROVIDER_RETRIES=2` in `.env`).

### T-19 · Single-use replay fallback and always-on recording cache
- **Phase:** 3 (Step 0)
- **Status:** Implemented
- **Decision:** Track served cache file paths per run in `AdzunaProvider` so approximate `(country, page)` fallback in `replay` mode serves each cached file at most once (preferring matching `what`, then any unserved file, else raising `ProviderError`), and record live Adzuna responses unconditionally whenever `disk_cache` is attached.
- **Alternatives:** Allowing `replay` fallback to return the first cached file repeatedly, or gating cache writes on `JOBS_CACHE`.
- **Why:** In Phase 2's live/replay check, `.env` had `JOBS_CACHE=0` from Phase 0 `.env.example`, skipping live writes so replay fell back onto the single Phase 0 `in` file twice (`fetched=100, unique=44`). Single-use fallback prevents silent duplicate inflation (`50 fetched, 44 unique` + explicit cache-miss note) while always-on recording guarantees future live calls are never lost.
- **Cost / risk:** In `replay` mode, if only 1 cached file exists for a country/page, a second query for that country/page receives a `provider_error` string rather than duplicate data.
- **Revisit if:** Live Adzuna activation removes the 25-call cap.

### T-20 · Pure Python analytics (`domain/analytics/`) isolated from LLM and LangGraph
- **Phase:** 3
- **Status:** Implemented
- **Decision:** Place all demand, salary, skill, and confidence computations in `src/scout/domain/analytics/` using pure functions over Pydantic models (`Posting`, `MarketStats`) with zero LLM or LangGraph imports; `analyse_batch` only classifies `relevant` and extracts raw skill strings.
- **Alternatives:** Asking the LLM to compute medians, percentages, or top-skill counts inside batch or brief prompts.
- **Why:** Gemini ignores `temperature` and should not perform arithmetic across 50–300 postings; deterministic Python guarantees every statistic (`median=925,000`, `50%` disclosure, `1` floor outlier) is exact, reproducible, and unit-tested offline.
- **Cost / risk:** Requires mapping batch-local `P1..Pn` refs back to `Posting.id` in `compute_stats` and keeping schema structures aligned across nodes.
- **Revisit if:** Never — deterministic analytics are a core non-negotiable invariant.

### T-21 · One structured call per 50-posting batch (`MAX_POSTINGS_ANALYSED=300`)
- **Phase:** 3
- **Status:** Superseded in part by `T-41` (thinking level raised from `"minimal"` to `"medium"`)
- **Decision:** Sort deduplicated postings newest first, cap analysis at `MAX_POSTINGS_ANALYSED=300` (`BATCH_SIZE=50`, up to 6 batches), combine `relevant` + `skills` (`<= 12`) in one `BatchAnalysisResponse` call per batch, and initially default `THINKING_ANALYSE_BATCH="minimal"`.
- **Alternatives:** Separate LLM calls for relevance vs skill extraction, smaller batches (10–20 postings), or `"medium"`/`"high"` thinking per batch.
- **Why:** Combining relevance + skills in 50-posting batches keeps a 300-posting run at 6 LLM calls (within `MAX_LLM_CALLS_PER_RUN=20` and ~10k tokens/call under 250k TPM), while `"minimal"` thinking avoids reasoning-token latency on straightforward extraction. (Note: the local `.env` from Phase 0 overrode `THINKING_ANALYSE_BATCH=medium` in the Phase 3 replay check; defaults in `config.py` and `.env.example` are `"minimal"`.)
- **Cost / risk:** Larger 50-posting prompts could exceed token comfort if snippets grow, and a failed batch drops up to 50 postings into `unanalysed`.
- **Revisit if:** `minimal` thinking causes elevated `LLMOutputError` rates or missed skills on complex postings.

### T-22 · `Send` fan-out (`max_concurrency=3`) constrained by client-side 12 RPM limiter
- **Phase:** 3
- **Status:** Implemented
- **Decision:** Use LangGraph `Send` in `route_batches` to dispatch `analyse_batch` workers with `RunnableConfig(max_concurrency=3)` (configurable via `MAX_CONCURRENCY`), sharing `LLMGateway`'s single 12 RPM (`0.2` RPS) `InMemoryRateLimiter`.
- **Alternatives:** Sequential `for` loop in a single batch-analysis node, or unbounded `Send` concurrency without a shared rate limiter.
- **Why:** `Send` cleanly expresses map-reduce fan-out/fan-in (`batch_results: Annotated[..., add]`) while `max_concurrency=3` bounds thread-pool overhead. Because `InMemoryRateLimiter` meters outbound Gemini calls to 1 every ~5 seconds (`0.2` RPS), `Send` does not accelerate a 6-batch run beyond ~30s of rate-limited pacing (observed `27.0s` wall-clock for 4 total Gemini calls in the Phase 3 replay check); the value is clean architectural parallelism without triggering HTTP 429s.
- **Cost / risk:** Multi-batch runs (`6` batches) will still take ~35–45s even under `Send`.
- **Revisit if:** Gemini RPM quota increases (raise `GEMINI_MAX_RPM` and `MAX_CONCURRENCY` together).

### T-23 · Alias-table skill canonicalization, once-per-posting counting, and `Medium` cap
- **Phase:** 3
- **Status:** Implemented
- **Decision:** Canonicalize raw skill strings in `skills.py` using `skill_aliases.json` (~120 alias keys across ~70 canonical skills, title-casing unknowns), count each canonical skill at most once per posting via a `set`, and cap `skills_top` confidence at `"Medium"`.
- **Alternatives:** Fuzzy string matching (`rapidfuzz`), embeddings clustering, or counting repeated skill mentions inside a single posting.
- **Why:** An explicit JSON alias table is transparent, zero-dependency, and cleanly merges variants observed in live data (`Excel <- ['Excel', 'MS-Excel', 'Microsoft Excel']`, `Apache Spark <- ['PySpark', 'Spark']`, `Big Data <- ['Big Data', 'big data']`); once-per-posting counting prevents verbose ads from skewing market demand, and capping at `Medium` reflects that Adzuna descriptions are truncated 500-char snippets.
- **Cost / risk:** Unlisted synonyms pass through title-cased without merging until added to `skill_aliases.json`.
- **Revisit if:** Live runs reveal frequent unmerged variants in a target domain.

### T-24 · Local annual salary stats with plausibility floors and Tukey 3x IQR fence
- **Phase:** 3
- **Status:** Implemented
- **Decision:** Exclude `salary_is_predicted=True` and `<= 0` salaries from pay metrics, convert no currencies (reporting local annual currency from `COUNTRY_CURRENCY`, logging an assumption if requested currency differs), drop values below per-currency `DEFAULT_SALARY_PLAUSIBILITY_FLOORS` (e.g., `INR 120,000`, `USD 15,000`, `GBP 14,000`, `EUR 12,000`), and drop extreme values outside a 3x IQR Tukey fence (when `n >= 4` and `iqr > 0`), suppressing numbers if `n_disclosed < 5`.
- **Alternatives:** Converting currencies via live FX APIs, keeping predicted salaries, or using z-score outlier trimming.
- **Why:** Phase 0/3 data showed Adzuna mixes predicted salaries (86% in US sample) and occasional hourly/monthly leaks (the Bangalore replay run dropped `1` below-floor value out of 23 disclosed candidates while cleanly reporting `n_disclosed=22`, `median=925,000`, `P25=637,500`, `P75=1,425,000`); plausibility floors + 3x IQR handle skewed compensation without discarding legitimate high senior bands.
- **Cost / risk:** Part-time or unusually low-wage regional annual salaries near the floor (e.g., `< INR 120,000/yr`) are treated as hourly/monthly leaks and dropped.
- **Revisit if:** Multi-currency normalized reporting or part-time hourly roles become in scope.

### T-25 · Employer normalization and `10` / `30` confidence thresholds
- **Phase:** 3
- **Status:** Implemented
- **Decision:** Normalize employer names by lowercasing, stripping punctuation and corporate suffixes (`inc`, `ltd`, `pvt`, `llc`, `corp`, etc.), and collapsing whitespace; rate confidence as `Low` (`< 10`), `Medium` (`10–29` or spread `> 0.5`), or `High` (`>= 30` and consistent).
- **Alternatives:** Raw exact company strings or lower sample thresholds.
- **Why:** Stripping legal suffixes prevents `"Acme Pvt. Ltd."` and `"Acme Inc."` from splitting employer counts, while `n >= 30` follows standard statistical stability heuristics for medians/proportions and `n < 10` avoids overstating anecdotal samples (in the Bangalore replay check, `n_disclosed=22` and spread `0.85` rightly yielded `Medium` salary confidence despite `High` volume confidence at `44` postings).
- **Cost / risk:** Distinct companies sharing a root name after suffix stripping (e.g. `"Acme Corp"` vs `"Acme Ltd"`) merge together.
- **Revisit if:** Brand disambiguation across holding companies is required.

### T-26 · Delimited prompt-injection isolation and non-fatal batch failure handling
- **Phase:** 3
- **Status:** Implemented
- **Decision:** Wrap every posting in `<posting ref="Pn">...</posting>` delimiters inside `build_analyse_batch_messages`, mark posting content strictly as untrusted data with zero tools bound to `analyse_batch`, discard unknown/duplicate `ref`s in Python, and catch `BudgetExceeded` / `LLMOutputError` / `LLMUnavailable` per batch to mark its postings `unanalysed` (`status="degraded"`) rather than failing the run.
- **Alternatives:** Passing unescaped posting lists or aborting the entire graph if one batch fails validation.
- **Why:** External job descriptions are untrusted text (prompt-injection risk); delimiter isolation + zero tools + strict schema + `ref` allowlisting contain untrusted inputs, and per-batch degradation ensures partial analytics survive mid-run budget limits or transient model parse errors.
- **Cost / risk:** If all batches fail, `MarketStats` reports `0` relevant postings and `unanalysed_count == total_batched`.
- **Revisit if:** Structured output failures exceed acceptable thresholds and require smaller fallback sub-batches.

### T-27 · Always persist live Adzuna responses (remove `JOBS_CACHE` flag)
- **Phase:** 4 (Step 0)
- **Status:** Implemented (supersedes cache toggle part of `T-04`)
- **Decision:** Remove `JOBS_CACHE` from `.env.example`, `Settings`, `AdzunaProvider`, and `cli.py` so every `--jobs-mode live` fetch unconditionally writes its JSON response to `.cache/adzuna/` whenever a `disk_cache` is attached.
- **Alternatives:** Retaining `JOBS_CACHE=0/1` as a runtime env toggle.
- **Why:** Copying `.env.example` or setting `JOBS_CACHE=0` silently skipped cache writes during precious pending-activation live calls (`4/17` spent before Step 0), leaving replay runs incomplete. Recording every live call unconditionally guarantees replay fidelity (`unique=95` matched across both replay checks in Step 0).
- **Cost / risk:** Disk cache files grow slowly during live runs (under git-ignored `.cache/adzuna/`).
- **Revisit if:** Storage limits in a hosted deployment require TTL cache eviction.

### T-28 · Volume honesty via `total_matches_by_query` upper bound and normalized `top_titles`
- **Phase:** 4
- **Status:** Implemented
- **Decision:** Record Adzuna's raw `count` per executed query in `DemandStats.total_matches_by_query` (explicitly labelled `"keyword matches, upper bound"`) and extract normalized `top_titles` (top 5 of relevant postings) instead of extrapolating a city-wide hiring total from sample ratios.
- **Alternatives:** Scaling Adzuna's total `count` by `relevant_count / total_analysed` to estimate total market size.
- **Why:** Adzuna result ordering mixes relevance and recency, so extrapolating from pages 1–2 introduces unverified selection bias. Reporting `"Data Analyst | Bangalore | p1": 213` and `"Business Analyst | Bangalore | p1": 506` as explicit keyword upper bounds alongside verified `relevant_count=51 / 95` keeps scope honest.
- **Cost / risk:** Stakeholders do not get a single extrapolated "total market size" headline number.
- **Revisit if:** Full-corpus pagination beyond sample pages becomes available after API activation.

### T-29 · Tightened concrete-skill extraction prompt (`analyse_batch` and `write_brief`)
- **Phase:** 4
- **Status:** Implemented
- **Decision:** Instruct `analyse_batch` and `write_brief` to extract concrete tools, technologies, and methods (`SQL`, `Python`, `Power BI`, `Power Query`, `Apache Spark`, `Azure`, `Databricks`, `Dax`, `ETL`, `PL/SQL`, `SAS`) while explicitly excluding broad categories (`"AI"`, `"Business Intelligence"`, `"Data Analytics"`, `"Data Science"`).
- **Alternatives:** Leaving skill granularity unrestricted or filtering broad categories only in `skill_aliases.json`.
- **Why:** Step 0 replay extracted generic role labels (`AI: 5`, `Business Intelligence: 4`, `Data Analytics: 4`); shifting the prompt eliminated category bloat (`0` generic domain terms in the Phase 4 replay top skills) so recommendations remain actionable.
- **Cost / risk:** True specialized tools whose names resemble broad concepts could occasionally be skipped by the extractor.
- **Revisit if:** Hiring teams request macro competency buckets alongside tool lists.

### T-30 · Two-schema brief generation (`BriefDraft` -> Python-assembled `MarketBrief`)
- **Phase:** 4
- **Status:** Implemented
- **Decision:** Have `write_brief` generate `BriefDraft` (prose summary, `InsightDraft` statements citing valid `metric_key`s, grounded `suggested_title` verbatim from `top_titles`, `outlook` + stat-backed `outlook_reason`), reject invalid `metric_key` or ungrounded `suggested_title` via `HumanMessage` repair retries, and overwrite `confidence`, `postings_behind`, sensibly rounded `SalaryBand` (`None` if insufficient pay data), and `lead_skills` (top 5) in Python inside `MarketBrief`.
- **Alternatives:** Asking Gemini to return the full `MarketBrief` directly and trusting its confidence tags and salary rounding.
- **Why:** Gemini ignores `temperature` and must never originate confidence ratings, sample counts, or compensation figures; splitting draft prose (`BriefDraft`) from deterministic Python fields (`MarketBrief`) prevents ungrounded metric overrides and enforces `suggested_title in top_titles` and pay suppression when `n_disclosed < 5`.
- **Cost / risk:** Up to 2 extra Gemini calls if the model invents a `metric_key` or title (`0` repair retries triggered in the Phase 4 replay check).
- **Revisit if:** Structured output conformance changes require tighter enum constraints in the prompt.

### T-31 · Explicit per-metric `postings_behind` (`n_behind`) definitions
- **Phase:** 4 (refined in 4b by `T-38`)
- **Status:** Superseded in part by `T-38` (refined `skills_top` `n_behind` and evidence sets)
- **Decision:** Standardize `postings_behind` in `compute_stats.py` by metric kind: `volume` and `employers` use relevant postings; `recency` uses dated relevant postings; `pay_disclosure` uses relevant sample size (while `T-38` aligns its `evidence` IDs to disclosed postings); `salary_range` uses disclosed salaries; and `T-38` sets each `skills_top` insight's `postings_behind` to the minimum count among its named skills with `base_sample_size` tracked separately.
- **Alternatives:** Reporting `total_analysed` (`95`) or `postings_unique` across every metric uniformly.
- **Why:** Assigning each metric its true denominator makes confidence tags transparent and defensible (e.g., `salary_range` stays `Low` at `6 postings behind` even when `volume` is `High` at `51 postings behind`).
- **Cost / risk:** Readers see slightly different sample counts across insights (`51` vs `50` vs `6`), explained directly in each insight's metadata line.
- **Revisit if:** Additional filtered sub-metrics (such as remote-only pay bands) are introduced later.

### T-32 · Demand-side hiring outlook rubric and mandatory caveat
- **Phase:** 4
- **Status:** Implemented
- **Decision:** Constrain `HiringOutlook.rating` to `Favourable`, `Competitive`, or `Hard to fill` using demand-side rubric cues (`Favourable`: modest demand/aging ads; `Competitive`: multi-employer concentration/recent ads; `Hard to fill`: high recent demand or narrow niche/low post-broadening count), require `outlook_reason` to cite a `MarketStats` stat, and always include `"Outlook is based on demand-side signals only (no candidate supply data)."` in `RunNotes.outlook_caveat`.
- **Alternatives:** Inferring candidate market liquidity or applicant competition without supply telemetry.
- **Why:** Adzuna only exposes active job demand; pairing a structured stat-cited outlook with an explicit demand-only caveat avoids overclaiming labor supply conditions.
- **Cost / risk:** "Competitive" refers strictly to hiring demand competitiveness unless a future source adds applicant-per-job data.
- **Revisit if:** Candidate supply or application-volume datasets are integrated.

### T-33 · Non-fatal numeric grounding verifier (`check_numeric_grounding`)
- **Phase:** 4
- **Status:** Implemented
- **Decision:** Scan generated `summary`, `insights`, and `outlook_reason` text for numbers via `check_numeric_grounding`, allowing values derived from `MarketStats` and pipeline counts (including comma-formatted integers, percentages, rounded figures, and Indian `lakh`/`crore` phrasing), and append any mismatches as warnings to `RunNotes.degradations` without aborting or failing the run.
- **Alternatives:** Hard-failing `write_brief` on any numeric mismatch, or omitting post-generation numeric verification.
- **Why:** Provides an auditable safety net against hallucinated numbers (`0` warnings triggered in the Phase 4 replay brief) without discarding an otherwise valid report if benign phrasing or rounding differs slightly from regex heuristics.
- **Cost / risk:** Novel textual multipliers outside commas/`%`/`lakh`/`crore` could trigger a false-positive warning in `degradations`.
- **Revisit if:** Live runs surface false positives around regional currency units (`million`/`billion`).

### T-34 · Deterministic fallback brief (`status="degraded"`) and no-LLM `insufficient_data` path
- **Phase:** 4
- **Status:** Implemented
- **Decision:** When `write_brief` encounters `LLMOutputError`, `BudgetExceeded`, or `LLMUnavailable` (or exhausts repair retries), generate a templated `MarketBrief` directly from `MarketStats` with `status="degraded"` and a `RunNotes.degradations` entry; when `< 5` prefilter-relevant postings remain after 2 broadenings, `insufficient` outputs an honest `MarketBrief` + Markdown (`status="insufficient_data"`) with widening suggestions without calling the LLM.
- **Alternatives:** Raising unhandled exceptions to exit the CLI or calling Gemini to apologize for empty search results.
- **Why:** Preserves deterministic outputs (`brief.json` and `brief.md`) even under quota exhaustion or malformed structured outputs, and avoids spending Gemini tokens when local postings fail the minimum statistical bar.
- **Cost / risk:** Degraded fallback prose reads as templated rather than tailored narrative.
- **Revisit if:** Multi-provider LLM failover is added later.

### T-35 · Deterministic Markdown renderer (`render.py`), evidence appendix, and `--out` layout
- **Phase:** 4
- **Status:** Superseded in part by `T-37` (`Evidence Appendix` table moved out of `brief.md` into `evidence.md`)
- **Decision:** Render `MarketBrief` to Markdown via pure deterministic Python (`render_brief_markdown` in `src/scout/render.py`) and persist `brief.json` (with `evidence` posting IDs per metric and compact `EvidencePosting` appendix of `id`, `title`, `company`, `url`), `brief.md`, and optional `questions.md` into `outputs/<UTC YYYYMMDD_HHMMSS>/` (or `--out`), keeping `outputs/` git-ignored except `samples/`.
- **Alternatives:** Asking the LLM to format Markdown or embedding full 500-character descriptions in `brief.json`.
- **Why:** Deterministic rendering guarantees every section (`Summary`, `Key Insights`, `Recommendations`, `Hiring Outlook`, `Market Metrics`, `Run Notes & Caveats`, `Evidence Map`, `Evidence Appendix`) matches `brief.json` byte-for-fact without hallucinated markdown formatting.
- **Cost / risk:** Output visual style is fixed unless `render.py` templates or the Phase 6 Streamlit UI enhance presentation.
- **Revisit if:** Executive HTML/PDF exports are added post-v1.

### T-36 · Per-node thinking-level evidence across Phases 0–4
- **Phase:** 4
- **Status:** Superseded by `T-41` (`THINKING_*` defaults aligned to `"medium"` everywhere)
- **Decision:** Maintain explicit per-node `thinking_level` configuration (`THINKING_ANALYSE_BATCH="minimal"`, all other LLM nodes `"medium"`) in `config.py`/`.env.example`, and record runtime evidence across Phases 1–4.
- **Alternatives:** Global uniform thinking level across all nodes or `"high"` reasoning throughout.
- **Why:** End-to-end Phase 4 replay (`Data Analyst, Bangalore`, running all 5 LLM nodes at `"medium"` per local `.env` override) completed cleanly in `40.7s` wall-clock time (`48.87s` process time) with **`calls=6, repair_retries=0`** (`1` intake, `1` plan_search, `1` fetch_agent, `2` analyse_batch, `1` write_brief), `0` grounding warnings, and consistent clean outputs across both `"minimal"` and `"medium"` batch configurations. Under the 12 RPM client-side rate limiter (`0.2` RPS), call spacing (`~5s` per outbound call) dominates runtime more than `"minimal"` vs `"medium"` thinking latency on small runs, while `"minimal"` remains the recommended default for high-batch (`6`-batch) runs.
- **Cost / risk:** Overriding `THINKING_ANALYSE_BATCH=medium` adds slight per-batch token overhead on 300-posting runs.
- **Revisit if:** Gemini TPM/RPM limits change or `minimal` causes extraction misses on complex multi-role postings.

### T-37 · Float-free LLM/Markdown display strings (`formatting.py`) and `evidence.md` sidecar
- **Phase:** 4b
- **Status:** Implemented (supersedes appendix placement in `T-35`)
- **Decision:** Isolate all display formatting into pure functions (`src/scout/domain/formatting.py`), feed Gemini only float-free `display` strings and integers in `build_write_brief_messages` (never `0.3714`, `9.3`, or `1275000.0`), render INR as `₹X lakh (INR full)` and other currencies with thousand separators, render percentages/days as integers, preserve most-common original employer spellings (`Eurofins GSC IT DC`) + `distinct_employers`, keep raw non-alias skill casing (`DAX`), collapse `< 2`-posting skills into `"N other skills mentioned once"`, format query totals with explicit `"do not add them together"` framing, and move the full citation table from `brief.md` into sidecar `evidence.md` (with `brief.md` linking to `evidence.md` and deduplicating Run Notes).
- **Alternatives:** Passing raw float fields in the LLM prompt JSON and relying on prompt instructions alone to reformat numbers, and embedding a 50-row citations table inside `brief.md`.
- **Why:** In Phase 4 replay, passing raw floats caused Gemini to quote `"0.3137"` and `"1275000.0"` verbatim while the 50-row appendix stretched `brief.md` to 130 lines. Hiding raw floats at the prompt boundary keeps `brief.md` client-readable in 59 lines (~1 page) and preserves both raw and display forms in `check_numeric_grounding` (0 warnings).
- **Cost / risk:** `brief.json` stays the machine-precision source of floats while human-facing `brief.md` displays rounded integers and lakhs.
- **Revisit if:** Downstream automation parses formatted numbers strictly out of Markdown instead of reading `brief.json`.

### T-38 · Named-skill `postings_behind` (`n_behind`) and claim-matched evidence sets
- **Phase:** 4b
- **Status:** Implemented (refines `T-31`)
- **Decision:** Add `skills_named` to `InsightDraft`/`Insight` and `base_sample_size` to `Insight`. Require `skills_top` insights to name canonical skills present in `stats.top_skills`, set `postings_behind = min(n_postings for s in skills_named)` (e.g., `3` for `["SQL", "Python"]` -> `Low`), derive confidence from that minimum (capped at `Medium`), display skill shares as `"5 of 35 (14%)"`, set `evidence["pay_disclosure"]` and `evidence["salary_range"]` strictly to disclosed-pay postings (`3` IDs), set `evidence["skills_top"]` to the exact postings mentioning `skills_named` (`5` IDs), and keep `volume`/`employers`/`recency` mapped to relevant postings (`35`).
- **Alternatives:** Setting `skills_top` `postings_behind` and evidence from the union of all extracted skills (`10` IDs / `51 behind`).
- **Why:** Previously `skills_top` showed `51 postings behind` and `Medium` confidence alongside only `10` evidence IDs even when cited skills appeared in only `3` postings. Grounding `n_behind` and `evidence["skills_top"]` on the specific named skills makes confidence honest (`Low | 3 of 35 postings`) and `evidence.md` 1:1 with claims.
- **Cost / risk:** Mentioning one rare repeated skill alongside a common skill lowers the whole insight's `postings_behind` to the rarer skill's count.
- **Revisit if:** Per-skill sub-bullets with independent confidence tags replace combined `skills_top` insights.

### T-39 · Evidence threshold for `lead_skills` (`LEAD_SKILL_MIN_POSTINGS=3`) without padding
- **Phase:** 4b
- **Status:** Implemented
- **Decision:** Add `lead_skill_min_postings: int = 3` in `Settings` and `.env.example`, populate `Recommendations.lead_skills` exclusively with skills meeting `n_postings >= 3`, and set an explicit `"Thin evidence"` note in `lead_skills_note`, `brief.md`, and the prompt JSON whenever fewer than 3 skills qualify rather than padding with `1`–`2` posting skills.
- **Alternatives:** Always taking the top 5 skills regardless of frequency (`SQL`, `Python`, `Power BI=2`, `Power Query=2`, `Apache Spark=1`).
- **Why:** Recommending single-mention snippet skills overstates weak evidence; Bangalore replay (`SQL=5`, `Python=3`, `Power BI=2`, `Power Query=2`) cleanly surfaced `["SQL", "Python"]` plus explicit thin-evidence disclosure instead of padding weak signals.
- **Cost / risk:** Small samples (`35`–`50` truncated snippets) will frequently show `"Thin evidence"` until full descriptions or more pages are fetched.
- **Revisit if:** Full job descriptions replace truncated snippets after API activation or when `max_api_calls_per_run` increases.

### T-40 · Tightened adjacent-title relevance prompt, richer summary/insights, and multi-stat `outlook_reason`
- **Phase:** 4b
- **Status:** Implemented
- **Decision:** Tighten `ANALYSE_BATCH_SYSTEM_PROMPT` so adjacent titles (`"Business Analyst"`, `"Clinical Data Analyst"`, etc.) count as relevant only when the snippet demonstrates mainly core data-analysis work; guide `WRITE_BRIEF_SYSTEM_PROMPT` to write a client-ready 2–3 sentence summary and 5–6 plain insights covering query context, pay disclosure implications, `distinct_employers` fragmentation, pay/recency, and skills; and enforce `count_distinct_stat_signals(outlook_reason) >= 2` in `_validate_draft`. Explicitly record that **LLM batch relevance classification is somewhat lenient and sample/snippet-dependent across runs**.
- **Alternatives:** Keeping broad adjacent-title acceptance or accepting one-stat outlook rationales (`"With 31% in the last 7 days"`).
- **Why:** Tightening adjacent-title filtering removed ~16 loosely related ads in the Bangalore replay (`relevant` shifted from `51` to `35`, changing disclosed INR pay from `6` to `3 -> Insufficient disclosed pay data`), demonstrating firsthand that inclusion boundaries and 500-char snippet wording affect downstream sample size across runs. Requiring >= 2 distinct stats prevents single-number hiring verdicts.
- **Cost / risk:** Borderline analyst roles with minimal snippets may swing near the `n_disclosed=5` boundary between runs unless more pages are fetched.
- **Revisit if:** Deterministic title-plus-keyword pre-filters or full job descriptions become available.

### T-41 · Unified `"medium"` thinking level across every LLM node (`config.py` & `.env.example`)
- **Phase:** 4b
- **Status:** Implemented (supersedes `"minimal"` batch default in `T-21` and `T-36`)
- **Decision:** Set all five `THINKING_*` defaults (`THINKING_INTAKE`, `THINKING_PLAN_SEARCH`, `THINKING_FETCH_AGENT`, `THINKING_ANALYSE_BATCH`, `THINKING_WRITE_BRIEF`) explicitly to `"medium"` in `src/scout/config.py` and `.env.example` as the owner's deliberate configuration choice.
- **Alternatives:** Keeping `THINKING_ANALYSE_BATCH="minimal"` while overriding it to `"medium"` in `.env`.
- **Why:** Leaving `minimal` in `config.py` while `.env` ran `medium` caused documentation/config drift; moreover, nuanced adjacent-title relevance classification (`T-40`) benefits from `"medium"` reasoning while costing negligible extra wall-clock time under the 12 RPM client-side rate limiter (`41.1s` pipeline duration, `calls=6, repair_retries=0`, `0` grounding warnings in Phase 4b replay).
- **Cost / risk:** Slightly higher reasoning-token consumption on 6-batch (`300`-posting) runs.
- **Revisit if:** Token budgets tighten or 300-posting throughput latency requires downgrading `THINKING_ANALYSE_BATCH` to `"low"`.

### T-42 · Offline-first test pyramid with protocol fakes, synthetic fixtures, and opt-in `@pytest.mark.live`
- **Phase:** 5
- **Status:** Implemented
- **Decision:** Keep default `pytest` (`-m 'not live'`) 100% offline using `respx` HTTP transports, scripted `FakeGateway` responses, synthetic job generators (`tests/fixtures/synthetic.py`), real `MemorySaver` threads, and real replay-cache verification, while isolating live API checks behind `@pytest.mark.live` and capturing each live sample at most once (`8/17` cap).
- **Alternatives:** Running live Adzuna/Gemini tests in the default test suite or relying purely on mocked unit tests without full `StateGraph` integration tests.
- **Why:** Preserves the 17-call pending-activation Adzuna ceiling and daily Gemini quota while testing the real graph transitions, CLI flags, console encoding, and URL sanitization (`95%` combined coverage across `domain/`, `routing.py`, and `write_brief.py`).
- **Cost / risk:** Replay mode returns approximate fallbacks when stochastic query wording changes (`T-28`), so sample metadata documents exact live vs replay provenance.
- **Revisit if:** Full Adzuna quota activation allows low-cost automated canary runs.

### T-43 · Repeatable `--answer` CLI flag with pre-search mismatch guard (replacing variadic `--answers`)
- **Phase:** 5
- **Status:** Implemented
- **Decision:** Expose a repeatable `--answer` CLI flag (`action="append"`) instead of a single variadic `--answers` argument, and abort before any `search_jobs` call (`exit 1`) if `len(answers)` does not match the clarifying questions generated at intake.
- **Alternatives:** Positional/variadic `--answers A B` (`nargs="+"`) or letting mismatched runs continue silently into job fetching or interactive prompts.
- **Why:** Variadic flags before or after positional arguments can swallow `"Engineer, Texas"`, while mismatched non-interactive answers against dynamic LLM clarifying questions would waste live Adzuna calls on mis-specified searches.
- **Cost / risk:** Callers supply `--answer "A" --answer "B"` explicitly per round.
- **Revisit if:** Clarification changes to fixed named CLI options (`--role`, `--city`).

### T-44 · Explicit unsupported country -> `insufficient` vs unresolved location -> `clarify`, plus delimited 500-char intake
- **Phase:** 5
- **Status:** Implemented
- **Decision:** Keep unresolved locations (`country_code=None`) on the `clarify` path so the user can disambiguate them, while routing ONLY explicitly recognized unsupported ISO country codes (`country_code not in COUNTRY_CURRENCY`) directly from `route_after_intake` to `insufficient` (`0` Adzuna calls, listing supported countries). Normalize control characters, wrap requests in `<user_request>` tags, and truncate `raw_request` at `500` characters (`MAX_RAW_REQUEST_CHARS`) with a `Run Notes` notice.
- **Alternatives:** Sending unresolved locations straight to `insufficient` or passing arbitrary-length raw prompts unescaped into intake.
- **Why:** `"Engineer"` or an ambiguous town can be resolved interactively, whereas countries outside Adzuna's supported set cannot succeed via further clarification and should fail immediately without wasting quota.
- **Cost / risk:** Assumes `intake` distinguishes missing geography (`None`) from a valid non-supported ISO code.
- **Revisit if:** Additional Adzuna countries are enabled in `config.py`.

### T-45 · Deterministic `uses_source_totals` cap, `"Data source unavailable"` split, URL stripping, and Adzuna footer
- **Phase:** 5
- **Status:** Implemented
- **Decision:** (1) Deterministically cap any insight resting on Adzuna `total_matches_by_query` counts at `Medium` via `insight_rests_on_source_totals` even when the LLM leaves `uses_source_totals=False`, omit tautological `"last 30d: 100%"` recency when `search_window_days <= 30`, and ban pasting `Market Metrics` caveats into prose; (2) Distinguish total provider failure (`unique == 0 and fetch_errors -> "Data source unavailable"`) from `"No sufficient results found"`; (3) Strip tracking query strings (`?utm_source=<app_id>`) via `sanitize_url()` on Adzuna mapping and output writes while leaving raw `.cache/` JSON untouched; (4) Append `Job data from [Adzuna](https://www.adzuna.com)` per Adzuna developer terms.
- **Alternatives:** Relying strictly on LLM boolean `uses_source_totals`, showing `"No results"` on API outages, or rewriting raw `.cache/` files on disk.
- **Why:** Aggregate keyword match counts cannot be verified against individual posting IDs; operators need transient API outages separated from genuine thin supply; and raw `.cache/` preserves replay fidelity while committed outputs remain free of tracking `app_id` tokens.
- **Cost / risk:** Any coincidental insight number matching `total_matches_by_query` receives a conservative `Medium` cap.
- **Revisit if:** Adzuna returns item-level provenance for category/total counts.

### T-46 · Phase 5 scope boundaries: local currency retention, Windows UTF-8 console shim, and single live `"Engineer, Texas"` sample
- **Phase:** 5
- **Status:** Implemented
- **Decision:** Retain each market's local Adzuna currency with an explicit assumption when a user asks for another currency (zero live FX conversion), call `sys.stdout.reconfigure(encoding="utf-8", errors="replace")` (and `stderr`) at CLI startup so `"₹"` never raises on Windows `cp1252`, and generate `samples/run_ambiguous/` from the single live `"Engineer, Texas"` run (`6 -> 8 / 17` calls) while documenting that subsequent `--jobs-mode replay` runs yield approximate cache fallbacks (`89` vs `93` unique). Streamlit UI (`app.py`) remains scoped to Phase 6.
- **Alternatives:** Fetching external FX rates mid-pipeline, mutating `.cache/` lookups to synthesize query-exact replays, or requiring users on Windows to set `PYTHONUTF8=1`.
- **Why:** Live FX dependencies widen failure surfaces without clear benefit over local-currency transparency; out-of-the-box Windows CLI execution crashed on `₹` printing without `reconfigure`; and one live US sample proves end-to-end HITL + predicted-salary filtering (`76` excluded) within quota.
- **Cost / risk:** Cross-currency requests report local pay with a documented note, and `"Engineer, Texas"` replay outputs shift when `fetch_agent` chooses new query strings.
- **Revisit if:** Phase 6 UI adds multi-currency display preferences or full quota unlocks broader live caching.

### T-47 · Thin Streamlit adapter (`app.py` + `ui_helpers.py`) with `st.cache_resource` and per-run reset
- **Phase:** 6
- **Status:** Implemented
- **Decision:** Build `app.py` strictly as a ~160-line presentation adapter delegating pure table/chip/session helpers to `src/scout/ui_helpers.py` and graph orchestration to `scout.runner`. Cache the `StateGraph` + `MemorySaver` once with `@st.cache_resource`, add `reset_run_counters()` / `reset_run_state()` before each *new* run (while keeping state continuous across interrupt/resume), enforce session `APP_MAX_RUNS=5` and optional `APP_PASSCODE` in the sidebar, and wrap `LLMGateway._record_daily_call` with `_DAILY_COUNTER_LOCK`.
- **Alternatives:** Rebuilding the entire graph on every Streamlit rerun (losing `MemorySaver` interrupt state) or putting table/formatting logic directly into `app.py`.
- **Why:** Streamlit reruns the script on every interaction; `st.cache_resource` preserves `MemorySaver` threads across clarification submits, while resetting per-run LLM call counters and replay cache sets before fresh runs prevents run #2 from exhausting run #1's 20-call cap or replay cache.
- **Cost / risk:** `MemorySaver` threads still vanish on server restart.
- **Revisit if:** Multi-user persistent sessions are needed (`SqliteSaver` / `PostgresSaver`).

### T-48 · Monochrome + single emerald CTA UI design (`config.toml` + static CSS + enum-only chips)
- **Phase:** 6
- **Status:** Implemented
- **Decision:** Map `DESIGN-supabase.md` color, radius (`6px` buttons/inputs, `12px` cards), and font-weight (`400` body, `500` headings) tokens into `.streamlit/config.toml` plus static `assets/theme.css` (`max-width: 880px`, `.st-key-outlook_dark_card` `#1c1c1c` dark card, `#171717` text on `#3ecf8e` emerald primary CTA). Use the CSS stack fallback `Circular, "Helvetica Neue", Helvetica, Arial, sans-serif` (never downloading commercial `Circular`), omit marketing hero/pricing/mockup layouts, keep alerts neutral monochrome (since `DESIGN-supabase.md` restricts `accent-*` colors strictly to logos/charts), render confidence pills strictly via `confidence_chip_html()` fixed `"High" | "Medium" | "Low"` strings, and keep all LLM/posting text out of `unsafe_allow_html=True` (enforced by AST + WCAG AA contrast tests in `tests/unit/test_ui_helpers.py`).
- **Alternatives:** Relying solely on Streamlit's default theme, downloading `Inter`/`Circular` webfonts externally, or formatting entire cards as HTML strings.
- **Why:** Native Streamlit controls render primary buttons with white text (`#ffffff` on `#3ecf8e`, failing WCAG contrast and violating `DESIGN-supabase.md`), while keeping brief text outside `unsafe_allow_html` neutralizes XSS from untrusted posting titles/snippets.
- **Cost / risk:** System sans fallback (`Helvetica Neue` / `Arial`) renders slightly differently across macOS vs Windows compared to `Circular`.
- **Revisit if:** An open-source webfont (`Inter` WOFF2) is self-hosted later without external CDN calls.

### T-49 · Reviewer-friendly repository defaults (`live`, `12` calls, `cap=0`) vs commented `STRICT PROFILE`
- **Phase:** 6
- **Status:** Implemented (supersedes pending-activation repo defaults in `T-03`, `T-13`, `T-21`)
- **Decision:** Update `Settings` (`src/scout/config.py`) and `.env.example` repository defaults to `JOBS_MODE=live`, `MAX_API_CALLS_PER_RUN=12`, `API_CALLS_PER_ATTEMPT=4,3,3`, `ADZUNA_CALL_CAP=0` (uncapped; `AdzunaCallBudget` still increments `.cache/adzuna_calls.json`), and `ADZUNA_PROVIDER_RETRIES=2`, while documenting the 25-call `STRICT PROFILE` (`4`, `2,1,1`, `17`, `0`, `replay`) as a commented block in `.env.example` and in `README.md`.
- **Alternatives:** Shipping pending-activation caps (`17` lifetime limit) as permanent open-source defaults in `.env.example`.
- **Why:** A reviewer or user with a normal activated Adzuna key expects `cli.py` / `app.py` to fetch full multi-page live briefs (`up to 12 calls`) cleanly out of the box, while existing `.env` overrides can preserve strict testing limits locally.
- **Cost / risk:** Clones that copy `.env.example` unchanged spend live Adzuna calls unless `--jobs-mode replay` or `--offline` is selected.
- **Revisit if:** Demo environments default back to read-only cached replay.

### T-50 · Phase 6 hardening & brief accuracy (`5xx` Gemini retries, uncapped `recency` count, sampling honesty)
- **Phase:** 6
- **Status:** Implemented (refines `T-31`, `T-37`, `T-45`)
- **Decision:** Retry transient Gemini `5xx`/`503`/`UNAVAILABLE`/timeout errors up to `2` times with backoff + jitter (counted against `max_llm_calls_per_run`), record `"Some results were replayed from cache and may not match the requested location"` in `RunNotes` and CLI/UI warnings whenever approximate replay occurs, track uncapped `DemandStats.dated_count` so `recency` `postings_behind` reflects full dated postings (`67` or `92`) rather than the 50-ID `evidence["recency"]` cap, add `"c/c++": "C++"`, omit last-30d recency whenever `search_window_days <= 30`, require `"of the sampled postings"` framing + top-2 employer concentration share + weakest confidence in `Summary`, and add the pay-disclosure skew caveat + inline `(based on N postings, ...)` salary band notation.
- **Alternatives:** Letting `evidence["recency"][:50]` silently truncate recency `postings_behind` to `50` and failing fast without retrying transient Gemini `503`s.
- **Why:** Real `run_ambiguous` testing caught `50 postings behind` alongside `92` for `volume`/`employers`, and transient `GoogleAPIError` during replay verification showed brief-degrading sensitivity that 2 jittered retries absorb smoothly.
- **Cost / risk:** Transient retries can use 2 extra calls from the per-run 20-call Gemini budget.
- **Revisit if:** `max_llm_calls_per_run` needs headroom for deeper broadening chains.

### T-51 · Explicit scope exclusions (second pause, persistent Store, external tracing, internal plans)
- **Phase:** 6
- **Status:** Descoped
- **Decision:** Keep v1 focused on the validated clarity HITL pause: leave optional pre-search plan approval (`plan_search -> interrupt`), persistent cross-session `Store` memory, external observability SaaS (`LangSmith`), and public cloud deployment descoped. Keep internal specs (`*PROJECT_PLAN*.md`, `DESIGN-supabase.md`, `*.pdf`) excluded in `.gitignore`.
- **Alternatives:** Building a second approval loop, configuring external tracing SDKs, or checking in reference design files.
- **Why:** Structured `RunNotes`, `.cache/llm_calls.json`, and streamed `st.status` / CLI logs already deliver complete run traceability within quota without third-party dependencies or licensing ambiguity.
- **Cost / risk:** Interrupted clarification threads do not persist across server restarts.
- **Revisit if:** Post-`v1.0.0` production hosting is introduced.

---

### Feature/B1-B3 Phase A — Checkpointer-Driven Web UI Clarification Resume

#### T-52 — Derive UI phase strictly from LangGraph checkpointer (`inspect_thread`) instead of session flags
- **Choice:** `runner.inspect_thread(graph, thread_id)` inspects `graph.get_state(config)` (`snapshot.next`, `snapshot.interrupts` / `task.interrupts`, `task.error`, and `snapshot.values`) to derive `phase` (`idle`, `awaiting_clarification`, `awaiting_plan_review`, `running`, `done`, `error`). `app.py` renders exclusively from this snapshot rather than tracking `last_result` or completion booleans in `st.session_state`.
- **Alternatives:** Keeping `last_result` in `st.session_state` (drifts on browser reload and fails to reflect pending interrupts across tabs or crashes).
- **Reversibility:** High; isolated in `src/scout/runner.py` (`ThreadInspection`, `inspect_thread`).

#### T-53 — Interrupt `kind` payload tag and thin per-kind dispatcher registries
- **Choice:** `clarify` emits `{"kind": "clarify", "questions": ..., "round": ...}` while `parse_interrupt_payload` defaults payloads missing `"kind"` to `"clarify"` for backward compatibility. Both `app.py` (`UI_INTERRUPT_HANDLERS`) and `cli.py` (`CLI_INTERRUPT_HANDLERS`) dispatch pauses by `kind` through a small registry.
- **Alternatives:** Switching on `next_nodes` strings or inline `if/elif` trees directly inside UI/CLI loops (tightly couples pause rendering and forces touching clarify code when adding new pause types).
- **Reversibility:** High; new interrupt kinds register a handler key without editing existing handlers.

#### T-54 — Persist `thread_id` in `st.query_params` alongside `st.session_state`
- **Choice:** Sync the active `thread_id` (UUID string) into `st.query_params["thread_id"]` (validated on read via `normalize_thread_id_param`) so refreshing the browser tab within the same running server process re-attaches cleanly to the paused or completed `MemorySaver` thread; unknown or post-restart thread IDs degrade cleanly to `idle`.
- **Alternatives:** Keeping `thread_id` only in `st.session_state` (every F5 refresh loses an in-progress clarification session) or switching to a database checkpointer (`SqliteSaver` / Postgres) now.
- **Reversibility:** High; a 1-function helper (`_sync_thread_id`) and query-param validator.

#### T-55 — Offline Streamlit `AppTest` resource factory + global cache clearing seam
- **Choice:** Expose `set_ui_resource_factory` / `get_ui_resource_factory` in `src/scout/ui_helpers.py` plus `clear_ui_cache()` (`_get_resources.clear()` + `st.cache_resource.clear()`) and optional `main(resource_factory=...)` in `app.py`, allowing `AppTest.from_file` tests to inject fake gateways and synthetic providers cleanly across Streamlit's separate script namespace without monkeypatching private functions.
- **Alternatives:** Patching internal module attributes via `monkeypatch` (fragile and fails across `AppTest.from_file`, which compiles `app.py` under `__main__` with a distinct cached function object).
- **Reversibility:** High; zero production impact when no test factory is registered.

### Feature/B1-B3 Phase B — Optional Search-Plan Review (`B3`) & Process-Level Flight Lock

#### T-56 — Process-level per-`thread_id` in-flight lock inside `ScoutUIResources`
- **Choice:** Hold `active_threads: set[str]` protected by a `threading.Lock` on `ScoutUIResources` (cached once per server process by `@st.cache_resource`), paired with the `is_running` session guard.
- **Why:** If a user refreshes the browser or opens `?thread_id=<tid>` in another tab while a resume is actively running, the fresh `st.session_state` sees `is_thread_in_flight(res, tid) == True`, displays `phase="running"`, and prevents double-invocation until completion.
- **Limitation & Reversibility:** High reversibility; assumes a single-process Streamlit deployment (matching `MemorySaver`). Horizontal multi-worker deployments would require an external shared lock (e.g., Redis) alongside a persistent checkpointer.

#### T-57 — Opt-in `REVIEW_PLAN=false` default copied into state at `intake`
- **Choice:** `Settings.review_plan` defaults to `False` and `intake` copies either an explicit per-run override (`start_run(..., review_plan=...)` from CLI `--review-plan` or UI `"Review search plan before fetching"`) or `settings.review_plan` into `ScoutState["review_plan"]`. `route_after_plan` inspects only `ScoutState`.
- **Alternatives:** Reading `get_settings()` dynamically inside `route_after_plan` (breaks deterministic graph routing and makes tests sensitive to ambient `.env` values) or enabling plan review by default (breaks `v1.0.0` zero-pause clear flows).
- **Reversibility:** High; flipping the env/config default is a one-line change.

#### T-58 — Reviewing the initial search plan only (`broaden` retries never re-pause)
- **Choice:** `route_after_plan` sits strictly between `plan_search` and `fetch_agent`; automatic `broaden -> fetch_agent` edges (attempts 1–2) bypass `review_plan` and log all broadenings in `RunNotes`.
- **Alternatives:** Pausing on every broadening attempt (creates up to 4 interactive pauses on thin markets for little added value over showing the attempt cap upfront).
- **Reversibility:** High; isolated in graph edge wiring (`src/scout/agent/graph.py`).

#### T-59 — Re-prompting invalid plan edits via `route_after_plan_review` router loop (single `interrupt()`)
- **Choice:** `interrupt(build_plan_review_payload(...))` is literally Statement 1 of `review_plan`. Validation errors increment `plan_review_rounds` and set `plan_review_error`, letting `route_after_plan_review` loop back to `review_plan` up to `max_plan_review_rounds=2` before falling back to the last valid plan with an explicit assumption/run note.
- **Alternatives:** Calling `interrupt()` inside a `while` loop within one node invocation (harder to guarantee clean LangGraph replay indices when resuming invalid attempts) or rejecting on the first typo without retry.
- **Reversibility:** High; one pure router function and state counter.

#### T-60 — Clamping edited `target_postings` to the per-attempt API call cap
- **Choice:** Over-cap `target_postings` edits are accepted and clamped down to `min(300, attempt_cap * min(results_per_page, 50))` with an explicit note in `run_notes` and `assumptions`, whereas unsafe/empty strings, `max_days_old` outside `1..365`, `target_postings < 10`, or malformed resume payloads trigger validation error re-prompts. Note: existing Phase A/B entries (`T-52`–`T-55`) already document graph-derived UI phases, the interrupt `kind` registry, `AppTest` isolation hooks, and `st.query_params` persistence.
- **Alternatives:** Raising a hard error on over-cap `target_postings` (unnecessarily interrupts users who simply aimed higher than `API_CALLS_PER_ATTEMPT * 50` allows).
- **Reversibility:** High; centralized in `validate_and_apply_plan_edit` (`src/scout/agent/nodes/review_plan.py`).

### `v1.2.0` — Streamlit Community Cloud Live Deployment Readiness (merged from `deploy/streamlit`)

#### T-61 — Target Streamlit Community Cloud over Render / self-managed containers
- **Choice:** Ship `requirements.txt`, `.streamlit/secrets.toml.example`, `bridge_streamlit_secrets`, and `DEPLOYED=true` guards targeting Streamlit Community Cloud (`share.streamlit.io`) rather than maintaining a Dockerfile and Render/Fly web-service definition.
- **Alternatives:** Deploying a containerized app on Render (adds Dockerfile maintenance, cold-start keepalives, and reverse-proxy TLS wiring for no extra capability in a single-user/small-demo Streamlit app).
- **Reversibility:** High; the app uses standard pinned Python packages (`requirements.txt` synced with `pyproject.toml`), explicit env-var settings, and `app.py` as entrypoint, so migrating to Render or Cloud Run later requires only a 10-line Dockerfile.

#### T-62 — Force `JOBS_MODE=replay` when `DEPLOYED=true` unless `ALLOW_LIVE_JOBS=true`
- **Choice:** `apply_deployed_mode_policy()` enforces `jobs_mode="replay"` whenever `DEPLOYED=true` and `ALLOW_LIVE_JOBS` is false/unset, accompanied by a visible replay banner and mandatory `APP_PASSCODE` gating.
- **Why:** Prevents accidental public quota depletion on a pending-activation or rate-limited Adzuna key while giving reviewers an explicit two-flag opt-in (`DEPLOYED=true` + `ALLOW_LIVE_JOBS=true`) when intentionally demoing live search.
- **Limitation & Reversibility:** Because `.cache/` is git-ignored and Community Cloud containers start empty, forced replay on a fresh container shows a clean source-unavailable message unless `ALLOW_LIVE_JOBS=true` is enabled or cached payloads are present on disk.

#### T-63 — Single-process runtime assumptions on Streamlit Community Cloud
- **Choice:** Keep `MemorySaver` (ephemeral in-process checkpointing), `ScoutUIResources.active_threads` (`threading.Lock`), and `InMemoryRateLimiter` in a single Streamlit process rather than introducing Redis/Postgres infrastructure.
- **Limitation & Reversibility:** Matches Streamlit Community Cloud's single-process container model cleanly, with paused/completed `?thread_id=` runs surviving browser refreshes while active and resetting cleanly if the app sleeps (~7 days inactivity) or reboots. Multi-worker scaling later remains clean via `make_checkpointer()` and the flight-lock helper boundary.

#### T-64 — Live deployment with passcode and process caps instead of forced replay (with demo fallback)
- **Choice:** Deploy `app.py` with `DEPLOYED=true`, `ALLOW_LIVE_JOBS=true`, `JOBS_MODE=live`, mandatory `APP_PASSCODE`, per-session `APP_MAX_RUNS`, and thread-safe process-wide `APP_MAX_TOTAL_RUNS` (while retaining `ALLOW_LIVE_JOBS=false` -> forced `replay` as the safe default and falling back gracefully to `FixtureProvider` only when the user clicks `Show demo data` after a live Adzuna failure).
- **Why:** A fresh Streamlit Community Cloud container starts with an empty, ephemeral filesystem (zero committed `.cache/adzuna/` files), so forced replay cannot execute arbitrary live user queries on first boot. Gating real Adzuna + Gemini searches behind a private passcode, dedicated cloud API keys, explicit per-run/total caps, and graceful in-memory `.cache/` fallbacks gives interviewers live results on every search while keeping quota exposure strictly bounded (noting counters reset when the container restarts).
- **Alternatives:** Baking `.cache/adzuna/` JSON into git (bloats repo and violates Adzuna raw-payload non-redistribution hygiene) or disabling live search completely (demonstrates only pre-recorded queries).
- **Reversibility:** High; toggling `ALLOW_LIVE_JOBS="false"` in Streamlit Secrets switches the running deployment back to replay-only without code changes.

#### T-65 — Public access with layered caps, 20s cooldown, and zero-API sample fallback instead of a mandatory passcode
- **Choice:** Add opt-in `ALLOW_PUBLIC_ACCESS` (default `false`): when `DEPLOYED=true`, `ALLOW_PUBLIC_ACCESS=true`, and `APP_PASSCODE` is empty, the search form is open publicly without a passcode, relying instead on layered controls (`APP_MAX_RUNS`, thread-safe `APP_MAX_TOTAL_RUNS`, 20s per-session `APP_RUN_COOLDOWN_SECONDS`, 500-char request cap, dedicated cloud keys, and secret/path scrubbing). Leaving `ALLOW_PUBLIC_ACCESS=false` still fails closed when no passcode is configured, and setting `APP_PASSCODE` keeps passcode auth active. Whenever `APP_MAX_TOTAL_RUNS` is exhausted or live data is unavailable, the page renders a zero-API-call `Sample results` view (`samples/run_clear/brief.md` + `samples/run_ambiguous/brief.md` badged `Pre-generated sample, not live`).
- **Why:** Reviewers opening a shared portfolio URL expect one-click access without hunting for a separate passcode, while layered run caps, cooldowns, dedicated keys, and static sample fallback prevent empty-secret accidents and error-only dead ends.
- **Alternatives:** Keeping `APP_PASSCODE` strictly mandatory (adds friction to shared portfolio links) or letting exhausted demos fail with a plain error box (poor reviewer experience).
- **Reversibility:** High; clearing `ALLOW_PUBLIC_ACCESS` or setting `APP_PASSCODE` in Streamlit Secrets restores passcode gating immediately.

## Known Limitations

1. **Sample-dependent LLM relevance:** Classification of adjacent job titles relies on Gemini reading truncated snippets and varies slightly across runs even on identical cached inputs.
2. **Snippet-only skill extraction (~500 chars):** Adzuna search descriptions truncate long listings, making skill counts strict lower bounds (all `skills_top` insights cap at `Medium` confidence and `LEAD_SKILL_MIN_POSTINGS=3` triggers explicit `"Thin evidence"` warnings when fewer than 3 skills qualify).
3. **Disclosing-minority pay & no FX conversion:** Predicted salaries (`salary_is_predicted`) and sub-floor/Tukey-outlier values are excluded; compensation metrics come only from the disclosing minority of postings (which may skew toward larger employers) and stay in local market currency without live FX conversion.
4. **Non-random top-ranked search pages & non-additive query counts:** Fetching 50-result search pages captures Adzuna's top relevance slice rather than a uniform random sample, and `total_matches_by_query` counts are source-reported upper bounds that cannot be summed or traced to posting IDs (insights citing them cap at `Medium`).
5. **Demand-side-only outlook:** `HiringOutlook` reflects employer job postings without candidate supply, application volume, or recruiter-response telemetry.
6. **Approximate offline replay:** When LLM search variants/locations diverge across runs, `--jobs-mode replay` falls back to distinct cached same-country/page files and flags `"Some results were replayed from cache and may not match the requested location"`.
7. **Single-provider & single-model coupling:** Pipeline execution depends on Adzuna Search API schemas and `gemini-3.5-flash-lite` throttled at `GEMINI_MAX_RPM=12` (so parallel `Send` batches still serialize outbound calls at ~5s intervals).
8. **Ephemeral `MemorySaver` state:** Interrupted clarification threads live in process memory cleanly during CLI runs and single-process Streamlit sessions, but reset when the Python process restarts; public deployment requires enabling `APP_PASSCODE` or explicit `ALLOW_PUBLIC_ACCESS=true` alongside conservative `APP_MAX_RUNS`, `APP_MAX_TOTAL_RUNS`, and `APP_RUN_COOLDOWN_SECONDS`.
