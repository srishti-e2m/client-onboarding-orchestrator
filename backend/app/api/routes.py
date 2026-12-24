"""REST API routes for Fieldwork — Client Onboarding Orchestrator."""

import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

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
    IntakeRequest,
    NoteCreateRequest,
    PlanResolveBenchmarkRequest,
    ReviewActionRequest,
)
from app.config import settings
from app.services.auth import create_access_token, get_current_user, verify_password
from app.services.chat import answer_question
from app.services.limits import public_limits_snapshot
from app.services.mcp_adapter import get_allowed_mcp_tools, is_mcp_configured
from app.services.orchestrator import enqueue_run
from app.services.planner import build_plan_spec
from app.services.sample_data import SAMPLE_CLIENTS

router = APIRouter(prefix="/api", tags=["audit"])


class LoginRequest(BaseModel):
    email: str = Field(min_length=3, max_length=200)
    password: str = Field(min_length=1, max_length=200)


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


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _serialize_plan(plan: Plan, client: Client) -> dict:
    return {
        "id": plan.id,
        "client_id": client.id,
        "client_name": client.name,
        "sample_key": client.sample_key,
        "version": plan.version,
        "client_mode": plan.client_mode,
        "objective_summary": plan.objective_summary,
        "specialists": plan.specialists_json,
        "approved_urls": plan.approved_urls_json,
        "approved_hosts": client.approved_hosts_json,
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
    """Expose explicit anti-loop, concurrency, timeout and budget caps."""
    return public_limits_snapshot()


@router.get("/connectors/status")
def get_connectors_status(db: Session = Depends(get_db)) -> dict:
    """Honest, real-time connector readiness report (never fakes unconfigured integrations)."""
    from sqlalchemy import text

    pg_status = "connected"
    try:
        db.execute(text("SELECT 1"))
    except Exception:
        pg_status = "unreachable"

    llm_ready = (
        (settings.llm_provider == "openai" and bool(settings.openai_api_key))
        or (settings.llm_provider == "gemini" and bool(settings.gemini_api_key))
    )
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
            {"id": "redis", "label": "Redis Queue + Worker", "status": redis_status, "detail": "Async job queue (falls back to bounded semaphore if offline)"},
            {"id": "http_tools", "label": "Web / SEO / Competitor (httpx + BS4)", "status": "live" if settings.live_fetch_enabled else "demo_snapshot", "detail": "SSRF-allowlisted read-only scraper (10s timeout)"},
            {"id": "social_tool", "label": "Social Comparator", "status": "live", "detail": "Real copy & destination URL analyzer (no private API needed)"},
            {"id": "mcp", "label": "Website Audit MCP Adapter", "status": "configured" if is_mcp_configured() else "standby", "detail": f"Approved read-only tools: {', '.join(sorted(get_allowed_mcp_tools()))}"},
            {"id": "llm", "label": f"Model API ({settings.llm_provider})", "status": "configured" if llm_ready else "fallback_template", "detail": "Server-side OpenAI/Gemini with 20s timeout & template fallback"},
            {"id": "ads", "label": "Paid Ads (Meta / Google)", "status": "out_of_scope", "detail": "Requires client OAuth tokens; never fabricated"},
        ]
    }


@router.get("/samples")
def list_samples(db: Session = Depends(get_db)) -> list[dict]:
    """Return seeded sample briefs (falls back cleanly to SAMPLE_CLIENTS)."""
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


