"""AI Calling Agent — Calls, TwiML Webhooks, Warm Transfer, and Callbacks API Routes."""

from __future__ import annotations

import asyncio
import uuid
from typing import Any

import structlog
from fastapi import APIRouter, Depends, Form, HTTPException, Query, Request
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.conversation.contact_review import pending_review
from app.conversation.tools import (
    book_callback,
    is_phone_dnc,
    list_callbacks,
    trigger_warm_transfer,
)
from app.core.admission import admit_dial, admit_webhook
from app.core.config import settings
from app.core.errors import DNCCheckUnavailableError, record_dependency_failure
from app.core.security import (
    AuthPrincipal,
    create_stream_token,
    escape_xml_attr,
    reconstruct_twilio_request_url,
    require_operator,
    require_viewer,
    sanitize_input_text,
    validate_agent_id,
    verify_twilio_signature,
)
from app.services.crm import CRMService
from app.services.providers_offline import OfflineTwilio
from app.utils.phone import (
    format_twilio_error,
    is_within_indian_calling_hours,
    normalize_phone_e164,
)

log = structlog.get_logger()
router = APIRouter()


class InitiateCallRequest(BaseModel):
    """Request body for triggering an outbound voice call."""

    model_config = ConfigDict(extra="forbid")

    phone_number: str = Field(..., min_length=4, max_length=32)
    agent_id: str | None = Field(default=None, max_length=64)
    lead_name: str | None = Field(default=None, max_length=120)

    @field_validator("phone_number")
    @classmethod
    def validate_phone(cls, value: str) -> str:
        return normalize_phone_e164(value, default_region=settings.DEFAULT_PHONE_REGION)

    @field_validator("agent_id")
    @classmethod
    def validate_agent(cls, value: str | None) -> str | None:
        if value is None or not value.strip():
            return None
        return validate_agent_id(value)


class CallbackCreateRequest(BaseModel):
    """Payload for explicitly booking a callback slot for a call/lead."""

    slot_iso: str = Field(..., min_length=3, max_length=120)
    phone_number: str = Field(default="", max_length=32)
    lead_id: str | None = Field(default=None, max_length=36)
    notes: str = Field(default="", max_length=500)

    @field_validator("phone_number")
    @classmethod
    def validate_phone(cls, value: str) -> str:
        if not value.strip():
            return ""
        return normalize_phone_e164(value, default_region=settings.DEFAULT_PHONE_REGION)


class WarmTransferRequest(BaseModel):
    """Optional override target number for warm transfer."""

    target_number: str | None = Field(default=None, max_length=32)

    @field_validator("target_number")
    @classmethod
    def validate_target(cls, value: str | None) -> str | None:
        if value is None or not value.strip():
            return None
        return normalize_phone_e164(value, default_region=settings.DEFAULT_PHONE_REGION)


async def _validate_twilio_webhook(request: Request, form_params: dict[str, str]) -> None:
    await admit_webhook(request.client.host if request.client is not None else "unknown")

    signature = request.headers.get("X-Twilio-Signature")
    req_url = reconstruct_twilio_request_url(request)
    if not verify_twilio_signature(req_url, form_params, signature):
        # Also verify against configured TWILIO_WEBHOOK_BASE_URL when proxied behind tunnel
        alt_url = f"{settings.TWILIO_WEBHOOK_BASE_URL.rstrip('/')}{request.url.path}"
        if request.url.query:
            alt_url = f"{alt_url}?{request.url.query}"
        if not verify_twilio_signature(alt_url, form_params, signature):
            raise HTTPException(status_code=403, detail="Invalid Twilio signature")


