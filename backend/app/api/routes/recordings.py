"""Signed short-lived call recording playback proxy endpoint."""

from __future__ import annotations

import uuid
from urllib.parse import urlsplit

import httpx
import structlog
from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import Response
from simulator.audio_codec import encode_speech_pcm16

from app.core.config import settings
from app.core.errors import DB_ERRORS, CRMUnavailableError, record_dependency_failure
from app.core.security import verify_recording_token
from app.utils.audio import pcm16_to_wav

log = structlog.get_logger()
router = APIRouter()


@router.get("/recordings/{call_id}")
async def stream_signed_recording(
    call_id: str,
    expires: int = Query(..., ge=0),
    sig: str = Query(..., min_length=16, max_length=128),
) -> Response:
    """Verify HMAC-SHA256 signature and stream recording audio without exposing Twilio URL."""
    if not verify_recording_token(call_id, expires, sig):
        raise HTTPException(status_code=403, detail="Invalid or expired recording signature")

    recording_url: str | None = None
    if settings.db_configured:
        from sqlalchemy import select

        from app.db.session import AsyncSessionLocal
        from app.models.call import Call

        if AsyncSessionLocal is not None:
            try:
                call_uuid = uuid.UUID(call_id)
            except ValueError as exc:
                raise HTTPException(status_code=422, detail="Invalid call_id UUID") from exc

            try:
                async with AsyncSessionLocal() as db:
                    row = await db.scalar(select(Call).where(Call.id == call_uuid))
            except DB_ERRORS as exc:
                record_dependency_failure("crm", "get_recording_url")
                raise CRMUnavailableError("get_recording_url", exc) from exc
            if row is not None:
                recording_url = row.recording_url

    if not recording_url:
        raise HTTPException(status_code=404, detail="Recording not found")

    if recording_url.startswith("offline://"):
        pcm = encode_speech_pcm16(f"Offline recording for call {call_id}", min_duration_s=0.5)
        wav_bytes = pcm16_to_wav(pcm, sample_rate=8000)
        return Response(content=wav_bytes, media_type="audio/wav")

    if not _is_trusted_recording_url(recording_url):
        # The stored URL is fetched with the Twilio account credentials, so only ever send
        # them to Twilio's own API host over HTTPS (defence against a tampered CRM row).
        log.warning("recording.untrusted_url_refused", call_id=call_id)
        raise HTTPException(status_code=404, detail="Recording not found")

    auth = (
        (settings.TWILIO_ACCOUNT_SID, settings.TWILIO_AUTH_TOKEN)
        if settings.TWILIO_ACCOUNT_SID and settings.TWILIO_AUTH_TOKEN
        else None
    )
    try:
        async with httpx.AsyncClient(timeout=10.0, follow_redirects=False) as client:
            upstream = await client.get(recording_url, auth=auth)
    except httpx.HTTPError as exc:
        record_dependency_failure("twilio", "fetch_recording")
        log.error("recording.fetch_failed", call_id=call_id, error_type=type(exc).__name__)
        raise HTTPException(status_code=502, detail="Unable to stream recording") from exc
    if upstream.status_code != 200:
        record_dependency_failure("twilio", "fetch_recording")
        raise HTTPException(status_code=502, detail="Upstream recording fetch failed")
    media_type = upstream.headers.get("content-type", "audio/mpeg")
    return Response(content=upstream.content, media_type=media_type)


_TRUSTED_RECORDING_HOSTS = frozenset({"api.twilio.com"})


def _is_trusted_recording_url(url: str) -> bool:
    """Return ``True`` only for ``https://api.twilio.com/...`` recording URLs."""
    parsed = urlsplit(url)
    return (
        parsed.scheme == "https"
        and (parsed.hostname or "").lower() in _TRUSTED_RECORDING_HOSTS
        and parsed.port in (None, 443)
        and not parsed.username
        and not parsed.password
    )
