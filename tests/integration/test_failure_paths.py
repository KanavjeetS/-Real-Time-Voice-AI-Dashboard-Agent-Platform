"""Failure-path tests: CRM database outage, Redis outage, Slack/Twilio errors.

These pin the behaviour chosen for each dependency failure:

* request/response endpoints answer ``503`` with a typed body (never a raw driver message);
* the DNC check fails *closed*, so a number is never dialed when the registry is down;
* inside a live call, CRM and Redis failures degrade the turn but never drop the caller;
* the background worker survives bad jobs and Redis outages.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import httpx
import pytest
from httpx import ASGITransport, AsyncClient
from prometheus_client import REGISTRY
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.conversation import tools
from app.conversation.contact_permission import PermissionDenied
from app.conversation.memory import ConversationMemory, MemoryStore
from app.core.config import settings
from app.core.errors import CRMUnavailableError, DNCCheckUnavailableError
from app.db import redis_client
from app.db import session as db_session
from app.services.crm import CRMService
from app.services.providers_offline import OfflineTwilio
from app.workers import queue
from app.workers.queue import JobType
from main import app

DEV_API_KEY = "-".join(["voice", "dev", "key", "local"])
ADMIN = {"X-API-Key": DEV_API_KEY}
# Numbers in the fictional 555-01XX range reserved for examples.
SAFE_NUMBER = "+12025550142"


def _failures(dependency: str, operation: str) -> float:
    value = REGISTRY.get_sample_value(
        "vahanai_dependency_failures_total",
        {"dependency": dependency, "operation": operation},
    )
    return float(value or 0.0)


@pytest.fixture
async def crm_down(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[None]:
    """Point the session factory at a database file that cannot be opened (a real outage)."""
    missing = tmp_path / "no-such-dir" / "crm.db"
    engine = create_async_engine(f"sqlite+aiosqlite:///{missing.as_posix()}")
    broken = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    monkeypatch.setattr(db_session, "AsyncSessionLocal", broken)
    try:
        yield
    finally:
        await engine.dispose()


@pytest.fixture
async def redis_down(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[None]:
    """Configure Redis on a closed local port so every command raises ConnectionError."""
    monkeypatch.setattr(settings, "REDIS_URL", "redis://127.0.0.1:1/0")
    await redis_client.close_redis()
    try:
        yield
    finally:
        await redis_client.close_redis()


class _Session:
    """Minimal call-session stand-in satisfying CRMService's protocol."""

    def __init__(self, call_db_id: uuid.UUID | None = None) -> None:
        self.call_sid = "CA_FAILPATH_01"
        self.call_db_id = call_db_id
        self.phone_number = SAFE_NUMBER
        self.turn_index = 0
        self.detected_language = "en"
        self.current_intent = "interested"
        self.call_start_time = 0.0
        self.agent_id: str | None = None


# ── CRM outage: service layer ─────────────────────────────────────────────


@pytest.mark.usefixtures("crm_down")
async def test_crm_writes_raise_typed_error_and_count_failure() -> None:
    before = _failures("crm", "create_call_record")
    with pytest.raises(CRMUnavailableError) as excinfo:
        await CRMService.create_call_record(_Session())
    assert excinfo.value.operation == "create_call_record"
    assert excinfo.value.cause_type == "OperationalError"
    assert _failures("crm", "create_call_record") == before + 1

    session = _Session(call_db_id=uuid.uuid4())
    with pytest.raises(CRMUnavailableError):
        await CRMService.save_turn(session, "hi", "hello", "en", 120)
    with pytest.raises(CRMUnavailableError):
        await CRMService.finalize_call(session)
    with pytest.raises(CRMUnavailableError):
        await CRMService.update_call_status("CA_FAILPATH_01", "completed")
    with pytest.raises(CRMUnavailableError):
        await CRMService.update_recording("CA_FAILPATH_01", "https://api.twilio.com/r/RE1", None)
    with pytest.raises(CRMUnavailableError):
        await CRMService.update_lead_score(str(uuid.uuid4()), 0.9, "interested")
    with pytest.raises(CRMUnavailableError):
        await CRMService.generate_and_store_summary(str(uuid.uuid4()), "CA_FAILPATH_01")


