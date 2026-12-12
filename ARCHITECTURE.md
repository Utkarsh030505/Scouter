# Architecture

> **Status:** Phase 3 complete (HITL intake, fetch/broadening loop, `Send` parallel batch analysis, deterministic analytics `compute_stats`, and `report_stats` stub).

## Layering

Dependencies point strictly inward:

- `src/scout/domain/`: Pydantic v2 schemas (`HiringRequest`, `IntakeResult`, `QAPair`, `SearchPlan`, `Posting`, `PostingAnalysis`, `BatchAnalysis`, `MarketStats`, etc.) and pure deterministic analytics (`domain/analytics/`: `demand.py`, `salary.py`, `skills.py`, `confidence.py`, `skill_aliases.json`) — zero I/O and zero LangGraph imports.
- `src/scout/infra/`: Configuration (`config.py`), `LLMGateway` (`structured`, `tool_call`), and `JobsProvider` implementations (`AdzunaProvider`, `FixtureProvider`, `AdzunaDiskCache`, `AdzunaCallBudget`).
- `src/scout/agent/`: LangGraph `StateGraph` (`graph.py`), `ScoutState` + `merge_dedupe` (`state.py`), prompts (`prompts.py`), `@tool search_jobs` (`tools.py`), pure routing (`routing.py`), and node modules (`nodes/`).
- `adapters` (`cli.py`, and `app.py` in Phase 6): Presentation only; delegates execution to `scout.runner`.

## Phase 3 Graph Diagram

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
    route_after_assess -- "relevant >= 30, or attempts == 2 & relevant >= 5" --> plan_batches
    route_after_assess -- "attempts == 2 & relevant < 5" --> insufficient
    plan_batches -- "Send x N batches (max_concurrency=3)" --> analyse_batch["analyse_batch (Send worker, thinking=minimal)"]
    plan_batches -- "0 batches" --> compute_stats
    analyse_batch -- "fan-in via add" --> compute_stats
    compute_stats --> report_stats["report_stats (Phase 3 stub)"]
    report_stats --> END([END])
    insufficient --> END
```

## State Schema (`ScoutState`)

| Field | Type / Reducer | Written By | Read By |
|---|---|---|---|
| `raw_request` | `str` | `runner.start_run` | `intake` |
| `request` | `HiringRequest` | `intake` | `plan_search`, `fetch_agent`, `execute_tool_calls`, `broaden`, `assess`, `compute_stats`, `insufficient` |
| `needs_clarification` | `bool` | `intake` | `route_after_intake` |
| `questions` | `list[str]` | `intake` | `clarify`, `runner`, `route_after_intake` |
| `qa_history` | `Annotated[list[QAPair], add]` | `clarify` | `intake`, CLI / run notes |
| `clarify_rounds` | `int` | `runner` (init), `clarify` (+1) | `intake`, `route_after_intake` |
| `assumptions` | `Annotated[list[str], add]` | `intake`, `compute_stats` | CLI / run notes |
| `plan` | `SearchPlan` | `plan_search`, `broaden` | `fetch_agent`, `execute_tool_calls`, `assess`, `broaden` |
| `fetch_ai_message` | `AIMessage` | `fetch_agent` | `execute_tool_calls` |
| `postings` | `Annotated[list[Posting], merge_dedupe]` | `execute_tool_calls` | `assess`, `fetch_agent`, `plan_batches`, `compute_stats` |
| `raw_fetched_count` | `Annotated[int, add]` | `execute_tool_calls` | CLI summary |
| `relevant_prefilter_count` | `int` | `assess` | `route_after_assess`, `plan_batches` |
| `fetch_attempts` | `int` | `runner` (init 0), `broaden` (+1) | `fetch_agent`, `execute_tool_calls`, `route_after_assess`, `plan_batches` |
| `api_calls_used` | `int` | `runner` (init 0), `execute_tool_calls` | `fetch_agent`, `execute_tool_calls`, CLI summary |
| `fetch_errors` | `Annotated[list[str], add]` | `execute_tool_calls` | CLI summary |
| `executed_queries` | `Annotated[list[str], add]` | `execute_tool_calls` | `fetch_agent` |
| `batches` | `list[list[Posting]]` | `plan_batches` | `route_batches`, `compute_stats` |
| `batch_results` | `Annotated[list[BatchAnalysis], add]` | `analyse_batch` (fan-in) | `compute_stats` |
| `stats` | `MarketStats` | `compute_stats` | `report_stats` (Phase 4 `write_brief`), CLI summary |
| `status` | `Literal["ok", "degraded", "insufficient_data"]` | `report_stats`, `insufficient` | CLI / runner caller |
| `run_notes` | `Annotated[list[str], add]` | nodes (`intake`..`report_stats`) | CLI / runner caller |

## Nodes & Routing

| Node | Type | Responsibility |
|---|---|---|
| `intake` | LLM (`structured(IntakeResult)`) | Parses `raw_request` + `qa_history`; asks <=3 clarifying questions when blocked; enforces round-cap assumptions. |
| `clarify` | `interrupt()`, no LLM | Zero side effects before `interrupt()`; records `QAPair`s and increments `clarify_rounds` on resume. |
| `plan_search` | LLM (`structured(SearchPlan)`) | Generates `<= 4` title variants, `location_query`, `max_days_old`, `target_postings`. |
| `fetch_agent` | LLM (`tool_call([search_jobs])`) | Single tool-calling turn bounded by `API_CALLS_PER_ATTEMPT`; deterministic fallback on empty tool calls. |
| `execute_tool_calls` | Python | Enforces attempt allotment, invokes `search_jobs` (`content_and_artifact`), merges via `merge_dedupe`. |
| `assess` | Python | Counts title-token overlap (`relevant_prefilter_count`). |
| `broaden` | Python | 2-rung broadening ladder (days/variants, then strip seniority/`what_or`/location+distance). |
| `plan_batches` | Python | Sorts newest first, caps at `MAX_POSTINGS_ANALYSED=300`, chunks into `BATCH_SIZE=50` batches. |
| `analyse_batch` | LLM (`Send` worker, `thinking=minimal`) | Classifies `relevant` and extracts `<= 12` raw skills per `<posting ref="Pn">`; marks omitted/failed refs unanalysed without crashing. |
| `compute_stats` | Python (`domain/analytics/`) | Joins batch results back to `Posting.id`s, computes `DemandStats`, `SalaryStats`, canonicalized once-per-posting `SkillCount`s, confidence tags, and capped `evidence` map (`<= 50` IDs/metric). |
| `report_stats` | Python (Phase 3 stub) | Sets `status="ok"` (or `"degraded"` if `failed_batches > 0`) and logs compact stats summary. Replaced in Phase 4. |
| `insufficient` | Python | Sets `status="insufficient_data"` when `< 5` prefilter-relevant postings remain after 2 broadenings. |
