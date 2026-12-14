"""Centralized LLM gateway for rate limiting, call budgets, retries, and structured output."""

from __future__ import annotations

import json
import logging
import random
import re
import threading
import time
from collections.abc import Callable, Sequence
from datetime import date
from pathlib import Path
from typing import Any, TypeVar

import httpx
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage
from langchain_core.rate_limiters import InMemoryRateLimiter
from langchain_google_genai import ChatGoogleGenerativeAI
from pydantic import BaseModel

from scout.config import Settings, ThinkingLevel

logger = logging.getLogger(__name__)

T = TypeVar("T", bound=BaseModel)

_RETRY_DELAY_RE = re.compile(r"retry(?:\s+in|\s+after)?\s*[:=]?\s*(\d+(?:\.\d+)?)\s*s", re.I)
_DAILY_COUNTER_LOCK = threading.Lock()
_FALLBACK_DAILY_COUNT: dict[str, Any] = {"date": "", "count": 0}
_DAILY_QUOTA_MARKERS = (
    "perday",
    "per_day",
    "requestsperday",
    "daily",
    "quota exceeded for metric: generativelanguage.googleapis.com/generate_requests_per_day",
)


class BudgetExceeded(RuntimeError):
    """Raised when the per-run LLM call cap is reached."""


class LLMOutputError(RuntimeError):
    """Raised when structured output fails validation after repair retries."""


class LLMUnavailable(RuntimeError):
    """Raised when Gemini is unavailable due to rate limits, daily quota, or transport errors."""


def _is_rate_limit_error(exc: Exception) -> bool:
    text = f"{type(exc).__name__}: {exc}".lower()
    return "429" in text or "resourceexhausted" in text or "rate limit" in text or "quota" in text


def _is_transient_server_or_timeout_error(exc: Exception) -> bool:
    if isinstance(exc, (TimeoutError, httpx.TimeoutException, httpx.TransportError)):
        return True
    text = f"{type(exc).__name__}: {exc}".lower()
    markers = (
        "500",
        "502",
        "503",
        "504",
        "unavailable",
        "serviceunavailable",
        "service unavailable",
        "deadlineexceeded",
        "deadline exceeded",
        "timeout",
        "timed out",
        "internal server error",
        "bad gateway",
        "gateway timeout",
    )
    return any(marker in text for marker in markers)


def _is_daily_quota_exhausted(exc: Exception) -> bool:
    text = str(exc).lower()
    return any(marker in text for marker in _DAILY_QUOTA_MARKERS)


def _extract_retry_delay(exc: Exception) -> float | None:
    match = _RETRY_DELAY_RE.search(str(exc))
    if not match:
        return None
    try:
        return max(1.0, float(match.group(1)))
    except ValueError:
        return None


def _record_daily_call(cache_dir: Path, warn_at: int) -> int:
    """Persist daily Gemini call count in `.cache/llm_calls.json`, reset by date."""
    with _DAILY_COUNTER_LOCK:
        today = date.today().isoformat()
        if _FALLBACK_DAILY_COUNT["date"] != today:
            _FALLBACK_DAILY_COUNT["date"] = today
            _FALLBACK_DAILY_COUNT["count"] = 0

        counter_path = cache_dir / "llm_calls.json"
        data = {"date": today, "count": int(_FALLBACK_DAILY_COUNT["count"])}
        try:
            if counter_path.exists():
                loaded = json.loads(counter_path.read_text(encoding="utf-8"))
                if loaded.get("date") == today:
                    data["count"] = max(data["count"], int(loaded.get("count", 0)))
        except (OSError, ValueError, TypeError) as exc:
            logger.warning(
                "Unable to read daily Gemini call counter (%s); using in-memory count.",
                type(exc).__name__,
            )

        data["count"] += 1
        _FALLBACK_DAILY_COUNT["count"] = data["count"]
        try:
            cache_dir.mkdir(parents=True, exist_ok=True)
            counter_path.write_text(json.dumps(data, indent=2), encoding="utf-8")
        except OSError as exc:
            logger.warning(
                "Unable to persist daily Gemini call counter (%s); keeping in-memory count.",
                type(exc).__name__,
            )
        if data["count"] >= warn_at:
            logger.warning(
                "Daily Gemini call count reached %d (warning threshold %d).",
                data["count"],
                warn_at,
            )
        return int(data["count"])


