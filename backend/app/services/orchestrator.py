"""
Corrected Multi-Agent Orchestrator:
- Cleanly separates LIVE mode (any public HTTPS business, fresh evidence, real tools, measured timings)
  from DEMO mode (transparently labeled curated showcase for mentor walkthroughs).
- settle_run() ALWAYS reads persisted Task.raw_observation_json from the database — never injects sample data!
- Every specialist has its own timeout, retry policy (temporary failures only), and measured wall-clock time.
- Runs dynamic peer cross-check ONLY when needed (bounded by MAX_PEER_HOPS=1 & MAX_PEER_QUESTIONS=1).
- Runs Reasoning & Verification after deterministic code merge; routes to Human Review (needs_review)
  when conflicts or material partial-live decisions arise.
- Creates an explicit Report(coverage_status='failed') when 0/4 specialists succeed.
- Includes stale-run recovery for crashed workers.
"""

import asyncio
import json
import logging
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy.orm import Session

from app.config import settings
from app.database import SessionLocal
from app.models.db_models import Client, Evidence, Finding, Message, PeerRequest, Report, Run, Task
from app.services.limits import GuardrailViolation, RunBudgetTracker
from app.services.llm import maybe_polish_summary
from app.services.merger import merge_and_rank
from app.services.sample_data import SAMPLE_CLIENTS
from app.services.specialists import run_live_specialist
from app.services.verifier import build_data_coverage_matrix, verify_and_reason

logger = logging.getLogger(__name__)
REDIS_QUEUE_KEY = "fieldwork:run_queue"

_run_semaphores: dict[int, asyncio.Semaphore] = {}
_active_tasks: set[asyncio.Task] = set()


def _get_run_semaphore() -> asyncio.Semaphore:
    loop_id = id(asyncio.get_running_loop())
    sem = _run_semaphores.get(loop_id)
    if sem is None:
        sem = asyncio.Semaphore(settings.max_concurrent_runs)
        _run_semaphores[loop_id] = sem
    return sem


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _append_event(
    run_id: str,
    time_sec: float,
    actor: str,
    message: str,
    tag: str = "info",
    evidence: list[str] | None = None,
    detail: str | None = None,
) -> None:
    with SessionLocal() as db:
        run = db.get(Run, run_id)
        if not run:
            return
        events = list(run.events_json or [])
        events.append(
            {
                "id": f"LOG-{len(events) + 1}",
                "time_sec": round(time_sec, 2),
                "actor": actor,
                "message": message,
                "tag": tag,
                "evidence_codes": evidence or [],
                "detail": detail,
            }
        )
        run.events_json = events
        db.commit()


def _extract_task_observations(raw_val) -> list[dict]:
    """Normalize Task.raw_observation_json (list for multi-obs live tasks, dict for single-obs demo)."""
    if not raw_val:
        return []
    if isinstance(raw_val, list):
        return [x for x in raw_val if isinstance(x, dict)]
    if isinstance(raw_val, dict):
        if isinstance(raw_val.get("observations"), list):
            return [x for x in raw_val["observations"] if isinstance(x, dict)]
        return [raw_val]
    return []


def enqueue_run(run_id: str) -> str:
    """
    Dispatch run_id via:
    1. Celery + Redis broker when TASK_QUEUE_MODE=celery and REDIS_URL is configured.
    2. Lightweight Redis list queue when REDIS_URL is configured.
    3. Bounded in-process async pool (daemon thread fallback for sync endpoints/CI).
    """
    if settings.redis_url and settings.task_queue_mode.lower() == "celery":
        try:
            from app.services.celery_app import execute_run_task

            execute_run_task.delay(run_id)
            logger.info("Dispatched run %s via Celery broker", run_id)
            return "celery_redis"
        except Exception as exc:
            logger.exception("Celery dispatch failed (%s); falling back to bounded async pool for %s", exc, run_id)
    elif settings.redis_url:
        try:
            import redis  # type: ignore

            r = redis.from_url(settings.redis_url, socket_connect_timeout=2)
            r.rpush(REDIS_QUEUE_KEY, json.dumps({"run_id": run_id}))
            logger.info("Enqueued run %s onto Redis queue %s", run_id, REDIS_QUEUE_KEY)
            return "redis_queue"
        except Exception as exc:
            logger.warning("Redis unavailable (%s); falling back to bounded async pool for %s", exc, run_id)

    try:
        loop = asyncio.get_running_loop()
        task = loop.create_task(execute_run(run_id))
        _active_tasks.add(task)
        task.add_done_callback(_active_tasks.discard)
    except RuntimeError:
        thread = threading.Thread(
            target=lambda: asyncio.run(execute_run(run_id)),
            name=f"fieldwork-run-{run_id}",
            daemon=True,
        )
        thread.start()
    return "async_semaphore_pool"


