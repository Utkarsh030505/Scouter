# Interview Notes — Stretch Features B1 & B3

Concise walkthrough of the two optional stretch capabilities added on `feature/b1-b3`:
- **B1:** End-to-end clarifying pause, browser-reload recovery, and resume in the Streamlit web UI.
- **B3:** Opt-in second HITL pause (`review_plan`) to approve, edit, or cancel the generated search plan before any job-search API call runs.

---

## B1 — Web UI Clarifying Pause & Checkpointer Truth

### Code Locations
- **Interrupt tag & backward-compatible normalization:** `clarify` emits `{"kind": "clarify", "questions": ..., "round": ...}` (`src/scout/agent/nodes/clarify.py`), normalized by [`parse_interrupt_payload`](../src/scout/runner.py) (missing `kind` defaults to `"clarify"`).
- **Checkpointer-derived state:** [`ThreadInspection`](../src/scout/runner.py) and [`inspect_thread`](../src/scout/runner.py) derive `phase` (`idle`, `awaiting_clarification`, `awaiting_plan_review`, `running`, `done`, `error`) directly from `graph.get_state(config)` (`snapshot.next`, `snapshot.interrupts`, `task.interrupts`, `task.error`, `snapshot.values`).
- **Dispatcher registries & UI/CLI adapters:** `UI_INTERRUPT_HANDLERS` + `dispatch_ui_interrupt` in [`app.py`](../app.py); `CLI_INTERRUPT_HANDLERS` in [`cli.py`](../cli.py).
- **Browser refresh & process-level lock:** `_sync_thread_id` + `normalize_thread_id_param` (`st.query_params["thread_id"]`), process-level `active_threads` + `acquire_thread_flight` / `release_thread_flight` / `is_thread_in_flight` on `ScoutUIResources` (`src/scout/ui_helpers.py`), friendly error mapping (`format_friendly_error`), and round-cap visibility (`extract_clarify_round_cap_note`).
- **Test seam:** `set_ui_resource_factory`, `get_ui_resource_factory` (`src/scout/ui_helpers.py`), `main(resource_factory=...)`, and `clear_ui_cache()` calling `st.cache_resource.clear()` (`app.py`).

### Tests (`tests/unit/test_app_hitl.py`)
- Unit & seam tests:
  - `test_parse_interrupt_payload_backward_compatibility`
  - `test_inspect_thread_derives_all_phases_from_checkpointer`
  - `test_ui_helpers_thread_id_round_cap_and_friendly_error`
  - `test_interrupt_registries_dispatch_by_kind`
  - `test_process_level_thread_flight_lock_and_refresh_during_resume`
- End-to-end offline Streamlit `AppTest` (`AppTest.from_file("app.py")`):
  - `test_apptest_clear_request_completes_without_interrupt`
  - `test_apptest_clarify_pause_resume_full_brief`
  - `test_apptest_vague_answers_hit_round_cap_and_show_note`
  - `test_apptest_rerun_after_submit_does_not_reinvoke_graph`
  - `test_apptest_browser_refresh_with_thread_id_recovers_clarify_form`
  - `test_apptest_error_path_renders_friendly_message`
  - `test_apptest_passcode_max_runs_and_double_submit_guard`

### Key Decisions
1. Derive UI screens from `MemorySaver` (`get_state`) rather than `st.session_state` result caches (`T-52`), paired with `?thread_id=` in `st.query_params` (`T-54`) so tab refreshes recover cleanly without losing paused state.
2. Dispatch pauses through small `kind`-keyed registries (`T-53`) so adding `plan_review` requires zero edits to the clarify form or CLI clarify loop.
3. Combine `session_state["is_running"]` with a process-level `threading.Lock` + `active_threads` set on cached `ScoutUIResources` (`T-56`) so refreshing mid-resume never triggers a second graph execution.

### Trade-offs & Limitations
- `MemorySaver` and `active_threads` are in-process only; process restarts clear active threads (`idle` fallback on reload), and multi-worker deployments would require an external checkpointer + distributed lock (`T-54`, `T-56`).

---

## B3 — Opt-In Search-Plan Review (`review_plan`)

