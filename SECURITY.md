# Security & Data Handling

> **Status:** Phase 2 full security baseline covering secrets, untrusted job postings, tool-arg validation, key redaction, and quota/rate-limit controls.

## 1. Secrets Management

- API credentials (`GEMINI_API_KEY`, `ADZUNA_APP_ID`, `ADZUNA_APP_KEY`) live only in `.env` (git-ignored) and are held as Pydantic `SecretStr` values in `Settings`.
- `.env.example` contains placeholder values only.
- Keys are never hardcoded, logged, printed in CLI/smoke scripts, or stored in `tests/fixtures/`.
- Pre-commit secret check (`git grep` for Google key prefixes or `app_key` tokens) must return zero matches across tracked files.

## 2. Error-Message Key Redaction

- `httpx` HTTP exceptions can include the full request URL containing `app_id` and `app_key` query parameters.
- `AdzunaProvider._fetch_live` explicitly strips both secrets (replacing them with `<REDACTED>`) before raising `ProviderError`.
- `search_jobs` catches all provider errors and returns structured JSON error strings (`{"error": ..., "message": ...}`) without credentials.

## 3. Untrusted Job Posting Posture (Prompt Injection)

- Job titles, company names, locations, and descriptions from Adzuna are untrusted third-party inputs.
- **Sanitization on ingest (`map_adzuna_response`):** strips HTML tags (`<...>`), unescapes entities, removes ASCII control characters (`\x00-\x1f`, `\x7f`), collapses whitespace, and truncates descriptions to `description_max_chars` (`600`).
- **Context isolation (`content_and_artifact`):** `search_jobs` returns only a one-line count/dedupe summary to the tool-calling model (`content`), keeping full posting payloads in `ToolMessage.artifact` out of `fetch_agent` context.
- **Downstream analysis boundary (Phase 3+):** batch analysis passes postings inside explicit delimiters (`<posting ref="P7">...</posting>`) with zero tools bound and strict Pydantic structured schemas.
- **Logging:** INFO-level logs record call counts, country codes, page numbers, and posting counts—never secrets, full prompts, or full posting bodies.

## 4. Tool Argument Validation & Budget Enforcement

- `search_jobs` enforces strict bounds in Python regardless of what arguments the LLM emits:
  - `country` is coerced to `request.country_code` (any mismatch is overridden and logged in `run_notes`).
  - `results_per_page` is clamped to `1..50`; `page` is clamped to `>= 1`; `max_days_old` is clamped to `>= 1`.
  - Per-run budget (`MAX_API_CALLS_PER_RUN`) is enforced inside the tool, and `execute_tool_calls` drops any tool calls beyond the attempt's `API_CALLS_PER_ATTEMPT` allotment.

## 5. Call Counters, Cache Hygiene & Deployment Risks

- Persisted call counters (`.cache/llm_calls.json` daily counter warning at `400`, `.cache/adzuna_calls.json` lifetime pending-activation cap `17`) and recorded Adzuna responses (`.cache/adzuna/`) live under `.cache/` (git-ignored).
- `FixtureProvider` serves only small, hand-trimmed sample files under `tests/fixtures/` with tracking query parameters (`adref`, signed `redirect_url`s) removed.
- Dependencies are pinned in `pyproject.toml`.
- **Deployment risk:** Exposing the UI publicly without authentication would let anonymous users exhaust daily Gemini (500 RPD) and Adzuna quotas; deployment remains out of scope for v1 and would require a per-session run cap and shared passcode/auth gate.
