"""Background task handlers (run via scripts/run_worker.py)."""

from __future__ import annotations

from typing import Any

import structlog

from app.workers.queue import JobType

log = structlog.get_logger()


async def handle_job(job: dict[str, Any]) -> None:
    """Dispatch queued background job by type."""
    job_type = job.get("type")
    payload: dict[str, Any] = dict(job.get("payload") or {})
    log.info("worker.job_start", job_id=job.get("id"), type=job_type)

    if job_type == JobType.POST_CALL_SUMMARY.value:
        await _post_call_summary(payload)
    elif job_type == JobType.LEAD_SCORE_SYNC.value:
        await _lead_score_sync(payload)
    elif job_type == JobType.SLACK_ALERT.value:
        await _slack_alert(payload)
    elif job_type == JobType.CRM_SYNC.value:
        await _crm_sync(payload)
    else:
        log.warning("worker.unknown_job", type=job_type)


async def _post_call_summary(payload: dict[str, Any]) -> None:
    from app.services.crm import CRMService

    call_db_id = str(payload["call_db_id"]) if payload.get("call_db_id") else None
    call_sid = str(payload.get("call_sid") or "")
    language = str(payload.get("language") or "en")
    await CRMService.generate_and_store_summary(
        call_db_id=call_db_id,
        call_sid=call_sid,
        language=language,
    )


async def _lead_score_sync(payload: dict[str, Any]) -> None:
    from app.services.crm import CRMService

    call_db_id = str(payload["call_db_id"]) if payload.get("call_db_id") else None
    lead_score = float(payload.get("lead_score") or 0.0)
    intent = str(payload["intent"]) if payload.get("intent") is not None else None
    await CRMService.update_lead_score(
        call_db_id=call_db_id,
        lead_score=lead_score,
        intent=intent,
    )


async def _slack_alert(payload: dict[str, Any]) -> None:
    from app.services.crm import CRMService

    class _Session:
        phone_number = str(payload.get("phone") or "")
        call_sid = str(payload.get("call_sid") or "")
        detected_language = str(payload.get("language") or "en")

    await CRMService.send_slack_alert(
        _Session(),
        str(payload.get("transcript") or ""),
        str(payload.get("intent") or ""),
    )


async def _crm_sync(payload: dict[str, Any]) -> None:
    log.info("worker.crm_sync", call_sid=payload.get("call_sid"))
