"""Unit tests for LLMGateway budget, repair retries, and 429/quota handling."""

from __future__ import annotations

from typing import Any

import pytest
from langchain_core.messages import AIMessage, HumanMessage

from scout.config import Settings
from scout.domain.schemas import HiringRequest, IntakeResult
from scout.infra.llm_gateway import (
    BudgetExceeded,
    LLMGateway,
    LLMOutputError,
    LLMUnavailable,
)


class _FakeStructuredRunnable:
    def __init__(self, responses: list[Any]) -> None:
        self._responses = list(responses)
        self.calls: list[list[Any]] = []

    def invoke(self, messages: list[Any]) -> Any:
        self.calls.append(messages)
        nxt = self._responses.pop(0)
        if isinstance(nxt, Exception):
            raise nxt
        return nxt


class _FakeChatModel:
    def __init__(self, runnable: _FakeStructuredRunnable) -> None:
        self._runnable = runnable

    def with_structured_output(self, schema: Any, **kwargs: Any) -> _FakeStructuredRunnable:
        return self._runnable


def test_structured_repair_retries_always_end_with_human_message() -> None:
    valid = IntakeResult(
        request=HiringRequest(role="Data Analyst", location="Bangalore", country_code="in"),
        needs_clarification=False,
        questions=[],
        assumptions=[],
    )
    runnable = _FakeStructuredRunnable(
        [
            {
                "raw": AIMessage(content='{"bad": 1}'),
                "parsed": None,
                "parsing_error": ValueError("missing field 'request'"),
            },
            {
                "raw": AIMessage(content='{"valid": true}'),
                "parsed": valid,
                "parsing_error": None,
            },
        ]
    )
    settings = Settings(_env_file=None, max_llm_calls_per_run=5)
    gateway = LLMGateway(
        settings,
        model_builder=lambda thinking, limiter: _FakeChatModel(runnable),
        track_daily_calls=False,
    )

    result = gateway.structured(
        IntakeResult,
        [HumanMessage(content="Data Analyst, Bangalore")],
        thinking="medium",
    )
    assert result.request.role == "Data Analyst"
    assert gateway.calls_used == 2
    assert len(runnable.calls) == 2
    # Critical Gemini rule: retry message list must end with a HumanMessage
    assert isinstance(runnable.calls[1][-1], HumanMessage)
    assert "missing field 'request'" in str(runnable.calls[1][-1].content)


def test_structured_raises_llm_output_error_after_two_repairs() -> None:
    bad = {
        "raw": AIMessage(content="not json"),
        "parsed": None,
        "parsing_error": ValueError("invalid json"),
    }
    runnable = _FakeStructuredRunnable([bad, bad, bad])
    settings = Settings(_env_file=None, max_llm_calls_per_run=5)
    gateway = LLMGateway(
        settings,
        model_builder=lambda thinking, limiter: _FakeChatModel(runnable),
        track_daily_calls=False,
    )

    with pytest.raises(LLMOutputError):
        gateway.structured(
            IntakeResult,
            [HumanMessage(content="Data Analyst, Bangalore")],
            thinking="medium",
        )
    assert gateway.calls_used == 3


def test_budget_exceeded_stops_before_model_call() -> None:
    valid = IntakeResult(
        request=HiringRequest(role="Data Analyst", location="Bangalore", country_code="in"),
        needs_clarification=False,
        questions=[],
        assumptions=[],
    )
    runnable = _FakeStructuredRunnable([valid])
    settings = Settings(_env_file=None, max_llm_calls_per_run=1)
    gateway = LLMGateway(
        settings,
        model_builder=lambda thinking, limiter: _FakeChatModel(runnable),
        track_daily_calls=False,
    )

    gateway.structured(
        IntakeResult,
        [HumanMessage(content="Data Analyst, Bangalore")],
        thinking="medium",
    )
    with pytest.raises(BudgetExceeded):
        gateway.structured(
            IntakeResult,
            [HumanMessage(content="Second call")],
            thinking="medium",
        )


def test_rate_limit_retries_and_daily_quota_fast_fail() -> None:
    sleeps: list[float] = []
    valid = IntakeResult(
        request=HiringRequest(role="Data Analyst", location="Bangalore", country_code="in"),
        needs_clarification=False,
        questions=[],
        assumptions=[],
    )
    runnable = _FakeStructuredRunnable(
        [
            RuntimeError("429 ResourceExhausted retry in 5s"),
            valid,
        ]
    )
    settings = Settings(_env_file=None, max_llm_calls_per_run=5)
    gateway = LLMGateway(
        settings,
        model_builder=lambda thinking, limiter: _FakeChatModel(runnable),
        sleep_fn=sleeps.append,
        track_daily_calls=False,
    )
    res = gateway.structured(
        IntakeResult,
        [HumanMessage(content="Data Analyst, Bangalore")],
        thinking="medium",
    )
    assert res.request.country_code == "in"
    assert sleeps == [5.0]

    # Daily quota error must NOT sleep or retry
    sleeps.clear()
    daily_runnable = _FakeStructuredRunnable(
        [RuntimeError("429 Quota exceeded for RequestsPerDay")]
    )
    daily_gateway = LLMGateway(
        settings,
        model_builder=lambda thinking, limiter: _FakeChatModel(daily_runnable),
        sleep_fn=sleeps.append,
        track_daily_calls=False,
    )
    with pytest.raises(LLMUnavailable, match="Daily Gemini quota"):
        daily_gateway.structured(
            IntakeResult,
            [HumanMessage(content="Data Analyst, Bangalore")],
            thinking="medium",
        )
    assert sleeps == []
    assert daily_gateway.calls_used == 1


def test_transient_503_unavailable_and_timeout_retries_with_budget() -> None:
    sleeps: list[float] = []
    valid = IntakeResult(
        request=HiringRequest(role="Data Analyst", location="Bangalore", country_code="in"),
        needs_clarification=False,
        questions=[],
        assumptions=[],
    )
    runnable = _FakeStructuredRunnable(
        [
            RuntimeError("503 UNAVAILABLE: service temporarily overloaded"),
            valid,
        ]
    )
    settings = Settings(_env_file=None, max_llm_calls_per_run=5)
    gateway = LLMGateway(
        settings,
        model_builder=lambda thinking, limiter: _FakeChatModel(runnable),
        sleep_fn=sleeps.append,
        track_daily_calls=False,
    )
    res = gateway.structured(
        IntakeResult,
        [HumanMessage(content="Data Analyst, Bangalore")],
        thinking="medium",
    )
    assert res.request.role == "Data Analyst"
    assert gateway.calls_used == 2
    assert len(sleeps) == 1
    assert 1.0 <= sleeps[0] <= 2.0

    # Retries at most 2 times on repeated timeouts/UNAVAILABLE, consuming budget, then raises
    sleeps.clear()
    failing = _FakeStructuredRunnable(
        [
            TimeoutError("read timed out"),
            RuntimeError("503 Service Unavailable"),
            TimeoutError("still timed out"),
        ]
    )
    fail_gw = LLMGateway(
        settings,
        model_builder=lambda thinking, limiter: _FakeChatModel(failing),
        sleep_fn=sleeps.append,
        track_daily_calls=False,
    )
    with pytest.raises(LLMUnavailable, match="unavailable after 2 retries"):
        fail_gw.structured(
            IntakeResult,
            [HumanMessage(content="Data Analyst, Bangalore")],
            thinking="medium",
        )
    assert len(sleeps) == 2
    assert fail_gw.calls_used == 3