class LLMGateway:
    """Rate-limited, budget-capped Gemini gateway supporting structured outputs."""

    def __init__(
        self,
        settings: Settings,
        *,
        model_builder: Callable[[ThinkingLevel, InMemoryRateLimiter], Any] | None = None,
        sleep_fn: Callable[[float], None] = time.sleep,
        track_daily_calls: bool = True,
    ) -> None:
        self._settings = settings
        self._calls_used = 0
        self._repair_retries = 0
        self._sleep = sleep_fn
        self._track_daily = track_daily_calls
        rps = max(0.01, settings.gemini_max_rpm / 60.0)
        self._rate_limiter = InMemoryRateLimiter(
            requests_per_second=rps,
            check_every_n_seconds=0.1,
            max_bucket_size=1,
        )
        self._model_builder = model_builder or self._default_model_builder
        self._models: dict[ThinkingLevel, Any] = {}

    @property
    def calls_used(self) -> int:
        return self._calls_used

    @property
    def repair_retries(self) -> int:
        return self._repair_retries

    def reset_run_counters(self) -> None:
        """Reset per-run call and repair counters before starting a new cached graph run."""
        self._calls_used = 0
        self._repair_retries = 0

    def _default_model_builder(
        self, thinking: ThinkingLevel, rate_limiter: InMemoryRateLimiter
    ) -> ChatGoogleGenerativeAI:
        if (
            self._settings.gemini_api_key is None
            or not self._settings.gemini_api_key.get_secret_value()
        ):
            raise LLMUnavailable("GEMINI_API_KEY is missing in .env or environment.")
        return ChatGoogleGenerativeAI(
            model=self._settings.gemini_model,
            api_key=self._settings.gemini_api_key,
            thinking_level=thinking,
            rate_limiter=rate_limiter,
            timeout=self._settings.llm_timeout_seconds,
            max_retries=0,
        )

    def _get_model(self, thinking: ThinkingLevel) -> Any:
        if thinking not in self._models:
            self._models[thinking] = self._model_builder(thinking, self._rate_limiter)
        return self._models[thinking]

    def _consume_budget(self) -> None:
        if self._calls_used >= self._settings.max_llm_calls_per_run:
            raise BudgetExceeded(
                f"LLM per-run call budget reached "
                f"({self._calls_used}/{self._settings.max_llm_calls_per_run})."
            )
        self._calls_used += 1
        if self._track_daily:
            _record_daily_call(
                self._settings.cache_dir,
                self._settings.gemini_daily_warn_threshold,
            )

    def _invoke_with_retries(
        self, runnable: Any, messages: Sequence[BaseMessage], *, label: str
    ) -> Any:
        max_429_retries = 3
        max_transient_retries = 2
        retries_429 = 0
        retries_transient = 0
        while True:
            self._consume_budget()
            logger.info(
                "LLM call %d/%d target=%s",
                self._calls_used,
                self._settings.max_llm_calls_per_run,
                label,
            )
            try:
                return runnable.invoke(list(messages))
            except BudgetExceeded:
                raise
            except Exception as exc:
                if _is_rate_limit_error(exc):
                    if _is_daily_quota_exhausted(exc):
                        raise LLMUnavailable(
                            "Daily Gemini quota reached, try after reset."
                        ) from exc
                    if retries_429 >= max_429_retries:
                        raise LLMUnavailable(
                            "Gemini rate limit persisted after 3 retries."
                        ) from exc
                    retries_429 += 1
                    delay = _extract_retry_delay(exc) or random.uniform(20.0, 60.0)
                    logger.warning(
                        "Gemini 429 on %s; sleeping %.1fs before retry (%d/%d).",
                        label,
                        delay,
                        retries_429,
                        max_429_retries,
                    )
                    self._sleep(delay)
                    continue
                if _is_transient_server_or_timeout_error(exc):
                    if retries_transient >= max_transient_retries:
                        raise LLMUnavailable(
                            f"Gemini request unavailable after {max_transient_retries} "
                            f"retries for {label}: {type(exc).__name__}"
                        ) from exc
                    retries_transient += 1
                    delay = _extract_retry_delay(exc) or (
                        float(2 ** (retries_transient - 1)) + random.uniform(0.0, 1.0)
                    )
                    logger.warning(
                        "Gemini transient error (%s) on %s; sleeping %.2fs before retry (%d/%d).",
                        type(exc).__name__,
                        label,
                        delay,
                        retries_transient,
                        max_transient_retries,
                    )
                    self._sleep(delay)
                    continue
                raise LLMUnavailable(
                    f"Gemini request failed for {label}: {type(exc).__name__}"
                ) from exc

    def structured(
        self,
        schema: type[T],
        messages: Sequence[BaseMessage],
        *,
        thinking: ThinkingLevel,
    ) -> T:
        """Invoke the model with Pydantic structured output and up to 2 repair retries."""
        model = self._get_model(thinking)
        runnable = model.with_structured_output(schema, method="json_schema", include_raw=True)
        conversation: list[BaseMessage] = list(messages)
        if not conversation or not isinstance(conversation[-1], HumanMessage):
            raise ValueError("LLM messages must end with a HumanMessage for Gemini.")

        max_repairs = 2
        last_error = "unknown parsing error"
        for repair_idx in range(max_repairs + 1):
            outcome = self._invoke_with_retries(
                runnable,
                conversation,
                label=f"{schema.__name__}[thinking={thinking}]",
            )
            if isinstance(outcome, schema):
                return outcome
            if isinstance(outcome, dict):
                parsed = outcome.get("parsed")
                parsing_error = outcome.get("parsing_error")
                raw = outcome.get("raw")
                if parsing_error is None and isinstance(parsed, schema):
                    return parsed
                if parsing_error is None and isinstance(parsed, dict):
                    try:
                        return schema.model_validate(parsed)
                    except Exception as exc:
                        last_error = str(exc)
                elif parsing_error is not None:
                    last_error = str(parsing_error)
                else:
                    last_error = "Model returned None for parsed output."
                if isinstance(raw, AIMessage) and raw.content:
                    conversation.append(raw)
            else:
                last_error = f"Unexpected structured output container: {type(outcome).__name__}"

            if repair_idx < max_repairs:
                self._repair_retries += 1
                logger.warning(
                    "Structured output validation failed for %s; repair retry %d/%d",
                    schema.__name__,
                    repair_idx + 1,
                    max_repairs,
                )
                # Gemini rejects calls ending with a model role; always append a HumanMessage.
                conversation.append(
                    HumanMessage(
                        content=(
                            f"Your previous response failed validation for {schema.__name__}: "
                            f"{last_error}. Please fix the output and return valid JSON matching "
                            "every required field and constraint."
                        )
                    )
                )

        raise LLMOutputError(
            f"Failed to parse valid {schema.__name__} after {max_repairs} repair retries: "
            f"{last_error}"
        )

    def tool_call(
        self,
        messages: Sequence[BaseMessage],
        tools: Sequence[Any],
        *,
        thinking: ThinkingLevel,
    ) -> AIMessage:
        """Invoke the model bound to tools for a single tool-planning turn."""
        conversation: list[BaseMessage] = list(messages)
        if not conversation or not isinstance(conversation[-1], HumanMessage):
            raise ValueError("LLM messages must end with a HumanMessage for Gemini.")
        model = self._get_model(thinking)
        bound = model.bind_tools(list(tools))
        response = self._invoke_with_retries(
            bound,
            conversation,
            label=f"tool_call[thinking={thinking}]",
        )
        if not isinstance(response, AIMessage):
            raise LLMOutputError(
                f"Expected AIMessage from tool_call, got {type(response).__name__}."
            )
        return response
