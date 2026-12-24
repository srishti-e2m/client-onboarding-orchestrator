"""
Async orchestrator with:
- Hard anti-loop guardrails (RunBudgetTracker)
- Bounded parallel execution (asyncio.Semaphore(MAX_CONCURRENT_WORKERS))
- Optional Redis queue dispatch to standalone worker container (graceful in-process fallback)
- Non-blocking bounded 1-hop peer relay (SEO -> Orchestrator -> Website)
- Late-write & duplicate-report lock via DB report_locked flag + UNIQUE(run_id)
"""

import asyncio
import json
import logging
import threading
import uuid
from datetime import datetime, timezone

from sqlalchemy.orm import Session

from app.config import settings
from app.database import SessionLocal
from app.models.db_models import Client, Evidence, Finding, Message, PeerRequest, Report, Run, Task
from app.services.limits import GuardrailViolation, RunBudgetTracker
from app.services.llm import maybe_polish_summary
from app.services.mcp_adapter import call_website_audit_mcp, is_mcp_configured
from app.services.merger import merge_and_rank
from app.services.sample_data import SAMPLE_CLIENTS
from app.services.specialists import (
    compare_benchmark,
    compare_social_post,
    inspect_seo_page,
    inspect_website_page,
)

logger = logging.getLogger(__name__)
REDIS_QUEUE_KEY = "fieldwork:run_queue"

# Process-wide bounded concurrency guards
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


def _append_event(run_id: str, time_sec: float, actor: str, message: str, tag: str = "info", evidence: list[str] | None = None, detail: str | None = None) -> None:
    with SessionLocal() as db:
        run = db.get(Run, run_id)
        if not run:
            return
        events = list(run.events_json or [])
        events.append(
            {
                "id": f"LOG-{len(events) + 1}",
                "time_sec": round(time_sec, 1),
                "actor": actor,
                "message": message,
                "tag": tag,
                "evidence_codes": evidence or [],
                "detail": detail,
            }
        )
        run.events_json = events
        db.commit()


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
            # Do NOT push to the raw redis_queue list when TASK_QUEUE_MODE=celery — no BLPOP worker is listening.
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
        # Called from a sync FastAPI threadpool (e.g. without Redis in CI/unit tests)
        thread = threading.Thread(
            target=lambda: asyncio.run(execute_run(run_id)),
            name=f"fieldwork-run-{run_id}",
            daemon=True,
        )
        thread.start()
    return "async_semaphore_pool"


