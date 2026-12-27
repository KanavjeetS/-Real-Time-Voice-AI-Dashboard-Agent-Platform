"""AI Calling Agent — Cross-Dialect SQLAlchemy Database Models (Postgres + SQLite)."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from sqlalchemy import Boolean, DateTime, ForeignKey, Integer, Numeric, String, Text, Uuid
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
