"""
Celery + Redis broker integration (matches planned production architecture).
Enable with:
  TASK_QUEUE_MODE=celery
  REDIS_URL=redis://...
Start worker with:
  celery -A app.services.celery_app worker --loglevel=info --concurrency=4

Key safety settings:
- task_acks_late=True: jobs are acknowledged ONLY after completion (crash-safe!)
- task_reject_on_worker_lost=True: requeues work if a worker container OOMs/restarts
- Hard/soft time limits tied directly to settings.run_timeout_sec
"""

import asyncio
import logging
import ssl

from celery import Celery

from app.config import settings

logger = logging.getLogger(__name__)

broker_url = settings.redis_url or "redis://localhost:6379/0"
ssl_opts = {"ssl_cert_reqs": ssl.CERT_NONE} if broker_url.startswith("rediss://") else None

celery_app = Celery(
    "fieldwork",
    broker=broker_url,
    backend=broker_url,
)

celery_app.conf.update(
    task_serializer="json",
    result_serializer="json",
    accept_content=["json"],
    task_acks_late=True,
    task_reject_on_worker_lost=True,
    worker_prefetch_multiplier=1,
    worker_concurrency=settings.max_concurrent_workers,
    task_time_limit=int(settings.run_timeout_sec),
    task_soft_time_limit=max(10, int(settings.run_timeout_sec) - 5),
    broker_connection_retry_on_startup=True,
    result_expires=3600,
    **({"broker_use_ssl": ssl_opts, "redis_backend_use_ssl": ssl_opts} if ssl_opts else {}),
)


@celery_app.task(name="fieldwork.execute_run", bind=True, max_retries=0)
def execute_run_task(self, run_id: str) -> str:
    """Execute one onboarding audit run inside the bounded async orchestrator."""
    from app.services.orchestrator import execute_run

    logger.info("Celery task %s executing run %s", self.request.id, run_id)
    asyncio.run(execute_run(run_id))
    return run_id
