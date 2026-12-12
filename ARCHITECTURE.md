# Architecture

> **Status:** Phase 2 complete (intake HITL loop, `plan_search`, `fetch_agent` tool calling, `execute_tool_calls` with `merge_dedupe`, `assess`, deterministic `broaden` ladder, and fetch summary / insufficient stubs).

## Layering

Dependencies point strictly inward:

- `src/scout/domain/`: Pydantic v2 schemas (`HiringRequest`, `IntakeResult`, `QAPair`, `SearchPlan`, `Posting`) — no I/O and no LangGraph imports.
- `src/scout/infra/`: Configuration (`config.py`), `LLMGateway` (`structured`, `tool_call`), and `JobsProvider` implementations (`AdzunaProvider`, `FixtureProvider`, `AdzunaDiskCache`, `AdzunaCallBudget`).
- `src/scout/agent/`: LangGraph `StateGraph` (`graph.py`), `ScoutState` + `merge_dedupe` (`state.py`), prompts (`prompts.py`), `@tool search_jobs` (`tools.py`), pure routing (`routing.py`), and node modules (`nodes/`).
- `adapters` (`cli.py`, and `app.py` in Phase 6): Presentation only; delegates execution to `scout.runner`.

## Phase 2 Graph Diagram

```mermaid
flowchart TD
    START([START]) --> intake
    intake --> route_after_intake{route_after_intake}
    route_after_intake -- "needs_clarification & questions & rounds < 2" --> clarify["clarify (interrupt)"]
    clarify --> intake
    route_after_intake -- "clear or round limit reached" --> plan_search
    plan_search --> fetch_agent["fetch_agent (bound search_jobs tool)"]
    fetch_agent --> execute_tool_calls
    execute_tool_calls --> assess
    assess --> route_after_assess{route_after_assess}
    route_after_assess -- "relevant < 30 & attempts < 2" --> broaden
    broaden --> fetch_agent
    route_after_assess -- "relevant >= 30, or attempts == 2 & relevant >= 5" --> plan_batches["plan_batches (Phase 2 report_fetch_summary stub)"]
    route_after_assess -- "attempts == 2 & relevant < 5" --> insufficient
    plan_batches --> END([END])
    insufficient --> END
```

## State Schema (`ScoutState`)

| Field | Type / Reducer | Written By | Read By |
|---|---|---|---|
| `raw_request` | `str` | `runner.start_run` | `intake` |
| `request` | `HiringRequest` | `intake` | `plan_search`, `fetch_agent`, `execute_tool_calls`, `broaden`, `assess`, `insufficient` |
| `needs_clarification` | `bool` | `intake` | `route_after_intake` |
| `questions` | `list[str]` | `intake` | `clarify`, `runner`, `route_after_intake` |
| `qa_history` | `Annotated[list[QAPair], add]` | `clarify` | `intake`, CLI / run notes |
| `clarify_rounds` | `int` | `runner` (init), `clarify` (+1) | `intake`, `route_after_intake` |
| `assumptions` | `Annotated[list[str], add]` | `intake` | CLI / run notes |
| `plan` | `SearchPlan` | `plan_search`, `broaden` | `fetch_agent`, `execute_tool_calls`, `assess`, `broaden` |
| `fetch_ai_message` | `AIMessage` | `fetch_agent` | `execute_tool_calls` |
| `postings` | `Annotated[list[Posting], merge_dedupe]` | `execute_tool_calls` | `assess`, `fetch_agent`, `report_fetch_summary` |
| `raw_fetched_count` | `Annotated[int, add]` | `execute_tool_calls` | `report_fetch_summary` |
| `relevant_prefilter_count` | `int` | `assess` | `route_after_assess`, `report_fetch_summary` |
| `fetch_attempts` | `int` | `runner` (init 0), `broaden` (+1) | `fetch_agent`, `execute_tool_calls`, `route_after_assess`, `report_fetch_summary` |
| `api_calls_used` | `int` | `runner` (init 0), `execute_tool_calls` | `fetch_agent`, `execute_tool_calls`, `report_fetch_summary` |
| `fetch_errors` | `Annotated[list[str], add]` | `execute_tool_calls` | `report_fetch_summary`, CLI |
| `executed_queries` | `Annotated[list[str], add]` | `execute_tool_calls` | `fetch_agent` |
| `status` | `Literal["ok", "degraded", "insufficient_data"]` | `plan_batches` stub, `insufficient` | CLI / runner caller |
| `run_notes` | `Annotated[list[str], add]` | nodes (`intake`, `plan_search`, `fetch_agent`, `execute_tool_calls`, `broaden`, terminals) | CLI / runner caller |

## Nodes

| Node | Type | Responsibility |
|---|---|---|
| `intake` | LLM (`structured(IntakeResult)`) | Parses `raw_request` + `qa_history` into `HiringRequest`; raises up to 3 clarifying questions on blocking ambiguity; applies round-cap assumptions if `clarify_rounds >= 2`. |
| `clarify` | `interrupt()`, no LLM | Zero side effects before `interrupt({"questions": ..., "round": n})`; appends `QAPair`s and increments `clarify_rounds` on resume. |
| `plan_search` | LLM (`structured(SearchPlan)`) | Generates `<= 4` title variants, `location_query`, `max_days_old`, and `target_postings` (clamped by config caps). |
| `fetch_agent` | LLM (`tool_call([search_jobs])`) | Single tool-calling turn given plan + per-attempt `API_CALLS_PER_ATTEMPT` allotment; falls back deterministically (`first variant, page 1`) if model emits zero calls or errors. |
| `execute_tool_calls` | Python | Enforces attempt allotment, invokes injected `search_jobs` tool (`content_and_artifact`), validates/coerces args, collects artifacts via `merge_dedupe`, records `fetch_errors` and `api_calls_used`. |
| `assess` | Python | Computes `relevant_prefilter_count` where posting title contains all alphanumeric tokens (plural `s` stripped) of at least one `plan.title_variants` entry. |
| `broaden` | Python (rule-based) | Attempt 1: widens `max_days_old` (`30 -> 90`) and expands variants. Attempt 2: drops seniority modifiers, enables `what_or`, widens location and sets `distance=50`. |
| `plan_batches` | Python (Phase 2 stub) | Currently `report_fetch_summary`: records fetched/unique/relevant/attempts/errors/calls and sets `status="ok"`. Replaced by Phase 3 batch analysis. |
| `insufficient` | Python | Sets `status="insufficient_data"` with widening suggestions when `< 5` relevant postings remain after 2 broadenings. |

## Routing Rules (`routing.py`) & Data Flow

1. `route_after_intake`: `"clarify"` if `needs_clarification`, non-empty `questions`, and `clarify_rounds < 2`; else `"plan_search"`.
2. `route_after_assess`:
   - `"plan_batches"` if `relevant_prefilter_count >= 30` (`MIN_RELEVANT_POSTINGS`)
   - `"broaden"` if `< 30` and `fetch_attempts < 2` (`MAX_FETCH_ATTEMPTS`)
   - `"plan_batches"` if `fetch_attempts >= 2` and `relevant_prefilter_count >= 5` (`MIN_POSTINGS_FOR_BRIEF`), with a run note recording `"continued with N postings after 2 broadenings"`
   - `"insufficient"` otherwise (`< 5` after 2 broadenings).
3. **Content-and-artifact split:** `search_jobs` returns a compact 1-line summary (`content`) and puts raw `Posting` dicts in `artifact`, keeping large payloads out of LLM context while `merge_dedupe` deduplicates by `id` then normalized `(title, company, location)`.
