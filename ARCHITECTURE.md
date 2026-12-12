# Architecture

> **Status:** Phase 1 complete (skeleton `StateGraph`, `LLMGateway`, `JobsProvider`s, `interrupt()`/`Command(resume=...)` HITL loop, `runner.py`, and `cli.py`).

## Layering

Dependencies point strictly inward:

- `src/scout/domain/`: Pydantic v2 schemas (`HiringRequest`, `IntakeResult`, `QAPair`, `Posting`) — no I/O and no LangGraph imports.
- `src/scout/infra/`: Configuration (`config.py`), `LLMGateway`, and `JobsProvider` implementations (`AdzunaProvider`, `FixtureProvider`, `AdzunaDiskCache`, `AdzunaCallBudget`).
- `src/scout/agent/`: LangGraph `StateGraph` (`graph.py`), `ScoutState` (`state.py`), prompts (`prompts.py`), routing (`routing.py`), and nodes (`intake`, `clarify`, `plan_search` stub, `report_request` stub).
- `adapters` (`cli.py`, and `app.py` in Phase 6): Presentation only; delegates execution to `scout.runner`.

## Phase 1 Graph Diagram

```mermaid
flowchart TD
    START([START]) --> intake
    intake --> route_after_intake{route_after_intake}
    route_after_intake -- "needs_clarification & questions & rounds < 2" --> clarify["clarify (interrupt)"]
    clarify --> intake
    route_after_intake -- "clear or round limit reached" --> plan_search["plan_search (stub)"]
    plan_search --> report_request["report_request (stub)"]
    report_request --> END([END])
```

## State Schema (`ScoutState`)

| Field | Type / Reducer | Written By | Read By |
|---|---|---|---|
| `raw_request` | `str` | `runner.start_run` | `intake` |
| `request` | `HiringRequest` | `intake` | `plan_search`, `report_request` |
| `needs_clarification` | `bool` | `intake` | `route_after_intake` |
| `questions` | `list[str]` | `intake` | `clarify`, `runner`, `route_after_intake` |
| `qa_history` | `Annotated[list[QAPair], add]` | `clarify` | `intake`, CLI / run notes |
| `clarify_rounds` | `int` | `runner` (init), `clarify` (+1) | `intake`, `route_after_intake` |
| `assumptions` | `Annotated[list[str], add]` | `intake` | CLI / run notes |
| `status` | `Literal["ok", "degraded", "insufficient_data"]` | `report_request` | CLI / runner caller |
| `run_notes` | `Annotated[list[str], add]` | `intake`, `plan_search`, `report_request` | CLI / runner caller |

## Nodes

| Node | Type | Responsibility |
|---|---|---|
| `intake` | LLM (`structured(IntakeResult)`) | Parses `raw_request` + `qa_history` into `HiringRequest`; identifies blocking ambiguities (max 3 one-sentence questions); enforces round-limit assumption fallback if `clarify_rounds >= 2`. |
| `clarify` | `interrupt()`, no LLM | Zero side effects before `interrupt({"questions": ..., "round": n})`; on `Command(resume=...)`, appends `QAPair`s and increments `clarify_rounds`. |
| `plan_search` | Python (Phase 1 stub) | Logs resolved `HiringRequest` parameters until Phase 2 search planning is wired. |
| `report_request` | Python (Phase 1 stub terminal) | Sets `status="ok"` and appends completion note. |

## Routing Rules (`routing.py`)

- `route_after_intake(state, max_clarify_rounds=2)`:
  - Returns `"clarify"` if `needs_clarification` is true, `questions` is non-empty, and `clarify_rounds < max_clarify_rounds`.
  - Returns `"plan_search"` otherwise (when clear, or when `clarify_rounds` hits the cap).

## Data Flow & Dependency Injection

`GraphDeps(settings, llm_gateway, jobs_provider)` is passed explicitly into `build_graph(deps, checkpointer=MemorySaver())`. Callers (`cli.py`, tests) hold one compiled graph instance across pause/resume cycles and pass `config={"configurable": {"thread_id": <uuid>}}` via `scout.runner`.