async def recover_stale_runs() -> int:
    """Recover runs abandoned in 'running' past the hard run timeout (e.g. after worker crash)."""
    cutoff = _utcnow() - timedelta(seconds=settings.run_timeout_sec + 30)
    stale_ids: list[str] = []
    with SessionLocal() as db:
        rows = db.query(Run).filter(Run.status == "running", Run.report_locked.is_(False), Run.started_at < cutoff).all()
        for r in rows:
            stale_ids.append(r.id)
            for t in db.query(Task).filter(Task.run_id == r.id).all():
                if t.status in {"queued", "running", "retrying"}:
                    t.status = "timed_out"
                    t.error_code = "WORKER_RECOVERY_TIMEOUT"
                    t.error_message = "Recovered after worker restart or hard deadline exceeded."
                    t.ended_at = _utcnow()
        db.commit()
    for rid in stale_ids:
        _append_event(rid, settings.run_timeout_sec, "Orchestrator", "Recovered stale run after worker interruption.", tag="warn")
        await settle_run(rid, RunBudgetTracker(), allow_human_review=False)
    return len(stale_ids)


async def execute_run(run_id: str) -> None:
    """Top-level run dispatcher: routes strictly to LIVE or DEMO execution."""
    async with _get_run_semaphore():
        with SessionLocal() as db:
            run = db.get(Run, run_id)
            if not run or run.report_locked or run.status == "needs_review":
                return
            audit_mode = run.audit_mode or "demo"

        try:
            if audit_mode == "live":
                await _execute_live_run(run_id)
            else:
                await _execute_demo_run(run_id)
        except Exception as exc:
            logger.exception("Orchestrator crashed on run %s: %s", run_id, exc)
            _append_event(run_id, 0.0, "Orchestrator", f"Unexpected execution error: {type(exc).__name__}", tag="error")
            await settle_run(run_id, RunBudgetTracker(), allow_human_review=False)


