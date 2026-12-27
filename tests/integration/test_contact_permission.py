"""Actual REST + SQLite tests for affirmative scoped permission (synthetic verifier only)."""

from __future__ import annotations

import asyncio
import secrets
import sqlite3
import time
import uuid
from pathlib import Path
from typing import Any

import httpx
import jwt
import pytest
from sqlalchemy import select, text
from tests.consent_fixture import approve, auth, receipt

from app.conversation.contact_permission import begin_signed_contact, end_signed_contact
from app.conversation.contact_review import hold_for_review, review_queue
from app.conversation.tools import clear_tool_caches, register_dnc_opt_out
from app.core.config import settings
from app.core.security import Role
from app.db import session
from app.models.call import ContactPermission, ContactSessionClosure
from app.services.defaults import DEFAULT_AGENT_ID
from app.services.providers_offline import OfflineTwilio
from main import app

PHONE = "+12025550159"
OTHER = "+12025550160"
PATH = "/api/v1/contact-permissions"
DIAL = "/api/v1/calls/initiate"


def client() -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")


async def dial(
    http: httpx.AsyncClient, permit: str | None = None, phone: str = PHONE, **overrides: Any
) -> httpx.Response:
    data = {"phone_number": phone, **overrides}
    if permit is not None:
        data["permission_id"] = permit
    return await http.post(DIAL, headers=auth(Role.OPERATOR, "dialer"), json=data)


async def state(http: httpx.AsyncClient, phone: str = PHONE) -> dict[str, Any]:
    result = await http.post(
        PATH + "/status", headers=auth(Role.ADMIN), json={"phone_number": phone}
    )
    assert result.status_code == 200
    assert phone not in result.text
    return dict(result.json())


async def test_default_deny_no_verifier_or_database(monkeypatch: pytest.MonkeyPatch) -> None:
    async with client() as http:
        assert (await dial(http)).status_code == 503
        monkeypatch.setattr(settings, "CONTACT_VERIFIER_KEY", secrets.token_urlsafe(48))
        assert (await dial(http)).status_code == 409
        monkeypatch.setattr(session, "AsyncSessionLocal", None)
        denied = await dial(http, str(uuid.uuid4()))
        assert denied.status_code == 503 and "call_sid" not in denied.text


@pytest.mark.parametrize(
    "overrides",
    [
        {"affirmative": False},
        {"affirmative": 1},
        {"deployment": "foreign"},
        {"purpose": "marketing"},
        {"channel": "sms"},
        {"agent_id": "not-an-agent"},
        {"phone": "2025550159"},
        {"iss": "operator"},
        {"aud": "voice-contact-session"},
        {"jti": "invalid"},
        {"review_of": "grant:forged"},
        {"unknown": "claim"},
    ],
)
async def test_verifier_rejects_wrong_claims(verifier_key: str, overrides: dict[str, Any]) -> None:
    async with client() as http:
        response = await http.post(
            PATH,
            headers=auth(Role.ADMIN),
            json={"receipt": receipt(verifier_key, PHONE, **overrides)},
        )
        assert response.status_code in (409, 422)
        assert PHONE not in response.text and "permission_id" not in response.text


async def test_verifier_origin_and_actor_separation(verifier_key: str) -> None:
    signed = receipt(verifier_key, PHONE)
    async with client() as http:
        for role in (Role.VIEWER, Role.OPERATOR):
            assert (
                await http.post(PATH, headers=auth(role), json={"receipt": signed})
            ).status_code == 403
        assert (
            await http.post(
                PATH, headers=auth(Role.ADMIN, deployment="foreign"), json={"receipt": signed}
            )
        ).status_code == 403
        key = "-".join(["voice", "dev", "key", "local"])
        assert (
            await http.post(PATH, headers={"X-API-Key": key}, json={"receipt": signed})
        ).status_code == 403
        fake = receipt(secrets.token_urlsafe(48), PHONE)
        assert (
            await http.post(PATH, headers=auth(Role.ADMIN), json={"receipt": fake})
        ).status_code == 422
        now = int(time.time())
        for invalid in (
            receipt(verifier_key, PHONE, iat=now - 120, exp=now - 1),
            receipt(verifier_key, PHONE, iat=now + 100, exp=now + 200),
            receipt(verifier_key, PHONE, exp=now + 86401),
        ):
            assert (
                await http.post(PATH, headers=auth(Role.ADMIN), json={"receipt": invalid})
            ).status_code == 422
        good = await http.post(PATH, headers=auth(Role.ADMIN), json={"receipt": signed})
        assert good.status_code == 201 and PHONE not in good.text and signed not in good.text
        replay = await http.post(PATH, headers=auth(Role.ADMIN), json={"receipt": signed})
        assert replay.status_code == 409


