# Sample Run Info — Clear Request (`run_clear`)

- **Request:** `"Data Analyst, Bangalore"`
- **Country / Currency:** India (`in` / `INR`, annual)
- **Mode:** `--jobs-mode replay` (`0` live Adzuna calls; replayed against live India postings cached on `2026-12-13`, using approximate fallback for additional `in` pages)
- **Command:**
  ```powershell
  .\.venv\Scripts\python.exe cli.py "Data Analyst, Bangalore" --jobs-mode replay --out samples\run_clear
  ```
- **Thinking Level:** `medium` across all LLM nodes (`calls=7`, `repair_retries=0`)

## Counts & Metrics

- **Pipeline Status:** `ok`
- **Clarifications Needed:** `0` (`needs_clarification=False`, proceeded directly to `plan_search`)
- **Postings:** `fetched=150`, `unique=131`, `analysed=131`, `relevant=67`, `unanalysed=0`, `failed_batches=0`, `fetch_attempts=0` (`1` uncached page-2 query errored gracefully in replay)
- **Adzuna Keyword Matches (upper bounds, not added):**
  - `Data Analyst`: `213`
  - `Business Intelligence Analyst`: `506`
  - `Data Analytics Specialist`: `635`
- **Salary Stats (`INR`, annual):** `23` of `67` disclosed (`34%`), `predicted_excluded=0`, `outliers_dropped=0`, `P25=750,000`, `Median=950,000`, `P75=1,500,000` (`Medium` confidence)
- **Top Skills (`>= 3` Lead Skills):** `SQL` (`16 of 67`), `Python` (`10 of 67`), `Excel` (`4 of 67`), `Power BI` (`4 of 67`), `Hive` (`3 of 67`), plus `8` two-posting skills and `20` single-mention skills
- **Outputs:** [brief.md](brief.md), [brief.json](brief.json), [evidence.md](evidence.md) (all posting URLs stripped of tracking query strings; raw `.cache/` untouched)
