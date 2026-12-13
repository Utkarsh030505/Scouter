"""Phase 0 smoke test for the Gemini LLM via langchain-google-genai.

Confirms model ID, API key loading from `.env`, the verified `thinking_level`
parameter name, and updates the local daily call counter without printing secrets.
"""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path

from langchain_core.messages import HumanMessage
from langchain_google_genai import ChatGoogleGenerativeAI

from scout.config import get_settings


def _increment_daily_llm_counter(cache_dir: Path, warn_at: int) -> int:
    """Track daily Gemini calls in `.cache/llm_calls.json` to protect the 500 RPD quota."""
    cache_dir.mkdir(parents=True, exist_ok=True)
    counter_path = cache_dir / "llm_calls.json"
    today = date.today().isoformat()
    data = {"date": today, "count": 0}
    if counter_path.exists():
        loaded = json.loads(counter_path.read_text(encoding="utf-8"))
        if loaded.get("date") == today:
            data["count"] = int(loaded.get("count", 0))
    data["count"] += 1
    counter_path.write_text(json.dumps(data, indent=2), encoding="utf-8")
    if data["count"] >= warn_at:
        print(f"WARNING: daily Gemini calls reached {data['count']} (warn threshold {warn_at}).")
    return data["count"]


def main() -> None:
    settings = get_settings()
    if settings.gemini_api_key is None or not settings.gemini_api_key.get_secret_value():
        raise SystemExit("GEMINI_API_KEY is missing in .env or environment.")

    thinking_param = "thinking_level"
    thinking_value = settings.thinking_intake

    llm = ChatGoogleGenerativeAI(
        model=settings.gemini_model,
        api_key=settings.gemini_api_key,
        thinking_level=thinking_value,
        timeout=settings.llm_timeout_seconds,
        max_retries=0,
    )

    daily_calls = _increment_daily_llm_counter(
        settings.cache_dir, settings.gemini_daily_warn_threshold
    )
    response = llm.invoke([HumanMessage(content="Reply with exactly two words: SMOKE OK")])

    response_model = response.response_metadata.get("model_name") or settings.gemini_model
    profile = llm.profile or {}

    print("=== Gemini Smoke Test ===")
    print(f"Configured model: {settings.gemini_model}")
    print(f"Response model_name: {response_model}")
    print(
        f"Verified thinking param: {thinking_param} "
        "(alias of ChatGoogleGenerativeAI.reasoning_effort)"
    )
    print(f"Explicit thinking value sent: {thinking_value}")
    print(f"Per-node thinking levels in config: {settings.thinking_by_node}")
    print(f"Profile reasoning_effort_levels: {profile.get('reasoning_effort_levels')}")
    print(f"Profile reasoning_effort_default: {profile.get('reasoning_effort_default')}")
    print(f"Response text: {str(response.content).strip()!r}")
    print(f"Usage metadata: {response.usage_metadata}")
    print(f"Daily LLM calls logged today: {daily_calls}")


if __name__ == "__main__":
    main()
