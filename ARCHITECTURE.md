# Architecture

> **Status:** Phase 5 complete (HITL intake with 500-char sanitization & unsupported-country routing, fetch/broadening loop, `Send` parallel batch analysis at `medium` thinking, deterministic analytics + display formatting, client-ready `brief.md` + `evidence.md`, Section 16 edge-case hardening, and recorded sample runs).

## Layering

Dependencies point strictly inward:

- `src/scout/domain/`: Pydantic v2 schemas (`HiringRequest`, `IntakeResult`, `QAPair`, `SearchPlan`, `Posting`, `PostingAnalysis`, `BatchAnalysis`, `MarketStats`, `BriefDraft`, `InsightDraft`, `MarketBrief`, `Insight`, `SalaryBand`, `Recommendations`, `HiringOutlook`, `RunNotes`, `EvidencePosting`, `TitleCount`) and pure deterministic analytics (`domain/formatting.py`, `domain/analytics/`: `demand.py`, `salary.py`, `skills.py`, `confidence.py`, `skill_aliases.json`) — zero I/O and zero LangGraph imports.
- `src/scout/infra/`: Configuration (`config.py`), `LLMGateway` (`structured`, `tool_call`), and `JobsProvider` implementations (`AdzunaProvider`, `FixtureProvider`, `AdzunaDiskCache`, `AdzunaCallBudget`).
- `src/scout/agent/`: LangGraph `StateGraph` (`graph.py`), `ScoutState` + `merge_dedupe` + `merge_dicts` (`state.py`), prompts (`prompts.py`), `@tool search_jobs` (`tools.py`), pure routing (`routing.py`), and node modules (`nodes/`).
- `src/scout/render.py` & `src/scout/runner.py`: Deterministic Markdown renderers (`brief.md`, `evidence.md`) and thread/output orchestration (`brief.json`, `brief.md`, `evidence.md`, `questions.md`).
- Adapters (`cli.py`, and `app.py` in Phase 6): Presentation only; delegates execution to `scout.runner`.

## Final Graph Diagram

```mermaid
flowchart TD
    START([START]) --> intake
    intake --> route_after_intake{route_after_intake}
    route_after_intake -- "needs_clarification & questions & rounds < 2" --> clarify["clarify (interrupt)"]
    clarify --> intake
    route_after_intake -- "explicitly unsupported country" --> insufficient
    route_after_intake -- "clear or round limit reached" --> plan_search
    plan_search --> fetch_agent["fetch_agent (bound search_jobs tool)"]
    fetch_agent --> execute_tool_calls
    execute_tool_calls --> assess
    assess --> route_after_assess{route_after_assess}
    route_after_assess -- "relevant < 30 & attempts < 2" --> broaden
    broaden --> fetch_agent
    route_after_assess -- "relevant >= 30, or attempts == 2 & relevant >= 5" --> plan_batches
    route_after_assess -- "attempts == 2 & relevant < 5" --> insufficient
    plan_batches -- "Send x N batches (max_concurrency=3)" --> analyse_batch["analyse_batch (Send worker, thinking=medium)"]
    plan_batches -- "0 batches" --> compute_stats
    analyse_batch -- "fan-in via add" --> compute_stats
    compute_stats --> write_brief["write_brief (BriefDraft + Python assembly + fallback)"]
    write_brief --> END([END])
    insufficient --> END
```

## State Schema (`ScoutState`)