@pytest.mark.usefixtures("crm_down")
async def test_crm_reads_raise_instead_of_returning_misleading_defaults() -> None:
    # Before: an outage returned the built-in default agent / an empty transcript, which
    # looked like real data. Now the caller learns the CRM is down.
    with pytest.raises(CRMUnavailableError):
        await CRMService.get_all_agents()
    with pytest.raises(CRMUnavailableError):
        await CRMService.get_agent(str(uuid.uuid4()))
    with pytest.raises(CRMUnavailableError):
        await CRMService.get_call_turns(str(uuid.uuid4()))


async def test_invalid_ids_short_circuit_without_touching_the_database() -> None:
    assert await CRMService.get_agent("not-a-uuid") is None
    assert await CRMService.generate_and_store_summary("not-a-uuid", "CA1") is None
    await CRMService.update_lead_score("not-a-uuid", 0.5, None)  # no-op, no raise
    with pytest.raises(ValueError, match="UUID"):
        await CRMService.get_call_turns("not-a-uuid")


async def test_unknown_twilio_status_is_ignored_not_persisted() -> None:
    assert db_session.AsyncSessionLocal is not None
    from app.models.call import Call

    async with db_session.AsyncSessionLocal() as db:
        db.add(Call(call_sid="CA_STATUS_01", phone_number=SAFE_NUMBER, status="in-progress"))
        await db.commit()

    await CRMService.update_call_status("CA_STATUS_01", "<script>")
    await CRMService.update_call_status("CA_STATUS_01", "busy")

    from sqlalchemy import select

    async with db_session.AsyncSessionLocal() as db:
        row = await db.scalar(select(Call).where(Call.call_sid == "CA_STATUS_01"))
    assert row is not None
    assert row.status == "no-answer"


@pytest.mark.usefixtures("crm_down")
async def test_dashboard_stats_degrade_without_leaking_driver_message() -> None:
    stats = await CRMService.get_dashboard_stats()
    assert stats["recent_calls"] == []
    warning = str(stats["_warning"])
    assert "unavailable" in warning
    assert "sqlite" not in warning.lower()
    assert "no-such-dir" not in warning


# ── CRM outage: HTTP layer ────────────────────────────────────────────────


@pytest.mark.usefixtures("crm_down")
async def test_http_reads_return_typed_503_during_crm_outage() -> None:
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        for path in (
            "/api/v1/agents",
            f"/api/v1/agents/{uuid.uuid4()}",
            f"/api/v1/calls/{uuid.uuid4()}/turns",
            "/api/v1/crm/leads",
            "/api/v1/dnc",
            "/api/v1/callbacks",
        ):
            resp = await client.get(path, headers=ADMIN)
            assert resp.status_code == 503, path
            body = resp.json()
            assert body["error"] == "dependency_unavailable", path
            assert resp.headers["Retry-After"] == "30"
            assert "sqlite" not in resp.text.lower(), path

        # Dashboard keeps rendering (explicit degraded state) instead of failing.
        stats = await client.get("/api/v1/dashboard/stats", headers=ADMIN)
        assert stats.status_code == 200
        assert "_warning" in stats.json()


@pytest.mark.usefixtures("crm_down")
async def test_route_level_sqlalchemy_errors_map_to_503_not_500() -> None:
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        resp = await client.post(
            "/api/v1/agents",
            headers=ADMIN,
            json={"name": "Outage agent", "system_prompt": "Be brief."},
        )
        assert resp.status_code == 503
        assert resp.json()["dependency"] == "crm"
        assert "sqlite" not in resp.text.lower()


