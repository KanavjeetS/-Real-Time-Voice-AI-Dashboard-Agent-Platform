"""Integration tests for FastAPI REST endpoints, RBAC, Twilio HMAC, DNC, and recordings."""

from __future__ import annotations

import uuid

import httpx
import pytest
from httpx import ASGITransport, AsyncClient
from tests.consent_fixture import approve
from twilio.request_validator import RequestValidator

from app.core.config import settings
from app.core.reliability import llm_circuit_breaker
from app.core.security import user_call_rate_limiter
from app.db import session as db_session
from app.models.call import Call
from main import app


async def _login(client: AsyncClient, username: str) -> str:
    resp = await client.post(
        "/api/v1/auth/login",
        json={"username": username, "password": "-".join([username, "local", "demo"])},
    )
    assert resp.status_code == 200
    return str(resp.json()["access_token"])


async def test_health_readyz_metrics_and_request_id() -> None:
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        r_health = await client.get("/health", headers={"X-Request-ID": "req-123"})
        assert r_health.status_code == 200
        assert r_health.headers["X-Request-ID"] == "req-123"
        assert r_health.json()["db_connected"] is True

        r_hz = await client.get("/healthz")
        assert r_hz.status_code == 200
        assert r_hz.json() == {"status": "ok"}

        r_rz = await client.get("/readyz")
        assert r_rz.status_code == 200
        assert r_rz.json()["status"] == "ready"

        # Trip circuit breaker -> /readyz must return 503
        for _ in range(5):
            llm_circuit_breaker.record_failure()
        r_rz_down = await client.get("/readyz")
        assert r_rz_down.status_code == 503
        llm_circuit_breaker.reset()

        r_metrics = await client.get("/metrics")
        assert r_metrics.status_code == 200
        assert "vahanai_turn_total_latency_seconds" in r_metrics.text


async def test_auth_rbac_matrix_and_api_key(verifier_key: str) -> None:
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        # Unauthenticated requests rejected
        assert (await client.get("/api/v1/calls")).status_code == 401
        assert (
            await client.post("/api/v1/calls/initiate", json={"phone_number": "9000000000"})
        ).status_code == 401

        viewer_tok = await _login(client, "viewer")
        operator_tok = await _login(client, "operator")
        admin_tok = await _login(client, "admin")

        # Verify /auth/me
        me = await client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {viewer_tok}"})
        assert me.status_code == 200
        assert me.json()["role"] == "viewer"

        # Viewer can read, cannot dial or create agents
        assert (
            await client.get("/api/v1/calls", headers={"Authorization": f"Bearer {viewer_tok}"})
        ).status_code == 200
        assert (
            await client.post(
                "/api/v1/calls/initiate",
                headers={"Authorization": f"Bearer {viewer_tok}"},
                json={"phone_number": "9000000000"},
            )
        ).status_code == 403

        # Operator can dial only with a separate verified one-shot permission.
        permission_id = await approve(client, verifier_key, "+919000000000")
        dial_resp = await client.post(
            "/api/v1/calls/initiate",
            headers={"Authorization": f"Bearer {operator_tok}"},
            json={"phone_number": "9000000000", "permission_id": permission_id},
        )
        assert dial_resp.status_code == 200
        call_sid = dial_resp.json()["call_sid"]
        assert call_sid.startswith("CA")

        assert (
            await client.post(
                "/api/v1/agents",
                headers={"Authorization": f"Bearer {operator_tok}"},
                json={"name": "Tenant Agent", "system_prompt": "Be polite."},
            )
        ).status_code == 403

        # Admin can create, update, and deactivate multi-tenant agent
        create_resp = await client.post(
            "/api/v1/agents",
            headers={"Authorization": f"Bearer {admin_tok}"},
            json={
                "tenant_id": "nbfc-alpha",
                "name": "Alpha Sales Priya",
                "system_prompt": "You are Priya for NBFC Alpha.",
                "escalation_number": "+919000000088",
                "phone_number": "+919000000077",
                "api_key": "tenant-alpha-key-1234",
            },
        )
        assert create_resp.status_code == 201
        agent_id = create_resp.json()["id"]
        assert create_resp.json()["tenant_id"] == "nbfc-alpha"
        assert create_resp.json()["has_api_key"] is True

        patch_resp = await client.patch(
            f"/api/v1/agents/{agent_id}",
            headers={"Authorization": f"Bearer {admin_tok}"},
            json={"escalation_number": "+919000000099"},
        )
        assert patch_resp.status_code == 200
        assert patch_resp.json()["escalation_number"] == "+919000000099"

        del_resp = await client.delete(
            f"/api/v1/agents/{agent_id}",
            headers={"Authorization": f"Bearer {admin_tok}"},
        )
        assert del_resp.status_code == 200
        assert del_resp.json()["is_active"] is False

        # Service X-API-Key header works for non-prod dev key
        dev_key = "-".join(["voice", "dev", "key", "local"])
        api_key_me = await client.get("/api/v1/auth/me", headers={"X-API-Key": dev_key})
        assert api_key_me.status_code == 200
        assert api_key_me.json()["auth_method"] == "api_key"