### Code Locations
- **Configuration & opt-in state propagation:** `review_plan: bool = False` & `max_plan_review_rounds: int = 2` in [`src/scout/config.py`](../src/scout/config.py) (`REVIEW_PLAN=false` in [`.env.example`](../.env.example)), CLI flags `--review-plan` / `--approve-plan` (`cli.py`), UI checkbox `"Review search plan before fetching"` (`app.py`), copied into state cleanly inside [`intake`](../src/scout/agent/nodes/intake.py).
- **Schemas, state & serializer allowlist:** `PlanEdit` and `PlanDecision` in [`src/scout/domain/schemas.py`](../src/scout/domain/schemas.py); `ScoutState` fields (`review_plan`, `plan_decision`, `plan_review_rounds`, `plan_review_error`, `plan_edits_note`, `status="cancelled"`) in [`src/scout/agent/state.py`](../src/scout/agent/state.py); allowlist entries in `make_checkpointer()` ([`src/scout/agent/graph.py`](../src/scout/agent/graph.py)).
- **Node & routing:** `make_review_plan_node`, `estimate_plan_calls`, `validate_and_apply_plan_edit` in [`src/scout/agent/nodes/review_plan.py`](../src/scout/agent/nodes/review_plan.py) (`interrupt(...)` strictly Statement 1); conditional routers `route_after_plan` and `route_after_plan_review` in [`src/scout/agent/routing.py`](../src/scout/agent/routing.py); prompt isolation (`<search_terms>` / `<search_where>` in `HumanMessage`) in [`src/scout/agent/prompts.py`](../src/scout/agent/prompts.py).
- **UI & CLI plan review renderers:** `_render_plan_review_interrupt` + `summarize_plan_changes` + `build_plan_decision_from_inputs` (`app.py`, `src/scout/ui_helpers.py`), `_prompt_plan_review_interrupt` (`cli.py`).

### Tests (`tests/graph/test_phase_b3_plan_review.py` & `tests/unit/test_app_hitl.py`)
- `test_checkpoint_serializer_roundtrip_b3_types` — `JsonPlusSerializer` allowlist round-trip for `PlanEdit`, `PlanDecision`, and `plan_review` payloads.
- `test_review_plan_first_statement_is_interrupt_and_no_side_effects_before` — AST + runtime spy verifying Statement 1 `interrupt()` and idempotency on resume.
- `test_review_plan_disabled_behaves_identically_to_v1` — default off path unchanged.
- `test_fetch_agent_prompt_isolates_user_edited_fields_from_system_prompt` — prompt injection / untrusted search-term isolation.
- `test_review_plan_approve_and_edit_update_fetch_args_without_duplicate_notes` — approve + edit propagation to tool args, single edit entry in `run_notes` and `brief.run_notes.assumptions`, read-only `what_or` / `distance` preservation.
- `test_review_plan_cancel_ends_cleanly_with_zero_fetch_calls_and_no_brief` — `status="cancelled"`, zero fetch calls, no brief.
- `test_review_plan_invalid_edit_untrusted_text_and_malformed_loop_cap` — router-loop re-pause + 2-round fallback.
- `test_review_plan_over_cap_edit_clamped_with_visible_note` — `target_postings` clamped to `attempt_cap * results_per_page` with note.
- `test_both_clarify_and_plan_review_pauses_on_same_thread` — end-to-end two-pause flow (`clarify` -> `plan_review` -> brief).
- `test_broadening_retries_do_not_trigger_second_plan_review` — broadening bypasses `review_plan`.
- `test_cli_review_plan_approve_flag_edit_and_cancel` — CLI `--review-plan`, `--approve-plan`, interactive edit, and cancel.
- `test_apptest_plan_review_form_edit_invalid_approve_and_cancel` — Streamlit `AppTest` live diff, invalid re-pause, edit approval, and cancel.

### Key Decisions
1. Opt-in `REVIEW_PLAN=false` copied into state at `intake` (`T-57`) preserves `v1.0.0` defaults and deterministic tests.
2. Re-prompting invalid edits via `route_after_plan_review` (`T-59`) keeps `review_plan` strictly one Statement-1 `interrupt()` per execution.
3. Initial plan only (`T-58`): broadening runs automatically within capped attempt budgets, and over-cap `target_postings` are clamped down rather than rejected (`T-60`).

### Trade-offs & Limitations
- Only `title_variants`, `location_query`, `max_days_old`, and `target_postings` are editable (`what_or` and `distance` remain read-only so initial search-plan editing stays aligned with standard Adzuna parameters and predictable query structure).
- Manual replay demos editing only `target_postings` keep exact cache keys untouched because `request_params_hash` hashes `country`, `what`, `where`, `page`, `results_per_page`, `max_days_old`, `what_or`, and `distance` — changing `what`, `where`, or `max_days_old` in `replay` mode falls back to approximate matching or cached-page errors if no exact cache entry exists.
