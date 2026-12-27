"""One-shot outbound contact permission; verified origin is not proof of human truth.

A separate externally operated verifier must sign a fresh, scoped affirmative
receipt. This app has no issuing endpoint and never infers permission from the
LLM, a callback, a review release, or a missed opt-out. Live dialing is disabled.
"""

from __future__ import annotations

import hashlib
import hmac
import time
import uuid
from typing import Literal

import jwt
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert as postgres_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import settings
from app.core.errors import DB_ERRORS, DependencyUnavailableError, record_dependency_failure
from app.core.security import AuthPrincipal, validate_agent_id, verify_api_key_principal
from app.db import session
from app.models.call import (
    Agent,
    ContactPermission,
    ContactReview,
    ContactSessionClosure,
    ContactState,
    DNCEntry,
)
from app.services.defaults import DEFAULT_AGENT_ID
from app.utils.phone import normalize_phone_e164

ISSUER = "voice-contact-verifier"
AUDIENCE = "voice-contact-permission"
CLOSURE_AUDIENCE = "voice-contact-session-closure"
MAX_RECEIPT_TTL = 24 * 60 * 60


class PermissionUnavailable(DependencyUnavailableError):
    dependency = "contact_permission"


class PermissionDenied(Exception):
    """Fail-closed policy result; messages contain no submitted data."""

    def __init__(self, message: str, status: int = 409) -> None:
        super().__init__(message)
        self.status = status


class PermissionReceipt(BaseModel):
    """Claims from the separately controlled verifier, not the operator's request."""

    model_config = ConfigDict(extra="forbid", strict=True)

    iss: Literal["voice-contact-verifier"]
    aud: Literal["voice-contact-permission"]
    deployment: str = Field(min_length=1, max_length=64)
    phone: str = Field(min_length=11, max_length=16)
    agent_id: str = Field(min_length=1, max_length=64)
    channel: Literal["voice"]
    purpose: Literal["loan_followup"]
    affirmative: Literal[True]
    evidence_ref: str = Field(
        min_length=3, max_length=120, pattern=r"^[A-Za-z0-9][A-Za-z0-9_./:-]+$"
    )
    jti: str = Field(min_length=36, max_length=36)
    iat: int
    exp: int
    review_of: str | None = Field(default=None, max_length=80)


class SessionClosureReceipt(BaseModel):
    """Distinct verifier attestation; cannot be used as contact permission."""

    model_config = ConfigDict(extra="forbid", strict=True)
    iss: Literal["voice-contact-verifier"]
    aud: Literal["voice-contact-session-closure"]
    deployment: str = Field(min_length=1, max_length=64)
    phone: str = Field(min_length=11, max_length=16)
    call_sid: str = Field(min_length=1, max_length=50, pattern=r"^[A-Za-z0-9_-]+$")
    closure_verified: Literal[True]
    evidence_ref: str = Field(
        min_length=3, max_length=120, pattern=r"^[A-Za-z0-9][A-Za-z0-9_./:-]+$"
    )
    jti: str = Field(min_length=36, max_length=36)
    iat: int
    exp: int


def verifier_key() -> str:
    key = settings.CONTACT_VERIFIER_KEY.strip()
    forbidden = [settings.effective_secret_key, settings.TWILIO_AUTH_TOKEN, settings.GROQ_API_KEY]
    if (
        not settings.AUTH_ENABLED
        or len(key.encode()) < 32
        or any(other and hmac.compare_digest(key.encode(), other.encode()) for other in forbidden)
    ):
        raise PermissionUnavailable("verifier_not_configured")
    # An operator/API key must never double as the external verifier key.
    try:
        if verify_api_key_principal(key) is not None:
            raise PermissionUnavailable("verifier_key_reuses_service_credential")
    except (ValueError, TypeError):
        raise PermissionUnavailable("verifier_config_invalid") from None
    return key


def verify_permission(receipt: str) -> PermissionReceipt:
    key = verifier_key()
    try:
        decoded = jwt.decode(
            receipt,
            key,
            algorithms=["HS256"],
            audience=AUDIENCE,
            issuer=ISSUER,
            options={"require": ["exp", "iat", "jti", "iss", "aud"]},
        )
        claims = PermissionReceipt.model_validate(decoded)
        now = int(time.time())
        if (
            claims.deployment != settings.DEPLOYMENT_TENANT_ID
            or normalize_phone_e164(claims.phone) != claims.phone
            or validate_agent_id(claims.agent_id) != claims.agent_id
            or str(uuid.UUID(claims.agent_id)) != claims.agent_id
            or str(uuid.UUID(claims.jti)) != claims.jti
            or not (0 <= claims.iat <= now < claims.exp <= claims.iat + MAX_RECEIPT_TTL)
            or decoded.get("affirmative") is not True
        ):
            raise ValueError("Invalid receipt scope")
    except (jwt.PyJWTError, ValidationError, ValueError, TypeError):
        raise PermissionDenied(
            "Invalid, expired or incorrectly scoped verifier receipt", 422
        ) from None
    return claims