async def test_dnc_pre_dial_block_callbacks_and_warm_transfer(verifier_key: str) -> None:
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        op_tok = await _login(client, "operator")
        headers = {"Authorization": f"Bearer {op_tok}"}

        # Add number to DNC -> dialing returns 409 Conflict
        dnc_add = await client.post(
            "/api/v1/dnc",
            headers=headers,
            json={"phone_number": "+919000000123", "reason": "customer_requested"},
        )
        assert dnc_add.status_code == 201

        dial_blocked = await client.post(
            "/api/v1/calls/initiate",
            headers=headers,
            json={"phone_number": "+919000000123"},
        )
        assert dial_blocked.status_code == 409

        # A permanent opt-out cannot be unenrolled through this API.
        dnc_del = await client.delete("/api/v1/dnc/+919000000123", headers=headers)
        assert dnc_del.status_code == 409
        # A separate synthetic target with affirmative, scoped permission remains usable.
        permission_id = await approve(client, verifier_key, "+12025550121")

        dial_ok = await client.post(
            "/api/v1/calls/initiate",
            headers=headers,
            json={"phone_number": "+12025550121", "permission_id": permission_id},
        )
        assert dial_ok.status_code == 200
        call_sid = dial_ok.json()["call_sid"]

        # Book callback + trigger warm transfer
        cb = await client.post(
            f"/api/v1/calls/{call_sid}/callbacks",
            headers=headers,
            json={
                "slot_iso": "2026-11-30T15:00:00+05:30",
                "phone_number": "+919000000123",
                "notes": "Confirmed 5 lakh home loan",
            },
        )
        assert cb.status_code == 201

        cbs = await client.get("/api/v1/callbacks", headers=headers)
        assert cbs.status_code == 200
        assert len(cbs.json()["callbacks"]) >= 1

        xfer = await client.post(
            f"/api/v1/calls/{call_sid}/transfer",
            headers=headers,
            json={"target_number": "+919000000055"},
        )
        assert xfer.status_code == 200
        assert xfer.json()["transfer_status"] == "transferred"


