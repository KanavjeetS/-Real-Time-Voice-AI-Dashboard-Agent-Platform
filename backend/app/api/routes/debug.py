"""AI Calling Agent — Debug Endpoints (non-production only)."""

from __future__ import annotations

from typing import Any

import numpy as np
from fastapi import APIRouter, Depends, HTTPException, Query

from app.core.config import settings
from app.core.security import AuthPrincipal, require_viewer, sanitize_input_text

router = APIRouter()


@router.get("/stt-test")
async def stt_test(
    _principal: AuthPrincipal = Depends(require_viewer),
) -> dict[str, Any]:
    """Test STT with synthetic speech-like audio at telephony sample rate (8 kHz)."""
    from app.services.stt import STT_SAMPLE_RATE, STTService
    from app.utils.audio import pcm16_to_wav

    duration_s = 1.5
    t = np.linspace(0, duration_s, int(STT_SAMPLE_RATE * duration_s), dtype=np.float32)
    samples = (np.sin(2 * np.pi * 440 * t) * 16000).astype(np.int16)
    audio_bytes = samples.tobytes()

    result = await STTService.transcribe(audio_bytes, sample_rate=STT_SAMPLE_RATE)
    return {
        "status": "ok" if settings.GROQ_API_KEY else "offline_fallback",
        "provider": settings.effective_stt_provider,
        "model": settings.GROQ_STT_MODEL,
        "sample_rate_hz": STT_SAMPLE_RATE,
        "wav_bytes": len(pcm16_to_wav(audio_bytes, sample_rate=STT_SAMPLE_RATE)),
        "result": result,
    }


@router.get("/llm-test")
async def llm_test(
    _principal: AuthPrincipal = Depends(require_viewer),
) -> dict[str, Any]:
    """Test LLM + intent classification (supports offline fallback)."""
    from app.services.llm import LLMService

    result = await LLMService.generate_response(
        messages=[{"role": "user", "content": "Hello, I'm calling about my loan application."}],
        system_prompt="You are a loan follow-up agent named Priya.",
        detected_language="en",
    )
    return {
        "status": "ok" if settings.GROQ_API_KEY else "offline_fallback",
        "provider": settings.effective_llm_provider,
        "model": settings.GROQ_LLM_MODEL,
        "intent_model": settings.groq_intent_model,
        "result": result,
    }


@router.get("/tts-test")
async def tts_test(
    text: str = Query(default="Hello, this is a test of the voice system."),
    _principal: AuthPrincipal = Depends(require_viewer),
) -> dict[str, Any]:
    """Test TTS pipeline — returns audio length."""
    from app.services.tts import TTSService

    try:
        cleaned = sanitize_input_text(text, max_length=settings.MAX_TEXT_LENGTH)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    audio_bytes = await TTSService.synthesize(cleaned, language="en")
    return {
        "status": "ok",
        "provider": TTSService._active_provider(),
        "audio_bytes": len(audio_bytes),
        "duration_ms": int(len(audio_bytes) / 8),
        "voice": settings.TTS_VOICE_ENGLISH,
    }


@router.get("/providers")
async def provider_status(
    _principal: AuthPrincipal = Depends(require_viewer),
) -> dict[str, Any]:
    """Check status of all configured providers."""
    return {
        "groq": bool(settings.GROQ_API_KEY),
        "groq_llm_model": settings.GROQ_LLM_MODEL,
        "groq_stt_model": settings.GROQ_STT_MODEL,
        "deepgram": bool(settings.DEEPGRAM_API_KEY),
        "twilio": bool(settings.TWILIO_ACCOUNT_SID and settings.TWILIO_AUTH_TOKEN),
        "llm_provider": settings.effective_llm_provider,
        "stt_provider": settings.effective_stt_provider,
        "tts_provider": settings.TTS_PROVIDER,
        "database": settings.db_configured,
        "redis": bool(settings.REDIS_URL),
        "slack": bool(settings.SLACK_WEBHOOK_URL),
        "model_tier": settings.MODEL_TIER,
    }


@router.get("/smoke-test")
async def smoke_test(
    _principal: AuthPrincipal = Depends(require_viewer),
) -> dict[str, Any]:
    """Run LLM + STT quick checks and return a single pass/fail summary."""
    from app.services.llm import LLMService
    from app.services.stt import STT_SAMPLE_RATE, STTService

    checks: dict[str, bool] = {"groq_api_key": bool(settings.GROQ_API_KEY)}

    llm = await LLMService.generate_response(
        messages=[{"role": "user", "content": "Say hello in one short sentence."}],
        system_prompt="You are a helpful assistant.",
        detected_language="en",
        max_tokens=40,
    )
    checks["llm"] = bool(
        llm.get("response") and "technical issue" not in str(llm["response"]).lower()
    )

    t = np.linspace(0, 1.0, STT_SAMPLE_RATE, dtype=np.float32)
    pcm = (np.sin(2 * np.pi * 440 * t) * 16000).astype(np.int16).tobytes()
    stt = await STTService.transcribe(pcm, sample_rate=STT_SAMPLE_RATE)
    checks["stt_api"] = int(stt.get("latency_ms", 0)) > 0 and float(stt.get("confidence", 0)) >= 0

    all_ok = checks["llm"] and checks["stt_api"]
    return {
        "status": "ok" if all_ok else "degraded",
        "mode": settings.effective_llm_provider,
        "checks": checks,
        "llm_preview": str(llm.get("response", ""))[:120],
    }
