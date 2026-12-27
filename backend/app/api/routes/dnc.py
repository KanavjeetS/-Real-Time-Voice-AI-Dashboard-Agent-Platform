"""Do-Not-Call (DNC) / Opt-out registry endpoints."""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field, SecretStr

from app.conversation.contact_permission import (
    PermissionDenied,
    approve_permission,
    contact_status,
    permission_audit,
    reconcile_session,
    require_deployment_actor,
    revoke_permission,
)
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


def _authorized_contact_actor(principal: AuthPrincipal, *, named_admin: bool = False) -> None:
    try:
        require_deployment_actor(principal)
    except PermissionDenied as exc:
        raise HTTPException(status_code=exc.status, detail=str(exc)) from None
    if named_admin and principal.auth_method != "jwt":
        raise HTTPException(status_code=403, detail="Named administrator authentication required")


class DNCAddRequest(BaseModel):
    """Payload to register a phone number on the DNC blocklist."""

    phone_number: str = Field(..., min_length=4, max_length=32)
    reason: str = Field(default="manual_opt_out", max_length=200)


@router.get("/dnc")
async def get_dnc_list(
    limit: int = Query(default=100, ge=1, le=500),
    principal: AuthPrincipal = Depends(require_viewer),
) -> dict[str, Any]:
    """List phone numbers registered on the DNC opt-out list."""
    _authorized_contact_actor(principal)
    entries = await list_dnc_entries(limit=limit)
    return {"entries": entries, "total": len(entries)}


@router.post("/dnc", status_code=201)
async def add_dnc_entry(
    payload: DNCAddRequest,
    principal: AuthPrincipal = Depends(require_operator),
) -> dict[str, Any]:
    """Add a phone number to the DNC opt-out registry."""
    _authorized_contact_actor(principal)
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
    principal: AuthPrincipal = Depends(require_operator),
) -> dict[str, Any]:
    """Compatibility endpoint: permanent DNC cannot be removed."""
    _authorized_contact_actor(principal)
    try:
        normalized = normalize_phone_e164(
            phone_number,
            default_region=settings.DEFAULT_PHONE_REGION,
        )
    except ValueError:
        normalized = phone_number.strip()

    try:
        removed = await remove_dnc_entry(normalized)
    except PermissionDenied as exc:
        raise HTTPException(status_code=exc.status, detail=str(exc)) from None
    return {"removed": removed}


@router.get("/contact-reviews")
async def list_contact_reviews(
    limit: int = Query(default=50, ge=1, le=200), principal: AuthPrincipal = Depends(require_admin)
) -> list[dict[str, str | int | None]]:
    """Open review IDs and masked destinations; only within this deployment database."""
    _authorized_contact_actor(principal)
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
    """Named admin only. This cannot restore a permission or remove permanent DNC."""
    _authorized_contact_actor(principal, named_admin=True)
    if not await release_review(review_id, principal.user_id, payload.evidence_ref):
        raise HTTPException(status_code=404, detail="No matching open review")
    return {"released": True}


class ContactPermissionApproval(BaseModel):
    """Externally verified and signed receipt; no operator-created checkbox consent."""

    model_config = ConfigDict(extra="forbid")
    receipt: SecretStr = Field(min_length=64, max_length=4096)


class ContactPermissionStatus(BaseModel):
    model_config = ConfigDict(extra="forbid")
    phone_number: str = Field(min_length=4, max_length=32)


@router.post("/contact-permissions", status_code=201)
async def approve_contact_permission(
    payload: ContactPermissionApproval, principal: AuthPrincipal = Depends(require_admin)
) -> dict[str, str | int | None]:
    """Named admin approval of a separate affirmative one-shot receipt."""
    try:
        return await approve_permission(payload.receipt.get_secret_value(), principal)
    except PermissionDenied as exc:
        raise HTTPException(status_code=exc.status, detail=str(exc)) from None


@router.post("/contact-permissions/status")
async def get_contact_permission_status(
    payload: ContactPermissionStatus, principal: AuthPrincipal = Depends(require_admin)
) -> dict[str, str | int | bool | None]:
    """Inspect masked contact state; POST avoids raw phone data in URL logs."""
    try:
        require_deployment_actor(principal)
        phone = normalize_phone_e164(payload.phone_number, settings.DEFAULT_PHONE_REGION)
    except PermissionDenied as exc:
        raise HTTPException(status_code=exc.status, detail=str(exc)) from None
    except ValueError:
        raise HTTPException(status_code=422, detail="Invalid phone number") from None
    return await contact_status(phone)


class ContactPermissionRevocation(BaseModel):
    model_config = ConfigDict(extra="forbid")
    evidence_ref: str = Field(
        min_length=3, max_length=120, pattern=r"^[A-Za-z0-9][A-Za-z0-9_./:-]+$"
    )


@router.post("/contact-permissions/reconcile-session")
async def reconcile_contact_session(
    payload: ContactPermissionApproval, principal: AuthPrincipal = Depends(require_admin)
) -> dict[str, str | int | bool]:
    """Reconcile a crashed session using a distinct verified closure receipt; no grant."""
    try:
        return await reconcile_session(payload.receipt.get_secret_value(), principal)
    except PermissionDenied as exc:
        raise HTTPException(status_code=exc.status, detail=str(exc)) from None


@router.post("/contact-permissions/{permission_id}/revoke")
async def revoke_contact_permission(
    permission_id: uuid.UUID,
    payload: ContactPermissionRevocation,
    principal: AuthPrincipal = Depends(require_admin),
) -> dict[str, bool]:
    """Revoke a grant; never remove its audit history or permanent DNC."""
    try:
        changed = await revoke_permission(permission_id, principal, payload.evidence_ref)
    except PermissionDenied as exc:
        raise HTTPException(status_code=exc.status, detail=str(exc)) from None
    if not changed:
        raise HTTPException(status_code=404, detail="No matching unrevoked permission")
    return {"revoked": True}


@router.get("/contact-permissions/{permission_id}")
async def get_contact_permission(
    permission_id: uuid.UUID, principal: AuthPrincipal = Depends(require_admin)
) -> dict[str, str | int | None]:
    """Masked, attributed, immutable grant audit; never returns the signed receipt."""
    try:
        row = await permission_audit(permission_id, principal)
    except PermissionDenied as exc:
        raise HTTPException(status_code=exc.status, detail=str(exc)) from None
    if row is None:
        raise HTTPException(status_code=404, detail="Permission not found")
    return row