@router.post("/calls/initiate")
async def initiate_call(
    req: InitiateCallRequest,
    principal: AuthPrincipal = Depends(require_operator),
) -> dict[str, Any]:
    """Trigger an outbound call (enforces RBAC, rate limits, DNC, and IST calling hours)."""
    await admit_dial(principal)

    to_number = req.phone_number

    try:
        on_dnc_list = await is_phone_dnc(to_number)
    except DNCCheckUnavailableError as exc:
        # Fail closed: never dial a number whose DNC status could not be verified.
        raise HTTPException(
            status_code=503,
            detail="Dial blocked: the Do-Not-Call registry is unavailable. Retry shortly.",
            headers={"Retry-After": "30"},
        ) from exc
    if on_dnc_list:
        raise HTTPException(
            status_code=409,
            detail="Dial blocked: phone number is registered on the Do-Not-Call (DNC) list.",
        )

    if settings.db_configured or settings.effective_twilio_mode == "live":
        try:
            held = await pending_review(to_number)
        except DNCCheckUnavailableError as exc:
            raise HTTPException(
                status_code=503, detail="Cannot verify contact review status"
            ) from exc
        if held:
            raise HTTPException(status_code=409, detail="Dial paused for contact preference review")

    if settings.ENFORCE_CALLING_HOURS and not is_within_indian_calling_hours():
        start_h = settings.CALLING_HOURS_START_IST
        end_h = settings.CALLING_HOURS_END_IST
        raise HTTPException(
            status_code=403,
            detail=(
                f"Dial blocked outside permitted IST calling hours "
                f"({start_h:02d}:00-{end_h:02d}:00 IST)."
            ),
        )

    live_credentials = bool(
        settings.TWILIO_ACCOUNT_SID.strip() and settings.TWILIO_AUTH_TOKEN.strip()
    )
    if settings.effective_twilio_mode == "live" and not live_credentials:
        # TWILIO_MODE=live with missing credentials must fail fast, not call the SDK.
        raise HTTPException(
            status_code=503,
            detail="Twilio credentials not configured for live mode.",
        )

    if settings.effective_twilio_mode == "offline":
        offline_call = OfflineTwilio.create_call(
            to=to_number,
            from_=settings.TWILIO_PHONE_NUMBER or "+15550100100",
            agent_id=req.agent_id,
        )
        log.info(
            "call.initiated_offline",
            call_sid=offline_call["sid"],
            agent_id=req.agent_id,
            actor=principal.username,
        )
        return {
            "call_sid": offline_call["sid"],
            "status": offline_call["status"],
            "to": to_number,
            "mode": "offline",
        }

    from twilio.base.exceptions import TwilioException, TwilioRestException
    from twilio.rest import Client

    try:
        client = Client(settings.TWILIO_ACCOUNT_SID, settings.TWILIO_AUTH_TOKEN)
        agent_qs = f"?agentId={req.agent_id}" if req.agent_id else ""
        webhook_url = f"{settings.TWILIO_WEBHOOK_BASE_URL}/api/v1/ws/twilio/twiml{agent_qs}"

        # The Twilio SDK is synchronous; calling it inline would stall every live media
        # stream served by this event loop for the duration of the REST round trip.
        call = await asyncio.to_thread(
            client.calls.create,
            to=to_number,
            from_=settings.TWILIO_PHONE_NUMBER,
            url=webhook_url,
            method="POST",
            # No durable, verified per-call recording consent exists in this API.
            # Do not record first and ask later. Legacy recording retrieval is separate.
            record=False,
            status_callback=f"{settings.TWILIO_WEBHOOK_BASE_URL}/api/v1/calls/status",
            status_callback_method="POST",
        )

        log.info(
            "call.initiated",
            call_sid=call.sid,
            agent_id=req.agent_id,
            actor=principal.username,
        )
        return {
            "call_sid": call.sid,
            "status": call.status,
            "to": to_number,
            "mode": "live",
        }
    except TwilioRestException as exc:
        record_dependency_failure("twilio", "create_call")
        log.error("call.initiate_twilio_error", code=exc.code, msg=str(exc))
        raise HTTPException(status_code=400, detail=format_twilio_error(exc)) from exc
    except (TwilioException, OSError) as exc:
        record_dependency_failure("twilio", "create_call")
        log.error("call.initiate_error", error_type=type(exc).__name__, error=str(exc))
        raise HTTPException(
            status_code=502,
            detail="Failed to initiate call: Twilio could not be reached.",
        ) from exc


@router.post("/ws/twilio/twiml")
async def twiml_connect(
    request: Request,
    agentId: str = Query(default=""),
    CallSid: str = Form(default=""),
) -> Response:
    """TwiML webhook: validates Twilio signature, escapes XML, and issues signed WS token."""
    form = await request.form()
    form_params = {str(k): str(v) for k, v in form.items()}
    await _validate_twilio_webhook(request, form_params)

    try:
        safe_agent = validate_agent_id(agentId)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    if not CallSid or len(CallSid) > 50:
        raise HTTPException(status_code=422, detail="Missing or invalid CallSid")
    # The signed webhook, not a later WebSocket frame, supplies the destination.
    phone = form_params.get("To", "")
    if phone:
        try:
            phone = normalize_phone_e164(phone)
        except ValueError:
            phone = ""  # an anonymous/non-telephone endpoint must not drive phone actions
    stream_token = create_stream_token(call_sid=CallSid, agent_id=safe_agent, phone_number=phone)
    if len("streamToken") + len(stream_token) >= 500:
        raise HTTPException(status_code=422, detail="Stream parameters too long")
    from urllib.parse import urlsplit

    base = urlsplit(settings.TWILIO_WEBHOOK_BASE_URL.rstrip("/"))
    if (
        base.scheme not in {"https", "http"}
        or not base.hostname
        or base.query
        or base.fragment
        or base.username
        or base.password
        or (settings.is_production and base.scheme != "https")
    ):
        raise HTTPException(status_code=503, detail="Invalid public webhook origin")
    ws_url = escape_xml_attr(f"wss://{base.netloc}{base.path}/api/v1/ws/twilio")
    param_xml = (
        f'        <Parameter name="streamToken" value="{escape_xml_attr(stream_token)}" />\n'
    )
    if safe_agent:
        param_xml += f'        <Parameter name="agentId" value="{escape_xml_attr(safe_agent)}" />\n'
    twiml = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        "<Response>\n"
        "    <Connect>\n"
        f'        <Stream url="{ws_url}">\n'
        f"{param_xml}"
        "        </Stream>\n"
        "    </Connect>\n"
        "</Response>"
    )
    log.info("twiml.generated", agent_id=safe_agent or "default")
    return Response(content=twiml, media_type="application/xml")