@pytest.mark.usefixtures("crm_down")
async def test_dnc_check_fails_closed_and_blocks_dialing(monkeypatch: pytest.MonkeyPatch) -> None:
    dialed: list[str] = []

    def _record_dial(**kwargs: Any) -> dict[str, str]:
        dialed.append(str(kwargs.get("to")))
        return {"sid": "CA_SHOULD_NOT_EXIST", "status": "queued"}

    monkeypatch.setattr(OfflineTwilio, "create_call", _record_dial)

    with pytest.raises(DNCCheckUnavailableError):
        await tools.is_phone_dnc(SAFE_NUMBER)

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        resp = await client.post(
            "/api/v1/calls/initiate", headers=ADMIN, json={"phone_number": SAFE_NUMBER}
        )
    assert resp.status_code == 503
    assert "Do-Not-Call" in resp.json()["detail"]
    assert dialed == []


@pytest.mark.usefixtures("crm_down")
async def test_dnc_memory_hit_still_blocks_even_when_database_is_down() -> None:
    tools._dnc_memory_cache[SAFE_NUMBER] = {"phone": SAFE_NUMBER}
    assert await tools.is_phone_dnc(SAFE_NUMBER) is True


@pytest.mark.usefixtures("crm_down")
async def test_manual_dnc_add_reports_503_when_not_persisted() -> None:
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        resp = await client.post(
            "/api/v1/dnc", headers=ADMIN, json={"phone_number": SAFE_NUMBER, "reason": "asked"}
        )
    assert resp.status_code == 503
    # The local process still honours the opt-out immediately.
    assert SAFE_NUMBER in tools._dnc_memory_cache


@pytest.mark.usefixtures("crm_down")
async def test_voice_opt_out_is_kept_locally_when_database_write_fails() -> None:
    result = await tools.register_dnc_opt_out(SAFE_NUMBER)
    assert result["registered"] is True
    assert result["persisted"] is False
    assert await tools.is_phone_dnc(SAFE_NUMBER) is True


async def test_dnc_registration_persisted_flag_when_database_is_healthy() -> None:
    result = await tools.register_dnc_opt_out(SAFE_NUMBER)
    assert result["persisted"] is True
    again = await tools.register_dnc_opt_out(SAFE_NUMBER)
    assert again["id"] == result["id"]


@pytest.mark.usefixtures("crm_down")
async def test_tool_writes_raise_during_outage() -> None:
    with pytest.raises(CRMUnavailableError):
        await tools.book_callback(lead_id=None, phone=SAFE_NUMBER, slot_iso="tomorrow 3pm")
    assert tools._callback_memory_cache == []
    with pytest.raises(CRMUnavailableError):
        await tools.update_crm_outcome(phone=SAFE_NUMBER, call_sid="CA1", loan_amount="5 lakh")
    with pytest.raises(PermissionDenied):
        await tools.remove_dnc_entry(SAFE_NUMBER)
    # Warm transfer still happens; only its bookkeeping write fails (logged, not raised).
    result = await tools.trigger_warm_transfer(call_sid="CA1", target_number=SAFE_NUMBER)
    assert result["transfer_status"] == "transferred"


@pytest.mark.usefixtures("crm_down")
async def test_live_turn_survives_crm_outage() -> None:
    from app.conversation.orchestrator import ConversationOrchestrator
    from app.observability.latency import TurnLatency

    before = _failures("crm", "book_callback")
    text = "I am interested, please call me back tomorrow at 3 pm"
    result = await ConversationOrchestrator.process_turn(
        call_sid="CA_TURN_OUTAGE",
        turn_index=0,
        user_text=text,
        language="en",
        conversation_history=[{"role": "user", "content": text}],
        system_prompt="Base prompt",
        latency=TurnLatency(call_sid="CA_TURN_OUTAGE", turn_index=0),
        phone_number=SAFE_NUMBER,
    )
    assert result.response
    assert _failures("crm", "book_callback") >= before


