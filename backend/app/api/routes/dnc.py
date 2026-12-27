"""Do-Not-Call (DNC) / Opt-out registry endpoints."""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from app.conversation.contact_review import release_review, review_queue
from app.conversation.tools import list_dnc_entries, register_dnc_opt_out, remove_dnc_entry
from app.core.config import settings
from app.core.security import (
    AuthPrincipal,
    require_admin,
    require_operator,
    require_viewer,
    sanitize_input_text,
)
from app.utils.phone import normalize_phone_e164

router = APIRouter()


class DNCAddRequest(BaseModel):
    """Payload to register a phone number on the DNC blocklist."""

    phone_number: str = Field(..., min_length=4, max_length=32)
    reason: str = Field(default="manual_opt_out", max_length=200)


@router.get("/dnc")
async def get_dnc_list(
    limit: int = Query(default=100, ge=1, le=500),
    _principal: AuthPrincipal = Depends(require_viewer),
) -> dict[str, Any]:
    """List phone numbers registered on the DNC opt-out list."""
    entries = await list_dnc_entries(limit=limit)
    return {"entries": entries, "total": len(entries)}


@router.post("/dnc", status_code=201)
async def add_dnc_entry(
    payload: DNCAddRequest,
    principal: AuthPrincipal = Depends(require_operator),
) -> dict[str, Any]:
    """Add a phone number to the DNC opt-out registry."""
    try:
        normalized = normalize_phone_e164(
            payload.phone_number,
            default_region=settings.DEFAULT_PHONE_REGION,
        )
        clean_reason = sanitize_input_text(
            payload.reason,
            max_length=min(200, settings.MAX_TEXT_LENGTH),
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    result = await register_dnc_opt_out(
        normalized,
        reason=clean_reason,
        source="manual",
        created_by=principal.username,
    )
    if result.get("persisted") is False:
        # Other API/worker instances read the database, so an unpersisted opt-out is not
        # yet enforced fleet-wide. Tell the operator to retry instead of reporting success.
        raise HTTPException(
            status_code=503,
            detail="DNC registry database unavailable; the opt-out was not saved. Retry.",
            headers={"Retry-After": "30"},
        )
    return result


@router.delete("/dnc/{phone_number}")
async def delete_dnc_entry(
    phone_number: str,
    _principal: AuthPrincipal = Depends(require_operator),
) -> dict[str, Any]:
    """Remove a phone number from the DNC registry."""
    try:
        normalized = normalize_phone_e164(
            phone_number,
            default_region=settings.DEFAULT_PHONE_REGION,
        )
    except ValueError:
        normalized = phone_number.strip()

    removed = await remove_dnc_entry(normalized)
    if not removed:
        raise HTTPException(status_code=404, detail="Phone number not found in DNC registry")
    return {"removed": True, "phone": normalized}


@router.get("/contact-reviews")
async def list_contact_reviews(
    limit: int = Query(default=50, ge=1, le=200), _principal: AuthPrincipal = Depends(require_admin)
) -> list[dict[str, str | int | None]]:
    """Open review IDs and masked destinations; only within this deployment database."""
    return await review_queue(limit)


class ReviewRelease(BaseModel):
    """Reference to a separately adjudicated case; never paste caller conversations here."""

    evidence_ref: str = Field(
        min_length=3, max_length=120, pattern=r"^[a-zA-Z0-9][a-zA-Z0-9_./:-]+$"
    )


@router.post("/contact-reviews/{review_id}/release")
async def release_contact_review(
    review_id: uuid.UUID, payload: ReviewRelease, principal: AuthPrincipal = Depends(require_admin)
) -> dict[str, bool]:
    """Admin only. This does not remove permanent DNC or release any other review."""
    if not await release_review(review_id, principal.user_id, payload.evidence_ref):
        raise HTTPException(status_code=404, detail="No matching open review")
    return {"released": True}