def require_deployment_actor(principal: AuthPrincipal) -> None:
    if (
        not settings.AUTH_ENABLED
        or principal.auth_method == "disabled"
        or principal.tenant_id != settings.DEPLOYMENT_TENANT_ID
        or not 1 <= len(principal.user_id) <= 64
    ):
        raise PermissionDenied("Authenticated actor is outside this deployment", 403)


def _factory() -> async_sessionmaker[AsyncSession]:
    if not settings.db_configured or session.AsyncSessionLocal is None:
        raise PermissionUnavailable("database_not_configured")
    return session.AsyncSessionLocal


async def lock_contact(db: AsyncSession, phone: str) -> ContactState:
    """Write-lock a single canonical contact before checking or mutating compliance.

    SQLite obtains a write transaction via the upsert/update; PostgreSQL locks
    the same contact row. Every durable DNC/review/permission write shares it.
    """
    dialect = db.get_bind().dialect.name
    if dialect == "sqlite":
        await db.execute(
            sqlite_insert(ContactState)
            .values(phone=phone, revision=0)
            .on_conflict_do_nothing(index_elements=["phone"])
        )
    elif dialect == "postgresql":
        await db.execute(
            postgres_insert(ContactState)
            .values(phone=phone, revision=0)
            .on_conflict_do_nothing(index_elements=["phone"])
        )
    else:
        raise PermissionUnavailable("unsupported_db")
    await db.execute(
        update(ContactState)
        .where(ContactState.phone == phone)
        .values(revision=ContactState.revision + 1)
    )
    state = await db.get(ContactState, phone)
    if state is None:
        raise PermissionUnavailable("contact_lock")
    return state


def _variants(phone: str) -> tuple[str, ...]:
    digits = phone.lstrip("+")
    variants = {phone, digits}
    if digits.startswith("91") and len(digits) == 12:
        variants.update({digits[2:], "0" + digits[2:]})
    return tuple(variants)


async def _dnc(db: AsyncSession, phone: str) -> bool:
    return (
        await db.scalar(select(DNCEntry.id).where(DNCEntry.phone.in_(_variants(phone))).limit(1))
    ) is not None


async def _pending(db: AsyncSession, phone: str) -> bool:
    return (
        await db.scalar(
            select(ContactReview.id)
            .where(ContactReview.phone.in_(_variants(phone)), ContactReview.resolved_at.is_(None))
            .limit(1)
        )
    ) is not None


async def _assert_allowed(db: AsyncSession, phone: str, state: ContactState) -> None:
    if await _dnc(db, phone):
        raise PermissionDenied("Dial blocked by permanent DNC")
    if await _pending(db, phone):
        raise PermissionDenied("Dial paused for contact preference review")
    if state.active_call_sid is not None:
        raise PermissionDenied("Contact has an active or unreconciled prior session")


def _assert_fresh(state: ContactState, review_of: str | None, issued_at: int) -> None:
    if review_of != state.last_contact_ref or (
        state.last_contact_at is not None and issued_at <= state.last_contact_at
    ):
        raise PermissionDenied("Fresh affirmative consent must bind the latest contact reference")


def _unavailable(operation: str, exc: Exception) -> PermissionUnavailable:
    record_dependency_failure("contact_permission", operation)
    return PermissionUnavailable(operation, exc)


async def _assert_agent(db: AsyncSession, agent_id: str) -> None:
    if agent_id == DEFAULT_AGENT_ID:
        return
    try:
        agent_uuid = uuid.UUID(agent_id)
    except ValueError:
        raise PermissionDenied("Unknown active agent scope") from None
    agent = await db.get(Agent, agent_uuid)
    if agent is None or not agent.is_active or agent.tenant_id != settings.DEPLOYMENT_TENANT_ID:
        raise PermissionDenied("Unknown active agent scope")


