"""SQLAlchemy ORM models for PostgreSQL (clients, plans, runs, tasks, evidence, peer_requests, findings, reports, messages, reviews)."""

from datetime import datetime, timezone

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class User(Base):
    __tablename__ = "users"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    email: Mapped[str] = mapped_column(String(200), unique=True, index=True, nullable=False)
    password_hash: Mapped[str] = mapped_column(Text, nullable=False)
    full_name: Mapped[str] = mapped_column(String(200), nullable=False)
    role: Mapped[str] = mapped_column(String(32), default="account_manager", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


class Client(Base):
    __tablename__ = "clients"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    owner_user_id: Mapped[str | None] = mapped_column(String(64), index=True, nullable=True)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    sample_key: Mapped[str | None] = mapped_column(String(16), nullable=True)  # "A" | "B" | None
    audit_mode: Mapped[str] = mapped_column(String(16), default="demo", nullable=False)  # "demo" | "live"
    target_url: Mapped[str] = mapped_column(Text, nullable=False)
    objective: Mapped[str] = mapped_column(Text, nullable=False)
    audience: Mapped[str] = mapped_column(Text, nullable=False)
    market: Mapped[str] = mapped_column(String(120), nullable=False)
    comparison_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    social_post: Mapped[str] = mapped_column(Text, nullable=False)
    social_posts_json: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    social_destination: Mapped[str] = mapped_column(Text, nullable=False)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    scope_confirmed: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    approved_hosts_json: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    authorized_sources_json: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)

    plans: Mapped[list["Plan"]] = relationship(back_populates="client", cascade="all, delete-orphan")


class Plan(Base):
    __tablename__ = "plans"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    client_id: Mapped[str] = mapped_column(ForeignKey("clients.id", ondelete="CASCADE"), index=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    client_mode: Mapped[str] = mapped_column(String(32), default="sample", nullable=False)  # sample | live | custom
    status: Mapped[str] = mapped_column(String(32), default="pending_approval", nullable=False)  # pending_approval | changes_requested | approved
    planner_engine: Mapped[str] = mapped_column(String(32), default="deterministic", nullable=False)  # llm | deterministic
    revision_feedback: Mapped[str | None] = mapped_column(Text, nullable=True)
    objective_summary: Mapped[str] = mapped_column(Text, nullable=False)
    specialists_json: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    approved_urls_json: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    benchmark_missing: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    estimated_cost_usd: Mapped[float] = mapped_column(Float, default=0.45, nullable=False)
    budget_cap_usd: Mapped[float] = mapped_column(Float, default=0.50, nullable=False)
    overage_approved: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    approved: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    approved_by: Mapped[str | None] = mapped_column(String(120), nullable=True)
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    idempotency_key: Mapped[str | None] = mapped_column(String(128), unique=True, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)

    client: Mapped["Client"] = relationship(back_populates="plans")


class Run(Base):
    __tablename__ = "runs"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    client_id: Mapped[str] = mapped_column(ForeignKey("clients.id", ondelete="CASCADE"), index=True)
    plan_id: Mapped[str] = mapped_column(ForeignKey("plans.id", ondelete="CASCADE"), index=True)
    plan_version: Mapped[int] = mapped_column(Integer, nullable=False)
    audit_mode: Mapped[str] = mapped_column(String(16), default="demo", nullable=False)  # "demo" | "live"
    idempotency_key: Mapped[str] = mapped_column(String(128), unique=True, nullable=False)
    scenario: Mapped[str] = mapped_column(String(32), default="live", nullable=False)  # live | timeout | success | all_fail
    no_peer_reply: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    speed: Mapped[float] = mapped_column(Float, default=1.0, nullable=False)
    status: Mapped[str] = mapped_column(String(32), default="running", nullable=False)  # running | needs_review | completed | partial | failed | timed_out
    report_locked: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    review_required: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    review_decisions_json: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    verification_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    human_reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # Explicit guardrail counters persisted for auditability
    peer_questions_used: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    peer_hops_used: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    orchestrator_loops_used: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    max_workers_cap: Mapped[int] = mapped_column(Integer, default=4, nullable=False)
    late_writes_rejected: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    events_json: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    tasks: Mapped[list["Task"]] = relationship(back_populates="run", cascade="all, delete-orphan")
    findings: Mapped[list["Finding"]] = relationship(back_populates="run", cascade="all, delete-orphan")
    report: Mapped["Report | None"] = relationship(back_populates="run", uselist=False, cascade="all, delete-orphan")


class Task(Base):
    __tablename__ = "tasks"
    __table_args__ = (UniqueConstraint("run_id", "specialist", name="uq_task_run_specialist"),)

    id: Mapped[str] = mapped_column(String(80), primary_key=True)
    run_id: Mapped[str] = mapped_column(ForeignKey("runs.id", ondelete="CASCADE"), index=True)
    specialist: Mapped[str] = mapped_column(String(32), nullable=False)
    status: Mapped[str] = mapped_column(String(32), default="queued", nullable=False)
    attempts: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    max_attempts: Mapped[int] = mapped_column(Integer, default=2, nullable=False)
    current_tool: Mapped[str] = mapped_column(String(200), default="Queued", nullable=False)
    elapsed_sec: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    measured_duration_sec: Mapped[float | None] = mapped_column(Float, nullable=True)
    retry_policy_json: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    tool_calls_json: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    segments_json: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    raw_observation_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    run: Mapped["Run"] = relationship(back_populates="tasks")


class Evidence(Base):
    __tablename__ = "evidence"

    id: Mapped[str] = mapped_column(String(80), primary_key=True)
    client_id: Mapped[str] = mapped_column(ForeignKey("clients.id", ondelete="CASCADE"), index=True)
    run_id: Mapped[str] = mapped_column(ForeignKey("runs.id", ondelete="CASCADE"), index=True)
    code: Mapped[str] = mapped_column(String(24), nullable=False)
    kind: Mapped[str] = mapped_column(String(32), nullable=False)
    kind_label: Mapped[str] = mapped_column(String(120), nullable=False)
    label: Mapped[str] = mapped_column(String(120), nullable=False)
    source_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    url_approved: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    page_section: Mapped[str] = mapped_column(String(200), nullable=False)
    captured_date: Mapped[str] = mapped_column(String(64), nullable=False)
    observation_text: Mapped[str] = mapped_column(Text, nullable=False)
    arithmetic: Mapped[str | None] = mapped_column(Text, nullable=True)
    disclaimer: Mapped[str] = mapped_column(Text, nullable=False)
    is_peer_context: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)