async def test_scope_consumption_and_reconsent(verifier_key: str) -> None:
    async with client() as http:
        permit = await approve(http, verifier_key, PHONE)
        assert (await dial(http, permit, OTHER)).status_code == 409
        assert (await dial(http, permit, agent_id=str(uuid.uuid4()))).status_code == 409
        assert (await dial(http, permit, purpose="marketing")).status_code == 422
        result = await dial(http, permit)
        assert result.status_code == 200 and result.json()["mode"] == "offline"
        assert result.json()["call_sid"] == "CA" + uuid.UUID(permit).hex
        assert (await dial(http, permit)).status_code == 409
        audit = await http.get(PATH + "/" + permit, headers=auth(Role.ADMIN))
        assert audit.status_code == 200 and PHONE not in audit.text
        info = audit.json()
        assert info["approved_by"] == "named-approver" and info["consumed_by"] == "dialer"
        assert info["call_sid"] == result.json()["call_sid"] and info["purpose"] == "loan_followup"
        assert (await http.get(PATH + "/" + permit, headers=auth(Role.OPERATOR))).status_code == 403
        marker = await state(http)
        assert marker["last_contact_ref"] == "grant:" + permit
        # Neither an otherwise valid new receipt without the exact previous marker,
        # nor a stale receipt that predates the attempt can authorize redial.
        for claims in (
            {},
            {"review_of": marker["last_contact_ref"], "iat": marker["last_contact_at"]},
        ):
            denied = await http.post(
                PATH,
                headers=auth(Role.ADMIN),
                json={"receipt": receipt(verifier_key, PHONE, **claims)},
            )
            assert denied.status_code == 409
        await asyncio.sleep(1.05)
        next_permit = await approve(http, verifier_key, PHONE, review_of=marker["last_contact_ref"])
        assert (await dial(http, next_permit)).status_code == 200


