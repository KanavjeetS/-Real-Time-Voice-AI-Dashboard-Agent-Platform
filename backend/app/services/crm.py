"""AI Calling Agent — CRM Service.

Handles multi-tenant agent profiles, call & turn persistence, signed recording URLs,
transcript-verified post-call summaries, Slack notifications, and dashboard aggregation.
"""

from __future__ import annotations

import time
import uuid
from datetime import UTC, datetime
from typing import Any, Protocol

import httpx
import structlog

from app.core.config import settings
from app.core.security import build_signed_recording_url, redact_and_truncate
from app.services.defaults import DEFAULT_AGENT, DEFAULT_AGENT_ID

log = structlog.get_logger()

_agent_cache: dict[str, dict[str, Any]] = {}


def clear_agent_cache() -> None:
    """Clear in-memory agent cache (used in tests and on agent updates)."""
    _agent_cache.clear()


class _AgentRecord(Protocol):
    @property
    def id(self) -> uuid.UUID: ...
    @property
    def name(self) -> str: ...
    @property
    def description(self) -> str | None: ...
    @property
    def system_prompt(self) -> str: ...
    @property
    def voice_english(self) -> str: ...
    @property
    def voice_hindi(self) -> str: ...
    @property
    def language_mode(self) -> str: ...


class _CallSessionLike(Protocol):
    call_sid: str
    call_db_id: uuid.UUID | None
    phone_number: str
    turn_index: int
    detected_language: str
    current_intent: str
    call_start_time: float

    @property
    def agent_id(self) -> str | None: ...


