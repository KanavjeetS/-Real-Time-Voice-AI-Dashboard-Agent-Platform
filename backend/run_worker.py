"""Redis queue worker entrypoint (Layer 4). Run: python run_worker.py"""

from __future__ import annotations

import asyncio

import structlog

from app.core.logging import configure_logging
from app.db.redis_client import close_redis
from app.db.session import close_db, init_db
from app.workers.queue import dequeue
from app.workers.tasks import handle_job

configure_logging()
log = structlog.get_logger()


async def main() -> None:
    """Initialize DB, poll Redis queue, and execute background CRM jobs."""
    await init_db()
    log.info("worker.started")
    try:
        while True:
            job = await dequeue(timeout_sec=5)
            if job:
                try:
                    await handle_job(job)
                except Exception as exc:
                    log.error("worker.job_failed", error=str(exc))
    finally:
        await close_db()
        await close_redis()


if __name__ == "__main__":
    asyncio.run(main())
