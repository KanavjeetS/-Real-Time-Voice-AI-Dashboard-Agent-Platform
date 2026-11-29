"""Redis queue worker entrypoint (Layer 4). Run: python run_worker.py"""

from __future__ import annotations

import asyncio

import structlog

from app.core.logging import configure_logging
from app.workers.queue import dequeue
from app.workers.tasks import handle_job

configure_logging()
log = structlog.get_logger()


async def main() -> None:
    """Poll Redis queue and execute background CRM jobs."""
    log.info("worker.started")
    while True:
        job = await dequeue(timeout_sec=5)
        if job:
            try:
                await handle_job(job)
            except Exception as exc:
                log.error("worker.job_failed", error=str(exc))


if __name__ == "__main__":
    asyncio.run(main())
