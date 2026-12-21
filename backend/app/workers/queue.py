"""Redis-backed job queue (RQ/Celery-compatible pattern, lightweight)."""

from __future__ import annotations

import json
import uuid
from enum import StrEnum
from typing import Any

import structlog

from app.core.errors import REDIS_ERRORS, RedisNotConfiguredError, record_dependency_failure

log = structlog.get_logger()

QUEUE_KEY = "vahanai:jobs"


class JobType(StrEnum):
    """Background worker job types."""

    POST_CALL_SUMMARY = "post_call_summary"
    LEAD_SCORE_SYNC = "lead_score_sync"
    SLACK_ALERT = "slack_alert"
    CRM_SYNC = "crm_sync"


async def enqueue(job_type: JobType, payload: dict[str, Any]) -> str | None:
    """Push a job to Redis.

    Returns the job id, or ``None`` when the job could not be queued (Redis unset or down).
    Enqueueing happens at the end of a live call, so failures are logged and counted rather
    than raised into the media loop.
    """
    job_id = uuid.uuid4().hex
    job = {
        "id": job_id,
        "type": job_type.value,
        "payload": payload,
    }
    try:
        from app.db.redis_client import get_redis

        redis = await get_redis()
        await redis.lpush(QUEUE_KEY, json.dumps(job))  # type: ignore[misc]
    except RedisNotConfiguredError:
        log.info("queue.disabled_job_dropped", job_type=job_type.value)
        return None
    except REDIS_ERRORS as exc:
        record_dependency_failure("redis", "enqueue")
        log.error(
            "queue.enqueue_failed",
            job_type=job_type.value,
            error_type=type(exc).__name__,
            error=str(exc),
        )
        return None
    log.info("queue.enqueued", job_id=job_id, type=job_type.value)
    return job_id


async def dequeue(timeout_sec: int = 5) -> dict[str, Any] | None:
    """Blocking pop for worker process."""
    from app.db.redis_client import get_redis

    redis = await get_redis()
    result = await redis.brpop([QUEUE_KEY], timeout=timeout_sec)  # type: ignore[misc]
    if not result:
        return None
    _, raw = result
    try:
        loaded = json.loads(raw)
    except ValueError:
        log.error("queue.malformed_job_dropped", size=len(raw))
        return None
    return loaded if isinstance(loaded, dict) else None