async def execute_run(run_id: str) -> None:
    """Run all 4 specialists concurrently inside hard worker, retry, loop, and deadline caps."""
    async with _get_run_semaphore():
        db = SessionLocal()
        try:
            run = db.get(Run, run_id)
            if not run or run.report_locked:
                return
            client = db.get(Client, run.client_id)
            if not client:
                return
            sample_key = client.sample_key if client.sample_key in SAMPLE_CLIENTS else "A"
            sample = SAMPLE_CLIENTS[sample_key]
            speed = max(0.5, float(run.speed or 1.0))
            tracker = RunBudgetTracker()

            # Pre-load evidence catalog scoped strictly to this client & run
            for code, ev in sample["evidence"].items():
                eid = f"{run.id}:{code}"
                if not db.get(Evidence, eid):
                    db.add(
                        Evidence(
                            id=eid,
                            client_id=client.id,
                            run_id=run.id,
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
            db.commit()

            # Record simultaneous start
            tasks_by_spec = {t.specialist: t for t in db.query(Task).filter(Task.run_id == run_id).all()}
            now = _utcnow()
            for t in tasks_by_spec.values():
                t.status = "running"
                t.attempts = 1
                t.started_at = now
                t.segments_json = [{"type": "running", "from": 0.0, "to": 0.0, "label": "Attempt 1"}]
            run.max_workers_cap = tracker.max_concurrent_workers
            db.commit()
            _append_event(
                run_id,
                0.0,
                "Orchestrator",
                f"Started 4 specialists concurrently (worker cap={tracker.max_concurrent_workers}, retry cap={tracker.max_retries_per_task}, peer hop cap={tracker.max_peer_hops}).",
                tag="start",
            )

            worker_sem = asyncio.Semaphore(tracker.max_concurrent_workers)
            obs_by_agent = {o["agent"]: o for o in sample["raw_observations"]}
            task_ids = {spec: t.id for spec, t in tasks_by_spec.items()}
            client_id = client.id
            client_hosts = list(client.approved_hosts_json or [])
            social_post = client.social_post
            social_destination = client.social_destination
            target_url = client.target_url
            comparison_url = client.comparison_url
            no_peer_reply = bool(run.no_peer_reply)
            is_timeout = run.scenario == "timeout"

            async def _run_peer_relay() -> None:
                await asyncio.sleep(2.0 / speed)
                px = sample["peer_exchange"]
                try:
                    # Explicit anti-loop enforcement!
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
                _append_event(
                    run_id,
                    2.0,
                    "SEO → Orchestrator → Website",
                    f"Request {px['request_code']}: \"{px['question']}\" (hop 1/{tracker.max_peer_hops}, 2s demo deadline).",
                    tag="relay",
                    detail=f"Scoped to client {client_id}, run {run_id}. Recursive hops blocked.",
                )

                if no_peer_reply:
                    await asyncio.sleep(2.0 / speed)
                    with SessionLocal() as p_db:
                        p = p_db.get(PeerRequest, pr_id)
                        if p and p.status == "pending":
                            p.status = "timed_out"
                            p.closed_at = _utcnow()
                            p_db.commit()
                    _append_event(
                        run_id,
                        4.0,
                        "Orchestrator",
                        "Cross-check unavailable · using direct evidence only.",
                        tag="warn",
                        detail=f"Optional context {px['evidence_code']} omitted. Both specialists keep running.",
                    )
                else:
                    await asyncio.sleep(1.0 / speed)
                    with SessionLocal() as p_db:
                        p = p_db.get(PeerRequest, pr_id)
                        if p and p.status == "pending":
                            p.status = "answered"
                            p.answer_text = px["answer_text"]
                            p.evidence_code = px["evidence_code"]
                            p.closed_at = _utcnow()
                            p_db.commit()
                    _append_event(
                        run_id,
                        3.0,
                        "Website → Orchestrator → SEO",
                        f"Reply to {px['request_code']}: \"{px['answer_text']}\"",
                        tag="relay",
                        evidence=[px["evidence_code"]],
                        detail=px["caveat"],
                    )

            async def _run_live_check(spec_id: str) -> str | None:
                """Run real read-only tool (MCP -> httpx -> safe fallback note) without breaking demos."""
                try:
                    if spec_id == "social":
                        res = compare_social_post(social_post, social_destination, target_url)
                        return f"[Social tool] {res['post_word_count']} words; links_to_listing={res['links_to_primary_listing']}; offer_detail={res['mentions_offer_detail']}."
                    if not settings.live_fetch_enabled:
                        return None
                    if spec_id == "website":
                        if is_mcp_configured():
                            mcp_ev = await call_website_audit_mcp("audit_page_structure", target_url, client_hosts)
                            return f"[MCP live] {mcp_ev['observation_text'][:180]}"
                        info = await inspect_website_page(target_url, client_hosts)
                        return f"[Live HTTP] title='{info['title'][:60]}', directions_link={info['has_directions_link']}, verify_marker={info['has_verify_placeholder']}."
                    if spec_id == "seo":
                        info = await inspect_seo_page(target_url, client_hosts)
                        return f"[Live SEO] meta_desc={info['meta_description_present']}, headings={len(info['heading_outline'])}, verify_hits={info['faq_verify_hits']}."
                    if spec_id == "competitors" and comparison_url:
                        info = await compare_benchmark(target_url, comparison_url, client_hosts)
                        return f"[Live benchmark] client_h1={len(info['client_page']['h1'])}, bench_h1={len(info['benchmark_page']['h1'])}."
                except Exception as exc:
                    return f"[Live check fallback] {type(exc).__name__}: kept curated reference note."
                return None

            async def _run_specialist(spec_id: str, duration_sec: float, force_timeout_twice: bool) -> None:
                async with worker_sem:
                    if not force_timeout_twice:
                        live_note = await _run_live_check(spec_id)
                        await asyncio.sleep(duration_sec / speed)
                        obs = dict(obs_by_agent[spec_id])
                        if live_note:
                            obs["live_tool_note"] = live_note
                        with SessionLocal() as s_db:
                            t = s_db.get(Task, task_ids[spec_id])
                            r = s_db.get(Run, run_id)
                            if not t or not r or r.report_locked:
                                if r:
                                    r.late_writes_rejected += 1
                                    s_db.commit()
                                return
                            t.status = "succeeded"
                            t.elapsed_sec = duration_sec
                            t.ended_at = _utcnow()
                            t.current_tool = "MCP / live check completed" if (settings.live_fetch_enabled and live_note) else "Completed · saved observation"
                            t.raw_observation_json = obs
                            t.segments_json = [{"type": "done", "from": 0.0, "to": duration_sec, "label": f"Done · {duration_sec:.0f}s"}]
                            s_db.commit()
                        _append_event(
                            run_id,
                            duration_sec,
                            spec_id.title(),
                            "Finished and returned 1 verified observation.",
                            tag="done",
                            evidence=obs["evidence_codes"],
                            detail=live_note,
                        )
                        return

                    # Attempt 1 timeout
                    await asyncio.sleep(6.0 / speed)
                    with SessionLocal() as s_db:
                        t = s_db.get(Task, task_ids[spec_id])
                        if not t:
                            return
                        if not tracker.allow_retry(current_attempts=t.attempts, error_is_temporary=True):
                            t.status = "failed"
                            t.ended_at = _utcnow()
                            s_db.commit()
                            return
                        t.status = "retrying"
                        t.elapsed_sec = 6.0
                        t.current_tool = "Attempt 1 timed out · backoff queued"
                        t.segments_json = [{"type": "timeout", "from": 0.0, "to": 6.0, "label": "Attempt 1 timeout"}]
                        s_db.commit()
                    _append_event(run_id, 6.0, "Social", "Attempt 1 of 2 timed out. Other specialists continue uninterrupted.", tag="error")

                    await asyncio.sleep(1.0 / speed)
                    with SessionLocal() as s_db:
                        t = s_db.get(Task, task_ids[spec_id])
                        if not t:
                            return
                        t.status = "running"
                        t.attempts = 2
                        t.current_tool = "Retry 2 of 2 (hard retry cap enforced)"
                        t.segments_json = [
                            {"type": "timeout", "from": 0.0, "to": 6.0, "label": "Attempt 1 timeout"},
                            {"type": "retrying", "from": 7.0, "to": 7.0, "label": "Attempt 2 of 2"},
                        ]
                        s_db.commit()
                    _append_event(run_id, 7.0, "Social", f"Retrying alone — Attempt 2 of 2 (max_retries_per_task={tracker.max_retries_per_task}).", tag="warn")

                    await asyncio.sleep(6.0 / speed)
                    with SessionLocal() as s_db:
                        t = s_db.get(Task, task_ids[spec_id])
                        if not t:
                            return
                        t.status = "failed"
                        t.elapsed_sec = 13.0
                        t.ended_at = _utcnow()
                        t.error_code = "TIMEOUT_RETRY_EXHAUSTED"
                        t.error_message = "Timed out on attempt 1 and retry attempt 2. Excluded as unknown."
                        t.current_tool = "Closed · timed out twice (excluded)"
                        t.segments_json = [
                            {"type": "timeout", "from": 0.0, "to": 6.0, "label": "Attempt 1 timeout"},
                            {"type": "timeout", "from": 7.0, "to": 13.0, "label": "Attempt 2 timeout"},
                        ]
                        s_db.commit()
                    _append_event(
                        run_id,
                        13.0,
                        "Social",
                        "Attempt 2 of 2 timed out. Loop cap reached — task closed and excluded as unknown.",
                        tag="error",
                        detail="No Social finding or E6/E7 evidence enters the merged report.",
                    )

            coros = [
                _run_specialist("website", 5.0, False),
                _run_specialist("seo", 6.0, False),
                _run_specialist("social", 5.0, is_timeout),
                _run_specialist("competitors", 8.0, False),
                _run_peer_relay(),
            ]
            # Hard overall deadline guard (scaled in demo mode, capped at settings.run_timeout_sec)
            deadline = min(settings.run_timeout_sec, 16.0 / speed)
            try:
                await asyncio.wait_for(asyncio.gather(*coros), timeout=deadline)
            except asyncio.TimeoutError:
                _append_event(run_id, 16.0, "Orchestrator", "Hard deadline reached; closing open tasks.", tag="warn")
                with SessionLocal() as d_db:
                    for t in d_db.query(Task).filter(Task.run_id == run_id).all():
                        if t.status in {"queued", "running", "retrying"}:
                            t.status = "timed_out"
                            t.ended_at = _utcnow()
                            t.current_tool = "Closed by run deadline"
                    d_db.commit()

            # Settle & merge once (with anti-loop check)
            try:
                tracker.consume_orchestrator_loop()
            except GuardrailViolation as gv:
                _append_event(run_id, 14.0 if is_timeout else 9.0, "Guardrail", gv.message, tag="warn")
            await asyncio.sleep(0.8 / speed)
            db.expire_all()
            await settle_run(db, run_id, client, sample, tracker)
        except Exception as exc:
            logger.exception("Orchestrator failed on run %s: %s", run_id, exc)
            r = db.get(Run, run_id)
            if r and not r.report_locked:
                r.status = "failed"
                r.finished_at = _utcnow()
                db.commit()
        finally:
            db.close()


async def settle_run(db: Session, run_id: str, client: Client, sample: dict, tracker: RunBudgetTracker) -> Report | None:
    """Lock the report once per run using deterministic merge_and_rank. Rejects late/duplicate calls."""
    run = db.get(Run, run_id)
    if not run:
        return None
    if run.report_locked or run.report is not None:
        run.late_writes_rejected += 1
        db.commit()
        return run.report

    tasks_rows = db.query(Task).filter(Task.run_id == run_id).all()
    task_dicts = [
        {"run_id": t.run_id, "specialist": t.specialist, "status": t.status, "attempts": t.attempts}
        for t in tasks_rows
    ]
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

    merged = merge_and_rank(
        run_id=run_id,
        client_id=client.id,
        tasks=task_dicts,
        raw_observations=sample["raw_observations"],
        evidence_catalog=ev_catalog,
        peer_request=pr_dict,
        merged_copy=sample["merged_copy"],
        metric=sample["metric"],
        metric_available=True,
    )

    for a in merged["actions"]:
        db.add(
            Finding(
                id=f"{run_id}:F{a['rank_order'] + 1}",
                run_id=run_id,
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
                rank_order=a["rank_order"],
            )
        )

    summary_lines = [
        f"# {client.name} — Onboarding Audit ({merged['coverage_status'].title()})",
        f"Coverage: {merged['completion_count']} of {merged['total_count']} specialists completed.",
        f"Observations: {merged['raw_observation_count']} → {merged['action_count']} actions.",
    ]
    fact_list = [f"{a['priority']}: {a['title']} — {a['observed_fact']}" for a in merged["actions"]]
    for a in merged["actions"]:
        summary_lines.append(f"- {a['priority']} · {a['title']} (Owner: {a['owner']}, Proof: {', '.join(a['evidence_codes'])})")

    # Wire optional server-side LLM summary polish (20s timeout + deterministic fallback)
    base_summary = "\n".join(summary_lines)
    polished, used_llm = await maybe_polish_summary(base_summary, fact_list, timeout_sec=settings.model_timeout_sec)
    summary_mode_tag = "llm_verified" if used_llm else "deterministic_template"
    final_md = f"{polished}\n\n_Summary engine: {summary_mode_tag} · live_fetch={settings.live_fetch_enabled} · mcp={is_mcp_configured()}_"

    report = Report(
        id=f"REP-{run_id}",
        run_id=run_id,
        plan_version=run.plan_version,
        coverage_status=merged["coverage_status"],
        completion_count=merged["completion_count"],
        total_count=merged["total_count"],
        raw_observation_count=merged["raw_observation_count"],
        action_count=merged["action_count"],
        limitations_json=merged["limitations"],
        merge_groups_json=merged["merge_groups"],
        metric_json=merged["metric"],
        missing_metric_reason=merged["missing_metric_reason"],
        summary_markdown=final_md,
    )
    db.add(report)
    run.report_locked = True
    run.status = merged["coverage_status"]
    run.orchestrator_loops_used = tracker.orchestrator_loops_used
    run.finished_at = _utcnow()

    db.add(
        Message(
            id=f"MSG-{uuid.uuid4().hex[:10]}",
            run_id=run_id,
            role="assistant",
            content=(
                f"Report ready ({merged['completion_count']} of {merged['total_count']} specialists completed). "
                "Ask about top priority, merged items, peer cross-check, parking, Social status, funnel math, or missing sources like ad spend."
            ),
            citations_json=[],
        )
    )
    db.commit()
    _append_event(
        run_id,
        14.0 if run.scenario == "timeout" else 9.0,
        "Orchestrator",
        f"Report locked: {merged['completion_count']}/{merged['total_count']} completed · {merged['raw_observation_count']} observations → {merged['action_count']} actions.",
        tag="done" if merged["coverage_status"] == "completed" else "warn",
    )
    return report