async def test_race_two_permits_only_one_consumed(
    verifier_key: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    actual = OfflineTwilio.create_call
    issued: list[str] = []

    def record(**kwargs: Any) -> dict[str, str]:
        issued.append(str(kwargs["call_sid"]))
        return actual(**kwargs)

    monkeypatch.setattr(OfflineTwilio, "create_call", record)
    async with client() as http:
        grant1 = await approve(http, verifier_key, PHONE)
        grant2 = await approve(http, verifier_key, PHONE)
        replies = await asyncio.gather(*(dial(http, g) for g in (grant1, grant2, grant1, grant2)))
        assert sorted(r.status_code for r in replies) == [200, 409, 409, 409]
        assert len(issued) == 1
        assert session.AsyncSessionLocal is not None
        async with session.AsyncSessionLocal() as db:
            rows = list((await db.scalars(select(ContactPermission))).all())
            assert sum(g.consumed_at is not None for g in rows) == 1
            assert next(g.call_sid for g in rows if g.consumed_at is not None) == issued[0]


async def test_permission_revoked_or_verifier_rotated(
    verifier_key: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with client() as http:
        grant1 = await approve(http, verifier_key, PHONE)
        endpoint = PATH + "/" + grant1 + "/revoke"
        data = {"evidence_ref": "withdrawn-at-external-verifier"}
        assert (
            await http.post(endpoint, headers=auth(Role.OPERATOR), json=data)
        ).status_code == 403
        assert (await http.post(endpoint, headers=auth(Role.ADMIN), json=data)).status_code == 200
        assert (await http.post(endpoint, headers=auth(Role.ADMIN), json=data)).status_code == 404
        assert (await dial(http, grant1)).status_code == 409
        g = (await http.get(PATH + "/" + grant1, headers=auth(Role.ADMIN))).json()
        assert (
            g["revoked_by"] == "admin" and g["revoked_at"] is not None and g["consumed_at"] is None
        )
        grant2 = await approve(http, verifier_key, PHONE)
        monkeypatch.setattr(settings, "CONTACT_VERIFIER_KEY", secrets.token_urlsafe(48))
        assert (await dial(http, grant2)).status_code == 409


async def test_concurrent_revoke_and_consume_linearized(verifier_key: str) -> None:
    async with client() as http:
        permit = await approve(http, verifier_key, PHONE)
        revoke = http.post(
            PATH + "/" + permit + "/revoke", headers=auth(Role.ADMIN), json={"evidence_ref": "race"}
        )
        r1, r2 = await asyncio.gather(revoke, dial(http, permit))
        assert r1.status_code == 200
        assert r2.status_code in (200, 409)
        audit = (await http.get(PATH + "/" + permit, headers=auth(Role.ADMIN))).json()
        assert audit["revoked_at"] is not None
        assert (audit["consumed_at"] is not None) == (r2.status_code == 200)
        assert (await dial(http, permit)).status_code == 409


async def test_permanent_dnc_and_review_invalidate_old_receipts(verifier_key: str) -> None:
    async with client() as http:
        permit = await approve(http, verifier_key, PHONE)
        assert await hold_for_review(PHONE, "CA-review", 2)
        assert (await dial(http, permit)).status_code == 409
        reviews = await review_queue(10)
        key = str(reviews[0]["review_id"])
        marker = await state(http)
        assert marker["last_contact_ref"] == "review:" + key
        assert (
            await http.post(
                "/api/v1/contact-reviews/" + key + "/release",
                headers=auth(Role.ADMIN),
                json={"evidence_ref": "manual-review"},
            )
        ).status_code == 200
        # Releasing the review does not restore an older grant or create consent.
        assert (await dial(http, permit)).status_code == 409
        assert not (await state(http))["pending_review"]
        await asyncio.sleep(1.05)
        grant = await approve(http, verifier_key, PHONE, review_of=marker["last_contact_ref"])
        assert (await register_dnc_opt_out(PHONE))["persisted"] is True
        assert (await dial(http, grant)).status_code == 409
        delete = await http.delete("/api/v1/dnc/" + PHONE, headers=auth(Role.ADMIN))
        assert delete.status_code == 409
        assert (await state(http))["permanent_dnc"]
        assert (
            await http.post(
                PATH,
                headers=auth(Role.ADMIN),
                json={
                    "receipt": receipt(verifier_key, PHONE, review_of=marker["last_contact_ref"])
                },
            )
        ).status_code == 409


async def test_active_media_crash_remains_denied_and_backup_recovers(
    verifier_key: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with client() as http:
        permit = await approve(http, verifier_key, PHONE)
        assert (await dial(http, permit)).status_code == 200
        assert await begin_signed_contact(OTHER, "CA-synthetic-active")
        state_before = await state(http, OTHER)
        assert state_before["active_session"]
        assert (await register_dnc_opt_out("+12025550161"))["persisted"] is True
        source = Path(settings.DATABASE_URL.removeprefix("sqlite+aiosqlite:///"))
        await session.close_db()
        backup = tmp_path / "restore.sqlite"
        with sqlite3.connect(source) as src, sqlite3.connect(backup) as target:
            src.backup(target)
        monkeypatch.setattr(settings, "DATABASE_URL", "sqlite+aiosqlite:///" + str(backup))
        clear_tool_caches()
        await session.init_db(settings.DATABASE_URL)
        assert (await dial(http, permit)).status_code == 409
        assert await state(http, OTHER) == state_before
        assert (await state(http, "+12025550161"))["permanent_dnc"]
        assert (
            await http.post(
                PATH,
                headers=auth(Role.ADMIN),
                json={
                    "receipt": receipt(
                        verifier_key, OTHER, review_of=state_before["last_contact_ref"]
                    )
                },
            )
        ).status_code == 409
        assert not await end_signed_contact(OTHER, "CA-wrong-owner")
        # Inspect the owning call marker; neither a bare admin assertion nor a
        # contact-permission receipt can reconcile a crashed session.
        closure_endpoint = PATH + "/reconcile-session"
        bogus = await http.post(
            closure_endpoint,
            headers=auth(Role.ADMIN),
            json={"receipt": receipt(verifier_key, OTHER)},
        )
        assert bogus.status_code == 422
        await asyncio.sleep(1.05)
        now = int(time.time())
        closure_id = str(uuid.uuid4())
        claims = {
            "iss": "voice-contact-verifier",
            "aud": "voice-contact-session-closure",
            "deployment": "default",
            "phone": OTHER,
            "call_sid": "CA-synthetic-active",
            "closure_verified": True,
            "evidence_ref": "synthetic-process-recovery",
            "jti": closure_id,
            "iat": now,
            "exp": now + 120,
        }
        signed = jwt.encode(claims, verifier_key, algorithm="HS256")
        assert (
            await http.post(closure_endpoint, headers=auth(Role.OPERATOR), json={"receipt": signed})
        ).status_code == 403
        wrong = jwt.encode(
            {**claims, "call_sid": "CA-wrong-owner"}, verifier_key, algorithm="HS256"
        )
        assert (
            await http.post(closure_endpoint, headers=auth(Role.ADMIN), json={"receipt": wrong})
        ).status_code == 409
        closed = await http.post(
            closure_endpoint, headers=auth(Role.ADMIN), json={"receipt": signed}
        )
        assert closed.status_code == 200 and closed.json()["reconciled"] is True
        assert (
            await http.post(closure_endpoint, headers=auth(Role.ADMIN), json={"receipt": signed})
        ).status_code == 409
        after = await state(http, OTHER)
        assert not after["active_session"] and after["last_contact_ref"] == "closure:" + closure_id
        assert (await dial(http, phone=OTHER)).status_code == 409
        assert not await end_signed_contact(OTHER, "CA-synthetic-active")
        assert session.AsyncSessionLocal is not None
        async with session.AsyncSessionLocal() as db:
            evidence = await db.get(ContactSessionClosure, uuid.UUID(closure_id))
            assert evidence is not None and evidence.reconciled_by == "admin"
        await asyncio.sleep(1.05)
        fresh = await approve(http, verifier_key, OTHER, review_of=after["last_contact_ref"])
        assert (await dial(http, fresh, OTHER)).status_code == 200


async def test_approval_default_agent_exact_and_pending_contact_state(verifier_key: str) -> None:
    assert DEFAULT_AGENT_ID
    async with client() as http:
        grant = await approve(http, verifier_key, PHONE)
        assert await begin_signed_contact(PHONE, "CA-new-signed-session")
        assert (await dial(http, grant)).status_code == 409
        assert not await begin_signed_contact(PHONE, "CA-second-signed-session")
        assert await end_signed_contact(PHONE, "CA-new-signed-session")
        assert (await dial(http, grant)).status_code == 409
        ref = (await state(http))["last_contact_ref"]
        assert ref == "call:CA-new-signed-session"


async def test_approved_permission_expires_and_missing_verifier_disables_it(
    verifier_key: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with client() as http:
        now = int(time.time())
        permit = await approve(http, verifier_key, PHONE, exp=now + 2)
        await asyncio.sleep(2.05)
        assert (await dial(http, permit)).status_code == 409
        permit2 = await approve(http, verifier_key, PHONE)
        monkeypatch.setattr(settings, "CONTACT_VERIFIER_KEY", "")
        assert (await dial(http, permit2)).status_code == 503
        ready = await http.get("/readyz")
        checks = ready.json()["checks"]
        assert not checks["contact_permission_ready"] and not checks["live_telephony_enabled"]


async def test_live_signed_webhook_is_disabled(
    verifier_key: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    from twilio.request_validator import RequestValidator

    monkeypatch.setattr(settings, "TWILIO_MODE", "live")
    monkeypatch.setattr(settings, "TWILIO_AUTH_TOKEN", "test-only-webhook-auth")
    path = "/api/v1/ws/twilio/twiml"
    payload = {"CallSid": "CA-noservice", "To": PHONE}
    signature = RequestValidator(settings.TWILIO_AUTH_TOKEN).compute_signature(
        "http://test" + path, payload
    )
    async with client() as http:
        response = await http.post(path, data=payload, headers={"X-Twilio-Signature": signature})
        assert response.status_code == 503 and "disabled" in response.text
        assert "Stream" not in response.text


async def test_restoring_pre_attempt_backup_requires_rotated_verifier(
    verifier_key: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Restore drill: no stale permission may survive coordinated verifier rotation."""
    async with client() as http:
        permit = await approve(http, verifier_key, PHONE)
        source = Path(settings.DATABASE_URL.removeprefix("sqlite+aiosqlite:///"))
        stale = tmp_path / "pre-attempt.sqlite"
        with sqlite3.connect(source) as src, sqlite3.connect(stale) as dst:
            src.backup(dst)
        assert (await dial(http, permit)).status_code == 200
        # Restore into an isolated DB with the verifier removed/rotated first.
        # A raw stale restore under the same key is NOT safe.
        monkeypatch.setattr(settings, "CONTACT_VERIFIER_KEY", "")
        await session.close_db()
        monkeypatch.setattr(settings, "DATABASE_URL", "sqlite+aiosqlite:///" + str(stale))
        await session.init_db(settings.DATABASE_URL)
        assert (await dial(http, permit)).status_code == 503
        monkeypatch.setattr(settings, "CONTACT_VERIFIER_KEY", secrets.token_urlsafe(48))
        assert (await dial(http, permit)).status_code == 409


async def test_reused_service_key_disables_verifier_and_foreign_cannot_manage_dnc(
    verifier_key: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with client() as http:
        monkeypatch.setattr(settings, "API_KEYS", "operator:" + verifier_key)
        assert (
            await http.post(
                PATH, headers=auth(Role.ADMIN), json={"receipt": receipt(verifier_key, PHONE)}
            )
        ).status_code == 503
        foreign = auth(Role.ADMIN, deployment="foreign")
        assert (
            await http.post(DIAL, headers=foreign, json={"phone_number": PHONE})
        ).status_code == 403
        assert (
            await http.post("/api/v1/dnc", headers=foreign, json={"phone_number": PHONE})
        ).status_code == 403
        assert (await http.get("/api/v1/dnc", headers=foreign)).status_code == 403
        assert (await http.get("/api/v1/contact-reviews", headers=foreign)).status_code == 403


async def test_nonloopback_synthetic_webhook_denied_even_with_valid_signature(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from twilio.request_validator import RequestValidator

    monkeypatch.setattr(settings, "TWILIO_AUTH_TOKEN", "test-only-webhook-auth")
    path = "/api/v1/ws/twilio/twiml"
    payload = {"CallSid": "CA-not-local", "To": PHONE}
    signature = RequestValidator(settings.TWILIO_AUTH_TOKEN).compute_signature(
        "http://test" + path, payload
    )
    transport = httpx.ASGITransport(app=app, client=("203.0.113.40", 9000))
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as http:
        response = await http.post(path, data=payload, headers={"X-Twilio-Signature": signature})
        assert response.status_code == 403 and "loopback" in response.text
        assert "Stream" not in response.text


async def test_simulator_rejects_configured_external_speech_provider(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "STT_PROVIDER", "groq")
    async with client() as http:
        response = await http.post(
            "/api/v1/simulator/run",
            headers=auth(Role.OPERATOR),
            json={"calls": 1, "concurrency": 1},
        )
        assert response.status_code == 503
        health = (await http.get("/health")).json()
        assert not health["synthetic_media_enabled"] and not health["live_telephony_enabled"]


async def test_durable_consume_failure_rolls_back_before_adapter(
    verifier_key: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A real database trigger aborts commit; no offline action can escape the transaction."""
    original = OfflineTwilio.create_call
    observed: list[str] = []

    def record(**kwargs: Any) -> dict[str, str]:
        observed.append(str(kwargs["call_sid"]))
        return original(**kwargs)

    monkeypatch.setattr(OfflineTwilio, "create_call", record)
    async with client() as http:
        permit = await approve(http, verifier_key, PHONE)
        before = await state(http)
        assert session.AsyncSessionLocal is not None
        async with session.AsyncSessionLocal() as db:
            await db.execute(
                text(
                    "CREATE TRIGGER synthetic_consume_abort BEFORE UPDATE OF consumed_at "
                    "ON contact_permissions WHEN NEW.consumed_at IS NOT NULL "
                    "BEGIN SELECT RAISE(ABORT, 'synthetic transaction failure'); END"
                )
            )
            await db.commit()
        failed = await dial(http, permit)
        assert failed.status_code == 503 and "call_sid" not in failed.text
        assert "synthetic transaction failure" not in failed.text and observed == []
        assert (await state(http)) == before
        audit = (await http.get(PATH + "/" + permit, headers=auth(Role.ADMIN))).json()
        assert audit["consumed_at"] is None and audit["call_sid"] is None
        async with session.AsyncSessionLocal() as db:
            await db.execute(text("DROP TRIGGER synthetic_consume_abort"))
            await db.commit()
        success = await dial(http, permit)
        assert success.status_code == 200 and observed == [success.json()["call_sid"]]


async def test_failed_grant_insert_rolls_back_contact_lock(
    verifier_key: str,
) -> None:
    from app.models.call import ContactState

    signed = receipt(verifier_key, PHONE)
    assert session.AsyncSessionLocal is not None
    async with session.AsyncSessionLocal() as db:
        await db.execute(
            text(
                "CREATE TRIGGER synthetic_grant_abort BEFORE INSERT ON contact_permissions "
                "BEGIN SELECT RAISE(ABORT, 'synthetic grant insert failure'); END"
            )
        )
        await db.commit()
    async with client() as http:
        failure = await http.post(PATH, headers=auth(Role.ADMIN), json={"receipt": signed})
        assert failure.status_code == 503 and signed not in failure.text
        assert PHONE not in failure.text and "permission_id" not in failure.text
        async with session.AsyncSessionLocal() as db:
            assert await db.get(ContactState, PHONE) is None
            assert not (await db.scalars(select(ContactPermission))).all()
            await db.execute(text("DROP TRIGGER synthetic_grant_abort"))
            await db.commit()
        accepted = await http.post(PATH, headers=auth(Role.ADMIN), json={"receipt": signed})
        assert accepted.status_code == 201


async def test_exact_active_agent_scope_and_deactivation(verifier_key: str) -> None:
    async with client() as http:
        created = await http.post(
            "/api/v1/agents",
            headers=auth(Role.ADMIN),
            json={"name": "Synthetic scoped agent", "system_prompt": "Only use simulated data."},
        )
        assert created.status_code == 201
        agent = created.json()["id"]
        permitted = await approve(http, verifier_key, PHONE, agent_id=agent)
        assert (await dial(http, permitted)).status_code == 409  # default differs
        assert (await dial(http, permitted, agent_id=agent)).status_code == 200
        second = await approve(http, verifier_key, OTHER, agent_id=agent)
        disabled = await http.delete("/api/v1/agents/" + agent, headers=auth(Role.ADMIN))
        assert disabled.status_code == 200
        assert (await dial(http, second, OTHER, agent_id=agent)).status_code == 409
        # A signed claim for a disabled scope is not sufficient even at approval.
        stale = await http.post(
            PATH,
            headers=auth(Role.ADMIN),
            json={"receipt": receipt(verifier_key, OTHER, agent_id=agent)},
        )
        assert stale.status_code == 409


async def test_grant_status_and_recovery_fail_closed_when_store_unavailable(
    verifier_key: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with client() as http:
        grant = await approve(http, verifier_key, PHONE)
        key = "-".join(["voice", "dev", "key", "local"])
        assert (
            await http.post(
                PATH + "/" + grant + "/revoke",
                headers={"X-API-Key": key},
                json={"evidence_ref": "manual"},
            )
        ).status_code == 403
        assert (
            await http.get(PATH + "/" + str(uuid.uuid4()), headers=auth(Role.ADMIN))
        ).status_code == 404
        monkeypatch.setattr(session, "AsyncSessionLocal", None)
        for destination, payload in (
            (PATH + "/status", {"phone_number": PHONE}),
            (PATH + "/" + grant + "/revoke", {"evidence_ref": "outage"}),
            (PATH, {"receipt": receipt(verifier_key, OTHER)}),
        ):
            unavailable = await http.post(destination, headers=auth(Role.ADMIN), json=payload)
            assert unavailable.status_code == 503 and PHONE not in unavailable.text
        unavailable = await http.get(PATH + "/" + grant, headers=auth(Role.ADMIN))
        assert unavailable.status_code == 503 and grant not in unavailable.text