async def test_twilio_hmac_xml_escape_and_signed_recordings(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    auth_tok = "-".join(["twilio", "webhook", "token", "01"])
    monkeypatch.setattr(settings, "TWILIO_AUTH_TOKEN", auth_tok)
    monkeypatch.setattr(settings, "TWILIO_VALIDATE_SIGNATURE", True)
    validator = RequestValidator(auth_tok)

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        # Missing signature -> 403
        r_bad = await client.post("/api/v1/ws/twilio/twiml", data={"CallSid": "CA101"})
        assert r_bad.status_code == 403

        # Valid signature + malicious agentId -> 422
        bad_agent = 'abc" /><Say>pwn</Say>'
        url_bad_agent = str(
            httpx.URL("http://testserver/api/v1/ws/twilio/twiml", params={"agentId": bad_agent})
        )
        sig_bad_agent = validator.compute_signature(url_bad_agent, {"CallSid": "CA101"})
        r_inj = await client.post(
            "/api/v1/ws/twilio/twiml",
            params={"agentId": bad_agent},
            data={"CallSid": "CA101"},
            headers={"X-Twilio-Signature": sig_bad_agent},
        )
        assert r_inj.status_code == 422

        # Signed custom start parameter, never an access token in the URL.
        good_agent = "00000000-0000-0000-0000-000000000001"
        url_good = f"http://testserver/api/v1/ws/twilio/twiml?agentId={good_agent}"
        sig_good = validator.compute_signature(url_good, {"CallSid": "CA101"})
        r_ok = await client.post(
            "/api/v1/ws/twilio/twiml",
            params={"agentId": good_agent},
            data={"CallSid": "CA101"},
            headers={"X-Twilio-Signature": sig_good},
        )
        assert r_ok.status_code == 200
        from xml.etree import ElementTree as ET

        from app.core.security import verify_stream_token

        stream = ET.fromstring(r_ok.text).find("./Connect/Stream")  # noqa: S314 - local fixture
        assert stream is not None
        ws_url = stream.attrib["url"]
        assert ws_url.startswith("wss://") and ws_url.endswith("/api/v1/ws/twilio")
        assert "?" not in ws_url
        params = {p.attrib["name"]: p.attrib["value"] for p in stream.findall("Parameter")}
        assert len("streamToken") + len(params["streamToken"]) < 500
        signed = verify_stream_token(params["streamToken"])
        assert signed is not None and signed["call_sid"] == "CA101"
        assert signed["agent_id"] == good_agent
        assert good_agent in r_ok.text

        # Seed a Call with internal recording URL -> verify /calls returns signed URL only
        assert db_session.AsyncSessionLocal is not None
        async with db_session.AsyncSessionLocal() as db:
            call_row = Call(
                id=uuid.uuid4(),
                call_sid="CA_REC_01",
                phone_number="+919000000333",
                status="completed",
                recording_url="offline://CA_REC_01.wav",
            )
            db.add(call_row)
            await db.commit()
            call_id = str(call_row.id)

        viewer_tok = await _login(client, "viewer")
        calls_resp = await client.get(
            "/api/v1/calls",
            headers={"Authorization": f"Bearer {viewer_tok}"},
        )
        assert calls_resp.status_code == 200
        rec_item = next(c for c in calls_resp.json()["calls"] if c["id"] == call_id)
        signed_url = rec_item["recording_url"]
        assert signed_url.startswith(f"/api/v1/recordings/{call_id}?expires=")
        assert "offline://" not in signed_url

        # Signed playback URL succeeds, tampered fails with 403
        play_ok = await client.get(signed_url)
        assert play_ok.status_code == 200
        assert play_ok.headers["content-type"].startswith("audio/")

        play_bad = await client.get(signed_url + "tamper")
        assert play_bad.status_code == 403


async def test_rate_limit_and_body_size_limit(
    monkeypatch: pytest.MonkeyPatch, verifier_key: str
) -> None:
    monkeypatch.setattr(user_call_rate_limiter, "_capacity", 1.0)
    user_call_rate_limiter.reset()

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        op_tok = await _login(client, "operator")
        headers = {"Authorization": f"Bearer {op_tok}"}

        permit = await approve(client, verifier_key, "+919000000000")
        monkeypatch.setattr(settings, "MAX_BODY_BYTES", 256)
        # Oversized body -> 413
        oversized = await client.post(
            "/api/v1/dnc",
            headers=headers,
            json={"phone_number": "9000000000", "reason": "x" * 400},
        )
        assert oversized.status_code == 413

        # 1st dial ok, 2nd dial rate-limited -> 429
        r1 = await client.post(
            "/api/v1/calls/initiate",
            headers=headers,
            json={"phone_number": "9000000000", "permission_id": permit},
        )
        assert r1.status_code == 200
        r2 = await client.post(
            "/api/v1/calls/initiate",
            headers=headers,
            json={"phone_number": "9000000000"},
        )
        assert r2.status_code == 429
        assert "Retry-After" in r2.headers
