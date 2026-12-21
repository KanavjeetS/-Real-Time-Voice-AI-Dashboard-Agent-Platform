"""AI Calling Agent — Health, Liveness, and Readiness Endpoints."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter
from fastapi.responses import JSONResponse

from app.core.config import settings
from app.core.reliability import CircuitState, llm_circuit_breaker, stt_circuit_breaker

router = APIRouter()


async def _check_database() -> tuple[bool, bool]:
    db_ok = False
    db_crm_ready = False
    if settings.db_configured:
        try:
            from sqlalchemy import text

            from app.db.session import AsyncSessionLocal

            if AsyncSessionLocal is not None:
                async with AsyncSessionLocal() as db:
                    await db.execute(text("SELECT 1"))
                db_ok = True
                try:
                    async with AsyncSessionLocal() as db:
                        await db.execute(text("SELECT 1 FROM agents LIMIT 1"))
                    db_crm_ready = True
                except Exception:
                    db_crm_ready = False
        except Exception:
            db_ok = False
    return db_ok, db_crm_ready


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
    is_ready = db_ready and breakers_ready

    payload = {
        "status": "ready" if is_ready else "not_ready",
        "checks": {
            "database_ok": db_ready,
            "database_crm_ready": db_crm_ready,
            "llm_circuit_breaker": llm_state.value,
            "stt_circuit_breaker": stt_state.value,
        },
    }
    return JSONResponse(status_code=200 if is_ready else 503, content=payload)