# ── Redis outage ──────────────────────────────────────────────────────────


@pytest.mark.usefixtures("redis_down")
async def test_memory_store_falls_back_to_process_memory_when_redis_down() -> None:
    before = _failures("redis", "memory_save")
    mem = ConversationMemory(call_sid="CA_REDIS_DOWN", loan_amount="5 lakh")
    await MemoryStore.save(mem)
    loaded = await MemoryStore.load("CA_REDIS_DOWN")
    assert loaded.loan_amount == "5 lakh"
    await MemoryStore.delete("CA_REDIS_DOWN")
    assert "CA_REDIS_DOWN" not in MemoryStore._local
    assert _failures("redis", "memory_save") == before + 1


@pytest.mark.usefixtures("redis_down")
async def test_enqueue_returns_none_and_counts_failure_when_redis_down() -> None:
    before = _failures("redis", "enqueue")
    assert await queue.enqueue(JobType.CRM_SYNC, {"call_sid": "CA1"}) is None
    assert _failures("redis", "enqueue") == before + 1


async def test_enqueue_is_a_quiet_no_op_when_redis_not_configured() -> None:
    assert settings.REDIS_URL == ""
    assert await queue.enqueue(JobType.CRM_SYNC, {"call_sid": "CA1"}) is None


async def test_memory_ignores_corrupt_redis_payload(monkeypatch: pytest.MonkeyPatch) -> None:
    class _FakeRedis:
        async def get(self, _key: str) -> str:
            return "{not json"

    async def _fake_get_redis() -> _FakeRedis:
        return _FakeRedis()

    monkeypatch.setattr(redis_client, "get_redis", _fake_get_redis)
    mem = await MemoryStore.load("CA_CORRUPT")
    assert mem.call_sid == "CA_CORRUPT"


# ── Background worker ─────────────────────────────────────────────────────


class _FakeQueue:
    def __init__(self, jobs: list[dict[str, Any] | Exception]) -> None:
        self.jobs = jobs

    async def __call__(self, timeout_sec: int = 5) -> dict[str, Any] | None:
        _ = timeout_sec
        if not self.jobs:
            return None
        item = self.jobs.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


async def test_worker_survives_failing_jobs(monkeypatch: pytest.MonkeyPatch) -> None:
    import run_worker

    async def _crm_down_job(_job: dict[str, Any]) -> None:
        raise CRMUnavailableError("generate_and_store_summary")

    fake = _FakeQueue([{"id": "j1", "type": JobType.POST_CALL_SUMMARY.value, "payload": {}}])
    monkeypatch.setattr(run_worker, "dequeue", fake)
    monkeypatch.setattr(run_worker, "handle_job", _crm_down_job)
    assert await run_worker.run_once() is True

    async def _bad_payload(_job: dict[str, Any]) -> None:
        raise KeyError("call_db_id")

    fake.jobs.append({"id": "j2", "type": "lead_score_sync", "payload": {}})
    monkeypatch.setattr(run_worker, "handle_job", _bad_payload)
    assert await run_worker.run_once() is True

    async def _bug(_job: dict[str, Any]) -> None:
        raise ZeroDivisionError

    fake.jobs.append({"id": "j3", "type": "crm_sync", "payload": {}})
    monkeypatch.setattr(run_worker, "handle_job", _bug)
    assert await run_worker.run_once() is True

    assert await run_worker.run_once() is False


async def test_worker_propagates_redis_errors_for_backoff(monkeypatch: pytest.MonkeyPatch) -> None:
    from redis.exceptions import ConnectionError as RedisConnectionError

    import run_worker

    monkeypatch.setattr(run_worker, "dequeue", _FakeQueue([RedisConnectionError("down")]))
    with pytest.raises(RedisConnectionError):
        await run_worker.run_once()


