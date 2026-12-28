"""REST API routes for Fieldwork — Client Onboarding Orchestrator (Live + Demo modes, client RBAC, revision loop & human review)."""

import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.config import settings
from app.database import get_db
from app.models.db_models import (
    Client,
    Evidence,
    Finding,
    Message,
    PeerRequest,
    Plan,
    Report,
    Review,
    Run,
    Task,
    User,
)
from app.models.schemas import (
    ApprovePlanRequest,
    ChatRequest,
    HumanReviewSubmitRequest,
    IntakeRequest,
    NoteCreateRequest,
    PlanRequestChangesRequest,
    PlanResolveBenchmarkRequest,
    ReviewActionRequest,
)
from app.services.auth import create_access_token, get_current_user, verify_password
from app.services.chat import answer_question_async
from app.services.limits import public_limits_snapshot
from app.services.llm import is_llm_configured
from app.services.mcp_adapter import get_allowed_mcp_tools, is_mcp_configured
from app.services.orchestrator import enqueue_run, finalize_after_human_review
from app.services.planner import generate_dynamic_plan
from app.services.sample_data import SAMPLE_CLIENTS
from app.services.url_utils import extract_host, is_valid_https_url

router = APIRouter(prefix="/api", tags=["audit"])


class LoginRequest(BaseModel):
    email: str = Field(min_length=3, max_length=200)
    password: str = Field(min_length=1, max_length=200)


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _require_manager(user: User) -> None:
    if user.role not in {"account_manager", "admin"}:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Read-only reviewer role cannot create or approve audits. Sign in as Account Manager.",
        )


def _require_client_access(client: Client, user: User) -> None:
    """Enforce client-level ownership: owner or reviewer/admin may view; other users blocked."""
    if user.role in {"reviewer", "admin"}:
        return
    if client.owner_user_id and client.owner_user_id != user.id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Access denied to this client's records.")


@router.post("/auth/login", tags=["auth"])
def login(payload: LoginRequest, db: Session = Depends(get_db)) -> dict:
    user = db.query(User).filter(User.email == payload.email.strip().lower()).first()
    if not user or not verify_password(payload.password, user.password_hash):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid email or password.")
    token = create_access_token(user.id, user.email, user.role)
    return {
        "access_token": token,
        "token_type": "bearer",
        "user": {"id": user.id, "email": user.email, "full_name": user.full_name, "role": user.role},
    }


@router.get("/auth/me", tags=["auth"])
def me(user: User = Depends(get_current_user)) -> dict:
    return {"id": user.id, "email": user.email, "full_name": user.full_name, "role": user.role}


def _serialize_plan(plan: Plan, client: Client) -> dict:
    return {
        "id": plan.id,
        "client_id": client.id,
        "client_name": client.name,
        "sample_key": client.sample_key,
        "audit_mode": client.audit_mode,
        "version": plan.version,
        "client_mode": plan.client_mode,
        "status": plan.status,
        "planner_engine": plan.planner_engine,
        "revision_feedback": plan.revision_feedback,
        "objective_summary": plan.objective_summary,
        "specialists": plan.specialists_json,
        "approved_urls": plan.approved_urls_json,
        "approved_hosts": client.approved_hosts_json,
        "authorized_sources": client.authorized_sources_json,
        "benchmark_missing": plan.benchmark_missing,
        "estimated_cost_usd": plan.estimated_cost_usd,
        "budget_cap_usd": plan.budget_cap_usd,
        "overage_approved": plan.overage_approved,
        "approved": plan.approved,
        "approved_by": plan.approved_by,
        "approved_at": plan.approved_at.isoformat() if plan.approved_at else None,
        "limits": public_limits_snapshot(),
    }


@router.get("/limits")
def get_limits() -> dict:
    return public_limits_snapshot()


