"""
Lightweight Redis Queue Worker container (drop-in alternative to Celery).
Starts cleanly in docker-compose, enforces bounded concurrency with asyncio.Semaphore,
and executes queued audit runs with strict retries and timeouts.
"""

import asyncio
import json
import logging
import os

import redis  # type: ignore

from app.config import settings
from app.services.orchestrator import REDIS_QUEUE_KEY, execute_run, recover_stale_runs

logging.basicConfig(level=logging.INFO, format="%(asctime)s [worker] %(levelname)s %(message)s")
logger = logging.getLogger("fieldwork.worker")


async def worker_loop() -> None:
    redis_url = settings.redis_url or os.getenv("REDIS_URL", "redis://redis:6379/0")
    logger.info(
        "Starting Fieldwork worker (redis=%s, max_concurrent_runs=%d, max_workers_per_run=%d, max_retries=%d)",
        redis_url,
        settings.max_concurrent_runs,
        settings.max_concurrent_workers,
        settings.max_retries_per_task,
    )
    await recover_stale_runs()
    client = redis.from_url(redis_url, socket_timeout=5)
    sem = asyncio.Semaphore(settings.max_concurrent_runs)
    active: set[asyncio.Task] = set()

    async def _handle(run_id: str) -> None:
        async with sem:
            logger.info("Processing run %s", run_id)
            await execute_run(run_id)
            logger.info("Finished run %s", run_id)

    while True:
        try:
            item = await asyncio.to_thread(client.blpop, REDIS_QUEUE_KEY, 2)
            if item:
                _, raw = item
                payload = json.loads(raw.decode("utf-8"))
                run_id = payload["run_id"]
                t = asyncio.create_task(_handle(run_id))
                active.add(t)
                t.add_done_callback(active.discard)
        except Exception as exc:
            logger.warning("Worker queue poll error: %s", exc)
            await asyncio.sleep(2)


if __name__ == "__main__":
    asyncio.run(worker_loop())
