"""AI Calling Agent — Async Redis Client."""

from __future__ import annotations

import redis.asyncio as aioredis
import structlog

from app.core.config import settings
from app.core.errors import RedisNotConfiguredError

log = structlog.get_logger()

redis_client: aioredis.Redis | None = None


async def get_redis() -> aioredis.Redis:
    """Get or lazily create an async Redis client."""
    global redis_client
    if not settings.REDIS_URL.strip():
        raise RedisNotConfiguredError("REDIS_URL is empty")
    if redis_client is None:
        client = aioredis.from_url(  # type: ignore[no-untyped-call]
            settings.REDIS_URL,
            encoding="utf-8",
            decode_responses=True,
            max_connections=50,
            # Bound connect/IO time so a black-holed Redis host cannot stall a live turn.
            socket_connect_timeout=2.0,
            socket_timeout=2.0,
        )
        try:
            await client.ping()
        except BaseException:
            # Close the half-open pool on any failure (including cancellation), then re-raise.
            await client.aclose()
            raise
        redis_client = client
        log.info("redis.connected")
    return redis_client


async def close_redis() -> None:
    """Close active Redis client connection."""
    global redis_client
    if redis_client is not None:
        await redis_client.aclose()
        redis_client = None
