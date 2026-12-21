"""Agent lifecycle, analytics, debug endpoints, readiness under DB outage, worker loop."""

from __future__ import annotations

import asyncio
import uuid
from pathlib import Path
from typing import Any

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.db import session as db_session
from main import app

ADMIN = {"X-API-Key": "-".join(["voice", "dev", "key", "local"])}


async def test_agent_create_update_deactivate_lifecycle() -> None:
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        created = await client.post(
            "/api/v1/agents",
            headers=ADMIN,
            json={
                "tenant_id": "acme",
                "name": "Collections EN",
                "system_prompt": "You are polite.",
                "api_key": "-".join(["agent", "key", "one"]),
                "greeting_en": "Hello!",
            },
        )
        assert created.status_code == 201
        agent = created.json()
        agent_id = agent["id"]
        assert agent["has_api_key"] is True
        assert "api_key" not in agent

        listed = await client.get("/api/v1/agents", headers=ADMIN, params={"tenant_id": "acme"})
        assert [a["id"] for a in listed.json()["agents"]] == [agent_id]

        fetched = await client.get(f"/api/v1/agents/{agent_id}", headers=ADMIN)
        assert fetched.json()["name"] == "Collections EN"

        patched = await client.patch(
            f"/api/v1/agents/{agent_id}",
            headers=ADMIN,
            json={
                "name": "Collections HI",
                "system_prompt": "Speak Hindi.",
                "description": "d",
                "voice_english": "v1",
                "voice_hindi": "v2",
                "language_mode": "hi",
                "phone_number": "+12025550150",
                "api_key": "",
                "greeting_en": "Hi",
                "greeting_hi": "नमस्ते",
                "is_active": True,
            },
        )
        assert patched.status_code == 200
        body = patched.json()
        assert body["name"] == "Collections HI"
        assert body["language_mode"] == "hi"
        assert body["phone_number"] == "+12025550150"
        assert body["has_api_key"] is False

        bad_name = await client.patch(
            f"/api/v1/agents/{agent_id}", headers=ADMIN, json={"name": "bad\u202ename"}
        )
        assert bad_name.status_code == 422

        deactivated = await client.delete(f"/api/v1/agents/{agent_id}", headers=ADMIN)
        assert deactivated.json() == {"id": agent_id, "is_active": False}
        listed_after = await client.get(
            "/api/v1/agents", headers=ADMIN, params={"tenant_id": "acme"}
        )
        assert agent_id not in [a["id"] for a in listed_after.json()["agents"]]


async def test_agent_routes_reject_bad_ids_and_unknown_agents() -> None:
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        missing = str(uuid.uuid4())
        assert (await client.get(f"/api/v1/agents/{missing}", headers=ADMIN)).status_code == 404
        assert (
            await client.patch(f"/api/v1/agents/{missing}", headers=ADMIN, json={})
        ).status_code == 404
        assert (await client.delete(f"/api/v1/agents/{missing}", headers=ADMIN)).status_code == 404
        assert (
            await client.patch("/api/v1/agents/not-a-uuid", headers=ADMIN, json={})
        ).status_code == 422
        assert (await client.delete("/api/v1/agents/not-a-uuid", headers=ADMIN)).status_code == 422
        bad_prompt = await client.post(
            "/api/v1/agents", headers=ADMIN, json={"name": "x", "system_prompt": "a\x00b"}
        )
        assert bad_prompt.status_code == 422


async def test_agent_writes_need_database(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.core.config import settings

    monkeypatch.setattr(settings, "USE_DATABASE", False)
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        resp = await client.post(
            "/api/v1/agents", headers=ADMIN, json={"name": "x", "system_prompt": "y"}
        )
        assert resp.status_code == 503
        listed = await client.get("/api/v1/agents", headers=ADMIN)
        assert listed.status_code == 200  # built-in default agent without a database


async def test_analytics_and_debug_endpoints() -> None:
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        latency = await client.get("/api/v1/analytics/latency", headers=ADMIN)
        assert latency.status_code == 200
        overview = await client.get("/api/v1/analytics/overview", headers=ADMIN)
        assert overview.status_code == 200
        assert "crm" in overview.json()

        providers = await client.get("/api/v1/debug/providers", headers=ADMIN)
        assert providers.json()["llm_provider"] == "offline"
        tts = await client.get("/api/v1/debug/tts-test", headers=ADMIN)
        assert tts.json()["audio_bytes"] > 0
        bad_tts = await client.get(
            "/api/v1/debug/tts-test", headers=ADMIN, params={"text": "a\x00b"}
        )
        assert bad_tts.status_code == 422
        stt = await client.get("/api/v1/debug/stt-test", headers=ADMIN)
        assert stt.json()["status"] == "offline_fallback"
        llm = await client.get("/api/v1/debug/llm-test", headers=ADMIN)
        assert llm.json()["provider"] == "offline"
        smoke = await client.get("/api/v1/debug/smoke-test", headers=ADMIN)
        assert smoke.status_code == 200
        assert "checks" in smoke.json()


async def test_readyz_reports_database_outage(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    engine = create_async_engine(f"sqlite+aiosqlite:///{(tmp_path / 'x' / 'y.db').as_posix()}")
    monkeypatch.setattr(
        db_session, "AsyncSessionLocal", async_sessionmaker(engine, class_=AsyncSession)
    )
    try:
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://testserver") as client:
            ready = await client.get("/readyz")
            assert ready.status_code == 503
            assert ready.json()["checks"]["database_ok"] is False
            health = await client.get("/health")
            assert health.json()["db_connected"] is False
    finally:
        await engine.dispose()


async def test_worker_main_loop_backs_off_on_redis_outage(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from redis.exceptions import ConnectionError as RedisConnectionError

    import run_worker

    sleeps: list[float] = []
    outcomes: list[Any] = [
        RedisConnectionError("down"),
        RedisConnectionError("down"),
        True,
        RedisConnectionError("down"),
    ]

    async def _run_once(timeout_sec: int = 5) -> bool:
        _ = timeout_sec
        if not outcomes:
            raise asyncio.CancelledError
        item = outcomes.pop(0)
        if isinstance(item, Exception):
            raise item
        return bool(item)

    async def _sleep(seconds: float) -> None:
        sleeps.append(seconds)

    async def _noop() -> None:
        return None

    async def _init_db(_url: str | None = None) -> None:
        return None

    monkeypatch.setattr(run_worker, "run_once", _run_once)
    monkeypatch.setattr(run_worker, "init_db", _init_db)
    monkeypatch.setattr(run_worker, "close_db", _noop)
    monkeypatch.setattr(run_worker, "close_redis", _noop)
    monkeypatch.setattr(asyncio, "sleep", _sleep)

    with pytest.raises(asyncio.CancelledError):
        await run_worker.main()
    # Exponential backoff, reset after a successful poll.
    assert sleeps == [1.0, 2.0, 1.0]