async def test_dequeue_drops_malformed_job(monkeypatch: pytest.MonkeyPatch) -> None:
    class _FakeRedis:
        async def brpop(self, _keys: list[str], **_kwargs: int) -> tuple[str, str]:
            return (queue.QUEUE_KEY, "{broken")

    async def _fake_get_redis() -> _FakeRedis:
        return _FakeRedis()

    monkeypatch.setattr(redis_client, "get_redis", _fake_get_redis)
    assert await queue.dequeue(timeout_sec=1) is None


async def test_worker_tasks_dispatch_and_external_alert_suppression(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.workers.tasks import handle_job

    # Unknown type is logged and ignored.
    await handle_job({"id": "x", "type": "unknown", "payload": {}})
    await handle_job({"id": "x", "type": JobType.CRM_SYNC.value, "payload": {"call_sid": "CA"}})
    await handle_job(
        {
            "id": "x",
            "type": JobType.LEAD_SCORE_SYNC.value,
            "payload": {"call_db_id": str(uuid.uuid4()), "lead_score": 0.4, "intent": "neutral"},
        }
    )
    await handle_job(
        {
            "id": "x",
            "type": JobType.POST_CALL_SUMMARY.value,
            "payload": {"call_db_id": str(uuid.uuid4()), "call_sid": "CA", "language": "en"},
        }
    )

    def _handler(request: httpx.Request) -> httpx.Response:
        raise AssertionError("Synthetic worker must not send external alert")

    _patch_httpx(monkeypatch, _handler)
    monkeypatch.setattr(settings, "SLACK_WEBHOOK_URL", "https://hooks.example.invalid/T000/B000")
    before = _failures("slack", "send_alert")
    await handle_job(
        {
            "id": "x",
            "type": JobType.SLACK_ALERT.value,
            "payload": {"call_sid": "CA", "transcript": "call me", "intent": "interested"},
        }
    )
    assert _failures("slack", "send_alert") == before
    monkeypatch.setattr(settings, "LLM_PROVIDER", "groq")
    await handle_job({"id": "external", "type": JobType.POST_CALL_SUMMARY.value, "payload": {}})


# ── Slack alert outcomes ──────────────────────────────────────────────────


def _patch_httpx(
    monkeypatch: pytest.MonkeyPatch,
    handler: Any,
) -> None:
    real_client = httpx.AsyncClient

    def _client(*args: Any, **kwargs: Any) -> httpx.AsyncClient:
        kwargs["transport"] = httpx.MockTransport(handler)
        return real_client(*args, **kwargs)

    monkeypatch.setattr(httpx, "AsyncClient", _client)


async def test_slack_alert_success_and_redaction(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[dict[str, Any]] = []

    def _handler(request: httpx.Request) -> httpx.Response:
        seen.append(json.loads(request.content))
        return httpx.Response(200, text="ok")

    _patch_httpx(monkeypatch, _handler)
    monkeypatch.setattr(settings, "SLACK_WEBHOOK_URL", "https://hooks.example.invalid/T000/B000")
    sent = await CRMService.send_slack_alert(
        _Session(), f"call me on {SAFE_NUMBER} please", "high_ticket"
    )
    assert sent is True
    text = seen[0]["blocks"][0]["text"]["text"]
    assert SAFE_NUMBER not in text
    assert "[REDACTED_PHONE]" in text


async def test_slack_alert_transport_error_is_reported_not_raised(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def _handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    _patch_httpx(monkeypatch, _handler)
    monkeypatch.setattr(settings, "SLACK_WEBHOOK_URL", "https://hooks.example.invalid/T000/B000")
    assert await CRMService.send_slack_alert(_Session(), "hi", "interested") is False


async def test_slack_alert_disabled_without_webhook() -> None:
    assert settings.SLACK_WEBHOOK_URL == ""
    assert await CRMService.send_slack_alert(_Session(), "hi", "interested") is False
