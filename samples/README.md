# Recorded Sample Outputs

This folder stores two committed end-to-end sample outputs produced by Scouter. All posting URLs are sanitized (`?utm_source=` stripped), and raw `.cache/` responses are never committed to Git.

## Sample Comparison

| Directory | Input Request | Recording Mode | Status | Key Highlights |
| --- | --- | --- | --- | --- |
| [`run_clear/`](run_clear/) | `"Data Analyst, Bangalore"` | `--jobs-mode replay` (Phase 6 regeneration against cached live `in` data recorded `2026-12-13`, `0` live Adzuna calls) | `ok` | Zero clarifying questions; `131` unique / `67` relevant postings (`SQL=16`, `Python=10`, `Excel=4`, `Power BI=4`, `Hive=3`); `23` of `67` disclosed pay (`₹7.5 lakh` – `₹15 lakh`, median `₹9.5 lakh`, `Medium` confidence); top-2 share + pay-skew caveat included. |
| [`run_ambiguous/`](run_ambiguous/) | `"Engineer, Texas"` with `--answer "Software Engineer" --answer "Austin, Texas"` | Recorded **LIVE** once on `2026-12-13` at commit `6f72303` (`2` Adzuna calls: `6 -> 8 / 17`); deterministic `brief.md` template updated from `brief.json` (`0` live calls) | `ok` | Round-1 HITL pause in [`questions.md`](run_ambiguous/questions.md); `93` unique / `92` relevant Austin software postings; `76` predicted salaries excluded & `1` Tukey outlier dropped; `15` of `92` disclosed (`USD 150,000` – `USD 188,000`, median `USD 169,050` / displayed `USD 169,000`). |

> **Provenance note on `run_ambiguous/`:** Because `run_ambiguous/brief.json` came from a one-time live US capture at commit `6f72303`, it was **not** re-run through the LLM after commit `6f72303`. Later Phase 6 prompt and skill-alias changes (`"of the sampled postings"`, top-2 employer concentration, `"C/C++" -> "C++"`, and uncapped `recency` count) apply to fresh runs (`run_clear/`) and can change LLM prose wording; only the deterministic template additions in `run_ambiguous/brief.md` (`(based on 15 postings, Medium confidence)` and Pay Caveat) were re-rendered from `brief.json`.

## File Inventory & Sizes

- **`run_clear/`**
  - [`brief.md`](run_clear/brief.md) (`5,079` bytes) — client-facing Markdown brief (~1.5 pages)
  - [`brief.json`](run_clear/brief.json) (`29,911` bytes) — structured `MarketBrief` output + evidence ID map
  - [`evidence.md`](run_clear/evidence.md) (`9,150` bytes) — clickable posting citations with sanitized URLs
  - [`run_info.md`](run_clear/run_info.md) (`1,609` bytes) — provenance, command, and exact counts
- **`run_ambiguous/`**
  - [`brief.md`](run_ambiguous/brief.md) (`4,844` bytes) — client-facing Markdown brief (~1.5 pages)
  - [`brief.json`](run_ambiguous/brief.json) (`29,121` bytes) — structured `MarketBrief` output + evidence ID map (captured at commit `6f72303`)
  - [`evidence.md`](run_ambiguous/evidence.md) (`9,798` bytes) — clickable posting citations with sanitized URLs
  - [`questions.md`](run_ambiguous/questions.md) (`348` bytes) — exact clarifying Q&A exchanged during intake
  - [`run_info.md`](run_ambiguous/run_info.md) (`2,308` bytes) — live recording provenance (`8/17` cap), counts, and replay approximation caveat

## Reproducing Offline (0 Live Adzuna Calls)

```powershell
# Sample 1: clear India request (offline replay if local .cache/ exists)
.\.venv\Scripts\python.exe cli.py "Data Analyst, Bangalore" --jobs-mode replay --out outputs\repro_clear

# Sample 2: ambiguous US request with non-interactive --answer flags
.\.venv\Scripts\python.exe cli.py "Engineer, Texas" --jobs-mode replay --answer "Software Engineer" --answer "Austin, Texas" --out outputs\repro_ambiguous
```

> **Note:** Replay mode requires locally cached responses in `.cache/adzuna/` (git-ignored) and uses approximate country/page fallbacks when stochastic LLM search queries differ from cached exact parameters.