async def _execute_live_run(run_id: str) -> None:
    """
    LIVE MODE: Zero sample_data imports, zero preloaded evidence, zero fake timings!
    Runs real SSRF-safe tools concurrently, records fresh Evidence & measured durations,
    uses dynamic peer cross-check ONLY when needed, verifies, and locks (or pauses for Human Review).
    """
    tracker = RunBudgetTracker()
    with SessionLocal() as db:
        run = db.get(Run, run_id)
        client = db.get(Client, run.client_id) if run else None
        if not run or not client:
            return
        posts = list(client.social_posts_json or [])
        if client.social_post and client.social_post not in posts:
            posts.insert(0, client.social_post)
        client_ctx = {
            "id": client.id,
            "name": client.name,
            "target_url": client.target_url,
            "comparison_url": client.comparison_url or "",
            "approved_hosts": list(client.approved_hosts_json or []),
            "social_posts": posts,
            "social_destination": client.social_destination or client.target_url,
            "objective": client.objective,
            "audience": client.audience,
            "market": client.market,
            "authorized_sources": dict(client.authorized_sources_json or {}),
        }
        task_rows = db.query(Task).filter(Task.run_id == run_id).all()
        task_ids = {t.specialist: t.id for t in task_rows}
        now = _utcnow()
        for t in task_rows:
            t.status = "running"
            t.started_at = now
            t.max_attempts = 1 + tracker.max_retries_per_task
            t.retry_policy_json = {
                "max_retries": tracker.max_retries_per_task,
                "attempt_timeout_sec": settings.attempt_timeout_sec,
                "tool_timeout_sec": settings.tool_timeout_sec,
                "retry_on": "temporary_errors_only",
            }
            t.current_tool = "Starting live read-only check…"
        run.max_workers_cap = tracker.max_concurrent_workers
        no_peer = bool(run.no_peer_reply)
        db.commit()

    run_start = time.monotonic()
    _append_event(
        run_id,
        0.0,
        "Orchestrator",
        f"Started LIVE audit for {client_ctx['name']} (4 specialists, worker cap={tracker.max_concurrent_workers}, max_retries={tracker.max_retries_per_task}). Zero sample data loaded.",
        tag="start",
    )

    worker_sem = asyncio.Semaphore(tracker.max_concurrent_workers)
    results_meta: dict[str, dict] = {}

    async def _run_one(spec_id: str) -> None:
        async with worker_sem:
            res = await run_live_specialist(
                specialist=spec_id,
                client_ctx=client_ctx,
                max_retries=tracker.max_retries_per_task,
                attempt_timeout_sec=settings.attempt_timeout_sec,
            )
            results_meta[spec_id] = res
            t_offset = round(time.monotonic() - run_start, 2)
            dur = res["measured_duration_sec"]
            seg_start = max(0.0, round(t_offset - dur, 2))

            with SessionLocal() as s_db:
                r = s_db.get(Run, run_id)
                t = s_db.get(Task, task_ids[spec_id])
                if not r or not t or r.report_locked:
                    if r:
                        r.late_writes_rejected += 1
                        s_db.commit()
                    return

                # Store FRESH captured evidence scoped strictly to this client & run
                for ev in res.get("evidence", []):
                    eid = f"{run_id}:{ev['code']}"
                    if not s_db.get(Evidence, eid):
                        s_db.add(
                            Evidence(
                                id=eid,
                                client_id=client_ctx["id"],
                                run_id=run_id,
                                code=ev["code"],
                                kind=ev["kind"],
                                kind_label=ev["kind_label"],
                                label=ev["label"],
                                source_url=ev.get("source_url"),
                                url_approved=bool(ev.get("url_approved")),
                                page_section=ev["page_section"],
                                captured_date=ev["captured_date"],
                                observation_text=ev["observation_text"],
                                arithmetic=ev.get("arithmetic"),
                                disclaimer=ev["disclaimer"],
                                is_peer_context=bool(ev.get("is_peer_context")),
                            )
                        )

                t.status = res["status"]
                t.attempts = res["attempts"]
                t.elapsed_sec = dur
                t.measured_duration_sec = dur
                t.tool_calls_json = res.get("tool_calls", [])
                t.ended_at = _utcnow()
                if res["status"] == "succeeded":
                    t.current_tool = f"Completed in {dur:.2f}s ({len(res['observations'])} finding(s))"
                    t.raw_observation_json = res["observations"]
                    t.segments_json = [{"type": "done", "from": seg_start, "to": t_offset, "label": f"Done · {dur:.2f}s"}]
                else:
                    t.error_code = res.get("error_code")
                    t.error_message = res.get("error_message")
                    t.current_tool = f"Failed ({res.get('error_code')})"
                    t.raw_observation_json = None
                    t.segments_json = [{"type": "timeout", "from": seg_start, "to": t_offset, "label": f"Failed · {dur:.2f}s"}]
                s_db.commit()

            if res["status"] == "succeeded":
                _append_event(
                    run_id,
                    t_offset,
                    spec_id.title(),
                    f"Completed in {dur:.2f}s with {len(res['observations'])} validated observation(s).",
                    tag="done",
                    evidence=[e["code"] for e in res.get("evidence", [])],
                )
            else:
                _append_event(
                    run_id,
                    t_offset,
                    spec_id.title(),
                    f"Failed after {res['attempts']} attempt(s) ({res.get('error_code')}): {res.get('error_message')}",
                    tag="error",
                    detail="Excluded honestly as unavailable. No sample data substituted.",
                )

    try:
        await asyncio.wait_for(
            asyncio.gather(*[_run_one(s) for s in ("website", "seo", "social", "competitors")]),
            timeout=settings.run_timeout_sec,
        )
    except asyncio.TimeoutError:
        _append_event(run_id, settings.run_timeout_sec, "Orchestrator", "Hard total run deadline reached; closing open tasks.", tag="warn")
        with SessionLocal() as d_db:
            for t in d_db.query(Task).filter(Task.run_id == run_id).all():
                if t.status in {"queued", "running", "retrying"}:
                    t.status = "timed_out"
                    t.error_code = "RUN_DEADLINE_EXCEEDED"
                    t.error_message = f"Exceeded hard run limit of {settings.run_timeout_sec}s."
                    t.ended_at = _utcnow()
            d_db.commit()

    # Dynamic peer cross-check ONLY when needed (not scripted unconditionally!)
    seo_res = results_meta.get("seo", {})
    web_res = results_meta.get("website", {})
    seo_needs_cta_check = (
        seo_res.get("status") == "succeeded"
        and web_res.get("status") == "succeeded"
        and bool(web_res.get("metadata"))
    )
    if seo_needs_cta_check:
        try:
            tracker.consume_peer_question(hop_number=1)
            pr_code = "REQ-001"
            pr_id = f"{run_id}:{pr_code}"
            web_meta = web_res["metadata"]
            question = "Did the Website DOM inspection find active CTAs or a directions/contact path?"
            t_off = round(time.monotonic() - run_start, 2)
            with SessionLocal() as p_db:
                p_db.add(
                    PeerRequest(
                        id=pr_id,
                        run_id=run_id,
                        request_code=pr_code,
                        from_agent="seo",
                        to_agent="website",
                        hop_number=1,
                        target_url=client_ctx["target_url"],
                        question=question,
                        deadline_sec=settings.peer_timeout_sec,
                        status="timed_out" if no_peer else "answered",
                        answer_text=(
                            None
                            if no_peer
                            else f"Website found {web_meta.get('cta_count', 0)} CTA cue(s), {web_meta.get('form_count', 0)} form(s), and directions_link={web_meta.get('has_directions_link', False)}."
                        ),
                        evidence_code=None if no_peer else "P1CTX",
                        closed_at=_utcnow(),
                    )
                )
                if not no_peer:
                    p_db.add(
                        Evidence(
                            id=f"{run_id}:P1CTX",
                            client_id=client_ctx["id"],
                            run_id=run_id,
                            code="P1CTX",
                            kind="peer_context",
                            kind_label="Peer context (Website → SEO)",
                            label="CTA & form cross-check",
                            source_url=client_ctx["target_url"],
                            url_approved=True,
                            page_section="Dynamic cross-check from saved DOM",
                            captured_date=datetime.now(timezone.utc).strftime("%d %b %Y"),
                            observation_text=f"Website saved DOM reported {web_meta.get('cta_count', 0)} CTA cue(s) and {web_meta.get('form_count', 0)} form(s).",
                            disclaimer="Served from already-saved Website evidence (1 hop max, zero extra HTTP fetch).",
                            is_peer_context=True,
                        )
                    )
                r = p_db.get(Run, run_id)
                if r:
                    r.peer_questions_used = tracker.peer_questions_used
                    r.peer_hops_used = tracker.peer_hops_used
                p_db.commit()
            _append_event(
                run_id,
                t_off,
                "SEO → Orchestrator → Website",
                f"{pr_code}: {'Cross-check suppressed — using direct evidence only.' if no_peer else 'Answered from saved Website evidence.'}",
                tag="warn" if no_peer else "relay",
                evidence=[] if no_peer else ["P1CTX"],
            )
        except GuardrailViolation as gv:
            _append_event(run_id, round(time.monotonic() - run_start, 2), "Guardrail", gv.message, tag="warn")

    try:
        tracker.consume_orchestrator_loop()
    except GuardrailViolation as gv:
        _append_event(run_id, round(time.monotonic() - run_start, 2), "Guardrail", gv.message, tag="warn")

    await settle_run(run_id, tracker, allow_human_review=True)


