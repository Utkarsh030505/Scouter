# Architecture

> **Status:** Phase 0 scaffold. Diagram, state fields, nodes, and routing tables will be populated starting in Phase 1.

## Layering

Dependencies point strictly inward:

- `src/scout/domain/`: Pydantic v2 schemas and deterministic analytics (no I/O, no LangGraph imports).
- `src/scout/infra/`: Configuration (`config.py`), `LLMGateway`, and `JobsProvider` implementations (`AdzunaProvider`, `FixtureProvider`, record/replay cache).
- `src/scout/agent/`: LangGraph `StateGraph`, `ScoutState`, prompts, `@tool search_jobs`, nodes, and pure routing functions.
- `adapters` (`cli.py`, `app.py`): Presentation only; delegates execution to `scout.runner`.

## Planned Graph (Phase 1+)

Details will be documented alongside the Phase 1 skeleton and updated each phase.
