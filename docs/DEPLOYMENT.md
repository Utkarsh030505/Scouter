# Deploying Talent Market Scout to Streamlit Community Cloud

This guide documents deploying `app.py` on **Streamlit Community Cloud** (`https://share.streamlit.io`).

---

## 1. Platform & Python Version

- Streamlit Community Cloud supports actively maintained Python releases receiving security updates (with **Python 3.12** as the platform default and newer supported releases selectable via the deployment modal).
- Configuration files such as `runtime.txt` or `.python-version` are **not** used by Community Cloud; choose the Python version explicitly in **Advanced settings** before clicking **Deploy** (cannot be edited in place afterward without deleting and redeploying the app).
- Recommend selecting **Python 3.13** (or **3.14** where offered in your workspace dropdown), verified against `requirements.txt` (`pyproject.toml` sets `requires-python = ">=3.11"`).

---

## 2. Deployment Steps (`share.streamlit.io`)

1. Ensure [`requirements.txt`](../requirements.txt) is committed at the repository root (contains pinned runtime + Streamlit UI dependencies matching [`pyproject.toml`](../pyproject.toml), plus `-e .`).
2. Sign in to `https://share.streamlit.io` and click **Create app** -> **Yup, I have an app**.
3. Fill in the deployment fields:
   - **Repository:** `<your-github-owner>/Scouter`
   - **Branch:** `main` (or the release branch you intend to serve)
   - **Main file path:** `app.py`
   - **App URL (optional):** choose a clean public subdomain (`https://<your-app-slug>.streamlit.app`)
4. Open **Advanced settings...** and configure:
   - **Python version:** select `3.13` (or `3.14` if listed)
   - **Secrets:** paste the contents of [`.streamlit/secrets.toml.example`](../.streamlit/secrets.toml.example) with your real secrets filled in (do **not** commit `.streamlit/secrets.toml`; it is git-ignored):

     ```toml
     DEPLOYED = "true"
     APP_PASSCODE = "choose-a-strong-passcode"
     APP_MAX_RUNS = "5"
     JOBS_MODE = "replay"
     ALLOW_LIVE_JOBS = "false"
     GEMINI_API_KEY = "your-gemini-api-key"
     GEMINI_MODEL = "gemini-3.5-flash-lite"
     ADZUNA_APP_ID = ""
     ADZUNA_APP_KEY = ""
     REVIEW_PLAN = "false"
     ```

5. Click **Save**, then **Deploy**.

> [!NOTE]
> **How `st.secrets` binds to `Settings`:** On startup, `app.py` calls [`bridge_streamlit_secrets`](../src/scout/ui_helpers.py) before initializing settings, copying top-level scalar keys from `st.secrets` into unset process environment variables so Pydantic `Settings` picks them up automatically.

---

## 3. How Deployed Mode Protects Quotas & Replay Cache Caveat

When `DEPLOYED = "true"` is active:
- **Passcode gate required:** `app.py` refuses to render the search form or run analysis unless `APP_PASSCODE` is non-empty in secrets and verified in the sidebar (`hmac.compare_digest`). No thread state or brief is rendered before authentication.
- **Replay forced by default:** Even if `JOBS_MODE = "live"` is configured, `app.py` and `build_ui_resources()` force `jobs_mode = "replay"` (and display a visible replay-mode banner) unless `ALLOW_LIVE_JOBS = "true"` is explicitly set in secrets.
- **No leaked paths, keys, or tracebacks:** `format_friendly_error()` scrubs secret values, URL query strings, and local Windows/POSIX file paths, and replaces missing-credential exceptions (`GEMINI_API_KEY`, `ADZUNA_*`) with neutral messages.

> [!IMPORTANT]
> **Fresh-container replay caveat:** `.cache/` is git-ignored. On a brand-new Community Cloud container in forced `replay` mode (`ALLOW_LIVE_JOBS = "false"`), no `.cache/adzuna/*.json` files exist on disk yet, so search calls will report cleanly that cached postings are unavailable unless you set `ALLOW_LIVE_JOBS = "true"` + `JOBS_MODE = "live"` with `ADZUNA_APP_ID`/`ADZUNA_APP_KEY` (and recommended `MAX_API_CALLS_PER_RUN`, `ADZUNA_CALL_CAP`).

---

## 4. Waking a Sleeping App

- Public apps on Community Cloud go to sleep after ~7 days without traffic.
- Visitors opening a sleeping app URL see a `"This app has gone to sleep due to inactivity"` prompt with **"Yes, get this app back up!"**; clicking it restarts the container within ~30–60 seconds.
- Because [`MemorySaver`](../src/scout/agent/graph.py), [`ScoutUIResources.active_threads`](../src/scout/ui_helpers.py), and the client-side rate limiter live in process memory, sleeping/rebooting resets in-flight or paused `?thread_id=` runs back to idle cleanly.

---

## 5. Quota Policy

- **Access & session cap:** Require `APP_PASSCODE` whenever `DEPLOYED = "true"`, keep `APP_MAX_RUNS = 5` (or lower, e.g. `2`–`3` for wide demos).
- **Adzuna:** Keep `ALLOW_LIVE_JOBS = "false"` (`JOBS_MODE = "replay"`) for public demos. If enabling live queries (`ALLOW_LIVE_JOBS = "true"`), pair with strict per-run limits (`MAX_API_CALLS_PER_RUN = "4"`, `API_CALLS_PER_ATTEMPT = "2,1,1"`) or an explicit `ADZUNA_CALL_CAP`.
- **Gemini:** Client-side `GEMINI_MAX_RPM = "12"` paces batches (~5s between calls), `MAX_LLM_CALLS_PER_RUN = "20"` caps per-run calls, and `.cache/llm_calls.json` logs a warning at `GEMINI_DAILY_WARN_THRESHOLD = 400`.

---

## 6. Key Rotation

To rotate `GEMINI_API_KEY`, `ADZUNA_APP_ID` / `ADZUNA_APP_KEY`, or `APP_PASSCODE`:
1. Generate the new credential in Google AI Studio or Adzuna Developer Portal (keep the old key active briefly if avoiding downtime, or delete immediately for suspected compromise).
2. In `share.streamlit.io`, open **App menu (⋮) -> Settings -> Secrets**, replace the key or `APP_PASSCODE`, and click **Save**.
3. Open **App menu (⋮) -> Reboot app** so `@st.cache_resource` rebuilds [`ScoutUIResources`](../src/scout/ui_helpers.py) with the updated environment variables.
4. Revoke the superseded key in the provider console once verified.

---

## 7. Taking the App Down

- **Temporary pause / emergency credential shutoff:** Open **App settings -> Secrets**, clear `GEMINI_API_KEY` / `ADZUNA_APP_KEY` (or change `APP_PASSCODE`), save, and **Reboot app** (or remove the app from Community Cloud).
- **Permanent takedown:** In your Community Cloud workspace (`share.streamlit.io`), click **⋮ -> Delete app** to stop the container immediately and purge its runtime secrets store.
