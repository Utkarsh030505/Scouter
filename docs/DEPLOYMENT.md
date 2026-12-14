# Deploying Talent Market Scout to Streamlit Community Cloud

This guide documents deploying `app.py` in **live mode** (real Gemini + Adzuna results on every search) on **Streamlit Community Cloud** (`https://share.streamlit.io`).

---

## 1. Platform & Python Version

- Streamlit Community Cloud supports actively maintained Python releases receiving security updates (with **Python 3.12** as the platform default and newer supported releases selectable via the deployment modal).
- Configuration files such as `runtime.txt` or `.python-version` are **not** used by Community Cloud; choose the Python version explicitly in **Advanced settings** before clicking **Deploy** (cannot be edited in place afterward without deleting and redeploying the app).
- Recommend selecting **Python 3.13** (or **3.14** where offered in your workspace dropdown), verified against `requirements.txt` (`pyproject.toml` sets `requires-python = ">=3.11"`).

---

## 2. Live Deployment Steps (`share.streamlit.io`)

1. Ensure [`requirements.txt`](../requirements.txt) is committed at the repository root (contains pinned runtime + Streamlit UI dependencies matching [`pyproject.toml`](../pyproject.toml), plus `-e .`).
2. Sign in to `https://share.streamlit.io` and click **Create app** -> **Yup, I have an app**.
3. Fill in the deployment fields:
   - **Repository:** `<your-github-owner>/Scouter`
   - **Branch:** `main` (release `v1.2.0`+, or the release branch you intend to serve)
   - **Main file path:** `app.py`
   - **App URL (optional):** choose a clean public subdomain (`https://<your-app-slug>.streamlit.app`)
4. Open **Advanced settings...** and configure:
   - **Python version:** select `3.13` (or `3.14` if listed)
   - **Secrets:** paste the complete secrets configuration from [`.streamlit/secrets.toml.example`](../.streamlit/secrets.toml.example) using **dedicated** API keys and a strong passcode (never commit `.streamlit/secrets.toml`; it is git-ignored).
5. Click **Save**, then **Deploy**.

> [!NOTE]
> **How `st.secrets` binds to `Settings`:** On startup, `app.py` calls [`bridge_streamlit_secrets`](../src/scout/ui_helpers.py) before initializing settings, copying top-level scalar keys from `st.secrets` into unset process environment variables so Pydantic `Settings` picks them up automatically.

---

## 3. Complete Secrets List

Copy from [`.streamlit/secrets.toml.example`](../.streamlit/secrets.toml.example) into **App settings -> Secrets**:

```toml
# Public live deployment settings
DEPLOYED = "true"
ALLOW_PUBLIC_ACCESS = "true"
ALLOW_LIVE_JOBS = "true"
JOBS_MODE = "live"
APP_PASSCODE = ""

# Usage & rate safeguards (process counters reset on app restart)
APP_MAX_RUNS = "5"
APP_MAX_TOTAL_RUNS = "25"
APP_RUN_COOLDOWN_SECONDS = "20"

# Required API credentials in deployed-live mode (use separate keys from local dev)
GEMINI_API_KEY = "replace-with-dedicated-gemini-api-key"
GEMINI_MODEL = "gemini-3.5-flash-lite"
GEMINI_MAX_RPM = "12"
MAX_LLM_CALLS_PER_RUN = "20"

ADZUNA_APP_ID = "replace-with-dedicated-adzuna-app-id"
ADZUNA_APP_KEY = "replace-with-dedicated-adzuna-app-key"
MAX_API_CALLS_PER_RUN = "12"
API_CALLS_PER_ATTEMPT = "4,3,3"
ADZUNA_CALL_CAP = "0"
ADZUNA_PROVIDER_RETRIES = "2"

# Optional B3 search-plan review pause
REVIEW_PLAN = "false"
```

| Setting | Purpose in Public Deployed Mode |
| --- | --- |
| `DEPLOYED = "true"` | Activates fail-closed deployment guards, cap/cooldown checks, and `Sample results` / demo recovery UX |
| `ALLOW_PUBLIC_ACCESS = "true"` | Opens the site publicly when `APP_PASSCODE` is empty (default `"false"` keeps refusing without a passcode so missing secrets never expose the app) |
| `APP_PASSCODE = ""` | Optional; if set non-empty later, passcode gating re-activates immediately even with `ALLOW_PUBLIC_ACCESS = "true"` |
| `APP_MAX_RUNS`, `APP_MAX_TOTAL_RUNS`, `APP_RUN_COOLDOWN_SECONDS` | Per-session run limit (`5`), process-wide total cap (`25`), and ~20s cooldown between per-session runs |

### Normal vs Strict Profile (Adzuna Quotas)

| Setting | Normal Profile (Active Key) | Strict Profile (Pending-Activation 25-Call Key) |
| --- | --- | --- |
| `MAX_API_CALLS_PER_RUN` | `"12"` | `"4"` |
| `API_CALLS_PER_ATTEMPT` | `"4,3,3"` | `"2,1,1"` |
| `ADZUNA_CALL_CAP` | `"0"` (uncapped; counter logs usage) | `"17"` (leaves reserve before hard 25 limit) |
| `ADZUNA_PROVIDER_RETRIES` | `"2"` | `"0"` |
| `APP_MAX_TOTAL_RUNS` | e.g. `"25"` (or `"0"` uncapped) | e.g. `"3"`–`"4"` |

---

## 4. Deployed-Mode Protections, Ephemeral Storage & Fallback UX