async def _execute_demo_run(run_id: str) -> None:
    """
    DEMO MODE: Deterministic mentor walkthrough (Third Wave Coffee / Blue Tokai).
    Supports scenarios: 'timeout' (Social fails twice), 'success' (4/4), and 'all_fail' (0/4 failed screen!).
    Writes task outputs into DB first so settle_run() reads strictly from persisted Task records.
    """
    tracker = RunBudgetTracker()
    with SessionLocal() as db:
        run = db.get(Run, run_id)
        client = db.get(Client, run.client_id) if run else None
        if not run or not client:
            return
        sample_key = client.sample_key if client.sample_key in SAMPLE_CLIENTS else "A"
        sample = SAMPLE_CLIENTS[sample_key]
        speed = max(0.5, float(run.speed or 1.0))
        scenario = run.scenario or "timeout"
        no_peer_reply = bool(run.no_peer_reply)
        client_id = client.id
        task_rows = db.query(Task).filter(Task.run_id == run_id).all()
        task_ids = {t.specialist: t.id for t in task_rows}
        obs_by_agent = {o["agent"]: o for o in sample["raw_observations"]}

        # Pre-register demo reference evidence ONLY for demo runs
        for code, ev in sample["evidence"].items():
            eid = f"{run_id}:{code}"
            if not db.get(Evidence, eid):
                db.add(
                    Evidence(
                        id=eid,
                        client_id=client_id,
                        run_id=run_id,
                        code=code,
                        kind=ev["kind"],
                        kind_label=ev["kind_label"],
                        label=ev["label"],
                        source_url=ev.get("source_url"),
                        url_approved=bool(ev.get("url_approved")),
                        page_section=ev["page_section"],
                        captured_date=ev["captured_date"],
                        observation_text=ev["observation_text"],
                        arithmetic=ev.get("arithmetic"),
                        disclaimer=ev["disclaimer"],
                        is_peer_context=bool(ev.get("is_peer_context")),
                    )
                )
        now = _utcnow()
        for t in task_rows:
            t.status = "running"
            t.attempts = 1
            t.started_at = now
            t.segments_json = [{"type": "running", "from": 0.0, "to": 0.0, "label": "Attempt 1"}]
        run.max_workers_cap = tracker.max_concurrent_workers
        db.commit()

    run_start = time.monotonic()
    _append_event(
        run_id,
        0.0,
        "Orchestrator",
        f"[DEMO MODE] Started 4 simulated specialists (scenario={scenario}, worker cap={tracker.max_concurrent_workers}).",
        tag="start",
    )

    async def _demo_peer() -> None:
        if scenario == "all_fail":
            return
        await asyncio.sleep(2.0 / speed)
        px = sample["peer_exchange"]
        try:
            tracker.consume_peer_question(hop_number=1)
        except GuardrailViolation as gv:
            _append_event(run_id, 2.0, "Guardrail", gv.message, tag="warn")
            return
        pr_id = f"{run_id}:{px['request_code']}"
        with SessionLocal() as p_db:
            p_db.add(
                PeerRequest(
                    id=pr_id,
                    run_id=run_id,
                    request_code=px["request_code"],
                    from_agent=px["from_agent"],
                    to_agent=px["to_agent"],
                    hop_number=1,
                    target_url=px["target_url"],
                    question=px["question"],
                    deadline_sec=2.0,
                    status="pending",
                )
            )
            r = p_db.get(Run, run_id)
            if r:
                r.peer_questions_used = tracker.peer_questions_used
                r.peer_hops_used = tracker.peer_hops_used
            p_db.commit()
        _append_event(run_id, 2.0, "SEO → Orchestrator → Website", f"Request {px['request_code']}: \"{px['question']}\"", tag="relay")
        await asyncio.sleep((2.0 if no_peer_reply else 1.0) / speed)
        with SessionLocal() as p_db:
            p = p_db.get(PeerRequest, pr_id)
            if p:
                p.status = "timed_out" if no_peer_reply else "answered"
                if not no_peer_reply:
                    p.answer_text = px["answer_text"]
                    p.evidence_code = px["evidence_code"]
                p.closed_at = _utcnow()
                p_db.commit()
        _append_event(
            run_id,
            4.0 if no_peer_reply else 3.0,
            "Orchestrator" if no_peer_reply else "Website → Orchestrator → SEO",
            "Cross-check unavailable · using direct evidence only." if no_peer_reply else f"Reply to {px['request_code']}: \"{px['answer_text']}\"",
            tag="warn" if no_peer_reply else "relay",
            evidence=[] if no_peer_reply else [px["evidence_code"]],
        )

    async def _demo_spec(spec_id: str, duration_sec: float, fail_twice: bool) -> None:
        if not fail_twice:
            await asyncio.sleep(duration_sec / speed)
            measured = round(time.monotonic() - run_start, 2)
            obs = dict(obs_by_agent[spec_id])
            with SessionLocal() as s_db:
                t = s_db.get(Task, task_ids[spec_id])
                if t:
                    t.status = "succeeded"
                    t.elapsed_sec = duration_sec
                    t.measured_duration_sec = measured
                    t.ended_at = _utcnow()
                    t.current_tool = "Completed (demo reference)"
                    t.raw_observation_json = [obs]
                    t.segments_json = [{"type": "done", "from": 0.0, "to": duration_sec, "label": f"Done · {duration_sec:.0f}s"}]
                    s_db.commit()
            _append_event(run_id, duration_sec, spec_id.title(), "Finished and returned 1 verified demo observation.", tag="done", evidence=obs["evidence_codes"])
            return

        await asyncio.sleep(min(6.0, duration_sec) / speed)
        with SessionLocal() as s_db:
            t = s_db.get(Task, task_ids[spec_id])
            if t:
                t.status = "retrying"
                t.segments_json = [{"type": "timeout", "from": 0.0, "to": 6.0, "label": "Attempt 1 timeout"}]
                s_db.commit()
        _append_event(run_id, 6.0, spec_id.title(), "Attempt 1 of 2 timed out (simulated).", tag="error")
        await asyncio.sleep(1.0 / speed)
        with SessionLocal() as s_db:
            t = s_db.get(Task, task_ids[spec_id])
            if t:
                t.status = "running"
                t.attempts = 2
                t.segments_json = [
                    {"type": "timeout", "from": 0.0, "to": 6.0, "label": "Attempt 1 timeout"},
                    {"type": "retrying", "from": 7.0, "to": 7.0, "label": "Attempt 2 of 2"},
                ]
                s_db.commit()
        _append_event(run_id, 7.0, spec_id.title(), "Retrying alone — Attempt 2 of 2.", tag="warn")
        await asyncio.sleep(min(6.0, duration_sec) / speed)
        measured = round(time.monotonic() - run_start, 2)
        with SessionLocal() as s_db:
            t = s_db.get(Task, task_ids[spec_id])
            if t:
                t.status = "failed"
                t.elapsed_sec = 13.0
                t.measured_duration_sec = measured
                t.ended_at = _utcnow()
                t.error_code = "TIMEOUT_RETRY_EXHAUSTED"
                t.error_message = "Timed out on attempt 1 and retry attempt 2. Excluded as unknown."
                t.current_tool = "Closed · timed out twice"
                t.raw_observation_json = None
                t.segments_json = [
                    {"type": "timeout", "from": 0.0, "to": 6.0, "label": "Attempt 1 timeout"},
                    {"type": "timeout", "from": 7.0, "to": 13.0, "label": "Attempt 2 timeout"},
                ]
                s_db.commit()
        _append_event(run_id, 13.0, spec_id.title(), "Attempt 2 timed out. Closed and excluded as unknown.", tag="error")

    all_fail = scenario == "all_fail"
    is_timeout = scenario == "timeout"
    await asyncio.gather(
        _demo_spec("website", 4.0 if all_fail else 5.0, all_fail),
        _demo_spec("seo", 4.0 if all_fail else 6.0, all_fail),
        _demo_spec("social", 4.0 if all_fail else 5.0, all_fail or is_timeout),
        _demo_spec("competitors", 4.0 if all_fail else 8.0, all_fail),
        _demo_peer(),
    )
    try:
        tracker.consume_orchestrator_loop()
    except GuardrailViolation as gv:
        _append_event(run_id, 14.0, "Guardrail", gv.message, tag="warn")
    await asyncio.sleep(0.5 / speed)
    await settle_run(run_id, tracker, allow_human_review=False)