@router.get("/connectors/status")
def get_connectors_status(db: Session = Depends(get_db)) -> dict:
    pg_status = "connected"
    try:
        db.execute(text("SELECT 1"))
    except Exception:
        pg_status = "unreachable"

    llm_ready = is_llm_configured()
    redis_status = "standby"
    if settings.redis_url:
        try:
            import redis  # type: ignore

            r = redis.from_url(settings.redis_url, socket_connect_timeout=1)
            r.ping()
            redis_status = "connected"
        except Exception:
            redis_status = "unreachable"
    return {
        "connectors": [
            {"id": "postgres", "label": "PostgreSQL / DB", "status": pg_status, "detail": "Live SELECT 1 health check via SQLAlchemy + Alembic"},
            {"id": "redis", "label": "Celery / Redis Queue", "status": redis_status, "detail": f"Mode: {settings.task_queue_mode}"},
            {"id": "http_tools", "label": "Live Web / SEO / Competitor (httpx + BS4)", "status": "live", "detail": "Active in Live Audit mode (SSRF-allowlisted, 10s tool timeout)"},
            {"id": "social_tool", "label": "Social Copy Comparator", "status": "live", "detail": "Analyses all supplied posts & destinations (reach requires Meta/LinkedIn OAuth)"},
            {"id": "mcp", "label": "Website Audit MCP Adapter", "status": "configured" if is_mcp_configured() else "standby", "detail": f"Approved read-only tools: {', '.join(sorted(get_allowed_mcp_tools()))}"},
            {"id": "llm", "label": f"Model API ({settings.llm_provider})", "status": "configured" if llm_ready else "fallback_template", "detail": "Drives planner, verifier, summary & chat when key is set; deterministic fallback otherwise"},
            {"id": "ga4_gsc_ads", "label": "GA4 / GSC / Revenue / Ads APIs", "status": "client_supplied", "detail": "Supply authorized counts in Intake; blank metrics are reported honestly as unavailable"},
        ]
    }


@router.get("/samples")
def list_samples() -> list[dict]:
    out = []
    for key in ("A", "B"):
        s = SAMPLE_CLIENTS[key]
        out.append(
            {
                "key": key,
                "short_label": s["short_label"],
                "name": s["name"],
                "benchmark_label": s["benchmark_label"],
                "intake": s["intake"],
                "plain_objective": s["plain_objective"],
            }
        )
    return out


@router.get("/runs")
def list_runs(db: Session = Depends(get_db), user: User = Depends(get_current_user)) -> list[dict]:
    """List recent audit runs accessible to the signed-in user."""
    q = db.query(Run).order_by(Run.started_at.desc()).limit(25).all()
    out = []
    for r in q:
        c = db.get(Client, r.client_id)
        if not c:
            continue
        if user.role not in {"reviewer", "admin"} and c.owner_user_id and c.owner_user_id != user.id:
            continue
        out.append(
            {
                "id": r.id,
                "client_name": c.name,
                "audit_mode": r.audit_mode,
                "plan_version": r.plan_version,
                "status": r.status,
                "report_locked": r.report_locked,
                "started_at": r.started_at.isoformat(),
            }
        )
    return out