async def approve_permission(receipt: str, principal: AuthPrincipal) -> dict[str, str | int | None]:
    require_deployment_actor(principal)
    if principal.auth_method != "jwt":
        raise PermissionDenied("Named admin authentication required for approval", 403)
    claims = verify_permission(receipt)
    key = uuid.UUID(claims.jti)
    try:
        async with _factory()() as db:
            state = await lock_contact(db, claims.phone)
            await _assert_allowed(db, claims.phone, state)
            await _assert_agent(db, claims.agent_id)
            _assert_fresh(state, claims.review_of, claims.iat)
            if claims.exp <= int(time.time()):
                raise PermissionDenied("Verifier receipt expired before approval")
            if await db.get(ContactPermission, key) is not None:
                raise PermissionDenied("Verifier receipt already used")
            grant = ContactPermission(
                id=key,
                phone=claims.phone,
                deployment=claims.deployment,
                agent_id=claims.agent_id,
                channel=claims.channel,
                purpose=claims.purpose,
                issuer=claims.iss,
                evidence_ref=claims.evidence_ref,
                receipt_hash=hashlib.sha256(receipt.encode()).hexdigest(),
                verifier_fingerprint=hashlib.sha256(verifier_key().encode()).hexdigest(),
                issued_at=claims.iat,
                expires_at=claims.exp,
                approved_by=principal.user_id,
                approved_at=int(time.time()),
                review_of=claims.review_of,
            )
            db.add(grant)
            await db.commit()
            return {
                "permission_id": str(grant.id),
                "phone_last_four": grant.phone[-4:],
                "agent_id": grant.agent_id,
                "expires_at": grant.expires_at,
                "review_of": grant.review_of,
            }
    except DB_ERRORS as exc:
        raise _unavailable("approve", exc) from exc


async def consume_permission(
    *,
    permission_id: uuid.UUID | None,
    phone: str,
    agent_id: str | None,
    purpose: str,
    principal: AuthPrincipal,
) -> str:
    """Durable single-use authorization linearizes before the offline provider.

    Losing a response or crashing after commit spends that attempt: no automatic
    retry. A new receipt must be issued after and explicitly bind the new marker.
    """
    require_deployment_actor(principal)
    # Also refuse previously approved receipts if verifier control is removed.
    key_fingerprint = hashlib.sha256(verifier_key().encode()).hexdigest()
    if permission_id is None:
        raise PermissionDenied("A fresh affirmative contact permission is required")
    try:
        async with _factory()() as db:
            state = await lock_contact(db, phone)
            await _assert_allowed(db, phone, state)
            await _assert_agent(db, agent_id or DEFAULT_AGENT_ID)
            grant = await db.get(ContactPermission, permission_id)
            now = int(time.time())
            if (
                grant is None
                or grant.phone != phone
                or grant.deployment != settings.DEPLOYMENT_TENANT_ID
                or grant.agent_id != (agent_id or DEFAULT_AGENT_ID)
                or grant.channel != "voice"
                or grant.purpose != purpose
                or purpose != "loan_followup"
                or grant.issuer != ISSUER
                or grant.consumed_at is not None
                or grant.revoked_at is not None
                or not hmac.compare_digest(grant.verifier_fingerprint, key_fingerprint)
                or not grant.issued_at <= now < grant.expires_at
            ):
                raise PermissionDenied("No current unused permission for this contact and scope")
            _assert_fresh(state, grant.review_of, grant.issued_at)
            sid = "CA" + grant.id.hex
            grant.consumed_at = now
            grant.consumed_by = principal.user_id
            grant.call_sid = sid
            state.last_contact_at = now
            state.last_contact_ref = "grant:" + str(grant.id)
            await db.commit()
            return sid
    except DB_ERRORS as exc:
        raise _unavailable("consume", exc) from exc


async def revoke_permission(
    permission_id: uuid.UUID, principal: AuthPrincipal, evidence_ref: str
) -> bool:
    """Revoke a particular receipt without touching other immutable history."""
    require_deployment_actor(principal)
    if principal.auth_method != "jwt":
        raise PermissionDenied("Named admin authentication required for revocation", 403)
    try:
        async with _factory()() as db:
            grant = await db.get(ContactPermission, permission_id)
            if grant is None or grant.deployment != settings.DEPLOYMENT_TENANT_ID:
                return False
            await lock_contact(db, grant.phone)
            await db.refresh(grant)
            if grant.revoked_at is not None:
                return False
            grant.revoked_at = int(time.time())
            grant.revoked_by = principal.user_id
            grant.revoke_ref = evidence_ref
            await db.commit()
            return True
    except DB_ERRORS as exc:
        raise _unavailable("revoke", exc) from exc


async def permission_audit(
    permission_id: uuid.UUID, principal: AuthPrincipal
) -> dict[str, str | int | None] | None:
    require_deployment_actor(principal)
    try:
        async with _factory()() as db:
            grant = await db.get(ContactPermission, permission_id)
            if grant is None or grant.deployment != settings.DEPLOYMENT_TENANT_ID:
                return None
            return {
                "permission_id": str(grant.id),
                "phone_last_four": grant.phone[-4:],
                "agent_id": grant.agent_id,
                "channel": grant.channel,
                "purpose": grant.purpose,
                "issuer": grant.issuer,
                "evidence_ref": grant.evidence_ref,
                "issued_at": grant.issued_at,
                "expires_at": grant.expires_at,
                "approved_at": grant.approved_at,
                "approved_by": grant.approved_by,
                "review_of": grant.review_of,
                "consumed_at": grant.consumed_at,
                "consumed_by": grant.consumed_by,
                "call_sid": grant.call_sid,
                "revoked_at": grant.revoked_at,
                "revoked_by": grant.revoked_by,
                "revoke_ref": grant.revoke_ref,
            }
    except DB_ERRORS as exc:
        raise _unavailable("audit", exc) from exc


