"""AI Calling Agent — Cross-Dialect SQLAlchemy Database Models (Postgres + SQLite)."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Integer,
    Numeric,
    String,
    Text,
    Uuid,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.session import Base


def _utc_now() -> datetime:
    return datetime.now(UTC)


class Agent(Base):
    """Multi-tenant voice agent profile."""

    __tablename__ = "agents"

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[str] = mapped_column(String(64), default="default", index=True)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    system_prompt: Mapped[str] = mapped_column(Text, nullable=False)
    voice_english: Mapped[str] = mapped_column(String(50), default="af_sarah")
    voice_hindi: Mapped[str] = mapped_column(String(50), default="af_sky")
    language_mode: Mapped[str] = mapped_column(String(20), default="auto")
    phone_number: Mapped[str | None] = mapped_column(String(20))
    escalation_number: Mapped[str | None] = mapped_column(String(20))
    api_key_hash: Mapped[str | None] = mapped_column(String(128))
    greeting_en: Mapped[str | None] = mapped_column(Text)
    greeting_hi: Mapped[str | None] = mapped_column(Text)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utc_now)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utc_now, onupdate=_utc_now
    )

    calls: Mapped[list[Call]] = relationship("Call", back_populates="agent")


class Lead(Base):
    """CRM lead record."""

    __tablename__ = "leads"

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    phone: Mapped[str] = mapped_column(String(20), nullable=False, index=True)
    name: Mapped[str | None] = mapped_column(String(100))
    email: Mapped[str | None] = mapped_column(String(200))
    loan_amount: Mapped[float | None] = mapped_column(Numeric(15, 2))
    loan_type: Mapped[str | None] = mapped_column(String(50))
    callback_time: Mapped[str | None] = mapped_column(String(120))
    status: Mapped[str] = mapped_column(String(30), default="pending", index=True)
    notes: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utc_now)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utc_now, onupdate=_utc_now
    )


class Call(Base):
    """Call session metadata and CRM outcome."""

    __tablename__ = "calls"

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    call_sid: Mapped[str | None] = mapped_column(String(50), unique=True, index=True)
    agent_id: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True), ForeignKey("agents.id"))
    lead_id: Mapped[str | None] = mapped_column(String(36), index=True)
    phone_number: Mapped[str] = mapped_column(String(20), nullable=False)
    direction: Mapped[str] = mapped_column(String(10), default="outbound")
    status: Mapped[str] = mapped_column(String(30), default="initiated", index=True)
    duration_seconds: Mapped[int] = mapped_column(Integer, default=0)
    detected_language: Mapped[str] = mapped_column(String(10), default="en")
    intent_label: Mapped[str | None] = mapped_column(String(50))
    sentiment_score: Mapped[float | None] = mapped_column(Numeric(4, 3))
    loan_amount: Mapped[str | None] = mapped_column(String(64))
    callback_time: Mapped[str | None] = mapped_column(String(120))
    transfer_status: Mapped[str | None] = mapped_column(String(30))
    escalated_to: Mapped[str | None] = mapped_column(String(30))
    summary: Mapped[str | None] = mapped_column(Text)
    summary_verified: Mapped[bool | None] = mapped_column(Boolean)
    recording_url: Mapped[str | None] = mapped_column(Text)
    slack_alert_sent: Mapped[bool] = mapped_column(Boolean, default=False)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utc_now)

    agent: Mapped[Agent | None] = relationship("Agent", back_populates="calls")
    turns: Mapped[list[CallTurn]] = relationship(
        "CallTurn", back_populates="call", cascade="all, delete-orphan"
    )


class CallTurn(Base):
    """Per-utterance turn transcript and latency record."""

    __tablename__ = "call_turns"

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    call_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("calls.id", ondelete="CASCADE"), index=True
    )
    turn_index: Mapped[int] = mapped_column(Integer, nullable=False)
    speaker: Mapped[str] = mapped_column(String(10), nullable=False)  # user | agent
    transcript: Mapped[str] = mapped_column(Text, nullable=False)
    language: Mapped[str | None] = mapped_column(String(10))
    intent: Mapped[str | None] = mapped_column(String(50))
    sentiment: Mapped[float | None] = mapped_column(Numeric(4, 3))
    latency_ms: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utc_now)

    call: Mapped[Call] = relationship("Call", back_populates="turns")


class DNCEntry(Base):
    """Do-Not-Call (DNC) opt-out registry."""

    __tablename__ = "dnc_entries"

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    phone: Mapped[str] = mapped_column(String(20), nullable=False, unique=True, index=True)
    reason: Mapped[str | None] = mapped_column(String(200))
    source: Mapped[str] = mapped_column(String(30), default="manual")
    created_by: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utc_now)


class ContactReview(Base):
    """Pending first-party contact restriction; no raw speech or transcript retained here."""

    __tablename__ = "contact_reviews"

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    call_sid: Mapped[str | None] = mapped_column(String(50))
    turn_index: Mapped[int | None] = mapped_column(Integer)
    phone: Mapped[str] = mapped_column(String(20), nullable=False, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utc_now)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    resolved_by: Mapped[str | None] = mapped_column(String(64))
    evidence_ref: Mapped[str | None] = mapped_column(String(120))


class ContactState(Base):
    """Single deployment contact lock and latest attempt / signed media marker."""

    __tablename__ = "contact_states"
    __table_args__ = (
        CheckConstraint("revision >= 0", name="ck_contact_states_revision"),
        CheckConstraint(
            "(last_contact_ref IS NULL AND last_contact_at IS NULL) OR "
            "(last_contact_ref IS NOT NULL AND last_contact_at IS NOT NULL)",
            name="ck_contact_states_marker",
        ),
    )

    phone: Mapped[str] = mapped_column(String(20), primary_key=True)
    revision: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    last_contact_ref: Mapped[str | None] = mapped_column(String(80))
    last_contact_at: Mapped[int | None] = mapped_column(BigInteger)
    active_call_sid: Mapped[str | None] = mapped_column(String(50))


class ContactPermission(Base):
    """Durable one-shot affirmative, scope-bound verifier receipt and audit trail."""

    __tablename__ = "contact_permissions"
    __table_args__ = (
        CheckConstraint("expires_at > issued_at", name="ck_contact_permission_expiry"),
        CheckConstraint(
            "(consumed_at IS NULL AND consumed_by IS NULL AND call_sid IS NULL) OR "
            "(consumed_at IS NOT NULL AND consumed_by IS NOT NULL AND call_sid IS NOT NULL)",
            name="ck_contact_permission_consumption",
        ),
        CheckConstraint(
            "(revoked_at IS NULL AND revoked_by IS NULL AND revoke_ref IS NULL) OR "
            "(revoked_at IS NOT NULL AND revoked_by IS NOT NULL AND revoke_ref IS NOT NULL)",
            name="ck_contact_permission_revocation",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    phone: Mapped[str] = mapped_column(String(20), nullable=False, index=True)
    deployment: Mapped[str] = mapped_column(String(64), nullable=False)
    agent_id: Mapped[str] = mapped_column(String(64), nullable=False)
    channel: Mapped[str] = mapped_column(String(16), nullable=False)
    purpose: Mapped[str] = mapped_column(String(40), nullable=False)
    issuer: Mapped[str] = mapped_column(String(64), nullable=False)
    evidence_ref: Mapped[str] = mapped_column(String(120), nullable=False)
    receipt_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    verifier_fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    issued_at: Mapped[int] = mapped_column(BigInteger, nullable=False)
    expires_at: Mapped[int] = mapped_column(BigInteger, nullable=False)
    approved_by: Mapped[str] = mapped_column(String(64), nullable=False)
    approved_at: Mapped[int] = mapped_column(BigInteger, nullable=False)
    review_of: Mapped[str | None] = mapped_column(String(80))
    consumed_at: Mapped[int | None] = mapped_column(BigInteger)
    consumed_by: Mapped[str | None] = mapped_column(String(64))
    call_sid: Mapped[str | None] = mapped_column(String(50))
    revoked_at: Mapped[int | None] = mapped_column(BigInteger)
    revoked_by: Mapped[str | None] = mapped_column(String(64))
    revoke_ref: Mapped[str | None] = mapped_column(String(120))


class ContactSessionClosure(Base):
    """Externally attested recovery of a crashed/unreconciled contact session."""

    __tablename__ = "contact_session_closures"

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    phone: Mapped[str] = mapped_column(String(20), nullable=False, index=True)
    call_sid: Mapped[str] = mapped_column(String(50), nullable=False)
    deployment: Mapped[str] = mapped_column(String(64), nullable=False)
    issuer: Mapped[str] = mapped_column(String(64), nullable=False)
    evidence_ref: Mapped[str] = mapped_column(String(120), nullable=False)
    receipt_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    issued_at: Mapped[int] = mapped_column(BigInteger, nullable=False)
    expires_at: Mapped[int] = mapped_column(BigInteger, nullable=False)
    reconciled_by: Mapped[str] = mapped_column(String(64), nullable=False)
    reconciled_at: Mapped[int] = mapped_column(BigInteger, nullable=False)


class CallbackBooking(Base):
    """Scheduled customer callback calendar entry."""

    __tablename__ = "callback_bookings"

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    call_sid: Mapped[str | None] = mapped_column(String(50), index=True)
    lead_id: Mapped[str | None] = mapped_column(String(36), index=True)
    phone: Mapped[str] = mapped_column(String(20), nullable=False, index=True)
    slot_iso: Mapped[str] = mapped_column(String(120), nullable=False)
    notes: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(30), default="scheduled", index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utc_now)
