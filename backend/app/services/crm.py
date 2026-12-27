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
from app.core.errors import DB_ERRORS, CRMUnavailableError, record_dependency_failure
from app.core.security import build_signed_recording_url, redact_and_truncate
from app.services.defaults import DEFAULT_AGENT, DEFAULT_AGENT_ID

log = structlog.get_logger()

_agent_cache: dict[str, dict[str, Any]] = {}

TWILIO_TO_INTERNAL_STATUS: dict[str, str] = {
    "queued": "queued",
    "initiated": "initiated",
    "ringing": "ringing",
    "in-progress": "in-progress",
    "completed": "completed",
    "busy": "no-answer",
    "no-answer": "no-answer",
    "failed": "failed",
    "canceled": "failed",
}
"""Twilio ``CallStatus`` values accepted by the status webhook, mapped to CRM statuses."""


def clear_agent_cache() -> None:
    """Clear in-memory agent cache (used in tests and on agent updates)."""
    _agent_cache.clear()


def _crm_failure(operation: str, exc: BaseException, **context: Any) -> CRMUnavailableError:  # noqa: ANN401
    """Log a failed CRM operation once, count it, and build the typed error to raise."""
    record_dependency_failure("crm", operation)
    log.error(
        "crm.operation_failed",
        operation=operation,
        error_type=type(exc).__name__,
        error=str(exc),
        **context,
    )
    return CRMUnavailableError(operation, exc)


