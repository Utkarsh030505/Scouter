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
