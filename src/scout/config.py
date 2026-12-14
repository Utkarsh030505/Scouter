"""Central configuration loaded from environment variables and `.env`.

All model names, per-node thinking levels, API caps, and analytics thresholds
live here so no module hardcodes operational limits.
"""

from __future__ import annotations

from pathlib import Path
from typing import Literal

from pydantic import AliasChoices, Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

ThinkingLevel = Literal["minimal", "low", "medium", "high"]
JobsMode = Literal["live", "replay"]

COUNTRY_CURRENCY: dict[str, str] = {
    "at": "EUR",
    "au": "AUD",
    "be": "EUR",
    "br": "BRL",
    "ca": "CAD",
    "ch": "CHF",
    "de": "EUR",
    "es": "EUR",
    "fr": "EUR",
    "gb": "GBP",
    "in": "INR",
    "it": "EUR",
    "mx": "MXN",
    "nl": "EUR",
    "nz": "NZD",
    "pl": "PLN",
    "sg": "SGD",
    "us": "USD",
    "za": "ZAR",
}

DEFAULT_SALARY_PLAUSIBILITY_FLOORS: dict[str, float] = {
    # Annual local-currency floors chosen below typical full-time entry wages
    # to catch hourly/monthly figures (e.g. $45/hr or INR 25k/mo) without dropping valid salaries.
    "AUD": 25_000.0,  # ~AUD 13/hr full-time equivalent floor
    "BRL": 18_000.0,  # ~BRL 1,500/mo annual minimum-wage boundary
    "CAD": 22_000.0,  # ~CAD 11/hr full-time equivalent floor
    "CHF": 30_000.0,  # catches monthly CHF figures (<3k/mo)
    "EUR": 12_000.0,  # catches monthly EUR figures (<1k/mo) across EU markets
    "GBP": 14_000.0,  # catches day-rate/monthly leaks in UK postings
    "INR": 120_000.0,  # catches monthly INR figures (e.g. 25,000-80,000/mo)
    "MXN": 60_000.0,  # catches monthly MXN postings (<5k/mo)
    "NZD": 25_000.0,  # catches hourly/monthly NZD leaks
    "PLN": 36_000.0,  # catches monthly PLN salaries (<3k/mo)
    "SGD": 18_000.0,  # catches monthly SGD salaries (<1.5k/mo)
    "USD": 15_000.0,  # catches hourly rates ($15-$200/hr) and monthly stipends
    "ZAR": 80_000.0,  # catches monthly ZAR salaries (<7k/mo)
}


class Settings(BaseSettings):
    """Typed application settings populated from `.env` and environment variables."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # --- Gemini LLM ---
    gemini_api_key: SecretStr | None = Field(
        default=None,
        validation_alias=AliasChoices("GEMINI_API_KEY", "GOOGLE_API_KEY"),
    )
    gemini_model: str = "gemini-3.5-flash-lite"
    gemini_max_rpm: int = 12
    max_llm_calls_per_run: int = 20
    gemini_daily_warn_threshold: int = 400
    llm_timeout_seconds: float = 60.0

    # Explicit thinking level per LLM node (do not rely on model defaults)
    thinking_intake: ThinkingLevel = "medium"
    thinking_plan_search: ThinkingLevel = "medium"
    thinking_fetch_agent: ThinkingLevel = "medium"
    thinking_analyse_batch: ThinkingLevel = "medium"
    thinking_write_brief: ThinkingLevel = "medium"

    # --- Adzuna Jobs API ---
    adzuna_app_id: SecretStr | None = None
    adzuna_app_key: SecretStr | None = None
    adzuna_base_url: str = "https://api.adzuna.com/v1/api/jobs"
    adzuna_max_rpm: int = 20
    adzuna_timeout_seconds: float = 15.0
    # Reviewer-friendly repository defaults (unlimited lifetime cap, live mode, 2 retries).
    # Pending-activation accounts can override with the STRICT PROFILE in `.env.example`.
    max_api_calls_per_run: int = 12
    api_calls_per_attempt: str = "4,3,3"
    adzuna_call_cap: int = 0  # 0 = no lifetime cap; counter still records in .cache/
    adzuna_provider_retries: int = 2
    jobs_mode: JobsMode = "live"

    # --- Streamlit UI & Deployment Guards ---
    deployed: bool = False
    allow_public_access: bool = False
    allow_live_jobs: bool = False
    app_max_runs: int = 5
    app_max_total_runs: int = 0  # 0 = unlimited process-wide cap (resets on restart)
    app_run_cooldown_seconds: int = 20  # per-session pause between runs
    app_passcode: SecretStr | None = None

    # --- Storage ---
    cache_dir: Path = Path(".cache")

    # --- Graph & analytics thresholds ---
    review_plan: bool = False
    max_plan_review_rounds: int = 2
    max_clarify_rounds: int = 2
    max_questions: int = 3
    max_fetch_attempts: int = 2
    min_relevant_postings: int = 30
    min_postings_for_brief: int = 5
    default_target_postings: int = 150
    results_per_page: int = 50
    batch_size: int = 50
    max_analyse_postings: int = Field(
        default=300,
        validation_alias=AliasChoices("MAX_POSTINGS_ANALYSED", "MAX_ANALYSE_POSTINGS"),
    )
    analyse_max_concurrency: int = Field(
        default=3,
        validation_alias=AliasChoices("MAX_CONCURRENCY", "ANALYSE_MAX_CONCURRENCY"),
    )
    description_max_chars: int = 600
    confidence_low_below: int = 10
    confidence_high_min: int = 30
    lead_skill_min_postings: int = 3
    salary_consistency_max_spread: float = 0.5
    min_disclosed_salaries: int = 5
    salary_plausibility_floors: dict[str, float] = Field(
        default_factory=lambda: dict(DEFAULT_SALARY_PLAUSIBILITY_FLOORS)
    )

    @property
    def thinking_by_node(self) -> dict[str, ThinkingLevel]:
        """Return explicit thinking levels keyed by graph node name."""
        return {
            "intake": self.thinking_intake,
            "plan_search": self.thinking_plan_search,
            "fetch_agent": self.thinking_fetch_agent,
            "analyse_batch": self.thinking_analyse_batch,
            "write_brief": self.thinking_write_brief,
        }

    def call_allotment_for_attempt(self, attempt: int, api_calls_used: int = 0) -> int:
        """Return max tool calls permitted for the given fetch attempt within run budget."""
        parts = [
            int(part.strip())
            for part in self.api_calls_per_attempt.split(",")
            if part.strip().isdigit()
        ]
        if not parts:
            parts = [1]
        idx = max(0, min(attempt, len(parts) - 1))
        remaining_run_budget = max(0, self.max_api_calls_per_run - api_calls_used)
        return min(max(0, parts[idx]), remaining_run_budget)


def get_settings() -> Settings:
    """Create a fresh Settings instance from the current environment."""
    return Settings()
