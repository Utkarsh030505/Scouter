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

### T-21 · One structured call per 50-posting batch (`MAX_POSTINGS_ANALYSED=300`, `minimal` thinking)
- **Phase:** 3
- **Status:** Implemented
- **Decision:** Sort deduplicated postings newest first, cap analysis at `MAX_POSTINGS_ANALYSED=300` (`BATCH_SIZE=50`, up to 6 batches), combine `relevant` + `skills` (`<= 12`) in one `BatchAnalysisResponse` call per batch, and default `THINKING_ANALYSE_BATCH="minimal"`.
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
