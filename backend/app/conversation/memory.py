"""Per-call memory: slots, confirmation state, objection history, Redis-backed."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from typing import Any, ClassVar

import structlog

from app.core.errors import REDIS_ERRORS, RedisNotConfiguredError, record_dependency_failure

log = structlog.get_logger()

MEMORY_TTL_SECONDS = 3600


@dataclass
class ConversationMemory:
    """Mutable per-call conversational memory stored in Redis or process fallback."""

    call_sid: str
    dialogue_state: str = "greeting"
    lead_name: str | None = None
    loan_amount: str | None = None
    loan_amount_pending_confirm: str | None = None
    loan_amount_confirmed: bool = False
    callback_time: str | None = None
    dnc_requested: bool = False
    transfer_status: str | None = None
    escalated_to: str | None = None
    objections_raised: list[str] = field(default_factory=list)
    not_interested_count: int = 0
    turn_count: int = 0
    facts: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ConversationMemory:
        return cls(
            call_sid=str(data.get("call_sid", "")),
            dialogue_state=str(data.get("dialogue_state", "greeting")),
            lead_name=data.get("lead_name"),
            loan_amount=data.get("loan_amount"),
            loan_amount_pending_confirm=data.get("loan_amount_pending_confirm"),
            loan_amount_confirmed=bool(data.get("loan_amount_confirmed", False)),
            callback_time=data.get("callback_time"),
            dnc_requested=bool(data.get("dnc_requested", False)),
            transfer_status=data.get("transfer_status"),
            escalated_to=data.get("escalated_to"),
            objections_raised=list(data.get("objections_raised") or []),
            not_interested_count=int(data.get("not_interested_count") or 0),
            turn_count=int(data.get("turn_count") or 0),
            facts=dict(data.get("facts") or {}),
        )

    def context_block(self) -> str:
        """Compact memory block injected into the LLM system prompt."""
        lines = [
            f"Dialogue state: {self.dialogue_state}",
            f"Turn: {self.turn_count}",
        ]
        if self.lead_name:
            lines.append(f"Customer name: {self.lead_name}")
        if self.loan_amount:
            status = "confirmed" if self.loan_amount_confirmed else "unconfirmed"
            lines.append(f"Loan interest: {self.loan_amount} ({status})")
        if self.loan_amount_pending_confirm:
            lines.append(f"Pending loan amount confirmation: {self.loan_amount_pending_confirm}")
        if self.callback_time:
            lines.append(f"Callback requested: {self.callback_time}")
        if self.dnc_requested:
            lines.append("DNC opt-out requested: yes")
        if self.objections_raised:
            lines.append(f"Objections already handled: {', '.join(self.objections_raised[-3:])}")
        return "\n".join(lines)


class MemoryStore:
    """Persist conversation memory in Redis (fallback: in-process dictionary)."""

    _local: ClassVar[dict[str, ConversationMemory]] = {}

    @classmethod
    def _key(cls, call_sid: str) -> str:
        return f"vahanai:call:{call_sid}:memory"

    @classmethod
    async def load(cls, call_sid: str) -> ConversationMemory:
        try:
            from app.db.redis_client import get_redis

            redis = await get_redis()
            raw = await redis.get(cls._key(call_sid))
            if raw:
                return ConversationMemory.from_dict(json.loads(raw))
        except RedisNotConfiguredError:
            pass  # local-only mode: the in-process dictionary is the source of truth
        except REDIS_ERRORS as exc:
            _redis_failure("load", exc)
        except (ValueError, TypeError) as exc:
            # Corrupt or schema-incompatible payload: start from the local copy instead.
            log.warning("memory.redis_payload_invalid", call_sid=call_sid, error=str(exc))

        if call_sid in cls._local:
            return cls._local[call_sid]
        mem = ConversationMemory(call_sid=call_sid)
        cls._local[call_sid] = mem
        return mem

    @classmethod
    async def save(cls, memory: ConversationMemory) -> None:
        cls._local[memory.call_sid] = memory
        try:
            from app.db.redis_client import get_redis

            redis = await get_redis()
            await redis.setex(
                cls._key(memory.call_sid),
                MEMORY_TTL_SECONDS,
                json.dumps(memory.to_dict()),
            )
        except RedisNotConfiguredError:
            pass
        except REDIS_ERRORS as exc:
            _redis_failure("save", exc)

    @classmethod
    async def delete(cls, call_sid: str) -> None:
        cls._local.pop(call_sid, None)
        try:
            from app.db.redis_client import get_redis

            redis = await get_redis()
            await redis.delete(cls._key(call_sid))
        except RedisNotConfiguredError:
            pass
        except REDIS_ERRORS as exc:
            _redis_failure("delete", exc)


def _redis_failure(operation: str, exc: BaseException) -> None:
    """Record a Redis outage; memory keeps working from the in-process fallback."""
    record_dependency_failure("redis", f"memory_{operation}")
    log.warning(
        "memory.redis_unavailable",
        operation=operation,
        error_type=type(exc).__name__,
        error=str(exc),
    )
