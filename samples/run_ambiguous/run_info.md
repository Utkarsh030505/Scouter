# Sample Run Info — Ambiguous Request (`run_ambiguous`)

- **Request:** `"Engineer, Texas"`
- **Country / Currency:** United States (`us` / `USD`, annual)
- **Mode:** Recorded **LIVE** (`JOBS_MODE=live`) on `2026-12-13` (one-time capture; reproduce offline using `--jobs-mode replay`)
- **Non-interactive Answers Used:** `--answer "Software Engineer" --answer "Austin, Texas"`
- **Adzuna Calls Spent:** `2` live US calls (`live_calls_used: 6 -> 8` of `17` cap), saving:
  - `.cache/adzuna/us_p1_8f9807d6c9aa64f7.json` (`90,786` bytes)
  - `.cache/adzuna/us_p1_023041d2ef12f9f5.json` (`89,160` bytes)
- **Thinking Level:** `medium` across all LLM nodes (`calls=7`, `repair_retries=0`)

## Clarifications Recorded (Round 1)

1. `What specific engineering role are you looking for, such as Software Engineer, Mechanical Engineer, or DevOps Engineer?` -> `"Software Engineer"`
2. `Which city or metropolitan area in Texas would you prefer, such as Austin, Dallas, or Houston?` -> `"Austin, Texas"`

## Counts & Metrics (Live Run Output)

- **Pipeline Status:** `ok`
- **Postings:** `fetched=100`, `unique=93`, `analysed=93`, `relevant=92`, `unanalysed=0`, `failed_batches=0`, `fetch_attempts=0`
- **Adzuna Keyword Matches (upper bounds, not added):**
  - `Software Engineer`: `1,040`
  - `Software Developer`: `940`
- **Salary Stats (`USD`, annual):** `15` of `92` disclosed (`16%`), `predicted_excluded=76`, `outliers_dropped=1` (`below_floor=0, tukey_3x_iqr=1`), `P25=150,000`, `Median=169,050` (rendered `USD 169,000` in Markdown), `P75=188,000`
- **Outputs:** [brief.md](brief.md), [brief.json](brief.json), [evidence.md](evidence.md), [questions.md](questions.md) (all posting URLs stripped of tracking query strings; raw `.cache/` untouched)

## Replay Verification Note

Re-running `"Engineer, Texas"` afterward with `--jobs-mode replay --answer "Software Engineer" --answer "Austin, Texas"` spent `0` Adzuna calls (`8/17` unchanged) and completed cleanly (`fetched=100`, `unique=89`). Because LLM query selection across runs is stochastic (for example, choosing `Full Stack Engineer` in `Austin, TX`), replay lookups use approximate country/page cache fallbacks when an exact `(country, page, what, where, max_days_old)` hash misses. These sample artifacts were kept directly from the live Austin run.
