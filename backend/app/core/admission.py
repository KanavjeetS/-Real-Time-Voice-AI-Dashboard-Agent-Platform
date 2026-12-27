"""Cross-worker admission for dial requests and provider webhooks.

The Redis transaction uses only the server clock. It inspects all applicable buckets
before debiting any of them; a denied user cannot drain the global budget and a
global denial cannot spend that user's remaining credit. No Twilio call is made here.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import math
from dataclasses import dataclass
from typing import Final, Literal, Protocol, cast

from fastapi import HTTPException

from app.core.config import settings
from app.core.errors import (
    REDIS_ERRORS,
    DependencyUnavailableError,
    RedisNotConfiguredError,
    record_dependency_failure,
)
from app.core.security import (
    AuthPrincipal,
    client_identifier,
    global_call_rate_limiter,
    user_call_rate_limiter,
    webhook_rate_limiter,
)
from app.db.redis_client import get_redis
from app.observability.latency import RATE_LIMIT_DROPPED

_STORE_ERRORS: Final[tuple[type[Exception], ...]] = (*REDIS_ERRORS, RedisNotConfiguredError)

Scope = Literal["user_call", "global_call", "webhook"]
_DETAILS: dict[Scope, str] = {
    "user_call": "Per-user call initiation rate limit exceeded",
    "global_call": "Global call initiation rate limit exceeded",
    "webhook": "Webhook rate limit exceeded",
}

# Each bucket stores the theoretical arrival time (GCRA). The next request may
# start up to (capacity - 1) intervals before this time. Redis serializes EVAL;
# keys use one hash slot. Expiration is when the bucket is full, never before.
# Denials perform NO writes. Only integral microseconds cross the Lua boundary.
_BUCKETS_LUA = """
local stamp = redis.call('TIME')
local now = tonumber(stamp[1]) * 1000000 + tonumber(stamp[2])
local proposed = {}
local limited = 0
local retry = 0
for i, key in ipairs(KEYS) do
    local capacity = tonumber(ARGV[2*i-1])
    local interval = tonumber(ARGV[2*i])
    local previous = redis.call('GET', key)
    local tat = now
    if previous then
        local saved = tonumber(previous)
        if not saved or saved ~= math.floor(saved) or saved < 0 or saved > 9007199254740991 then
            return redis.error_reply('invalid admission state')
        end
        tat = math.max(now, saved)
    end
    local wait = tat - (capacity - 1) * interval - now
    if wait > retry then
        limited = i
        retry = wait
    end
    proposed[i] = tat + interval
end
if limited ~= 0 then return {limited, math.ceil(retry / 1000)} end
for i, key in ipairs(KEYS) do
    redis.call('SET', key, string.format('%.0f', proposed[i]),
               'PX', math.max(1, math.ceil((proposed[i] - now) / 1000)))
end
return {0, 0}
"""


class _CommandClient(Protocol):
    """Async boundary for redis-py's variadic, untyped execute_command API."""

    async def execute_command(self, command: str, *args: str | int) -> object: ...


class AdmissionUnavailable(DependencyUnavailableError):
    """Required shared state could not positively authorize the request."""

    dependency = "admission"


@dataclass(frozen=True, slots=True)
class _Bucket:
    scope: Scope
    subject: str
    capacity: int
    refill_per_sec: float


def _deny(scope: Scope, wait_seconds: float) -> None:
    RATE_LIMIT_DROPPED.labels(scope=scope).inc()
    raise HTTPException(
        status_code=429,
        detail=_DETAILS[scope],
        headers={"Retry-After": str(max(1, math.ceil(wait_seconds)))},
    )


async def _shared(buckets: tuple[_Bucket, ...]) -> None:
    prefix = f"voice:{{{settings.RATE_LIMIT_NAMESPACE}}}:admit:v1"
    keys = [f"{prefix}:{b.scope}:{b.subject}" for b in buckets]
    args = [n for b in buckets for n in (b.capacity, math.ceil(1_000_000 / b.refill_per_sec))]
    try:
        client = cast(_CommandClient, await get_redis())
        result: object = await client.execute_command("EVAL", _BUCKETS_LUA, len(keys), *keys, *args)
    except _STORE_ERRORS as exc:
        record_dependency_failure("admission", "quota")
        raise AdmissionUnavailable("quota", exc) from exc
    if (
        not isinstance(result, (list, tuple))
        or len(result) != 2
        or type(result[0]) is not int
        or type(result[1]) is not int
        or not 0 <= result[0] <= len(buckets)
        or (result[0] == 0 and result[1] != 0)
        or (result[0] > 0 and result[1] < 1)
    ):
        record_dependency_failure("admission", "invalid_reply")
        raise AdmissionUnavailable("invalid_reply")
    if result[0]:
        _deny(buckets[result[0] - 1].scope, result[1] / 1000)


async def admit_dial(principal: AuthPrincipal) -> None:
    """Bound one authenticated principal and all dials together, before side effects."""
    if not settings.RATE_LIMIT_ENABLED:
        return
    identity = json.dumps([principal.tenant_id, principal.user_id], separators=(",", ":"))
    subject = hashlib.sha256(identity.encode()).hexdigest()
    if settings.shared_admission:
        await _shared(
            (
                _Bucket(
                    "user_call",
                    subject,
                    settings.RATE_LIMIT_USER_CAPACITY,
                    settings.RATE_LIMIT_USER_REFILL_PER_SEC,
                ),
                _Bucket(
                    "global_call",
                    "all",
                    settings.RATE_LIMIT_GLOBAL_CAPACITY,
                    settings.RATE_LIMIT_GLOBAL_REFILL_PER_SEC,
                ),
            )
        )
        return
    # Development-only per-process limiter (not an atomic distributed reservation).
    user_decision = user_call_rate_limiter.allow(subject)
    if not user_decision.allowed:
        _deny("user_call", user_decision.retry_after_seconds)
    global_decision = global_call_rate_limiter.allow("__global__")
    if not global_decision.allowed:
        _deny("global_call", global_decision.retry_after_seconds)


async def admit_webhook(host: str) -> None:
    """Bound webhook attempts per transport peer; do not trust forwarded client IP."""
    if not settings.RATE_LIMIT_ENABLED:
        return
    subject = client_identifier(host)
    if settings.shared_admission:
        await _shared(
            (
                _Bucket(
                    "webhook",
                    subject,
                    max(settings.RATE_LIMIT_GLOBAL_CAPACITY * 2, 60),
                    max(settings.RATE_LIMIT_GLOBAL_REFILL_PER_SEC * 2, 10.0),
                ),
            )
        )
        return
    decision = webhook_rate_limiter.allow(subject)
    if not decision.allowed:
        _deny("webhook", decision.retry_after_seconds)


async def shared_store_ready() -> bool:
    """Check that required admission state responds to a read-only script; never spend credit."""
    if not settings.shared_admission:
        return True
    try:
        async with asyncio.timeout(2.0):
            client = cast(_CommandClient, await get_redis())
            result: object = await client.execute_command("EVAL", "return 1", 0)
        return type(result) is int and result == 1
    except _STORE_ERRORS:
        return False
