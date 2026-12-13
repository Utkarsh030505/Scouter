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
OutlookRating = Literal["Favourable", "Competitive", "Hard to fill"]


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


class PlanEdit(BaseModel):
    """User-editable subset of SearchPlan fields during optional plan review."""

    title_variants: list[str]
    location_query: str
    max_days_old: int = 30
    target_postings: int = 150


class PlanDecision(BaseModel):
    """Typed resume decision returned from the `review_plan` interrupt."""

    action: Literal["approve", "edit", "cancel"]
    plan: PlanEdit | None = None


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


class TitleCount(BaseModel):
    """Normalized job title paired with relevant posting count."""

    title: str
    count: int


class DemandStats(BaseModel):
    """Deterministic demand and recency metrics over LLM-relevant postings."""

    relevant_count: int
    total_analysed: int
    distinct_employers: int = 0
    search_window_days: int = 30
    dated_count: int | None = None
    median_age_days: float | None = None
    share_last_7_days: float = 0.0
    share_last_30_days: float = 0.0
    top_employers: list[EmployerCount] = Field(default_factory=list)
    top_titles: list[TitleCount] = Field(default_factory=list)
    total_matches_by_query: dict[str, int] = Field(default_factory=dict)
    total_matches_label: str = (
        "keyword matches in the last 30 days, upper bound, do not add them together"
    )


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
    singleton_skills_count: int = 0
    confidence_by_metric: dict[MetricKey, ConfidenceLevel] = Field(default_factory=dict)
    postings_behind: dict[MetricKey, int] = Field(default_factory=dict)
    evidence: dict[MetricKey, list[str]] = Field(default_factory=dict)
    unanalysed_count: int = 0
    failed_batches: int = 0


class InsightDraft(BaseModel):
    """LLM-facing draft insight naming a stat metric key."""

    statement: str
    metric_key: MetricKey
    skills_named: list[str] = Field(default_factory=list)
    uses_source_totals: bool = False


class BriefDraft(BaseModel):
    """LLM-facing brief prose; Python overrides confidence, counts, and bands."""

    summary: str
    insights: list[InsightDraft] = Field(min_length=1, max_length=6)
    suggested_title: str
    outlook: OutlookRating
    outlook_reason: str


class Insight(BaseModel):
    """Final grounded market insight with Python-computed confidence and sample size."""

    statement: str
    metric_key: MetricKey
    confidence: ConfidenceLevel
    postings_behind: int
    base_sample_size: int | None = None
    skills_named: list[str] = Field(default_factory=list)


class SalaryBand(BaseModel):
    """Rounded annual salary band in local currency (None when pay data is insufficient)."""

    currency: str
    period: Literal["annual"] = "annual"
    p25: int
    median: int
    p75: int
    n_disclosed: int | None = None
    confidence: ConfidenceLevel | None = None


class Recommendations(BaseModel):
    """Python-grounded title, salary band, and top skills recommendations."""

    suggested_title: str
    salary_band: SalaryBand | None = None
    lead_skills: list[str] = Field(default_factory=list)
    lead_skills_note: str | None = None


class HiringOutlook(BaseModel):
    """Hiring difficulty rating and stat-backed one-line rationale."""

    rating: OutlookRating
    reason: str


class RunNotes(BaseModel):
    """Transparent audit trail of clarifications, counts, caveats, and degradations."""

    qa_history: list[QAPair] = Field(default_factory=list)
    postings_fetched: int = 0
    postings_unique: int = 0
    postings_analysed: int = 0
    postings_relevant: int = 0
    unanalysed_count: int = 0
    failed_batches: int = 0
    fetch_attempts: int = 0
    total_matches_by_query: dict[str, int] = Field(default_factory=dict)
    total_matches_label: str = (
        "keyword matches in the last 30 days, upper bound, do not add them together"
    )
    predicted_salaries_excluded: int = 0
    outliers_dropped: int = 0
    assumptions: list[str] = Field(default_factory=list)
    degradations: list[str] = Field(default_factory=list)
    fetch_errors: list[str] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)
    outlook_caveat: str = "Outlook is based on demand-side signals only (no candidate supply data)."
    pay_caveat: str = (
        "Pay statistics reflect only the share of postings that disclose pay, "
        "which may skew to larger employers."
    )
    snippet_caveat: str = (
        "Skills were extracted from truncated ~500-character posting snippets (lower bound)."
    )


class EvidencePosting(BaseModel):
    """Compact posting citation included in the JSON evidence appendix."""

    id: str
    title: str
    company: str | None = None
    url: str | None = None


class MarketBrief(BaseModel):
    """Final evidence-backed hiring market brief assembled in Python."""

    role: str
    location: str
    country_code: str | None = None
    status: Literal["ok", "degraded", "insufficient_data"]
    summary: str
    insights: list[Insight] = Field(default_factory=list)
    recommendations: Recommendations
    hiring_outlook: HiringOutlook
    stats: MarketStats | None = None
    run_notes: RunNotes
    evidence: dict[MetricKey, list[str]] = Field(default_factory=dict)
    evidence_appendix: list[EvidencePosting] = Field(default_factory=list)