async def settle_run(run_id: str, tracker: RunBudgetTracker, allow_human_review: bool = True) -> Report | None:
    """
    Validate persisted Task outputs, merge deterministically, run Reasoning & Verification,
    optionally pause at Human Review (needs_review), and lock ONE report per run.
    NEVER reads sample['raw_observations'] directly!
    """
    with SessionLocal() as db:
        run = db.get(Run, run_id)
        if not run:
            return None
        if run.report_locked:
            run.late_writes_rejected += 1
            db.commit()
            return db.query(Report).filter(Report.run_id == run_id).first()

        client = db.get(Client, run.client_id)
        if not client:
            return None
        audit_mode = run.audit_mode or "demo"
        sample = SAMPLE_CLIENTS.get(client.sample_key) if (audit_mode == "demo" and client.sample_key in SAMPLE_CLIENTS) else None

        tasks_rows = db.query(Task).filter(Task.run_id == run_id).all()
        task_dicts = [
            {
                "run_id": t.run_id,
                "specialist": t.specialist,
                "status": t.status,
                "attempts": t.attempts,
                "error_code": t.error_code,
                "error_message": t.error_message,
            }
            for t in tasks_rows
        ]
        tasks_by_spec = {t["specialist"]: t for t in task_dicts}

        # READ ACTUAL PERSISTED OBSERVATIONS FROM TASK ROWS (never hardcoded samples!)
        raw_observations: list[dict] = []
        for t in tasks_rows:
            if t.status == "succeeded":
                raw_observations.extend(_extract_task_observations(t.raw_observation_json))

        ev_rows = db.query(Evidence).filter(Evidence.run_id == run_id).all()
        ev_catalog = {
            e.code: {
                "client_id": e.client_id,
                "code": e.code,
                "is_peer_context": e.is_peer_context,
                "label": e.label,
            }
            for e in ev_rows
        }
        pr_row = db.query(PeerRequest).filter(PeerRequest.run_id == run_id).first()
        pr_dict = (
            {
                "request_code": pr_row.request_code,
                "from_agent": pr_row.from_agent,
                "to_agent": pr_row.to_agent,
                "target_url": pr_row.target_url,
                "status": pr_row.status,
                "evidence_code": pr_row.evidence_code,
            }
            if pr_row
            else None
        )

        sample_metric = sample["metric"] if sample else None
        data_coverage, calculated_metric = build_data_coverage_matrix(
            audit_mode=audit_mode,
            authorized_sources=dict(client.authorized_sources_json or {}),
            tasks_by_spec=tasks_by_spec,
            sample_metric=sample_metric,
        )

        merged = merge_and_rank(
            run_id=run_id,
            client_id=client.id,
            tasks=task_dicts,
            raw_observations=raw_observations,
            evidence_catalog=ev_catalog,
            peer_request=pr_dict,
            merged_copy=sample["merged_copy"] if sample else None,
            metric=calculated_metric,
            metric_available=bool(calculated_metric),
        )

        verification = await verify_and_reason(
            client_name=client.name,
            objective=client.objective,
            audit_mode=audit_mode,
            merged=merged,
            tasks_list=task_dicts,
            peer_request=pr_dict,
            data_coverage=data_coverage,
        )

        run.verification_json = verification
        run.orchestrator_loops_used = tracker.orchestrator_loops_used

        # Decision needed? Pause at Human Review gate BEFORE locking final report!
        if allow_human_review and verification["decision_needed"] and not run.human_reviewed_at:
            run.review_required = True
            run.review_decisions_json = verification["decision_prompts"]
            run.status = "needs_review"
            db.commit()
            _append_event(
                run_id,
                round(sum((t.measured_duration_sec or 0) for t in tasks_rows), 2),
                "Reasoning & Verification",
                f"Human review required ({len(verification['decision_prompts'])} decision(s) flagged) before locking final report.",
                tag="warn",
            )
            return None

        return await _lock_report(db, run, client, merged, data_coverage, verification, audit_mode)