class CRMService:
    """Async CRM & persistence facade backed by SQLAlchemy (Postgres/SQLite)."""

    @classmethod
    def _agent_to_dict(cls, agent: _AgentRecord) -> dict[str, Any]:
        return {
            "id": str(agent.id),
            "tenant_id": getattr(agent, "tenant_id", "default"),
            "name": agent.name,
            "description": agent.description,
            "system_prompt": agent.system_prompt,
            "voice_english": agent.voice_english,
            "voice_hindi": agent.voice_hindi,
            "language_mode": agent.language_mode,
            "phone_number": getattr(agent, "phone_number", None),
            "escalation_number": getattr(agent, "escalation_number", None),
            "has_api_key": bool(getattr(agent, "api_key_hash", None)),
            "greeting_en": getattr(agent, "greeting_en", None),
            "greeting_hi": getattr(agent, "greeting_hi", None),
            "is_active": bool(getattr(agent, "is_active", True)),
        }

    @classmethod
    async def get_agent(cls, agent_id: str | None) -> dict[str, Any] | None:
        """Fetch agent config by ID (with in-memory cache)."""
        if not agent_id or agent_id == DEFAULT_AGENT_ID:
            return dict(DEFAULT_AGENT)

        if agent_id in _agent_cache:
            return _agent_cache[agent_id]

        if not settings.db_configured:
            return None

        try:
            from sqlalchemy import select

            from app.db.session import AsyncSessionLocal
            from app.models.call import Agent

            if AsyncSessionLocal is None:
                return None

            async with AsyncSessionLocal() as db:
                result = await db.execute(select(Agent).where(Agent.id == uuid.UUID(agent_id)))
                agent = result.scalar_one_or_none()
                if agent is not None:
                    data = cls._agent_to_dict(agent)
                    _agent_cache[agent_id] = data
                    return data
        except Exception as exc:
            log.error("crm.get_agent_error", error=str(exc))
        return None

    @classmethod
    async def get_all_agents(cls, tenant_id: str | None = None) -> list[dict[str, Any]]:
        """Fetch all active agents (optionally filtered by ``tenant_id``)."""
        if not settings.db_configured:
            return [dict(DEFAULT_AGENT)]
        try:
            from sqlalchemy import select

            from app.db.session import AsyncSessionLocal
            from app.models.call import Agent

            if AsyncSessionLocal is None:
                return [dict(DEFAULT_AGENT)]

            async with AsyncSessionLocal() as db:
                stmt = select(Agent).where(Agent.is_active.is_(True))
                if tenant_id:
                    stmt = stmt.where(Agent.tenant_id == tenant_id)
                result = await db.execute(stmt)
                agents = result.scalars().all()
                if not agents:
                    return [dict(DEFAULT_AGENT)]
                return [cls._agent_to_dict(a) for a in agents]
        except Exception as exc:
            log.error("crm.get_agents_error", error=str(exc))
            return [dict(DEFAULT_AGENT)]

    @classmethod
    async def create_call_record(cls, session: _CallSessionLike) -> None:
        """Create initial call record in DB."""
        if not settings.db_configured:
            return
        try:
            from app.db.session import AsyncSessionLocal
            from app.models.call import Call

            if AsyncSessionLocal is None:
                return

            async with AsyncSessionLocal() as db:
                agent_uuid: uuid.UUID | None = None
                if session.agent_id and session.agent_id != DEFAULT_AGENT_ID:
                    try:
                        agent_uuid = uuid.UUID(str(session.agent_id))
                    except ValueError:
                        agent_uuid = None
                call = Call(
                    call_sid=session.call_sid,
                    agent_id=agent_uuid,
                    lead_id=getattr(session, "lead_id", None),
                    phone_number=session.phone_number or "unknown",
                    direction="outbound",
                    status="in-progress",
                    started_at=datetime.now(UTC),
                )
                db.add(call)
                await db.commit()
                session.call_db_id = call.id
                log.info("crm.call_created", call_sid=session.call_sid)
        except Exception as exc:
            log.error("crm.create_call_error", error=str(exc))

    @classmethod
    async def save_turn(
        cls,
        session: _CallSessionLike,
        user_transcript: str,
        agent_response: str,
        language: str,
        latency_ms: int,
        turn_index: int | None = None,
    ) -> None:
        """Save a conversation turn (user + agent) to DB."""
        if not settings.db_configured or not getattr(session, "call_db_id", None):
            return
        try:
            from app.db.session import AsyncSessionLocal
            from app.models.call import CallTurn

            if AsyncSessionLocal is None:
                return

            ti = turn_index if turn_index is not None else int(session.turn_index)
            async with AsyncSessionLocal() as db:
                db.add(
                    CallTurn(
                        call_id=session.call_db_id,
                        turn_index=ti * 2,
                        speaker="user",
                        transcript=user_transcript,
                        language=language,
                        intent=session.current_intent,
                    )
                )
                db.add(
                    CallTurn(
                        call_id=session.call_db_id,
                        turn_index=ti * 2 + 1,
                        speaker="agent",
                        transcript=agent_response,
                        language=language,
                        intent=getattr(session, "follow_up_action", "continue"),
                        sentiment=getattr(session, "lead_score", None),
                        latency_ms=latency_ms,
                    )
                )
                await db.commit()
        except Exception as exc:
            log.error("crm.save_turn_error", error=str(exc))

    @classmethod
    async def update_call_status(cls, call_sid: str, status: str) -> None:
        """Update call status from Twilio status callback."""
        if not settings.db_configured or not call_sid:
            return
        try:
            from sqlalchemy import update

            from app.db.session import AsyncSessionLocal
            from app.models.call import Call

            if AsyncSessionLocal is None:
                return

            twilio_to_internal = {
                "completed": "completed",
                "busy": "no-answer",
                "no-answer": "no-answer",
                "failed": "failed",
                "canceled": "failed",
            }
            internal_status = twilio_to_internal.get(status, status)

            async with AsyncSessionLocal() as db:
                await db.execute(
                    update(Call).where(Call.call_sid == call_sid).values(status=internal_status)
                )
                await db.commit()
        except Exception as exc:
            log.error("crm.update_status_error", error=str(exc))

    @classmethod
    async def finalize_call(cls, session: _CallSessionLike) -> None:
        """Update call record with final status, duration, and CRM lead outcome."""
        if not settings.db_configured or not getattr(session, "call_db_id", None):
            return
        try:
            from sqlalchemy import update

            from app.conversation.tools import update_crm_outcome
            from app.db.session import AsyncSessionLocal
            from app.models.call import Call

            if AsyncSessionLocal is None:
                return

            duration = int(time.monotonic() - session.call_start_time)
            lead_score = getattr(session, "lead_score", None)
            sentiment = float(lead_score) if lead_score is not None else None
            follow_up_action = getattr(session, "follow_up_action", "continue")

            async with AsyncSessionLocal() as db:
                await db.execute(
                    update(Call)
                    .where(Call.id == session.call_db_id)
                    .values(
                        status="completed",
                        duration_seconds=duration,
                        detected_language=session.detected_language,
                        intent_label=session.current_intent,
                        sentiment_score=sentiment,
                        summary=f"Follow-up action: {follow_up_action}",
                        ended_at=datetime.now(UTC),
                    )
                )
                await db.commit()

            await update_crm_outcome(
                phone=session.phone_number,
                call_sid=session.call_sid,
                intent=session.current_intent,
                follow_up_action=follow_up_action,
            )
            log.info(
                "crm.call_finalized",
                call_sid=session.call_sid,
                duration_s=duration,
                intent=session.current_intent,
                lead_score=lead_score,
            )
        except Exception as exc:
            log.error("crm.finalize_error", error=str(exc))

    @classmethod
    async def generate_and_store_summary(
        cls,
        call_db_id: str | None,
        call_sid: str,
        language: str = "en",
    ) -> dict[str, Any] | None:
        """Generate transcript-verified LLM call summary and persist to CRM."""
        if not settings.db_configured or not call_db_id:
            return None
        try:
            from sqlalchemy import select, update

            from app.db.session import AsyncSessionLocal
            from app.models.call import Call, CallTurn
            from app.services.llm import LLMService

            if AsyncSessionLocal is None:
                return None

            async with AsyncSessionLocal() as db:
                turns = await db.execute(
                    select(CallTurn)
                    .where(CallTurn.call_id == uuid.UUID(call_db_id))
                    .order_by(CallTurn.turn_index)
                )
                lines = [f"{t.speaker.upper()}: {t.transcript}" for t in turns.scalars().all()]
                verified_res = await LLMService.generate_verified_call_summary(lines, language)
                summary_text = str(verified_res.get("summary") or "")
                is_verified = bool(verified_res.get("verified", True))
                if summary_text:
                    await db.execute(
                        update(Call)
                        .where(Call.id == uuid.UUID(call_db_id))
                        .values(summary=summary_text, summary_verified=is_verified)
                    )
                    await db.commit()
                    log.info(
                        "crm.summary_stored",
                        call_sid=call_sid,
                        verified=is_verified,
                    )
                return verified_res
        except Exception as exc:
            log.error("crm.summary_error", error=str(exc))
            return None

    @classmethod
    async def update_lead_score(
        cls,
        call_db_id: str | None,
        lead_score: float,
        intent: str | None,
    ) -> None:
        """Persist final lead score and intent to Call."""
        if not settings.db_configured or not call_db_id:
            return
        try:
            from sqlalchemy import update

            from app.db.session import AsyncSessionLocal
            from app.models.call import Call

            if AsyncSessionLocal is None:
                return

            async with AsyncSessionLocal() as db:
                await db.execute(
                    update(Call)
                    .where(Call.id == uuid.UUID(call_db_id))
                    .values(intent_label=intent, sentiment_score=lead_score)
                )
                await db.commit()
        except Exception as exc:
            log.error("crm.lead_score_error", error=str(exc))

    @classmethod
    async def update_recording(
        cls,
        call_sid: str,
        recording_url: str | None,
        recording_status: str | None,
    ) -> None:
        """Persist raw Twilio recording URL internally (exposed only via signed links)."""
        _ = recording_status
        if not settings.db_configured or not call_sid:
            return
        stored_url = recording_url
        if (
            stored_url
            and not stored_url.endswith(".mp3")
            and not stored_url.startswith("offline://")
        ):
            stored_url = f"{stored_url}.mp3"
        try:
            from sqlalchemy import update

            from app.db.session import AsyncSessionLocal
            from app.models.call import Call

            if AsyncSessionLocal is None:
                return

            async with AsyncSessionLocal() as db:
                await db.execute(
                    update(Call).where(Call.call_sid == call_sid).values(recording_url=stored_url)
                )
                await db.commit()
        except Exception as exc:
            log.error("crm.recording_update_error", error=str(exc))

    @classmethod
    async def get_call_turns(cls, call_id: str) -> list[dict[str, Any]]:
        """Fetch transcript turns for a given call."""
        if not settings.db_configured:
            return []
        try:
            from sqlalchemy import select

            from app.db.session import AsyncSessionLocal
            from app.models.call import CallTurn

            if AsyncSessionLocal is None:
                return []

            async with AsyncSessionLocal() as db:
                result = await db.execute(
                    select(CallTurn)
                    .where(CallTurn.call_id == uuid.UUID(call_id))
                    .order_by(CallTurn.turn_index.asc())
                )
                turns = result.scalars().all()
                return [
                    {
                        "turn_index": t.turn_index,
                        "speaker": t.speaker,
                        "transcript": t.transcript,
                        "language": t.language,
                        "intent": t.intent,
                        "sentiment": float(t.sentiment) if t.sentiment is not None else None,
                        "latency_ms": t.latency_ms,
                        "created_at": t.created_at.isoformat() if t.created_at else None,
                    }
                    for t in turns
                ]
        except Exception as exc:
            log.error("crm.get_turns_error", error=str(exc))
            return []

    @classmethod
    async def send_slack_alert(
        cls,
        session: _CallSessionLike | Any,  # noqa: ANN401
        transcript: str,
        intent: str,
    ) -> None:
        """Send redacted Slack webhook for high-value intent during call."""
        if not settings.SLACK_WEBHOOK_URL:
            return
        try:
            preview = redact_and_truncate(transcript, max_chars=180)
            message = {
                "text": f"Hot Lead Alert — {intent.upper()}",
                "blocks": [
                    {
                        "type": "section",
                        "text": {
                            "type": "mrkdwn",
                            "text": (
                                f"*Intent:* `{intent}`\n"
                                f"*Transcript:* _{preview}_\n"
                                f"*Language:* {session.detected_language}\n"
                                f"*Call SID:* `{session.call_sid}`"
                            ),
                        },
                    }
                ],
            }
            async with httpx.AsyncClient(timeout=5.0) as client:
                resp = await client.post(settings.SLACK_WEBHOOK_URL, json=message)
                log.info("slack.alert_sent", status=resp.status_code, intent=intent)
        except Exception as exc:
            log.error("slack.alert_error", error=str(exc))

    @classmethod
    async def get_dashboard_stats(cls) -> dict[str, Any]:
        """Get aggregated stats for dashboard (with signed recording URLs)."""
        if not settings.db_configured:
            return _mock_stats("Database disabled (USE_DATABASE=false or DATABASE_URL empty)")
        try:
            from sqlalchemy import func, select

            from app.db.session import AsyncSessionLocal
            from app.models.call import Call, CallTurn
            from app.observability.latency import LatencyAggregator

            if AsyncSessionLocal is None:
                return _mock_stats("Database session not initialized")

            async with AsyncSessionLocal() as db:
                today = datetime.now(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
                total_today = await db.scalar(
                    select(func.count(Call.id)).where(Call.created_at >= today)
                )
                intents = await db.execute(
                    select(Call.intent_label, func.count(Call.id))
                    .where(Call.intent_label.isnot(None))
                    .group_by(Call.intent_label)
                )
                intent_counts = {str(row[0]): int(row[1]) for row in intents}

                avg_duration = await db.scalar(
                    select(func.avg(Call.duration_seconds))
                    .where(Call.status == "completed")
                    .where(Call.created_at >= today)
                )

                recent = await db.execute(select(Call).order_by(Call.created_at.desc()).limit(25))
                recent_call_rows = recent.scalars().all()
                recent_calls = [
                    {
                        "id": str(c.id),
                        "call_sid": c.call_sid,
                        "phone": c.phone_number,
                        "status": c.status,
                        "intent": c.intent_label,
                        "loan_amount": c.loan_amount,
                        "callback_time": c.callback_time,
                        "transfer_status": c.transfer_status,
                        "escalated_to": c.escalated_to,
                        "summary": c.summary,
                        "summary_verified": c.summary_verified,
                        "follow_up_action": (
                            c.summary.replace("Follow-up action: ", "")
                            if c.summary and c.summary.startswith("Follow-up action: ")
                            else None
                        ),
                        "sentiment_score": (
                            float(c.sentiment_score) if c.sentiment_score is not None else None
                        ),
                        # Never expose raw Twilio RecordingUrl — issue HMAC-signed short-lived link
                        "recording_url": (
                            build_signed_recording_url(str(c.id)) if c.recording_url else None
                        ),
                        "duration_s": c.duration_seconds,
                        "language": c.detected_language,
                        "created_at": c.created_at.isoformat() if c.created_at else None,
                    }
                    for c in recent_call_rows
                ]

                turn_rows = await db.execute(
                    select(CallTurn.call_id, CallTurn.intent, CallTurn.speaker)
                    .where(CallTurn.speaker == "user")
                    .where(CallTurn.intent.isnot(None))
                )
                user_turns = turn_rows.all()
                total_user_intent_turns = len(user_turns)
                mismatch_turns = 0
                call_final_intent = {str(c.id): c.intent_label for c in recent_call_rows}
                for row in user_turns:
                    cid = str(row[0])
                    final_intent = call_final_intent.get(cid)
                    if final_intent and row[1] and row[1] != final_intent and row[1] != "neutral":
                        mismatch_turns += 1
                false_positive_rate = (
                    round((mismatch_turns / total_user_intent_turns) * 100, 2)
                    if total_user_intent_turns
                    else 0.0
                )

                qualified = int(intent_counts.get("interested", 0)) + int(
                    intent_counts.get("high_ticket", 0)
                )
                return {
                    "total_calls_today": int(total_today or 0),
                    "avg_duration_seconds": float(avg_duration or 0),
                    "intent_breakdown": intent_counts,
                    "conversion_metrics": {
                        "qualified_calls": qualified,
                        "conversion_rate_percent": round(
                            (qualified / max(int(total_today or 0), 1)) * 100,
                            2,
                        ),
                    },
                    "intent_false_positive_rate_percent": false_positive_rate,
                    "recent_calls": recent_calls,
                    "active_calls": 0,
                    "latency": LatencyAggregator.summary(),
                }
        except Exception as exc:
            log.error("crm.stats_error", error=str(exc))
            return _mock_stats(f"Stats unavailable: {str(exc)[:120]}")


def _mock_stats(warning: str = "Database not configured — showing empty stats") -> dict[str, Any]:
    """Fallback stats when DB is unavailable."""
    from app.observability.latency import LatencyAggregator

    return {
        "total_calls_today": 0,
        "avg_duration_seconds": 0,
        "intent_breakdown": {},
        "conversion_metrics": {
            "qualified_calls": 0,
            "conversion_rate_percent": 0.0,
        },
        "intent_false_positive_rate_percent": 0.0,
        "recent_calls": [],
        "active_calls": 0,
        "latency": LatencyAggregator.summary(),
        "_warning": warning,
    }