async def contact_status(phone: str) -> dict[str, str | int | bool | None]:
    try:
        async with _factory()() as db:
            state = await db.get(ContactState, phone)
            return {
                "phone_last_four": phone[-4:],
                "last_contact_ref": state.last_contact_ref if state else None,
                "last_contact_at": state.last_contact_at if state else None,
                "active_session": bool(state and state.active_call_sid),
                "active_call_sid": state.active_call_sid if state else None,
                "permanent_dnc": await _dnc(db, phone),
                "pending_review": await _pending(db, phone),
            }
    except DB_ERRORS as exc:
        raise _unavailable("status", exc) from exc


async def begin_signed_contact(phone: str, call_sid: str) -> bool:
    """Independently record all scoped signed simulator media, not classifier output."""
    try:
        async with _factory()() as db:
            state = await lock_contact(db, phone)
            if state.active_call_sid is not None:
                return False
            state.active_call_sid = call_sid
            state.last_contact_ref = "call:" + call_sid
            state.last_contact_at = int(time.time())
            await db.commit()
            return True
    except DB_ERRORS as exc:
        raise _unavailable("media_start", exc) from exc


async def end_signed_contact(phone: str, call_sid: str) -> bool:
    """A crashed/unreconciled active session remains blocked rather than guessed closed."""
    try:
        async with _factory()() as db:
            state = await lock_contact(db, phone)
            if state.active_call_sid != call_sid:
                return False
            state.active_call_sid = None
            state.last_contact_at = int(time.time())
            await db.commit()
            return True
    except DB_ERRORS as exc:
        raise _unavailable("media_end", exc) from exc


async def reconcile_session(receipt: str, principal: AuthPrincipal) -> dict[str, str | int | bool]:
    """Externally attested closure of an interrupted media session; never grants a dial."""
    require_deployment_actor(principal)
    if principal.auth_method != "jwt":
        raise PermissionDenied("Named admin authentication required for reconciliation", 403)
    key = verifier_key()
    try:
        decoded = jwt.decode(
            receipt,
            key,
            algorithms=["HS256"],
            audience=CLOSURE_AUDIENCE,
            issuer=ISSUER,
            options={"require": ["exp", "iat", "jti", "iss", "aud"]},
        )
        claims = SessionClosureReceipt.model_validate(decoded)
        now = int(time.time())
        if (
            claims.deployment != settings.DEPLOYMENT_TENANT_ID
            or normalize_phone_e164(claims.phone) != claims.phone
            or str(uuid.UUID(claims.jti)) != claims.jti
            or not (0 <= claims.iat <= now < claims.exp <= claims.iat + MAX_RECEIPT_TTL)
            or decoded.get("closure_verified") is not True
        ):
            raise ValueError("Invalid closure scope")
    except (jwt.PyJWTError, ValidationError, ValueError, TypeError):
        raise PermissionDenied("Invalid or expired session closure receipt", 422) from None
    try:
        async with _factory()() as db:
            state = await lock_contact(db, claims.phone)
            if (
                state.active_call_sid != claims.call_sid
                or state.last_contact_at is None
                or claims.iat <= state.last_contact_at
                or claims.exp <= int(time.time())
                or await db.get(ContactSessionClosure, uuid.UUID(claims.jti)) is not None
            ):
                raise PermissionDenied("No matching unreconciled session for this fresh closure")
            now = int(time.time())
            db.add(
                ContactSessionClosure(
                    id=uuid.UUID(claims.jti),
                    phone=claims.phone,
                    call_sid=claims.call_sid,
                    deployment=claims.deployment,
                    issuer=claims.iss,
                    evidence_ref=claims.evidence_ref,
                    receipt_hash=hashlib.sha256(receipt.encode()).hexdigest(),
                    issued_at=claims.iat,
                    expires_at=claims.exp,
                    reconciled_by=principal.user_id,
                    reconciled_at=now,
                )
            )
            state.active_call_sid = None
            state.last_contact_ref = "closure:" + claims.jti
            state.last_contact_at = now
            await db.commit()
            return {
                "reconciled": True,
                "last_contact_ref": state.last_contact_ref,
                "last_contact_at": now,
            }
    except DB_ERRORS as exc:
        raise _unavailable("reconcile", exc) from exc