@router.post("/calls/status")
async def call_status_callback(
    request: Request,
    CallSid: str = Form(default=""),
    CallStatus: str = Form(default=""),
    To: str = Form(default=""),
    From: str = Form(default=""),
) -> dict[str, bool]:
    """Twilio status callback — validates signature and updates call status in DB."""
    form = await request.form()
    form_params = {str(k): str(v) for k, v in form.items()}
    await _validate_twilio_webhook(request, form_params)

    log.info("call.status_callback", call_sid=CallSid, status=CallStatus, to=To, from_=From)
    if CallSid and CallStatus and settings.db_configured:
        await CRMService.update_call_status(CallSid, CallStatus)
    return {"received": True}


@router.post("/calls/recording-status")
async def recording_status_callback(
    request: Request,
    CallSid: str = Form(default=""),
    RecordingUrl: str = Form(default=""),
    RecordingStatus: str = Form(default=""),
) -> dict[str, bool]:
    """Twilio recording callback — validates signature and persists internal recording URL."""
    form = await request.form()
    form_params = {str(k): str(v) for k, v in form.items()}
    await _validate_twilio_webhook(request, form_params)

    if CallSid and settings.db_configured:
        await CRMService.update_recording(CallSid, RecordingUrl, RecordingStatus)
    return {"received": True}


@router.post("/calls/{call_id}/transfer")
async def warm_transfer_call(
    call_id: str,
    payload: WarmTransferRequest | None = None,
    _principal: AuthPrincipal = Depends(require_operator),
) -> dict[str, Any]:
    """Trigger warm transfer to human specialist for a call (ID or CallSid)."""
    call_sid = call_id
    target_number = (
        payload.target_number
        if payload and payload.target_number
        else settings.WARM_TRANSFER_NUMBER
    )

    if settings.db_configured:
        from sqlalchemy import select

        from app.db.session import AsyncSessionLocal
        from app.models.call import Agent, Call

        if AsyncSessionLocal is not None:
            async with AsyncSessionLocal() as db:
                call_row: Call | None = None
                try:
                    call_uuid = uuid.UUID(call_id)
                    call_row = await db.scalar(select(Call).where(Call.id == call_uuid))
                except ValueError:
                    call_row = await db.scalar(select(Call).where(Call.call_sid == call_id))
                if call_row is not None:
                    call_sid = call_row.call_sid or call_id
                    if not target_number and call_row.agent_id is not None:
                        agent_row = await db.scalar(
                            select(Agent).where(Agent.id == call_row.agent_id)
                        )
                        if agent_row and agent_row.escalation_number:
                            target_number = agent_row.escalation_number

    if not target_number:
        # Never fall back to a hard-coded number: transferring a live borrower to an
        # unconfigured line would leak their call to an arbitrary third party.
        raise HTTPException(
            status_code=409,
            detail=(
                "No warm-transfer target configured: pass target_number, set the agent's "
                "escalation_number, or set WARM_TRANSFER_NUMBER."
            ),
        )

    result = await trigger_warm_transfer(call_sid=call_sid, target_number=target_number)
    if result.get("transfer_status") == "failed":
        raise HTTPException(status_code=502, detail="Warm transfer failed at Twilio")
    return result


@router.post("/calls/{call_id}/callbacks", status_code=201)
async def create_call_callback(
    call_id: str,
    payload: CallbackCreateRequest,
    _principal: AuthPrincipal = Depends(require_operator),
) -> dict[str, Any]:
    """Book a scheduled callback slot for a call/lead."""
    try:
        clean_slot = sanitize_input_text(payload.slot_iso, max_length=120)
        clean_notes = (
            sanitize_input_text(payload.notes, max_length=500) if payload.notes.strip() else ""
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    return await book_callback(
        lead_id=payload.lead_id,
        phone=payload.phone_number,
        slot_iso=clean_slot,
        notes=clean_notes,
        call_sid=call_id,
    )


@router.get("/callbacks")
async def get_callbacks(
    limit: int = Query(default=50, ge=1, le=200),
    _principal: AuthPrincipal = Depends(require_viewer),
) -> dict[str, Any]:
    """List booked callback calendar entries."""
    items = await list_callbacks(limit=limit)
    return {"callbacks": items, "total": len(items)}


@router.get("/calls")
async def list_calls(
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    _principal: AuthPrincipal = Depends(require_viewer),
) -> dict[str, Any]:
    """List recent calls from CRM (with signed recording URLs)."""
    stats = await CRMService.get_dashboard_stats()
    calls = list(stats.get("recent_calls", []))
    return {
        "calls": calls[offset : offset + limit],
        "total": stats.get("total_calls_today", len(calls)),
    }


@router.get("/calls/{call_id}/turns")
async def call_turns(
    call_id: str,
    _principal: AuthPrincipal = Depends(require_viewer),
) -> dict[str, Any]:
    """Return transcript turns for a call."""
    try:
        turns = await CRMService.get_call_turns(call_id)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="call_id must be a UUID") from exc
    return {"call_id": call_id, "turns": turns}
