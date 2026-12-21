"""Redis queue worker entrypoint (Layer 4). Run: python backend/run_worker.py"""

from __future__ import annotations

import asyncio

import structlog

from app.core.errors import (
    REDIS_ERRORS,
    DependencyUnavailableError,
    record_dependency_failure,
)
from app.core.logging import configure_logging
from app.db.redis_client import close_redis
from app.db.session import close_db, init_db
from app.workers.queue import dequeue
from app.workers.tasks import handle_job

configure_logging()
log = structlog.get_logger()

_MAX_BACKOFF_S = 30.0


async def run_once(timeout_sec: int = 5) -> bool:
    """Pop and run at most one job. Returns ``True`` if a job was taken off the queue.

    A failing job is logged with its id and type and then dropped, so one bad payload cannot
    wedge the queue. Redis errors propagate to :func:`main`, which backs off and retries.
    """
    job = await dequeue(timeout_sec=timeout_sec)
    if not job:
        return False
    job_id = job.get("id")
    job_type = job.get("type")
    try:
        await handle_job(job)
    except DependencyUnavailableError as exc:
        log.error(
            "worker.job_failed_dependency",
            job_id=job_id,
            type=job_type,
            dependency=exc.dependency,
            operation=exc.operation,
        )
    except (KeyError, TypeError, ValueError) as exc:
        log.error(
            "worker.job_failed_bad_payload",
            job_id=job_id,
            type=job_type,
            error_type=type(exc).__name__,
            error=str(exc),
        )
    except Exception:
        log.exception("worker.job_failed_unexpected", job_id=job_id, type=job_type)
    return True


async def main() -> None:
    """Initialize DB, poll the Redis queue, and execute background CRM jobs forever."""
    await init_db()
    log.info("worker.started")
    backoff = 1.0
    try:
        while True:
            try:
                await run_once(timeout_sec=5)
            except REDIS_ERRORS as exc:
                # Redis outage: keep the process alive and retry with capped backoff
                # instead of crash-looping under the process supervisor.
                record_dependency_failure("redis", "dequeue")
                log.warning(
                    "worker.redis_unavailable",
                    error_type=type(exc).__name__,
                    retry_in_s=backoff,
                )
                await close_redis()
                await asyncio.sleep(backoff)
                backoff = min(backoff * 2.0, _MAX_BACKOFF_S)
                continue
            backoff = 1.0
    finally:
        await close_db()
        await close_redis()


if __name__ == "__main__":
    asyncio.run(main())
