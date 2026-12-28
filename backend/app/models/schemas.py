"""Strict Pydantic v2 schemas for API requests, responses, authorized sources, and validated specialist outputs."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field, field_validator

from app.services.url_utils import is_valid_https_url


class AuthorizedSources(BaseModel):
    """Client-provided authorized data & permissions. Blank fields are reported honestly as unavailable."""

    allow_live_crawl: bool = True
    ga4_sessions: int | None = Field(default=None, ge=0)
    ga4_conversions: int | None = Field(default=None, ge=0)
    conversion_label: str = Field(default="conversions", max_length=120)
    gsc_clicks: int | None = Field(default=None, ge=0)
    gsc_impressions: int | None = Field(default=None, ge=0)
    revenue_amount: float | None = Field(default=None, ge=0)
    revenue_currency: str = Field(default="INR", max_length=12)
    revenue_period: str = Field(default="", max_length=80)
    social_reach: int | None = Field(default=None, ge=0)
    ad_spend: float | None = Field(default=None, ge=0)
    pagespeed_mobile_score: int | None = Field(default=None, ge=0, le=100)
    data_source_note: str = Field(default="", max_length=300)


class IntakeRequest(BaseModel):
    client_id: str | None = Field(default=None, max_length=64)  # Pass existing client_id to generate v2+ plan
    name: str = Field(min_length=1, max_length=200)
    audit_mode: Literal["demo", "live"] = "live"
    sample_key: Literal["A", "B"] | None = None
    target_url: str
    objective: str = Field(min_length=5, max_length=1000)
    audience: str = Field(min_length=2, max_length=300)
    market: str = Field(min_length=2, max_length=120)
    comparison_url: str | None = ""
    social_post: str = Field(default="", max_length=1000)
    social_posts: list[str] = Field(default_factory=list, max_length=10)
    social_destination: str | None = ""
    notes: str | None = ""
    scope_confirmed: bool = False
    budget_cap_usd: float = Field(default=0.50, ge=0.0, le=50.0)
    authorized_sources: AuthorizedSources = Field(default_factory=AuthorizedSources)

    @field_validator("target_url")
    @classmethod
    def validate_required_https(cls, v: str) -> str:
        if not is_valid_https_url(v):
            raise ValueError("Must be a valid public https:// URL (private/loopback IPs blocked).")
        return v.strip()

    @field_validator("comparison_url", "social_destination")
    @classmethod
    def validate_optional_https(cls, v: str | None) -> str:
        if not v or not v.strip():
            return ""
        if not is_valid_https_url(v):
            raise ValueError("URL must be a valid public https:// URL or blank.")
        return v.strip()


class PlanResolveBenchmarkRequest(BaseModel):
    use_sample_benchmark: bool = True
    benchmark_url: str | None = None


class PlanRequestChangesRequest(BaseModel):
    feedback: str = Field(min_length=3, max_length=1000)


class ApprovePlanRequest(BaseModel):
    scenario: Literal["live", "timeout", "success", "all_fail"] = "live"
    no_peer_reply: bool = False
    speed: float = Field(default=1.0, ge=0.5, le=4.0)
    budget_cap_usd: float = Field(default=0.50, ge=0.0, le=50.0)
    overage_approved: bool = False
    reviewer: str = Field(default="Demo reviewer", min_length=1, max_length=120)
    idempotency_key: str | None = Field(default=None, max_length=128)


class HumanReviewDecision(BaseModel):
    decision_id: str
    resolution: Literal["approve", "exclude", "accept_limitation"]
    note: str = Field(default="", max_length=500)


class HumanReviewSubmitRequest(BaseModel):
    decisions: list[HumanReviewDecision] = Field(default_factory=list)
    summary_note: str = Field(default="", max_length=1000)


class ReviewActionRequest(BaseModel):
    status: Literal["reviewed", "flagged", "resolved"]
    note_text: str | None = None
    author: str = Field(default="Demo reviewer", max_length=120)


class NoteCreateRequest(BaseModel):
    stage: str = "report"
    item_label: str = "General"
    note_text: str = Field(min_length=1, max_length=2000)
    entry_type: Literal["note", "flag", "decision", "resolved"] = "note"
    finding_id: str | None = None
    author: str = Field(default="Demo reviewer", max_length=120)


class ChatRequest(BaseModel):
    question: str = Field(min_length=1, max_length=1000)


class SpecialistObservation(BaseModel):
    """Structured output contract every specialist agent must validate against before storage."""

    agent: Literal["website", "seo", "social", "competitors"]
    agent_label: str
    target_url: str
    issue_code: str = Field(min_length=2, max_length=64)
    component: str = Field(min_length=2, max_length=64)
    priority: Literal["P1", "P2", "P3"]
    priority_reason: str
    owner: Literal["Content", "Web", "Social"]
    suggested_title: str
    observed_fact: str
    business_relevance: str
    proposed_next_step: str
    evidence_codes: list[str] = Field(min_length=1)


class PlanResponse(BaseModel):
    id: str
    client_id: str
    client_name: str
    sample_key: str | None
    audit_mode: str
    version: int
    client_mode: str
    status: str
    planner_engine: str
    revision_feedback: str | None
    objective_summary: str
    specialists: list[dict]
    approved_urls: list[dict]
    benchmark_missing: bool
    estimated_cost_usd: float
    budget_cap_usd: float
    overage_approved: bool
    approved: bool
    approved_by: str | None
    approved_at: datetime | None
    limits: dict
