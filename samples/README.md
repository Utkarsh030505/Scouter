# Recorded Sample Outputs

This folder stores two committed end-to-end sample outputs produced with Scouter's Phase 5 pipeline. All posting URLs are sanitized (`?utm_source=` stripped), and raw `.cache/` responses are never committed to Git.

## Sample Comparison

| Directory | Input Request | Recording Mode | Status | Key Highlights |
| --- | --- | --- | --- | --- |
| [`run_clear/`](run_clear/) | `"Data Analyst, Bangalore"` | `--jobs-mode replay` (replaying live `in` data recorded `2026-12-13`) | `ok` | Zero clarifying questions; `95` unique / `47` relevant postings (`SQL=5`, `Python=3`, `Thin evidence`); `5` of `47` disclosed pay (`₹11 lakh` – `₹17.75 lakh`, median `₹14.5 lakh`). |
| [`run_ambiguous/`](run_ambiguous/) | `"Engineer, Texas"` with `--answer "Software Engineer" --answer "Austin, Texas"` | Recorded **LIVE** once on `2026-12-13` (`2` Adzuna calls: `6 -> 8 / 17`); replay verified separately (`0` calls) | `ok` | Round-1 HITL pause in [`questions.md`](run_ambiguous/questions.md); `93` unique / `92` relevant Austin software postings; `76` predicted salaries excluded & `1` Tukey outlier dropped; `15` of `92` disclosed (`USD 150,000` – `USD 188,000`, median `USD 169,050` / displayed `USD 169,000`). |

## File Inventory & Sizes

- **`run_clear/`**
  - [`brief.md`](run_clear/brief.md) (`4,251` bytes) — client-facing Markdown brief (~1.5 pages)
  - [`brief.json`](run_clear/brief.json) (`22,976` bytes) — structured `MarketBrief` output + evidence ID map
  - [`evidence.md`](run_clear/evidence.md) (`7,001` bytes) — clickable posting citations with sanitized URLs
  - [`run_info.md`](run_clear/run_info.md) (`1,385` bytes) — provenance, command, and exact counts
- **`run_ambiguous/`**
  - [`brief.md`](run_ambiguous/brief.md) (`4,678` bytes) — client-facing Markdown brief (~1.5 pages)
  - [`brief.json`](run_ambiguous/brief.json) (`29,121` bytes) — structured `MarketBrief` output + evidence ID map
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
