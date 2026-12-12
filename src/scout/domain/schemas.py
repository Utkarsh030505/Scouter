"""Pydantic v2 domain models for Talent Market Scout.

Schemas sent to the LLM stay flat and simple so Gemini structured output
validates reliably without deep unions or free-form dicts.
"""
from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field, computed_field


class HiringRequest(BaseModel):
    """Normalized hiring parameters extracted from the user's request."""

    role: str
    location: str
    country_code: str | None = None
    seniority: str | None = None
    work_mode: Literal["remote", "onsite", "hybrid", "any"] = "any"
    currency: str | None = None


class IntakeResult(BaseModel):
    """LLM-facing schema returned by the intake node."""

    request: HiringRequest
    needs_clarification: bool
    questions: list[str] = Field(default_factory=list, max_length=3)
    assumptions: list[str] = Field(default_factory=list)


class QAPair(BaseModel):
    """One clarifying question asked to the user and its recorded answer."""

    question: str
    answer: str


class SearchPlan(BaseModel):
    """LLM-facing search plan translated into Adzuna queries and broadening steps."""

    title_variants: list[str] = Field(min_length=1, max_length=4)
    location_query: str
    max_days_old: int = Field(default=30, ge=1, le=365)
    target_postings: int = Field(default=150, ge=10, le=300)
    what_or: str | None = None
    distance: int | None = None


class Posting(BaseModel):
    """Normalized job posting from a JobsProvider."""

    id: str
    title: str
    company: str | None = None
    location: str | None = None
    created: datetime | None = None
    url: str | None = None
    salary_min: float | None = None
    salary_max: float | None = None
    salary_is_predicted: bool = False
    description: str = ""

    @computed_field
    @property
    def has_disclosed_salary(self) -> bool:
        """Return True only when pay is employer-disclosed (not predicted) and positive."""
        if self.salary_is_predicted:
            return False
        has_min = self.salary_min is not None and self.salary_min > 0
        has_max = self.salary_max is not None and self.salary_max > 0
        return has_min or has_max