@router.post("/intake", status_code=status.HTTP_201_CREATED)
async def submit_intake(
    payload: IntakeRequest, db: Session = Depends(get_db), user: User = Depends(get_current_user)
) -> dict:
    _require_manager(user)
    if not payload.scope_confirmed:
        raise HTTPException(status_code=400, detail="Please confirm authorization and scope before generating a plan.")

    data = payload.model_dump()
    spec = await generate_dynamic_plan(data, payload.sample_key)
    posts = [p.strip() for p in payload.social_posts if p and p.strip()]
    if payload.social_post.strip() and payload.social_post.strip() not in posts:
        posts.insert(0, payload.social_post.strip())

    # Update existing client (for true v1 -> v2 versioning!) or create new client
    client = db.get(Client, payload.client_id) if payload.client_id else None
    if client:
        _require_client_access(client, user)
        client.name = payload.name.strip()
        client.sample_key = spec["sample_key"]
        client.audit_mode = spec["audit_mode"]
        client.target_url = payload.target_url.strip()
        client.objective = payload.objective.strip()
        client.audience = payload.audience.strip()
        client.market = payload.market.strip()
        client.comparison_url = (payload.comparison_url or "").strip()
        client.social_post = posts[0] if posts else ""
        client.social_posts_json = posts
        client.social_destination = (payload.social_destination or payload.target_url).strip()
        client.notes = (payload.notes or "").strip()
        client.scope_confirmed = payload.scope_confirmed
        client.approved_hosts_json = spec["approved_hosts"]
        client.authorized_sources_json = payload.authorized_sources.model_dump()
    else:
        client = Client(
            id=f"CLI-{uuid.uuid4().hex[:8].upper()}",
            owner_user_id=user.id,
            name=payload.name.strip(),
            sample_key=spec["sample_key"],
            audit_mode=spec["audit_mode"],
            target_url=payload.target_url.strip(),
            objective=payload.objective.strip(),
            audience=payload.audience.strip(),
            market=payload.market.strip(),
            comparison_url=(payload.comparison_url or "").strip(),
            social_post=posts[0] if posts else "",
            social_posts_json=posts,
            social_destination=(payload.social_destination or payload.target_url).strip(),
            notes=(payload.notes or "").strip(),
            scope_confirmed=payload.scope_confirmed,
            approved_hosts_json=spec["approved_hosts"],
            authorized_sources_json=payload.authorized_sources.model_dump(),
        )
        db.add(client)
    db.flush()

    existing_versions = db.query(Plan).filter(Plan.client_id == client.id).count()
    plan = Plan(
        id=f"PLN-{uuid.uuid4().hex[:8].upper()}",
        client_id=client.id,
        version=existing_versions + 1,
        client_mode=spec["client_mode"],
        status="pending_approval",
        planner_engine=spec["planner_engine"],
        objective_summary=spec["objective_summary"],
        specialists_json=spec["specialists"],
        approved_urls_json=spec["approved_urls"],
        benchmark_missing=spec["benchmark_missing"],
        estimated_cost_usd=spec["estimated_cost_usd"],
        budget_cap_usd=payload.budget_cap_usd,
    )
    db.add(plan)
    db.commit()
    db.refresh(plan)
    return _serialize_plan(plan, client)


