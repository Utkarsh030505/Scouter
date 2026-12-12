"""Pydantic v2 domain models for Talent Market Scout.

Schemas sent to the LLM stay flat and simple so Gemini structured output
validates reliably without deep unions or free-form dicts.
"""
from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field, computed_field

MetricKey = Literal[
    "volume",
    "recency",
    "employers",
    "pay_disclosure",
    "salary_range",
    "skills_top",
]
ConfidenceLevel = Literal["Low", "Medium", "High"]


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


class PostingAnalysis(BaseModel):
    """LLM-facing relevance and raw skill extraction for one posting in a batch."""

    ref: str
    relevant: bool
    skills: list[str] = Field(default_factory=list, max_length=12)


class BatchAnalysisResponse(BaseModel):
    """LLM-facing wrapper returned by analyse_batch structured output."""

    items: list[PostingAnalysis] = Field(default_factory=list)


class BatchAnalysis(BaseModel):
    """State-level record for one batch worker, tracking failures and missing refs."""

    batch_id: int
    items: list[PostingAnalysis] = Field(default_factory=list)
    failed: bool = False
    unanalysed_refs: list[str] = Field(default_factory=list)
    error: str | None = None


class EmployerCount(BaseModel):
    """Normalized employer name paired with relevant posting count."""

    name: str
    count: int


class DemandStats(BaseModel):
    """Deterministic demand and recency metrics over LLM-relevant postings."""

    relevant_count: int
    total_analysed: int
    median_age_days: float | None = None
    share_last_7_days: float = 0.0
    share_last_30_days: float = 0.0
    top_employers: list[EmployerCount] = Field(default_factory=list)


class SalaryStats(BaseModel):
    """Deterministic annual compensation statistics in local currency (no FX)."""

    currency: str
    period: Literal["annual"] = "annual"
    n_disclosed: int
    disclosure_share: float
    median: float | None = None
    p25: float | None = None
    p75: float | None = None
    predicted_excluded: int = 0
    outliers_dropped: int = 0
    floor_dropped: int = 0
    tukey_dropped: int = 0
    insufficient_pay_data: bool = True


class SkillCount(BaseModel):
    """Canonicalized skill count and share across relevant analysed postings."""

    skill: str
    n_postings: int
    share: float


class MarketStats(BaseModel):
    """Complete deterministic analytics snapshot plus evidence IDs per metric."""

    demand: DemandStats
    salary: SalaryStats
    top_skills: list[SkillCount] = Field(default_factory=list)
    confidence_by_metric: dict[MetricKey, ConfidenceLevel] = Field(default_factory=dict)
    postings_behind: dict[MetricKey, int] = Field(default_factory=dict)
    evidence: dict[MetricKey, list[str]] = Field(default_factory=dict)
    unanalysed_count: int = 0
    failed_batches: int = 0