@router.post("/intake", status_code=status.HTTP_201_CREATED)
def submit_intake(
    payload: IntakeRequest, db: Session = Depends(get_db), _user: User = Depends(get_current_user)
) -> dict:
    if not payload.scope_confirmed:
        raise HTTPException(status_code=400, detail="Please confirm the sources are in scope before generating a plan.")

    data = payload.model_dump()
    spec = build_plan_spec(data, payload.sample_key)

    client_id = f"CLI-{uuid.uuid4().hex[:8].upper()}"
    client = Client(
        id=client_id,
        name=payload.name.strip(),
        sample_key=spec["sample_key"],
        target_url=payload.target_url.strip(),
        objective=payload.objective.strip(),
        audience=payload.audience.strip(),
        market=payload.market.strip(),
        comparison_url=(payload.comparison_url or "").strip(),
        social_post=payload.social_post.strip(),
        social_destination=payload.social_destination.strip(),
        notes=(payload.notes or "").strip(),
        scope_confirmed=payload.scope_confirmed,
        approved_hosts_json=spec["approved_hosts"],
    )
    db.add(client)
    db.flush()

    existing_versions = db.query(Plan).filter(Plan.client_id == client_id).count()
    plan = Plan(
        id=f"PLN-{uuid.uuid4().hex[:8].upper()}",
        client_id=client_id,
        version=existing_versions + 1,
        client_mode=spec["client_mode"],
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


@router.post("/plans/{plan_id}/resolve-benchmark")
def resolve_benchmark(
    plan_id: str,
    payload: PlanResolveBenchmarkRequest,
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_user),
) -> dict:
    plan = db.get(Plan, plan_id)
    if not plan:
        raise HTTPException(status_code=404, detail="Plan not found.")
    client = db.get(Client, plan.client_id)
    if not client:
        raise HTTPException(status_code=404, detail="Client not found.")
    sample = SAMPLE_CLIENTS.get(client.sample_key or "A", SAMPLE_CLIENTS["A"])
    if payload.use_sample_benchmark:
        from app.services.url_utils import extract_host

        url = sample["intake"]["comparison_url"]
        client.comparison_url = url
        hosts = set(client.approved_hosts_json or [])
        hosts.add(extract_host(url))
        client.approved_hosts_json = sorted(hosts)
        urls = list(plan.approved_urls_json or [])
        if not any(u.get("url") == url for u in urls):
            urls.append({"label": sample["benchmark_label"], "url": url, "approved": True})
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
    plan = db.get(Plan, plan_id)
    if not plan:
        raise HTTPException(status_code=404, detail="Plan not found.")
    client = db.get(Client, plan.client_id)
    if not client:
        raise HTTPException(status_code=404, detail="Client not found.")

    # Idempotency check: duplicate clicks return the exact same run_id
    idem_key = payload.idempotency_key or f"appr-{plan.id}-v{plan.version}"
    existing_run = db.query(Run).filter(Run.idempotency_key == idem_key).first()
    if existing_run:
        return {"run_id": existing_run.id, "status": existing_run.status, "idempotent_replay": True}

    if plan.client_mode == "custom":
        raise HTTPException(
            status_code=400,
            detail="Custom briefs are preview-only in demo mode. Restore a sample brief before running.",
        )
    if plan.benchmark_missing:
        raise HTTPException(status_code=400, detail="Resolve the missing benchmark before approving.")
    if payload.budget_cap_usd < plan.estimated_cost_usd and not payload.overage_approved:
        raise HTTPException(
            status_code=400,
            detail=f"Estimated cost ${plan.estimated_cost_usd:.2f} exceeds cap ${payload.budget_cap_usd:.2f}. Explicit overage approval required.",
        )

    plan.approved = True
    plan.approved_by = user.full_name
    plan.approved_at = _utcnow()
    plan.budget_cap_usd = payload.budget_cap_usd
    plan.overage_approved = payload.overage_approved
    plan.idempotency_key = idem_key

    run_id = f"RUN-{client.sample_key or 'X'}-{uuid.uuid4().hex[:6].upper()}"
    limits = public_limits_snapshot()
    run = Run(
        id=run_id,
        client_id=client.id,
        plan_id=plan.id,
        plan_version=plan.version,
        idempotency_key=idem_key,
        scenario=payload.scenario,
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
                max_attempts=2 if (spec == "social" and payload.scenario == "timeout") else 1,
                current_tool="Queued",
                segments_json=[],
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
            note_text=f"Approved plan v{plan.version} (scenario={payload.scenario}, no_peer_reply={payload.no_peer_reply}). Run {run_id} queued.",
        )
    )
    db.commit()

    dispatch_mode = enqueue_run(run_id)
    return {
        "run_id": run_id,
        "status": "running",
        "dispatch_mode": dispatch_mode,
        "idempotency_key": idem_key,
        "idempotent_replay": False,
    }