@router.post("/plans/{plan_id}/request-changes", status_code=status.HTTP_201_CREATED)
async def request_plan_changes(
    plan_id: str,
    payload: PlanRequestChangesRequest,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    """Human review loop: 'Changes requested' regenerates Plan v(N+1) incorporating reviewer feedback."""
    _require_manager(user)
    old_plan = db.get(Plan, plan_id)
    if not old_plan:
        raise HTTPException(status_code=404, detail="Plan not found.")
    client = db.get(Client, old_plan.client_id)
    if not client:
        raise HTTPException(status_code=404, detail="Client not found.")
    _require_client_access(client, user)
    if old_plan.approved:
        raise HTTPException(status_code=400, detail="Cannot revise an already approved plan. Submit a new intake.")

    old_plan.status = "changes_requested"
    intake_dict = {
        "name": client.name,
        "audit_mode": client.audit_mode,
        "target_url": client.target_url,
        "objective": client.objective,
        "audience": client.audience,
        "market": client.market,
        "comparison_url": client.comparison_url or "",
        "social_post": client.social_post,
        "social_posts": client.social_posts_json or [],
        "social_destination": client.social_destination,
        "notes": client.notes or "",
        "authorized_sources": client.authorized_sources_json or {},
    }
    spec = await generate_dynamic_plan(intake_dict, client.sample_key, revision_feedback=payload.feedback)
    existing_versions = db.query(Plan).filter(Plan.client_id == client.id).count()
    new_plan = Plan(
        id=f"PLN-{uuid.uuid4().hex[:8].upper()}",
        client_id=client.id,
        version=existing_versions + 1,
        client_mode=spec["client_mode"],
        status="pending_approval",
        planner_engine=spec["planner_engine"],
        revision_feedback=payload.feedback.strip(),
        objective_summary=spec["objective_summary"],
        specialists_json=spec["specialists"],
        approved_urls_json=spec["approved_urls"],
        benchmark_missing=spec["benchmark_missing"],
        estimated_cost_usd=spec["estimated_cost_usd"],
        budget_cap_usd=old_plan.budget_cap_usd,
    )
    db.add(new_plan)
    db.commit()
    db.refresh(new_plan)
    return _serialize_plan(new_plan, client)


@router.post("/plans/{plan_id}/resolve-benchmark")
def resolve_benchmark(
    plan_id: str,
    payload: PlanResolveBenchmarkRequest,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    _require_manager(user)
    plan = db.get(Plan, plan_id)
    if not plan:
        raise HTTPException(status_code=404, detail="Plan not found.")
    client = db.get(Client, plan.client_id)
    if not client:
        raise HTTPException(status_code=404, detail="Client not found.")
    _require_client_access(client, user)

    url = ""
    label = "Approved competitor benchmark"
    if payload.benchmark_url and payload.benchmark_url.strip():
        if not is_valid_https_url(payload.benchmark_url):
            raise HTTPException(status_code=400, detail="Benchmark URL must be a valid public https:// URL.")
        url = payload.benchmark_url.strip()
    elif payload.use_sample_benchmark and client.sample_key in SAMPLE_CLIENTS:
        sample = SAMPLE_CLIENTS[client.sample_key]
        url = sample["intake"]["comparison_url"]
        label = sample["benchmark_label"]

    if url:
        client.comparison_url = url
        hosts = set(client.approved_hosts_json or [])
        hosts.add(extract_host(url))
        client.approved_hosts_json = sorted(hosts)
        urls = list(plan.approved_urls_json or [])
        if not any(u.get("url") == url for u in urls):
            urls.append({"label": label, "url": url, "approved": True})
        plan.approved_urls_json = urls
        plan.benchmark_missing = False
        db.commit()
    return _serialize_plan(plan, client)


@router.post("/plans/{plan_id}/approve", status_code=status.HTTP_202_ACCEPTED)
def approve_plan(
    plan_id: str,
    payload: ApprovePlanRequest,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    _require_manager(user)
    plan = db.get(Plan, plan_id)
    if not plan:
        raise HTTPException(status_code=404, detail="Plan not found.")
    client = db.get(Client, plan.client_id)
    if not client:
        raise HTTPException(status_code=404, detail="Client not found.")
    _require_client_access(client, user)

    idem_key = payload.idempotency_key or f"appr-{plan.id}-v{plan.version}"
    existing_run = db.query(Run).filter(Run.idempotency_key == idem_key).first()
    if existing_run:
        return {"run_id": existing_run.id, "status": existing_run.status, "idempotent_replay": True}

    if plan.estimated_cost_usd > settings.max_cost_usd_per_run:
        raise HTTPException(
            status_code=400,
            detail=f"Estimated cost ${plan.estimated_cost_usd:.2f} exceeds hard max ${settings.max_cost_usd_per_run:.2f}.",
        )
    if plan.benchmark_missing and client.audit_mode == "demo":
        raise HTTPException(status_code=400, detail="Resolve the missing benchmark before approving.")
    if payload.budget_cap_usd < plan.estimated_cost_usd and not payload.overage_approved:
        raise HTTPException(
            status_code=400,
            detail=f"Estimated cost ${plan.estimated_cost_usd:.2f} exceeds cap ${payload.budget_cap_usd:.2f}. Explicit overage approval required.",
        )

    plan.approved = True
    plan.status = "approved"
    plan.approved_by = user.full_name
    plan.approved_at = _utcnow()
    plan.budget_cap_usd = payload.budget_cap_usd
    plan.overage_approved = payload.overage_approved
    plan.idempotency_key = idem_key

    prefix = "LIVE" if client.audit_mode == "live" else (client.sample_key or "D")
    run_id = f"RUN-{prefix}-{uuid.uuid4().hex[:6].upper()}"
    scenario = "live" if client.audit_mode == "live" else (payload.scenario if payload.scenario != "live" else "timeout")
    limits = public_limits_snapshot()
    run = Run(
        id=run_id,
        client_id=client.id,
        plan_id=plan.id,
        plan_version=plan.version,
        audit_mode=client.audit_mode,
        idempotency_key=idem_key,
        scenario=scenario,
        no_peer_reply=payload.no_peer_reply,
        speed=payload.speed,
        status="running",
        max_workers_cap=limits["concurrency"]["max_concurrent_workers"],
    )
    db.add(run)
    db.flush()

    for spec in ("website", "seo", "social", "competitors"):
        db.add(
            Task(
                id=f"{run_id}:{spec}",
                run_id=run_id,
                specialist=spec,
                status="queued",
                attempts=0,
                max_attempts=1 + settings.max_retries_per_task,
                current_tool="Queued",
                segments_json=[],
                retry_policy_json={
                    "max_retries": settings.max_retries_per_task,
                    "attempt_timeout_sec": settings.attempt_timeout_sec,
                    "tool_timeout_sec": settings.tool_timeout_sec,
                },
            )
        )

    db.add(
        Review(
            id=f"REV-{uuid.uuid4().hex[:8]}",
            run_id=run_id,
            stage="plan",
            item_label=f"Plan v{plan.version}",
            author=user.full_name,
            entry_type="decision",
            note_text=f"Approved plan v{plan.version} ({client.audit_mode.upper()} mode, scenario={scenario}). Run {run_id} queued.",
        )
    )
    db.commit()

    dispatch_mode = enqueue_run(run_id)
    return {
        "run_id": run_id,
        "audit_mode": client.audit_mode,
        "status": "running",
        "dispatch_mode": dispatch_mode,
        "idempotency_key": idem_key,
        "idempotent_replay": False,
    }


@router.post("/runs/{run_id}/human-review")
async def submit_human_review(
    run_id: str,
    payload: HumanReviewSubmitRequest,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    """Resolve paused 'needs_review' decisions and lock the final verified report."""
    _require_manager(user)
    run = db.get(Run, run_id)
    if not run:
        raise HTTPException(status_code=404, detail="Run not found.")
    client = db.get(Client, run.client_id)
    if client:
        _require_client_access(client, user)
    if run.report_locked:
        return {"run_id": run_id, "status": run.status, "report_locked": True}

    report = await finalize_after_human_review(
        run_id=run_id,
        decisions=[d.model_dump() for d in payload.decisions],
        reviewer_name=user.full_name,
        summary_note=payload.summary_note,
    )
    db.expire_all()
    refreshed = db.get(Run, run_id)
    return {
        "run_id": run_id,
        "status": refreshed.status if refreshed else "completed",
        "report_locked": bool(report),
    }


@router.get("/runs/{run_id}")
def get_run_status(run_id: str, db: Session = Depends(get_db), user: User = Depends(get_current_user)) -> dict:
    run = db.get(Run, run_id)
    if not run:
        raise HTTPException(status_code=404, detail="Run not found.")
    client = db.get(Client, run.client_id)
    if client:
        _require_client_access(client, user)
    tasks = db.query(Task).filter(Task.run_id == run_id).all()
    pr = db.query(PeerRequest).filter(PeerRequest.run_id == run_id).first()
    return {
        "id": run.id,
        "client_id": run.client_id,
        "client_name": client.name if client else "",
        "audit_mode": run.audit_mode,
        "sample_key": client.sample_key if client else None,
        "plan_version": run.plan_version,
        "idempotency_key": run.idempotency_key,
        "scenario": run.scenario,
        "no_peer_reply": run.no_peer_reply,
        "status": run.status,
        "report_locked": run.report_locked,
        "review_required": run.review_required,
        "review_decisions": run.review_decisions_json,
        "verification": run.verification_json,
        "guardrails": {
            "peer_questions_used": run.peer_questions_used,
            "peer_hops_used": run.peer_hops_used,
            "orchestrator_loops_used": run.orchestrator_loops_used,
            "max_workers_cap": run.max_workers_cap,
            "late_writes_rejected": run.late_writes_rejected,
        },
        "tasks": [
            {
                "id": t.id,
                "specialist": t.specialist,
                "status": t.status,
                "attempts": t.attempts,
                "max_attempts": t.max_attempts,
                "current_tool": t.current_tool,
                "elapsed_sec": t.elapsed_sec,
                "measured_duration_sec": t.measured_duration_sec,
                "retry_policy": t.retry_policy_json,
                "tool_calls": t.tool_calls_json,
                "error_code": t.error_code,
                "error_message": t.error_message,
                "segments": t.segments_json,
                "raw_observation": t.raw_observation_json,
            }
            for t in tasks
        ],
        "peer_request": (
            {
                "request_code": pr.request_code,
                "from_agent": pr.from_agent,
                "to_agent": pr.to_agent,
                "hop_number": pr.hop_number,
                "question": pr.question,
                "deadline_sec": pr.deadline_sec,
                "status": pr.status,
                "answer_text": pr.answer_text,
                "evidence_code": pr.evidence_code,
            }
            if pr
            else None
        ),
        "events": run.events_json,
        "limits": public_limits_snapshot(),
    }


@router.get("/runs/{run_id}/report")
def get_report(run_id: str, db: Session = Depends(get_db), user: User = Depends(get_current_user)) -> dict:
    run = db.get(Run, run_id)
    if not run:
        raise HTTPException(status_code=404, detail="Run not found.")
    client = db.get(Client, run.client_id)
    if client:
        _require_client_access(client, user)
    report = db.query(Report).filter(Report.run_id == run_id).first()
    if not report:
        raise HTTPException(status_code=202, detail="Report is still being prepared or awaits human review.")

    findings = db.query(Finding).filter(Finding.run_id == run_id).order_by(Finding.rank_order).all()
    evidence = db.query(Evidence).filter(Evidence.run_id == run_id).all()
    reviews = db.query(Review).filter(Review.run_id == run_id).order_by(Review.created_at).all()
    messages = db.query(Message).filter(Message.run_id == run_id).order_by(Message.created_at).all()
    tasks = db.query(Task).filter(Task.run_id == run_id).all()
    pr = db.query(PeerRequest).filter(PeerRequest.run_id == run_id).first()

    return {
        "id": report.id,
        "run_id": run.id,
        "audit_mode": report.audit_mode,
        "idempotency_key": run.idempotency_key,
        "plan_version": report.plan_version,
        "client": {
            "id": client.id if client else "",
            "name": client.name if client else "",
            "sample_key": client.sample_key if client else None,
            "objective": client.objective if client else "",
            "market": client.market if client else "",
            "audience": client.audience if client else "",
            "approved_hosts": client.approved_hosts_json if client else [],
        },
        "coverage_status": report.coverage_status,
        "completion_count": report.completion_count,
        "total_count": report.total_count,
        "raw_observation_count": report.raw_observation_count,
        "action_count": report.action_count,
        "limitations": report.limitations_json,
        "merge_groups": report.merge_groups_json,
        "data_coverage": report.data_coverage_json,
        "verification": report.verification_json,
        "metric": report.metric_json,
        "missing_metric_reason": report.missing_metric_reason,
        "summary_markdown": report.summary_markdown,
        "tasks": [
            {
                "specialist": t.specialist,
                "status": t.status,
                "attempts": t.attempts,
                "elapsed_sec": t.elapsed_sec,
                "measured_duration_sec": t.measured_duration_sec,
                "tool_calls": t.tool_calls_json,
                "error_code": t.error_code,
                "error_message": t.error_message,
                "raw_observation": t.raw_observation_json,
            }
            for t in tasks
        ],
        "peer_request": (
            {
                "request_code": pr.request_code,
                "from_agent": pr.from_agent,
                "to_agent": pr.to_agent,
                "question": pr.question,
                "status": pr.status,
                "answer_text": pr.answer_text,
                "evidence_code": pr.evidence_code,
            }
            if pr
            else None
        ),
        "findings": [
            {
                "id": f.id,
                "group_key": f.group_key,
                "normalized_url": f.normalized_url,
                "issue_code": f.issue_code,
                "component": f.component,
                "priority": f.priority,
                "priority_reason": f.priority_reason,
                "title": f.title,
                "observed_fact": f.observed_fact,
                "business_relevance": f.business_relevance,
                "proposed_next_step": f.proposed_next_step,
                "owner": f.owner,
                "contributing_agents": f.contributing_agents_json,
                "evidence_codes": f.evidence_codes_json,
                "peer_context_code": f.peer_context_code,
                "is_merged": f.is_merged,
                "has_disagreement": f.has_disagreement,
                "disagreement_note": f.disagreement_note,
                "raw_observations": f.raw_observations_json,
                "review_status": f.review_status,
            }
            for f in findings
        ],
        "evidence": {
            e.code: {
                "code": e.code,
                "kind": e.kind,
                "kind_label": e.kind_label,
                "label": e.label,
                "source_url": e.source_url,
                "url_approved": e.url_approved,
                "page_section": e.page_section,
                "captured_date": e.captured_date,
                "observation_text": e.observation_text,
                "arithmetic": e.arithmetic,
                "disclaimer": e.disclaimer,
                "is_peer_context": e.is_peer_context,
            }
            for e in evidence
        },
        "reviews": [
            {
                "id": r.id,
                "finding_id": r.finding_id,
                "stage": r.stage,
                "item_label": r.item_label,
                "author": r.author,
                "entry_type": r.entry_type,
                "note_text": r.note_text,
                "resolved": r.resolved,
                "created_at": r.created_at.isoformat(),
            }
            for r in reviews
        ],
        "messages": [
            {
                "id": m.id,
                "role": m.role,
                "content": m.content,
                "citations": m.citations_json,
                "created_at": m.created_at.isoformat(),
            }
            for m in messages
        ],
    }


@router.post("/runs/{run_id}/findings/{finding_id}/review")
def update_finding_review(
    run_id: str,
    finding_id: str,
    payload: ReviewActionRequest,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    finding = db.query(Finding).filter(Finding.id == finding_id, Finding.run_id == run_id).first()
    if not finding:
        raise HTTPException(status_code=404, detail="Finding not found.")
    run = db.get(Run, run_id)
    if run:
        client = db.get(Client, run.client_id)
        if client:
            _require_client_access(client, user)

    if payload.status == "resolved":
        finding.review_status = "reviewed"
        db.query(Review).filter(Review.finding_id == finding_id, Review.entry_type == "flag").update({"resolved": True})
        entry_type = "resolved"
        default_text = "Flag resolved by reviewer."
    elif payload.status == "flagged":
        finding.review_status = "flagged"
        entry_type = "flag"
        default_text = "Flagged for follow-up — kept open until resolved."
    else:
        finding.review_status = "reviewed"
        db.query(Review).filter(Review.finding_id == finding_id, Review.entry_type == "flag").update({"resolved": True})
        entry_type = "decision"
        default_text = "Marked reviewed (source facts unchanged)."

    db.add(
        Review(
            id=f"REV-{uuid.uuid4().hex[:8]}",
            run_id=run_id,
            finding_id=finding.id,
            stage="report",
            item_label=f"{finding.priority} · {finding.title}",
            author=user.full_name,
            entry_type=entry_type,
            note_text=payload.note_text or default_text,
            resolved=(entry_type != "flag"),
        )
    )
    db.commit()
    return {"finding_id": finding.id, "review_status": finding.review_status}


@router.post("/runs/{run_id}/notes", status_code=status.HTTP_201_CREATED)
def add_note(
    run_id: str,
    payload: NoteCreateRequest,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    run = db.get(Run, run_id)
    if not run:
        raise HTTPException(status_code=404, detail="Run not found.")
    client = db.get(Client, run.client_id)
    if client:
        _require_client_access(client, user)
    note = Review(
        id=f"REV-{uuid.uuid4().hex[:8]}",
        run_id=run_id,
        finding_id=payload.finding_id,
        stage=payload.stage,
        item_label=payload.item_label,
        author=user.full_name,
        entry_type=payload.entry_type,
        note_text=payload.note_text,
        resolved=(payload.entry_type != "flag"),
    )
    db.add(note)
    db.commit()
    return {"id": note.id, "created_at": note.created_at.isoformat()}


@router.post("/runs/{run_id}/chat")
async def ask_report_chat(
    run_id: str,
    payload: ChatRequest,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    run = db.get(Run, run_id)
    report = db.query(Report).filter(Report.run_id == run_id).first()
    if not run or not report:
        raise HTTPException(status_code=404, detail="Completed report not found for this run.")
    client = db.get(Client, run.client_id)
    if client:
        _require_client_access(client, user)

    findings_rows = db.query(Finding).filter(Finding.run_id == run_id).order_by(Finding.rank_order).all()
    tasks_rows = db.query(Task).filter(Task.run_id == run_id).all()
    ev_rows = db.query(Evidence).filter(Evidence.run_id == run_id).all()
    pr = db.query(PeerRequest).filter(PeerRequest.run_id == run_id).first()

    ev_map = {e.code: {"label": e.label, "observation_text": e.observation_text} for e in ev_rows}
    findings_dicts = [
        {
            "title": f.title,
            "priority": f.priority,
            "priority_reason": f.priority_reason,
            "owner": f.owner,
            "observed_fact": f.observed_fact,
            "evidence_codes": f.evidence_codes_json,
            "peer_context_code": f.peer_context_code,
        }
        for f in findings_rows
    ]
    tasks_dicts = [{"specialist": t.specialist, "status": t.status, "attempts": t.attempts} for t in tasks_rows]
    pr_dict = (
        {
            "request_code": pr.request_code,
            "from_agent": pr.from_agent,
            "to_agent": pr.to_agent,
            "question": pr.question,
            "status": pr.status,
            "answer_text": pr.answer_text,
            "evidence_code": pr.evidence_code,
        }
        if pr
        else None
    )

    user_msg = Message(id=f"MSG-{uuid.uuid4().hex[:10]}", run_id=run_id, role="user", content=payload.question, citations_json=[])
    db.add(user_msg)

    reply_text, citations = await answer_question_async(
        question=payload.question,
        run_id=run_id,
        client_name=client.name if client else "",
        audit_mode=report.audit_mode,
        report_status=report.coverage_status,
        findings=findings_dicts,
        merge_groups=report.merge_groups_json,
        tasks=tasks_dicts,
        peer_request=pr_dict,
        evidence_map=ev_map,
        metric=report.metric_json,
        data_coverage=report.data_coverage_json,
        verification=report.verification_json,
    )
    bot_msg = Message(id=f"MSG-{uuid.uuid4().hex[:10]}", run_id=run_id, role="assistant", content=reply_text, citations_json=citations)
    db.add(bot_msg)
    db.commit()
    return {
        "reply": {
            "id": bot_msg.id,
            "role": "assistant",
            "content": reply_text,
            "citations": citations,
            "created_at": bot_msg.created_at.isoformat(),
        }
    }
