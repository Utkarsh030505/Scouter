# Security & Data Handling

> **Status:** Phase 0 baseline; expanded as external inputs and providers are implemented.

## Secrets Handling

- API keys (`GEMINI_API_KEY`, `ADZUNA_APP_ID`, `ADZUNA_APP_KEY`) live only in `.env` (git-ignored) and are never hardcoded, logged, printed, or stored in test fixtures.
- `.env.example` contains placeholder values only.
- Before committing, scan tracked files for Google API key prefixes or Adzuna credentials and confirm zero matches.

## Untrusted Data & Logging Posture

- Job posting titles and descriptions from external APIs are treated as untrusted data (prompt-injection risk), cleaned/truncated in the provider layer, and analysed without tools under strict Pydantic schemas.
- Error messages containing request URLs must redact `app_id` and `app_key` query parameters.
- Local API caches and call counters live in `.cache/` (git-ignored).
