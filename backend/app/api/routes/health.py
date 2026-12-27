"""AI Calling Agent — Health, Liveness, and Readiness Endpoints."""

from __future__ import annotations

import asyncio
from typing import Any

from fastapi import APIRouter
from fastapi.responses import JSONResponse

from app.conversation.contact_permission import PermissionUnavailable, verifier_key
from app.core.admission import shared_store_ready
from app.core.config import settings
from app.core.errors import DB_ERRORS
from app.core.reliability import CircuitState, llm_circuit_breaker, stt_circuit_breaker

router = APIRouter()


_PROBE_TIMEOUT_S = 2.0


async def _probe(statement: str) -> bool:
    """Run one probe query with a hard timeout; ``False`` on any database failure."""
    from sqlalchemy import text

    from app.db.session import AsyncSessionLocal

    if AsyncSessionLocal is None:
        return False
    session_factory = AsyncSessionLocal

    async def _run() -> None:
        async with session_factory() as db:
            await db.execute(text(statement))

    try:
        await asyncio.wait_for(_run(), timeout=_PROBE_TIMEOUT_S)
    except DB_ERRORS:
        return False
    return True


async def _check_database() -> tuple[bool, bool]:
    if not settings.db_configured:
        return False, False
    db_ok = await _probe("SELECT 1")
    db_crm_ready = db_ok and await _probe("SELECT 1 FROM agents LIMIT 1")
    return db_ok, db_crm_ready


async def _contact_permission_ready() -> bool:
    """Separate readiness for the offline affirmative-permission path, never live capability."""
    try:
        verifier_key()
    except PermissionUnavailable:
        return False
    return (
        await _probe(
            "SELECT id, receipt_hash, expires_at, consumed_at FROM contact_permissions LIMIT 1"
        )
        and await _probe("SELECT phone, revision, active_call_sid FROM contact_states LIMIT 1")
        and await _probe("SELECT id FROM contact_session_closures LIMIT 1")
    )


@router.get("/health")
async def health() -> dict[str, Any]:
    """Compatibility health probe with provider and DB status."""
    db_ok, db_crm_ready = await _check_database()
    return {
        "status": "ok",
        "env": settings.APP_ENV,
        "tier": settings.MODEL_TIER,
        "db_enabled": settings.db_configured,
        "db_connected": db_ok,
        "db_crm_ready": db_crm_ready,
        "groq_configured": bool(settings.GROQ_API_KEY),
        "twilio_configured": bool(settings.TWILIO_ACCOUNT_SID and settings.TWILIO_AUTH_TOKEN),
        "live_telephony_enabled": False,
        "synthetic_media_enabled": settings.synthetic_media_enabled,
        "contact_permission_ready": await _contact_permission_ready(),
        "llm_provider": settings.effective_llm_provider,
        "stt_provider": settings.effective_stt_provider,
        "tts_provider": settings.TTS_PROVIDER,
    }


@router.get("/healthz")
async def healthz() -> dict[str, str]:
    """Liveness probe returning 200 when ASGI process is responsive."""
    return {"status": "ok"}


@router.get("/readyz")
async def readyz() -> JSONResponse:
    """Readiness probe returning 503 if DB is configured & down or breakers are OPEN."""
    db_ok, db_crm_ready = await _check_database()
    db_ready = (not settings.db_configured) or db_ok
    llm_state = llm_circuit_breaker.state
    stt_state = stt_circuit_breaker.state
    breakers_ready = llm_state != CircuitState.OPEN and stt_state != CircuitState.OPEN
    admission_ready = await shared_store_ready()
    is_ready = db_ready and breakers_ready and admission_ready

    payload = {
        "status": "ready" if is_ready else "not_ready",
        "checks": {
            "database_ok": db_ready,
            "admission_store_ready": admission_ready,
            "database_crm_ready": db_crm_ready,
            "contact_permission_ready": await _contact_permission_ready(),
            "live_telephony_enabled": False,
            "synthetic_media_enabled": settings.synthetic_media_enabled,
            "llm_circuit_breaker": llm_state.value,
            "stt_circuit_breaker": stt_state.value,
        },
    }
    return JSONResponse(status_code=200 if is_ready else 503, content=payload)