| Field | Type / Reducer | Written By | Read By |
|---|---|---|---|
| `raw_request` | `str` | `runner.start_run` | `intake`, `insufficient` |
| `request` | `HiringRequest` | `intake` | `plan_search`, `fetch_agent`, `execute_tool_calls`, `broaden`, `assess`, `compute_stats`, `write_brief`, `insufficient` |
| `needs_clarification` | `bool` | `intake` | `route_after_intake` |
| `questions` | `list[str]` | `intake` | `clarify`, `runner`, `route_after_intake` |
| `qa_history` | `Annotated[list[QAPair], add]` | `clarify` | `intake`, `write_brief`, `insufficient`, `runner.write_brief_outputs` |
| `clarify_rounds` | `int` | `runner` (init), `clarify` (+1) | `intake`, `route_after_intake` |
| `assumptions` | `Annotated[list[str], add]` | `intake`, `compute_stats` | `write_brief`, `insufficient`, CLI / run notes |
| `plan` | `SearchPlan` | `plan_search`, `broaden` | `fetch_agent`, `execute_tool_calls`, `assess`, `broaden` |
| `fetch_ai_message` | `AIMessage` | `fetch_agent` | `execute_tool_calls` |
| `postings` | `Annotated[list[Posting], merge_dedupe]` | `execute_tool_calls` | `assess`, `fetch_agent`, `plan_batches`, `compute_stats`, `write_brief`, `insufficient` |
| `raw_fetched_count` | `Annotated[int, add]` | `execute_tool_calls` | `write_brief`, `insufficient` |
| `relevant_prefilter_count` | `int` | `assess` | `route_after_assess`, `plan_batches`, `insufficient` |
| `fetch_attempts` | `int` | `runner` (init 0), `broaden` (+1) | `fetch_agent`, `execute_tool_calls`, `route_after_assess`, `plan_batches`, `write_brief`, `insufficient` |
| `api_calls_used` | `int` | `runner` (init 0), `execute_tool_calls` | `fetch_agent`, `execute_tool_calls` |
| `fetch_errors` | `Annotated[list[str], add]` | `execute_tool_calls` | `write_brief`, `insufficient` |
| `executed_queries` | `Annotated[list[str], add]` | `execute_tool_calls` | `fetch_agent` |
| `total_matches_by_query` | `Annotated[dict[str, int], merge_dicts]` | `execute_tool_calls` | `compute_stats`, `insufficient` |
| `batches` | `list[list[Posting]]` | `plan_batches` | `route_batches`, `compute_stats` |
| `batch_results` | `Annotated[list[BatchAnalysis], add]` | `analyse_batch` (fan-in) | `compute_stats` |
| `stats` | `MarketStats` | `compute_stats` | `write_brief` |
| `brief` | `MarketBrief` | `write_brief`, `insufficient` | `runner.write_brief_outputs`, CLI |
| `brief_markdown` | `str` | `write_brief`, `insufficient` | `runner.write_brief_outputs`, CLI |
| `status` | `Literal["ok", "degraded", "insufficient_data"]` | `write_brief`, `insufficient` | CLI / runner caller |
| `run_notes` | `Annotated[list[str], add]` | nodes (`intake`..`write_brief` / `insufficient`) | `write_brief`, `insufficient`, CLI |

## Nodes & Routing

| Node | Type | Responsibility |
|---|---|---|
| `intake` | LLM (`structured(IntakeResult)`) | Strips control chars, truncates >500 chars with a run note, wraps input in `<user_request>` delimiters, routes unresolved locations through `clarify`, flags explicitly unsupported ISO countries directly to `insufficient`, and enforces round-cap assumptions. |
| `clarify` | `interrupt()`, no LLM | Zero side effects before `interrupt()`; records `QAPair`s and increments `clarify_rounds` on resume. |
| `plan_search` | LLM (`structured(SearchPlan)`) | Generates `<= 4` title variants, `location_query`, `max_days_old`, `target_postings`. |
| `fetch_agent` | LLM (`tool_call([search_jobs])`) | Single tool-calling turn bounded by `API_CALLS_PER_ATTEMPT`; deterministic fallback on empty tool calls. |
| `execute_tool_calls` | Python | Enforces attempt allotment, invokes `search_jobs` (`content_and_artifact`), merges postings via `merge_dedupe` and match totals via `total_matches_by_query`. |
| `assess` | Python | Counts title-token overlap (`relevant_prefilter_count`). |
| `broaden` | Python | 2-rung broadening ladder (days/variants, then strip seniority/`what_or`/location+distance). |
| `plan_batches` | Python | Sorts newest first, caps at `MAX_POSTINGS_ANALYSED=300`, chunks into `BATCH_SIZE=50` batches, and adds a `"Directional only"` note if proceeding after 2 broadenings with `< 30` postings. |
| `analyse_batch` | LLM (`Send` worker, `thinking=medium`) | Classifies `relevant` (requiring core work on adjacent titles) and extracts `<= 12` concrete tools/skills per `<posting ref="Pn">`; marks omitted/failed refs unanalysed without crashing. |
| `compute_stats` | Python (`domain/analytics/`) | Joins batch results back to `Posting.id`s, computes `DemandStats` (original top-employer spellings, `distinct_employers`, `top_titles`, `total_matches_by_query`), `SalaryStats`, repeated skills (`>= 2`) + `singleton_skills_count` + raw unknown casing, per-metric `postings_behind` + confidence tags, and metric-matched `evidence` IDs (`<= 50`/metric). |
| `write_brief` | LLM (`structured(BriefDraft)`) + Python | Sends float-free display stats JSON (dropping tautological 30d share when window <= 30d) + rubric (zero raw postings), repairs invalid `metric_key`/`suggested_title`/`skills_named`/raw floats/pasted match caveats/one-signal `outlook_reason`, sets `skills_top` `postings_behind = min(named skill counts)` + `evidence["skills_top"]` + `lead_skills` (`>= LEAD_SKILL_MIN_POSTINGS`), deterministically caps source-total insights at `Medium`, runs grounding warnings, sanitizes evidence URLs, falls back deterministically on failure/budget errors, and renders `brief_markdown` with Adzuna attribution footer. |
| `insufficient` | Python (no LLM) | No-LLM terminal node distinguishing explicitly unsupported countries (lists supported countries), `"Data source unavailable"` (`unique == 0` with `fetch_errors`), and `"No sufficient results found"` (`< 5` relevant), outputting `status="insufficient_data"` Markdown + JSON. |