async def finalize_after_human_review(run_id: str, decisions: list[dict], reviewer_name: str, summary_note: str) -> Report | None:
    """Apply human review decisions and lock the final verified report."""
    with SessionLocal() as db:
        run = db.get(Run, run_id)
        if not run or run.report_locked:
            return db.query(Report).filter(Report.run_id == run_id).first()
        run.human_reviewed_at = _utcnow()
        run.review_required = False
        existing_prompts = list(run.review_decisions_json or [])
        by_id = {d["decision_id"]: d for d in decisions}
        updated_prompts = []
        excluded_issues: set[str] = set()
        for p in existing_prompts:
            match = by_id.get(p["id"])
            if match:
                p = dict(p)
                p["status"] = match["resolution"]
                p["note"] = match.get("note", "")
                p["resolved_by"] = reviewer_name
                if match["resolution"] == "exclude" and p["id"].startswith("DEC-CONFLICT-"):
                    excluded_issues.add(p["id"].replace("DEC-CONFLICT-", ""))
            updated_prompts.append(p)
        run.review_decisions_json = updated_prompts
        ver = dict(run.verification_json or {})
        ver["human_reviewed_by"] = reviewer_name
        ver["human_note"] = summary_note
        ver["excluded_issues"] = sorted(excluded_issues)
        ver["decision_needed"] = False
        run.verification_json = ver
        db.commit()

    _append_event(run_id, 0.0, "Human Review", f"Reviewed by {reviewer_name}. Proceeding to final verified report.", tag="done")
    return await settle_run(run_id, RunBudgetTracker(), allow_human_review=False)