def _parse_uuid(raw: str | None) -> uuid.UUID | None:
    """Return ``raw`` as a UUID, or ``None`` when it is not a well-formed UUID string."""
    if not raw:
        return None
    try:
        return uuid.UUID(str(raw))
    except ValueError:
        return None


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
            return {**DEFAULT_AGENT, "tenant_id": settings.DEPLOYMENT_TENANT_ID}

        if agent_id in _agent_cache:
            cached = _agent_cache[agent_id]
            if settings.is_production and cached.get("tenant_id") != settings.DEPLOYMENT_TENANT_ID:
                return None
            return cached

        if not settings.db_configured:
            return None

        agent_uuid = _parse_uuid(agent_id)
        if agent_uuid is None:
            return None

        from sqlalchemy import select

        from app.db.session import AsyncSessionLocal
        from app.models.call import Agent

        if AsyncSessionLocal is None:
            return None

        try:
            async with AsyncSessionLocal() as db:
                query = select(Agent).where(Agent.id == agent_uuid)
                if settings.is_production:
                    query = query.where(Agent.tenant_id == settings.DEPLOYMENT_TENANT_ID)
                result = await db.execute(query)
                agent = result.scalar_one_or_none()
        except DB_ERRORS as exc:
            raise _crm_failure("get_agent", exc) from exc
        if agent is None:
            return None
        data = cls._agent_to_dict(agent)
        _agent_cache[agent_id] = data
        return data

    @classmethod
    async def get_all_agents(cls, tenant_id: str | None = None) -> list[dict[str, Any]]:
        """Fetch all active agents (optionally filtered by ``tenant_id``)."""
        if not settings.db_configured:
            return [dict(DEFAULT_AGENT)]

        from sqlalchemy import select

        from app.db.session import AsyncSessionLocal
        from app.models.call import Agent

        if AsyncSessionLocal is None:
            return [dict(DEFAULT_AGENT)]

        try:
            async with AsyncSessionLocal() as db:
                stmt = select(Agent).where(Agent.is_active.is_(True))
                if tenant_id:
                    stmt = stmt.where(Agent.tenant_id == tenant_id)
                result = await db.execute(stmt)
                agents = result.scalars().all()
        except DB_ERRORS as exc:
            raise _crm_failure("get_all_agents", exc) from exc
        if not agents:
            return [dict(DEFAULT_AGENT)]
        return [cls._agent_to_dict(a) for a in agents]

    @classmethod
    async def create_call_record(cls, session: _CallSessionLike) -> None:
        """Create initial call record in DB."""
        if not settings.db_configured:
            return

        from app.db.session import AsyncSessionLocal
        from app.models.call import Call

        if AsyncSessionLocal is None:
            return

        agent_uuid: uuid.UUID | None = None
        if session.agent_id and session.agent_id != DEFAULT_AGENT_ID:
            agent_uuid = _parse_uuid(session.agent_id)
        try:
            async with AsyncSessionLocal() as db:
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
        except DB_ERRORS as exc:
            raise _crm_failure("create_call_record", exc, call_sid=session.call_sid) from exc
        session.call_db_id = call.id
        log.info("crm.call_created", call_sid=session.call_sid)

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

        from app.db.session import AsyncSessionLocal
        from app.models.call import CallTurn

        if AsyncSessionLocal is None:
            return

        ti = turn_index if turn_index is not None else int(session.turn_index)
        try:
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
        except DB_ERRORS as exc:
            raise _crm_failure("save_turn", exc, call_sid=session.call_sid, turn_index=ti) from exc

    @classmethod
    async def update_call_status(cls, call_sid: str, status: str) -> None:
        """Update call status from Twilio status callback."""
        if not settings.db_configured or not call_sid:
            return

        from sqlalchemy import update

        from app.db.session import AsyncSessionLocal
        from app.models.call import Call

        if AsyncSessionLocal is None:
            return

        internal_status = TWILIO_TO_INTERNAL_STATUS.get(status)
        if internal_status is None:
            log.warning("crm.unknown_call_status_ignored", call_sid=call_sid, status=status[:32])
            return
        try:
            async with AsyncSessionLocal() as db:
                await db.execute(
                    update(Call).where(Call.call_sid == call_sid).values(status=internal_status)
                )
                await db.commit()
        except DB_ERRORS as exc:
            raise _crm_failure("update_call_status", exc, call_sid=call_sid) from exc

    @classmethod
    async def finalize_call(cls, session: _CallSessionLike) -> None:
        """Update call record with final status, duration, and CRM lead outcome."""
        if not settings.db_configured or not getattr(session, "call_db_id", None):
            return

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

        try:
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
        except DB_ERRORS as exc:
            raise _crm_failure("finalize_call", exc, call_sid=session.call_sid) from exc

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

    @classmethod
    async def generate_and_store_summary(
        cls,
        call_db_id: str | None,
        call_sid: str,
        language: str = "en",
    ) -> dict[str, Any] | None:
        """Generate transcript-verified LLM call summary and persist to CRM."""
        call_uuid = _parse_uuid(call_db_id)
        if not settings.db_configured or call_uuid is None:
            return None

        from sqlalchemy import select, update

        from app.db.session import AsyncSessionLocal
        from app.models.call import Call, CallTurn
        from app.services.llm import LLMService

        if AsyncSessionLocal is None:
            return None

        try:
            async with AsyncSessionLocal() as db:
                turns = await db.execute(
                    select(CallTurn)
                    .where(CallTurn.call_id == call_uuid)
                    .order_by(CallTurn.turn_index)
                )
                lines = [f"{t.speaker.upper()}: {t.transcript}" for t in turns.scalars().all()]
                verified_res = await LLMService.generate_verified_call_summary(lines, language)
                summary_text = str(verified_res.get("summary") or "")
                is_verified = bool(verified_res.get("verified", True))
                if summary_text:
                    await db.execute(
                        update(Call)
                        .where(Call.id == call_uuid)
                        .values(summary=summary_text, summary_verified=is_verified)
                    )
                    await db.commit()
        except DB_ERRORS as exc:
            raise _crm_failure("generate_and_store_summary", exc, call_sid=call_sid) from exc
        if summary_text:
            log.info("crm.summary_stored", call_sid=call_sid, verified=is_verified)
        return verified_res

    @classmethod
    async def update_lead_score(
        cls,
        call_db_id: str | None,
        lead_score: float,
        intent: str | None,
    ) -> None:
        """Persist final lead score and intent to Call."""
        call_uuid = _parse_uuid(call_db_id)
        if not settings.db_configured or call_uuid is None:
            return

        from sqlalchemy import update

        from app.db.session import AsyncSessionLocal
        from app.models.call import Call

        if AsyncSessionLocal is None:
            return

        try:
            async with AsyncSessionLocal() as db:
                await db.execute(
                    update(Call)
                    .where(Call.id == call_uuid)
                    .values(intent_label=intent, sentiment_score=lead_score)
                )
                await db.commit()
        except DB_ERRORS as exc:
            raise _crm_failure("update_lead_score", exc) from exc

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

        from sqlalchemy import update

        from app.db.session import AsyncSessionLocal
        from app.models.call import Call

        if AsyncSessionLocal is None:
            return

        try:
            async with AsyncSessionLocal() as db:
                await db.execute(
                    update(Call).where(Call.call_sid == call_sid).values(recording_url=stored_url)
                )
                await db.commit()
        except DB_ERRORS as exc:
            raise _crm_failure("update_recording", exc, call_sid=call_sid) from exc

    @classmethod
    async def get_call_turns(cls, call_id: str) -> list[dict[str, Any]]:
        """Fetch transcript turns for a given call.

        Raises:
            ValueError: ``call_id`` is not a UUID.
            CRMUnavailableError: the database could not be read.
        """
        call_uuid = _parse_uuid(call_id)
        if call_uuid is None:
            raise ValueError("call_id must be a UUID")
        if not settings.db_configured:
            return []

        from sqlalchemy import select

        from app.db.session import AsyncSessionLocal
        from app.models.call import CallTurn

        if AsyncSessionLocal is None:
            return []

        try:
            async with AsyncSessionLocal() as db:
                result = await db.execute(
                    select(CallTurn)
                    .where(CallTurn.call_id == call_uuid)
                    .order_by(CallTurn.turn_index.asc())
                )
                turns = result.scalars().all()
        except DB_ERRORS as exc:
            raise _crm_failure("get_call_turns", exc) from exc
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

    @classmethod
    async def send_slack_alert(
        cls,
        session: _CallSessionLike | Any,  # noqa: ANN401
        transcript: str,
        intent: str,
    ) -> bool:
        """Send a redacted Slack webhook for a high-value intent.

        Returns ``True`` when Slack accepted the message, ``False`` when alerts are disabled
        or delivery failed (the failure is logged and counted, never raised into the call).
        """
        if not settings.SLACK_WEBHOOK_URL:
            return False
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
        try:
            async with httpx.AsyncClient(timeout=5.0) as client:
                resp = await client.post(settings.SLACK_WEBHOOK_URL, json=message)
            resp.raise_for_status()
        except httpx.HTTPStatusError as exc:
            record_dependency_failure("slack", "send_alert")
            log.error("slack.alert_rejected", status=exc.response.status_code, intent=intent)
            return False
        except httpx.HTTPError as exc:
            record_dependency_failure("slack", "send_alert")
            log.error("slack.alert_error", error_type=type(exc).__name__, intent=intent)
            return False
        log.info("slack.alert_sent", status=resp.status_code, intent=intent)
        return True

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
        except DB_ERRORS as exc:
            # Dashboard degrades to an explicit empty state instead of a 503 so the UI can
            # still render live latency metrics; the failure is logged and counted.
            _crm_failure("get_dashboard_stats", exc)
            return _mock_stats("CRM database unavailable; showing empty stats")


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
