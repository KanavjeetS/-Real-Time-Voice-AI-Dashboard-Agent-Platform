"""Initial FDE schema with multi-tenant agents, calls, turns, leads, DNC, callbacks.

Revision ID: 0001_initial_schema
Revises: None
Create Date: 2026-11-29
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0001_initial_schema"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "agents",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("tenant_id", sa.String(length=64), nullable=False, server_default="default"),
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("system_prompt", sa.Text(), nullable=False),
        sa.Column("voice_english", sa.String(length=50), nullable=False, server_default="af_sarah"),
        sa.Column("voice_hindi", sa.String(length=50), nullable=False, server_default="af_sky"),
        sa.Column("language_mode", sa.String(length=20), nullable=False, server_default="auto"),
        sa.Column("phone_number", sa.String(length=20), nullable=True),
        sa.Column("escalation_number", sa.String(length=20), nullable=True),
        sa.Column("api_key_hash", sa.String(length=128), nullable=True),
        sa.Column("greeting_en", sa.Text(), nullable=True),
        sa.Column("greeting_hi", sa.Text(), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_agents_tenant_id", "agents", ["tenant_id"])

    op.create_table(
        "leads",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("phone", sa.String(length=20), nullable=False),
        sa.Column("name", sa.String(length=100), nullable=True),
        sa.Column("email", sa.String(length=200), nullable=True),
        sa.Column("loan_amount", sa.Numeric(15, 2), nullable=True),
        sa.Column("loan_type", sa.String(length=50), nullable=True),
        sa.Column("callback_time", sa.String(length=120), nullable=True),
        sa.Column("status", sa.String(length=30), nullable=False, server_default="pending"),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_leads_phone", "leads", ["phone"])
    op.create_index("ix_leads_status", "leads", ["status"])

    op.create_table(
        "calls",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("call_sid", sa.String(length=50), nullable=True, unique=True),
        sa.Column("agent_id", sa.Uuid(), sa.ForeignKey("agents.id"), nullable=True),
        sa.Column("lead_id", sa.String(length=36), nullable=True),
        sa.Column("phone_number", sa.String(length=20), nullable=False),
        sa.Column("direction", sa.String(length=10), nullable=False, server_default="outbound"),
        sa.Column("status", sa.String(length=30), nullable=False, server_default="initiated"),
        sa.Column("duration_seconds", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("detected_language", sa.String(length=10), nullable=False, server_default="en"),
        sa.Column("intent_label", sa.String(length=50), nullable=True),
        sa.Column("sentiment_score", sa.Numeric(4, 3), nullable=True),
        sa.Column("loan_amount", sa.String(length=64), nullable=True),
        sa.Column("callback_time", sa.String(length=120), nullable=True),
        sa.Column("transfer_status", sa.String(length=30), nullable=True),
        sa.Column("escalated_to", sa.String(length=30), nullable=True),
        sa.Column("summary", sa.Text(), nullable=True),
        sa.Column("summary_verified", sa.Boolean(), nullable=True),
        sa.Column("recording_url", sa.Text(), nullable=True),
        sa.Column(
            "slack_alert_sent", sa.Boolean(), nullable=False, server_default=sa.text("false")
        ),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("ended_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_calls_call_sid", "calls", ["call_sid"])
    op.create_index("ix_calls_lead_id", "calls", ["lead_id"])
    op.create_index("ix_calls_status", "calls", ["status"])

    op.create_table(
        "call_turns",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "call_id",
            sa.Uuid(),
            sa.ForeignKey("calls.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("turn_index", sa.Integer(), nullable=False),
        sa.Column("speaker", sa.String(length=10), nullable=False),
        sa.Column("transcript", sa.Text(), nullable=False),
        sa.Column("language", sa.String(length=10), nullable=True),
        sa.Column("intent", sa.String(length=50), nullable=True),
        sa.Column("sentiment", sa.Numeric(4, 3), nullable=True),
        sa.Column("latency_ms", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_call_turns_call_id", "call_turns", ["call_id"])

    op.create_table(
        "dnc_entries",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("phone", sa.String(length=20), nullable=False, unique=True),
        sa.Column("reason", sa.String(length=200), nullable=True),
        sa.Column("source", sa.String(length=30), nullable=False, server_default="manual"),
        sa.Column("created_by", sa.String(length=64), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_dnc_entries_phone", "dnc_entries", ["phone"])

    op.create_table(
        "callback_bookings",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("call_sid", sa.String(length=50), nullable=True),
        sa.Column("lead_id", sa.String(length=36), nullable=True),
        sa.Column("phone", sa.String(length=20), nullable=False),
        sa.Column("slot_iso", sa.String(length=120), nullable=False),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("status", sa.String(length=30), nullable=False, server_default="scheduled"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_callback_bookings_call_sid", "callback_bookings", ["call_sid"])
    op.create_index("ix_callback_bookings_phone", "callback_bookings", ["phone"])
    op.create_index("ix_callback_bookings_status", "callback_bookings", ["status"])


def downgrade() -> None:
    op.drop_table("callback_bookings")
    op.drop_table("dnc_entries")
    op.drop_table("call_turns")
    op.drop_table("calls")
    op.drop_table("leads")
    op.drop_table("agents")