class PeerRequest(Base):
    __tablename__ = "peer_requests"

    id: Mapped[str] = mapped_column(String(80), primary_key=True)
    run_id: Mapped[str] = mapped_column(ForeignKey("runs.id", ondelete="CASCADE"), index=True)
    request_code: Mapped[str] = mapped_column(String(32), nullable=False)
    from_agent: Mapped[str] = mapped_column(String(32), nullable=False)
    to_agent: Mapped[str] = mapped_column(String(32), nullable=False)
    hop_number: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    target_url: Mapped[str] = mapped_column(Text, nullable=False)
    question: Mapped[str] = mapped_column(Text, nullable=False)
    deadline_sec: Mapped[float] = mapped_column(Float, default=5.0, nullable=False)
    status: Mapped[str] = mapped_column(String(32), default="pending", nullable=False)
    answer_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    evidence_code: Mapped[str | None] = mapped_column(String(24), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class Finding(Base):
    __tablename__ = "findings"

    id: Mapped[str] = mapped_column(String(80), primary_key=True)
    run_id: Mapped[str] = mapped_column(ForeignKey("runs.id", ondelete="CASCADE"), index=True)
    group_key: Mapped[str] = mapped_column(Text, nullable=False)
    normalized_url: Mapped[str] = mapped_column(Text, nullable=False)
    issue_code: Mapped[str] = mapped_column(String(64), nullable=False)
    component: Mapped[str] = mapped_column(String(64), nullable=False)
    priority: Mapped[str] = mapped_column(String(8), nullable=False)
    priority_reason: Mapped[str] = mapped_column(Text, nullable=False)
    title: Mapped[str] = mapped_column(String(240), nullable=False)
    observed_fact: Mapped[str] = mapped_column(Text, nullable=False)
    business_relevance: Mapped[str] = mapped_column(Text, nullable=False)
    proposed_next_step: Mapped[str] = mapped_column(Text, nullable=False)
    owner: Mapped[str] = mapped_column(String(64), nullable=False)
    contributing_agents_json: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    evidence_codes_json: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    peer_context_code: Mapped[str | None] = mapped_column(String(24), nullable=True)
    is_merged: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    has_disagreement: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    disagreement_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    raw_observations_json: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    review_status: Mapped[str] = mapped_column(String(32), default="pending", nullable=False)
    rank_order: Mapped[int] = mapped_column(Integer, default=0, nullable=False)

    run: Mapped["Run"] = relationship(back_populates="findings")


class Report(Base):
    __tablename__ = "reports"

    id: Mapped[str] = mapped_column(String(80), primary_key=True)
    run_id: Mapped[str] = mapped_column(ForeignKey("runs.id", ondelete="CASCADE"), unique=True, nullable=False)
    audit_mode: Mapped[str] = mapped_column(String(16), default="demo", nullable=False)
    plan_version: Mapped[int] = mapped_column(Integer, nullable=False)
    coverage_status: Mapped[str] = mapped_column(String(32), nullable=False)
    completion_count: Mapped[int] = mapped_column(Integer, nullable=False)
    total_count: Mapped[int] = mapped_column(Integer, nullable=False)
    raw_observation_count: Mapped[int] = mapped_column(Integer, nullable=False)
    action_count: Mapped[int] = mapped_column(Integer, nullable=False)
    limitations_json: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    merge_groups_json: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    data_coverage_json: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    verification_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    metric_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    missing_metric_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    summary_markdown: Mapped[str] = mapped_column(Text, default="", nullable=False)
    locked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)

    run: Mapped["Run"] = relationship(back_populates="report")


class Message(Base):
    __tablename__ = "messages"

    id: Mapped[str] = mapped_column(String(80), primary_key=True)
    run_id: Mapped[str] = mapped_column(ForeignKey("runs.id", ondelete="CASCADE"), index=True)
    role: Mapped[str] = mapped_column(String(16), nullable=False)  # user | assistant
    content: Mapped[str] = mapped_column(Text, nullable=False)
    citations_json: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


class Review(Base):
    __tablename__ = "reviews"

    id: Mapped[str] = mapped_column(String(80), primary_key=True)
    run_id: Mapped[str] = mapped_column(ForeignKey("runs.id", ondelete="CASCADE"), index=True)
    finding_id: Mapped[str | None] = mapped_column(ForeignKey("findings.id", ondelete="SET NULL"), nullable=True)
    stage: Mapped[str] = mapped_column(String(32), nullable=False)
    item_label: Mapped[str] = mapped_column(String(240), nullable=False)
    author: Mapped[str] = mapped_column(String(120), default="Demo reviewer", nullable=False)
    entry_type: Mapped[str] = mapped_column(String(32), default="note", nullable=False)
    note_text: Mapped[str] = mapped_column(Text, nullable=False)
    resolved: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
