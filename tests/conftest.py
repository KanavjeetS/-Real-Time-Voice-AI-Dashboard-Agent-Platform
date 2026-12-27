"""Shared pytest fixtures for isolated DB, security, and offline provider testing."""

from __future__ import annotations

import sys
from collections.abc import AsyncIterator
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
BACKEND_DIR = REPO_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))


@pytest.fixture(autouse=True)
async def _isolated_runtime(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[None]:
    """Configure offline providers, isolated SQLite DB, and reset stateful singletons per test."""
    from app.conversation.memory import MemoryStore
    from app.conversation.tools import clear_tool_caches
    from app.core.config import settings
    from app.core.reliability import llm_circuit_breaker, stt_circuit_breaker
    from app.core.security import (
        global_call_rate_limiter,
        user_call_rate_limiter,
        webhook_rate_limiter,
    )
    from app.db.session import close_db, init_db
    from app.observability.latency import LatencyAggregator
    from app.observability.tracing import configure_tracing, shutdown_tracing
    from app.services.crm import clear_agent_cache
    from app.services.tts import _phrase_cache

    db_file = tmp_path / "test_voice_agent.db"
    monkeypatch.setattr(settings, "APP_ENV", "development")
    monkeypatch.setattr(settings, "AUTH_ENABLED", True)
    monkeypatch.setattr(settings, "DATABASE_URL", f"sqlite+aiosqlite:///{db_file.as_posix()}")
    monkeypatch.setattr(settings, "USE_DATABASE", True)
    monkeypatch.setattr(settings, "REDIS_URL", "")
    monkeypatch.setattr(settings, "LLM_PROVIDER", "offline")
    monkeypatch.setattr(settings, "STT_PROVIDER", "offline")
    monkeypatch.setattr(settings, "TTS_PROVIDER", "offline")
    monkeypatch.setattr(settings, "TWILIO_MODE", "offline")
    monkeypatch.setattr(settings, "CONTACT_VERIFIER_KEY", "")
    monkeypatch.setattr(settings, "TWILIO_VALIDATE_SIGNATURE", True)
    monkeypatch.setattr(settings, "ENFORCE_CALLING_HOURS", False)
    monkeypatch.setattr(settings, "RATE_LIMIT_ENABLED", True)
    monkeypatch.setattr(settings, "OTEL_ENABLED", True)
    monkeypatch.setattr(settings, "OTEL_EXPORTER", "memory")

    MemoryStore._local.clear()
    clear_tool_caches()
    clear_agent_cache()
    _phrase_cache.clear()
    LatencyAggregator.clear()
    user_call_rate_limiter.reset()
    global_call_rate_limiter.reset()
    webhook_rate_limiter.reset()
    llm_circuit_breaker.reset()
    stt_circuit_breaker.reset()
    # Tests assert emitted spans; a developer's sampled production policy must not leak in.
    monkeypatch.setenv("OTEL_TRACES_SAMPLER", "always_on")
    configure_tracing(settings)

    await init_db(f"sqlite+aiosqlite:///{db_file.as_posix()}")
    try:
        yield
    finally:
        await close_db()
        shutdown_tracing()


@pytest.fixture
def verifier_key(monkeypatch: pytest.MonkeyPatch) -> str:
    """A distinct synthetic-only issuer; no production verifier is configured."""
    import secrets

    from app.core.config import settings

    key = secrets.token_urlsafe(48)
    monkeypatch.setattr(settings, "CONTACT_VERIFIER_KEY", key)
    return key