async def _lock_report(
    db: Session,
    run: Run,
    client: Client,
    merged: dict,
    data_coverage: list[dict],
    verification: dict,
    audit_mode: str,
) -> Report:
    excluded_issues = set((verification or {}).get("excluded_issues") or [])
    actions = [a for a in merged["actions"] if a["issue_code"] not in excluded_issues]

    for idx, a in enumerate(actions):
        db.add(
            Finding(
                id=f"{run.id}:F{idx + 1}",
                run_id=run.id,
                group_key=a["group_key"],
                normalized_url=a["normalized_url"],
                issue_code=a["issue_code"],
                component=a["component"],
                priority=a["priority"],
                priority_reason=a["priority_reason"],
                title=a["title"],
                observed_fact=a["observed_fact"],
                business_relevance=a["business_relevance"],
                proposed_next_step=a["proposed_next_step"],
                owner=a["owner"],
                contributing_agents_json=a["contributing_agents"],
                evidence_codes_json=a["evidence_codes"],
                peer_context_code=a["peer_context_code"],
                is_merged=a["is_merged"],
                has_disagreement=a["has_disagreement"],
                disagreement_note=a["disagreement_note"],
                raw_observations_json=a["raw_observations"],
                review_status="pending",
                rank_order=idx,
            )
        )

    mode_label = "DEMO SIMULATION" if audit_mode == "demo" else "LIVE AUDIT"
    summary_lines = [
        f"# {client.name} — Onboarding Audit ({merged['coverage_status'].title()} · {mode_label})",
        f"Coverage: {merged['completion_count']} of {merged['total_count']} specialists completed.",
        f"Observations: {merged['raw_observation_count']} → {len(actions)} actions.",
    ]
    for a in actions:
        summary_lines.append(f"- {a['priority']} · {a['title']} (Owner: {a['owner']}, Proof: {', '.join(a['evidence_codes'])})")
    if merged["coverage_status"] == "failed":
        summary_lines.append("\nAll specialists failed to return verified evidence. No recommendations or scores are generated.")

    base_summary = "\n".join(summary_lines)
    fact_list = [f"{a['priority']}: {a['title']} — {a['observed_fact']}" for a in actions]
    polished, used_llm = (
        await maybe_polish_summary(base_summary, fact_list, timeout_sec=settings.model_timeout_sec)
        if actions
        else (base_summary, False)
    )
    final_md = polished if used_llm else base_summary

    report = Report(
        id=f"REP-{run.id}",
        run_id=run.id,
        audit_mode=audit_mode,
        plan_version=run.plan_version,
        coverage_status=merged["coverage_status"],
        completion_count=merged["completion_count"],
        total_count=merged["total_count"],
        raw_observation_count=merged["raw_observation_count"],
        action_count=len(actions),
        limitations_json=merged["limitations"],
        merge_groups_json=merged["merge_groups"],
        data_coverage_json=data_coverage,
        verification_json=verification,
        metric_json=merged["metric"],
        missing_metric_reason=merged["missing_metric_reason"],
        summary_markdown=final_md,
    )
    db.add(report)
    run.report_locked = True
    run.review_required = False
    run.status = merged["coverage_status"]
    run.finished_at = _utcnow()

    welcome_text = (
        "Audit failed — 0 of 4 specialists completed. Inspect the error details above or start a new run."
        if merged["coverage_status"] == "failed"
        else f"Report ready ({merged['completion_count']}/{merged['total_count']} specialists, {audit_mode} mode). Ask about priorities, evidence, missing business data (revenue, traffic, reach), or limitations."
    )
    db.add(Message(id=f"MSG-{uuid.uuid4().hex[:10]}", run_id=run.id, role="assistant", content=welcome_text, citations_json=[]))
    db.commit()
    _append_event(
        run.id,
        0.0,
        "Orchestrator",
        f"Report locked ({merged['coverage_status']}): {merged['completion_count']}/{merged['total_count']} completed · {len(actions)} action(s).",
        tag="error" if merged["coverage_status"] == "failed" else ("done" if merged["coverage_status"] == "completed" else "warn"),
    )
    return report
