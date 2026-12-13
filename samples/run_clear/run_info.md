# Sample Run Info — Clear Request (`run_clear`)

- **Request:** `"Data Analyst, Bangalore"`
- **Country / Currency:** India (`in` / `INR`, annual)
- **Mode:** `--jobs-mode replay` (`0` live Adzuna calls; replayed against live India postings recorded on `2026-12-13`)
- **Command:**
  ```powershell
  .\.venv\Scripts\python.exe cli.py "Data Analyst, Bangalore" --jobs-mode replay --out samples\run_clear
  ```
- **Thinking Level:** `medium` across all LLM nodes (`calls=6`, `repair_retries=0`)

## Counts & Metrics

- **Pipeline Status:** `ok`
- **Clarifications Needed:** `0` (`needs_clarification=False`, proceeded directly to `plan_search`)
- **Postings:** `fetched=100`, `unique=95`, `analysed=95`, `relevant=47`, `unanalysed=0`, `failed_batches=0`, `fetch_attempts=0`
- **Adzuna Keyword Matches (upper bounds, not added):**
  - `Data Analyst`: `213`
  - `Business Data Analyst`: `506`
- **Salary Stats (`INR`, annual):** `5` of `47` disclosed (`11%`), `predicted_excluded=0`, `outliers_dropped=0`, `P25=1,100,000`, `Median=1,450,000`, `P75=1,775,000`
- **Top Skills (`>= 2` postings):** `SQL` (`5 of 47`), `Python` (`3 of 47`), `Power BI` (`2 of 47`), `Power Query` (`2 of 47`), plus `9` single-mention skills
- **Outputs:** [brief.md](brief.md), [brief.json](brief.json), [evidence.md](evidence.md) (all posting URLs stripped of tracking query strings; raw `.cache/` untouched)