@router.get("/runs/{run_id}")
def get_run_status(run_id: str, db: Session = Depends(get_db), _user: User = Depends(get_current_user)) -> dict:
    run = db.get(Run, run_id)
    if not run:
        raise HTTPException(status_code=404, detail="Run not found.")
    client = db.get(Client, run.client_id)
    tasks = db.query(Task).filter(Task.run_id == run_id).all()
    pr = db.query(PeerRequest).filter(PeerRequest.run_id == run_id).first()
    return {
        "id": run.id,
        "client_id": run.client_id,
        "client_name": client.name if client else "",
        "sample_key": client.sample_key if client else None,
        "plan_version": run.plan_version,
        "idempotency_key": run.idempotency_key,
        "scenario": run.scenario,
        "no_peer_reply": run.no_peer_reply,
        "status": run.status,
        "report_locked": run.report_locked,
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
def get_report(run_id: str, db: Session = Depends(get_db), _user: User = Depends(get_current_user)) -> dict:
    run = db.get(Run, run_id)
    if not run:
        raise HTTPException(status_code=404, detail="Run not found.")
    report = db.query(Report).filter(Report.run_id == run_id).first()
    if not report:
        raise HTTPException(status_code=202, detail="Report is still being prepared.")

    client = db.get(Client, run.client_id)
    findings = db.query(Finding).filter(Finding.run_id == run_id).order_by(Finding.rank_order).all()
    evidence = db.query(Evidence).filter(Evidence.run_id == run_id).all()
    reviews = db.query(Review).filter(Review.run_id == run_id).order_by(Review.created_at).all()
    messages = db.query(Message).filter(Message.run_id == run_id).order_by(Message.created_at).all()
    tasks = db.query(Task).filter(Task.run_id == run_id).all()
    pr = db.query(PeerRequest).filter(PeerRequest.run_id == run_id).first()

    return {
        "id": report.id,
        "run_id": run.id,
        "idempotency_key": run.idempotency_key,
        "plan_version": report.plan_version,
        "client": {
            "id": client.id,
            "name": client.name,
            "sample_key": client.sample_key,
            "objective": client.objective,
            "approved_hosts": client.approved_hosts_json,
        },
        "coverage_status": report.coverage_status,
        "completion_count": report.completion_count,
        "total_count": report.total_count,
        "raw_observation_count": report.raw_observation_count,
        "action_count": report.action_count,
        "limitations": report.limitations_json,
        "merge_groups": report.merge_groups_json,
        "metric": report.metric_json,
        "missing_metric_reason": report.missing_metric_reason,
        "summary_markdown": report.summary_markdown,
        "tasks": [
            {
                "specialist": t.specialist,
                "status": t.status,
                "attempts": t.attempts,
                "elapsed_sec": t.elapsed_sec,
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
    if not db.get(Run, run_id):
        raise HTTPException(status_code=404, detail="Run not found.")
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
def ask_report_chat(
    run_id: str,
    payload: ChatRequest,
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_user),
) -> dict:
    run = db.get(Run, run_id)
    report = db.query(Report).filter(Report.run_id == run_id).first()
    if not run or not report:
        raise HTTPException(status_code=404, detail="Completed report not found for this run.")
    client = db.get(Client, run.client_id)
    findings_rows = db.query(Finding).filter(Finding.run_id == run_id).order_by(Finding.rank_order).all()
    tasks_rows = db.query(Task).filter(Task.run_id == run_id).all()
    ev_rows = db.query(Evidence).filter(Evidence.run_id == run_id).all()
    pr = db.query(PeerRequest).filter(PeerRequest.run_id == run_id).first()

    ev_map = {e.code: {"label": e.label} for e in ev_rows}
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

    reply_text, citations = answer_question(
        question=payload.question,
        run_id=run_id,
        client_name=client.name if client else "",
        sample_key=client.sample_key if client else None,
        report_status=report.coverage_status,
        findings=findings_dicts,
        merge_groups=report.merge_groups_json,
        tasks=tasks_dicts,
        peer_request=pr_dict,
        evidence_map=ev_map,
        metric=report.metric_json,
    )
    bot_msg = Message(id=f"MSG-{uuid.uuid4().hex[:10]}", run_id=run_id, role="assistant", content=reply_text, citations_json=citations)
    db.add(bot_msg)
    db.commit()
    return {
        "reply": {"id": bot_msg.id, "role": "assistant", "content": reply_text, "citations": citations, "created_at": bot_msg.created_at.isoformat()}
    }