When `DEPLOYED = "true"` is configured:
- **Public access or fail-closed passcode gate (`ALLOW_PUBLIC_ACCESS`, `APP_PASSCODE`):** With default `ALLOW_PUBLIC_ACCESS = "false"`, missing `APP_PASSCODE` refuses to render the search form (`requires APP_PASSCODE`). Setting `ALLOW_PUBLIC_ACCESS = "true"` with empty `APP_PASSCODE` opens the site publicly with zero passcode barrier; setting any non-empty `APP_PASSCODE` keeps the constant-time passcode gate enforced.
- **Required credentials check:** When `DEPLOYED = "true"`, `ALLOW_LIVE_JOBS = "true"`, and `JOBS_MODE = "live"` are active, `app.py` requires all three of `GEMINI_API_KEY`, `ADZUNA_APP_ID`, and `ADZUNA_APP_KEY`. If any credential is missing, a neutral error appears (never printing key names, secret values, or file paths) alongside the pre-generated **Sample results** view, and runs stay blocked.
- **Process-wide, session, cooldown & input caps (`APP_MAX_RUNS`, `APP_MAX_TOTAL_RUNS`, `APP_RUN_COOLDOWN_SECONDS`):** Each browser session enforces `APP_MAX_RUNS` (default `5`), a ~20s pause (`APP_RUN_COOLDOWN_SECONDS = 20`) between searches, a 500-character input limit (`MAX_RAW_REQUEST_CHARS`), and a shared thread-safe `APP_MAX_TOTAL_RUNS` cap (`0` = unlimited). Once `APP_MAX_TOTAL_RUNS` is reached, the sidebar reads `0 / <cap>`, `"This demo has reached its usage limit"` appears, new searches stay disabled, and the **Sample results** view renders committed briefs with **0 API calls**.
- **Ephemeral filesystem & cap reset caveat:** Community Cloud containers start cleanly with **no `.cache/` directory** and use **ephemeral storage**. Both `AdzunaDiskCache` / `AdzunaCallBudget` and `_record_daily_call` degrade cleanly to in-memory tracking if `.cache/` is absent or unwritable (logging warnings without paths or secrets). **Caveat:** `APP_MAX_TOTAL_RUNS`, `MemorySaver` conversation threads, and `.cache/` reset back to zero whenever the app sleeps, restarts, or redeploys.
- **Replay safety default:** If `ALLOW_LIVE_JOBS` is omitted or `"false"`, `apply_deployed_mode_policy()` forces `JOBS_MODE = "replay"` and shows a replay banner so live keys cannot be spent unintentionally.
- **Adzuna failure UX, `"Sample results"` & `"Show demo data"` fallback:** When Adzuna returns a rate-limit/usage error (`429`, `402`, `403`, call cap reached) or all search calls fail, `app.py` shows `"Live job data is temporarily unavailable. Please try again later."` (distinct from `"no results"`, zero tracebacks/keys/paths) and renders the committed **Sample results** view (`samples/run_clear/brief.md` + `samples/run_ambiguous/brief.md`, labeled **`Pre-generated sample, not live`** with **0 API calls**) so visitors never hit a dead-end error screen. When total cap is not exhausted, an optional **`Show demo data`** secondary button can also re-run through committed [`FixtureProvider`](../src/scout/infra/jobs/fixture.py) fixtures labeled **`DEMO DATA, not live`**.
- **Log & error secret scrubbing:** `AdzunaProvider` disables `httpx`/`httpcore` INFO request logging and attaches a redacting log filter alongside `scrub_sensitive_text()` so keys, app IDs, `?app_key=` query strings, and local file paths never surface in UI messages or logs.

---

## 5. Waking a Sleeping App

- Public apps on Community Cloud go to sleep after ~7 days without traffic.
- Visitors opening a sleeping app URL see a `"This app has gone to sleep due to inactivity"` prompt with **"Yes, get this app back up!"**; clicking it restarts the container within ~30–60 seconds.
- Because [`MemorySaver`](../src/scout/agent/graph.py), [`ScoutUIResources.active_threads`](../src/scout/ui_helpers.py), [`ScoutUIResources.total_runs`](../src/scout/ui_helpers.py), and the client-side rate limiter live in process memory, sleeping/rebooting resets in-flight `?thread_id=` runs and `APP_MAX_TOTAL_RUNS` back to `0`.

---

## 6. Key Rotation

To rotate `GEMINI_API_KEY`, `ADZUNA_APP_ID` / `ADZUNA_APP_KEY`, or `APP_PASSCODE`:
1. Generate the new credential in Google AI Studio or Adzuna Developer Portal (keep a separate credential specifically for the deployed app so local revocations do not break the demo, and vice versa).
2. In `share.streamlit.io`, open **App menu (⋮) -> Settings -> Secrets**, replace the key or `APP_PASSCODE`, and click **Save**.
3. Open **App menu (⋮) -> Reboot app** so `@st.cache_resource` rebuilds [`ScoutUIResources`](../src/scout/ui_helpers.py) with updated environment variables.
4. Revoke the superseded key in the provider console once verified.

---

## 7. Taking the App Down

- **Temporary pause / emergency credential shutoff:** Open **App settings -> Secrets**, clear `GEMINI_API_KEY` and `ADZUNA_APP_KEY` (or rotate `APP_PASSCODE`), save, and **Reboot app**.
- **Permanent takedown:** In your Community Cloud workspace (`share.streamlit.io`), click **⋮ -> Delete app** to stop the container immediately and purge its runtime secrets store.
