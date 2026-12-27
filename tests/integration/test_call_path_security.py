"""Security coverage for the outbound call path.

* every state-changing route requires authentication (enumerated from the live app, so a new
  route without auth fails this suite);
* every Twilio webhook rejects missing and forged signatures and accepts a valid one;
* CORS never combines a wildcard origin with credentials;
* dial, transfer, callback and agent numbers must be E.164 before anything is dialed;
* the warm transfer never falls back to a hard-coded number;
* recordings are only fetched with Twilio credentials from Twilio's own HTTPS host.
"""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from httpx import ASGITransport, AsyncClient
from pydantic import ValidationError
from twilio.request_validator import RequestValidator

from app.api.routes import recordings
from app.core.config import Settings, settings
from app.core.security import build_signed_recording_url
from app.db import session as db_session
from app.models.call import Call
from app.services.providers_offline import OfflineTwilio
from main import app

DEV_API_KEY = "-".join(["voice", "dev", "key", "local"])
ADMIN = {"X-API-Key": DEV_API_KEY}
SAFE_NUMBER = "+12025550143"
TRANSFER_NUMBER = "+12025550199"

# Routes that change state without an RBAC principal, and what protects them instead.
_UNAUTHENTICATED_WRITE_ALLOWLIST = {
    ("POST", "/api/v1/auth/login"): "credentials are the request",
    ("POST", "/api/v1/ws/twilio/twiml"): "X-Twilio-Signature HMAC",
    ("POST", "/api/v1/calls/status"): "X-Twilio-Signature HMAC",
    ("POST", "/api/v1/calls/recording-status"): "X-Twilio-Signature HMAC",
}


def _concrete_path(path: str) -> str:
    return (
        path.replace("{call_id}", str(uuid.uuid4()))
        .replace("{agent_id}", str(uuid.uuid4()))
        .replace("{phone_number}", SAFE_NUMBER)
    )


def _state_changing_routes() -> list[tuple[str, str]]:
    """Enumerate write routes from the generated OpenAPI schema (the public route table)."""
    found: list[tuple[str, str]] = []
    for path, operations in app.openapi()["paths"].items():
        for method in operations:
            if method.upper() in {"POST", "PUT", "PATCH", "DELETE"}:
                found.append((method.upper(), path))
    return sorted(found)


def test_route_inventory_is_not_empty() -> None:
    routes = _state_changing_routes()
    assert ("POST", "/api/v1/calls/initiate") in routes
    assert len(routes) >= 10


@pytest.mark.parametrize(("method", "path"), _state_changing_routes())
async def test_every_state_changing_route_requires_auth(method: str, path: str) -> None:
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        resp = await client.request(method, _concrete_path(path), json={})
    if (method, path) in _UNAUTHENTICATED_WRITE_ALLOWLIST:
        # Webhooks reject unsigned requests before touching state; login rejects bad input.
        assert resp.status_code in {403, 422}, (method, path, resp.status_code)
    else:
        assert resp.status_code == 401, (method, path, resp.status_code)


async def test_viewer_cannot_call_operator_or_admin_writes() -> None:
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        login = await client.post(
            "/api/v1/auth/login",
            json={"username": "viewer", "password": "-".join(["viewer", "local", "demo"])},
        )
        headers = {"Authorization": f"Bearer {login.json()['access_token']}"}
        for method, path in _state_changing_routes():
            if (method, path) in _UNAUTHENTICATED_WRITE_ALLOWLIST:
                continue
            resp = await client.request(method, _concrete_path(path), json={}, headers=headers)
            assert resp.status_code == 403, (method, path, resp.status_code)


async def test_invalid_api_key_and_bearer_rejected() -> None:
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        body = {"phone_number": SAFE_NUMBER}
        bad_key = await client.post(
            "/api/v1/calls/initiate", json=body, headers={"X-API-Key": "wrong-key-value"}
        )
        assert bad_key.status_code == 403
        bad_bearer = await client.post(
            "/api/v1/calls/initiate", json=body, headers={"Authorization": "Bearer not.a.jwt"}
        )
        assert bad_bearer.status_code == 401


# ── Twilio webhook signatures ─────────────────────────────────────────────

_WEBHOOKS: list[tuple[str, dict[str, str]]] = [
    ("/api/v1/ws/twilio/twiml", {"CallSid": "CA_SIG_01"}),
    ("/api/v1/calls/status", {"CallSid": "CA_SIG_01", "CallStatus": "completed"}),
    (
        "/api/v1/calls/recording-status",
        {
            "CallSid": "CA_SIG_01",
            "RecordingUrl": "https://api.twilio.com/2010-04-01/Accounts/AC0/Recordings/RE0",
            "RecordingStatus": "completed",
        },
    ),
]


@pytest.fixture
def twilio_token(monkeypatch: pytest.MonkeyPatch) -> str:
    token = "-".join(["twilio", "sig", "test", "token"])
    monkeypatch.setattr(settings, "TWILIO_AUTH_TOKEN", token)
    monkeypatch.setattr(settings, "TWILIO_VALIDATE_SIGNATURE", True)
    return token


@pytest.mark.parametrize(("path", "form"), _WEBHOOKS)
async def test_webhook_signature_missing_invalid_and_valid(
    twilio_token: str, path: str, form: dict[str, str]
) -> None:
    validator = RequestValidator(twilio_token)
    url = f"http://testserver{path}"
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        missing = await client.post(path, data=form)
        assert missing.status_code == 403

        forged = await client.post(path, data=form, headers={"X-Twilio-Signature": "AAAA"})
        assert forged.status_code == 403

        # Signature for different params (tampered body) must not validate.
        other = validator.compute_signature(url, {**form, "CallSid": "CA_OTHER"})
        tampered = await client.post(path, data=form, headers={"X-Twilio-Signature": other})
        assert tampered.status_code == 403

        good = validator.compute_signature(url, form)
        ok = await client.post(path, data=form, headers={"X-Twilio-Signature": good})
        assert ok.status_code == 200


async def test_webhook_accepts_signature_for_public_base_url(
    twilio_token: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Behind a tunnel/proxy Twilio signs the public URL, not the internal one.
    monkeypatch.setattr(settings, "TWILIO_WEBHOOK_BASE_URL", "https://voice.example.invalid")
    form = {"CallSid": "CA_SIG_02", "CallStatus": "ringing"}
    sig = RequestValidator(twilio_token).compute_signature(
        "https://voice.example.invalid/api/v1/calls/status", form
    )
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        resp = await client.post(
            "/api/v1/calls/status", data=form, headers={"X-Twilio-Signature": sig}
        )
    assert resp.status_code == 200


async def test_webhook_rejects_when_auth_token_unset(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "TWILIO_AUTH_TOKEN", "")
    monkeypatch.setattr(settings, "TWILIO_VALIDATE_SIGNATURE", True)
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        resp = await client.post(
            "/api/v1/calls/status",
            data={"CallSid": "CA1", "CallStatus": "completed"},
            headers={"X-Twilio-Signature": "anything"},
        )
    assert resp.status_code == 403


async def test_signature_check_cannot_be_disabled_in_production(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.core.security import verify_twilio_signature

    monkeypatch.setattr(settings, "TWILIO_VALIDATE_SIGNATURE", False)
    monkeypatch.setattr(settings, "TWILIO_AUTH_TOKEN", "")
    monkeypatch.setattr(settings, "APP_ENV", "development")
    assert verify_twilio_signature("http://x/y", {}, None) is True
    monkeypatch.setattr(settings, "APP_ENV", "production")
    assert verify_twilio_signature("http://x/y", {}, None) is False


# ── Production configuration guards & CORS ───────────────────────────────


def test_production_rejects_disabled_auth() -> None:
    secret = "x" * 32
    with pytest.raises(ValidationError, match="AUTH_ENABLED"):
        Settings(APP_ENV="production", SECRET_KEY=secret, AUTH_ENABLED=False)
    ok = Settings(APP_ENV="production", SECRET_KEY=secret, AUTH_ENABLED=True)
    assert ok.AUTH_ENABLED is True


def test_cors_wildcard_only_yields_no_origins() -> None:
    assert Settings(CORS_ALLOWED_ORIGINS="*").cors_origins == []


@pytest.mark.parametrize(
    "raw",
    [
        "https://app.example.invalid,*",
        '["*", "https://app.example.invalid"]',
        "https://*.vercel.app,https://app.example.invalid",
    ],
)
def test_cors_never_allows_wildcard_origins(raw: str) -> None:
    origins = Settings(CORS_ALLOWED_ORIGINS=raw).cors_origins
    assert all("*" not in origin for origin in origins)
    assert origins == ["https://app.example.invalid"]


async def test_cors_preflight_only_echoes_configured_origin() -> None:
    allowed = settings.cors_origins[0]
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        good = await client.options(
            "/api/v1/calls/initiate",
            headers={"Origin": allowed, "Access-Control-Request-Method": "POST"},
        )
        assert good.headers.get("access-control-allow-origin") == allowed
        assert good.headers.get("access-control-allow-credentials") == "true"

        evil = await client.options(
            "/api/v1/calls/initiate",
            headers={
                "Origin": "https://evil.example.invalid",
                "Access-Control-Request-Method": "POST",
            },
        )
        assert evil.headers.get("access-control-allow-origin") is None


# ── Dial-path input validation ────────────────────────────────────────────


@pytest.mark.parametrize(
    "number",
    ["12345", "+91123", "+1202555014", "not a number", "+9112345678901", "+0000000000"],
)
async def test_initiate_rejects_non_e164_numbers_before_dialing(
    number: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    dialed: list[Any] = []
    monkeypatch.setattr(OfflineTwilio, "create_call", lambda **kw: dialed.append(kw))
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        resp = await client.post(
            "/api/v1/calls/initiate", headers=ADMIN, json={"phone_number": number}
        )
    assert resp.status_code == 422, number
    assert dialed == []


async def test_dnc_is_checked_for_every_format_of_the_same_number() -> None:
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        add = await client.post(
            "/api/v1/dnc", headers=ADMIN, json={"phone_number": "+91 90000 00456"}
        )
        assert add.status_code == 201
        for variant in ("9000000456", "+919000000456", "09000000456", "919000000456"):
            resp = await client.post(
                "/api/v1/calls/initiate", headers=ADMIN, json={"phone_number": variant}
            )
            assert resp.status_code == 409, variant


async def test_calling_hours_guard_blocks_dial(monkeypatch: pytest.MonkeyPatch) -> None:
    import app.api.routes.calls as calls_module

    monkeypatch.setattr(settings, "ENFORCE_CALLING_HOURS", True)
    monkeypatch.setattr(calls_module, "is_within_indian_calling_hours", lambda: False)
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        resp = await client.post(
            "/api/v1/calls/initiate", headers=ADMIN, json={"phone_number": SAFE_NUMBER}
        )
    assert resp.status_code == 403
    assert "calling hours" in resp.json()["detail"]


async def test_global_call_rate_limit_returns_retry_after(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.core.security import global_call_rate_limiter

    monkeypatch.setattr(global_call_rate_limiter, "_capacity", 1.0)
    global_call_rate_limiter.reset()
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        first = await client.post(
            "/api/v1/calls/initiate", headers=ADMIN, json={"phone_number": SAFE_NUMBER}
        )
        assert first.status_code == 200
        second = await client.post(
            "/api/v1/calls/initiate", headers=ADMIN, json={"phone_number": SAFE_NUMBER}
        )
        assert second.status_code == 429
        assert int(second.headers["Retry-After"]) >= 1


async def test_live_mode_without_credentials_refuses_to_dial(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Regression: with TWILIO_MODE=live and no credentials the old guard was unreachable and
    # the SDK was invoked with empty credentials (a real network call to Twilio).
    import twilio.rest

    def _no_client(*_args: Any) -> None:
        raise AssertionError("Twilio client must not be constructed without credentials")

    monkeypatch.setattr(twilio.rest, "Client", _no_client)
    monkeypatch.setattr(settings, "TWILIO_MODE", "live")
    monkeypatch.setattr(settings, "TWILIO_ACCOUNT_SID", "")
    monkeypatch.setattr(settings, "TWILIO_AUTH_TOKEN", "")
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        resp = await client.post(
            "/api/v1/calls/initiate", headers=ADMIN, json={"phone_number": SAFE_NUMBER}
        )
    assert resp.status_code == 503
    assert "credentials" in resp.json()["detail"]


async def test_live_dial_runs_twilio_sdk_off_the_event_loop(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import threading

    import twilio.rest

    main_thread = threading.get_ident()
    calls: list[int] = []

    class _FakeCall:
        sid = "CA_LIVE_FAKE"
        status = "queued"

    class _FakeCalls:
        def create(self, **_kwargs: Any) -> _FakeCall:
            assert _kwargs["record"] is False
            assert "recording_status_callback" not in _kwargs
            calls.append(threading.get_ident())
            return _FakeCall()

    class _FakeClient:
        def __init__(self, *_args: Any) -> None:
            self.calls = _FakeCalls()

    monkeypatch.setattr(twilio.rest, "Client", _FakeClient)
    monkeypatch.setattr(settings, "TWILIO_MODE", "live")
    monkeypatch.setattr(settings, "TWILIO_ACCOUNT_SID", "AC" + "0" * 32)
    monkeypatch.setattr(settings, "TWILIO_AUTH_TOKEN", "-".join(["fake", "token"]))
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        resp = await client.post(
            "/api/v1/calls/initiate", headers=ADMIN, json={"phone_number": SAFE_NUMBER}
        )
    assert resp.status_code == 200
    assert resp.json()["mode"] == "live"
    assert calls and calls[0] != main_thread


async def test_live_dial_transport_error_is_502_without_internal_details(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import twilio.rest

    class _BrokenCalls:
        def create(self, **_kwargs: Any) -> None:
            raise ConnectionRefusedError("10.0.0.5:443 refused")

    class _FakeClient:
        def __init__(self, *_args: Any) -> None:
            self.calls = _BrokenCalls()

    monkeypatch.setattr(twilio.rest, "Client", _FakeClient)
    monkeypatch.setattr(settings, "TWILIO_MODE", "live")
    monkeypatch.setattr(settings, "TWILIO_ACCOUNT_SID", "AC" + "0" * 32)
    monkeypatch.setattr(settings, "TWILIO_AUTH_TOKEN", "-".join(["fake", "token"]))
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        resp = await client.post(
            "/api/v1/calls/initiate", headers=ADMIN, json={"phone_number": SAFE_NUMBER}
        )
    assert resp.status_code == 502
    assert "10.0.0.5" not in resp.text


# ── Warm transfer & callback validation ───────────────────────────────────


async def test_warm_transfer_without_any_target_is_refused(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Regression: this used to silently transfer the borrower to a hard-coded number.
    monkeypatch.setattr(settings, "WARM_TRANSFER_NUMBER", "")
    transferred: list[Any] = []
    monkeypatch.setattr(OfflineTwilio, "transfer_call", lambda **kw: transferred.append(kw))
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        resp = await client.post("/api/v1/calls/CA_NO_TARGET/transfer", headers=ADMIN, json={})
    assert resp.status_code == 409
    assert transferred == []


async def test_warm_transfer_target_must_be_e164() -> None:
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        bad = await client.post(
            "/api/v1/calls/CA_X/transfer",
            headers=ADMIN,
            json={"target_number": "<Dial>evil</Dial>"},
        )
        assert bad.status_code == 422
        good = await client.post(
            "/api/v1/calls/CA_X/transfer", headers=ADMIN, json={"target_number": TRANSFER_NUMBER}
        )
        assert good.status_code == 200
        assert good.json()["escalated_to"] == TRANSFER_NUMBER


async def test_warm_transfer_uses_configured_and_agent_numbers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "WARM_TRANSFER_NUMBER", TRANSFER_NUMBER)
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        cfg = await client.post("/api/v1/calls/CA_CFG/transfer", headers=ADMIN)
        assert cfg.status_code == 200
        assert cfg.json()["escalated_to"] == TRANSFER_NUMBER

        monkeypatch.setattr(settings, "WARM_TRANSFER_NUMBER", "")
        agent = await client.post(
            "/api/v1/agents",
            headers=ADMIN,
            json={
                "name": "Escalating agent",
                "system_prompt": "Be brief.",
                "escalation_number": "+1 (202) 555-0188",
            },
        )
        assert agent.status_code == 201
        assert agent.json()["escalation_number"] == "+12025550188"

        assert db_session.AsyncSessionLocal is not None
        async with db_session.AsyncSessionLocal() as db:
            row = Call(
                call_sid="CA_AGENT_XFER",
                agent_id=uuid.UUID(agent.json()["id"]),
                phone_number=SAFE_NUMBER,
                status="in-progress",
            )
            db.add(row)
            await db.commit()
            call_id = str(row.id)
        by_agent = await client.post(f"/api/v1/calls/{call_id}/transfer", headers=ADMIN)
        assert by_agent.status_code == 200
        assert by_agent.json()["escalated_to"] == "+12025550188"
        assert by_agent.json()["call_sid"] == "CA_AGENT_XFER"


async def test_live_warm_transfer_failure_returns_502(monkeypatch: pytest.MonkeyPatch) -> None:
    import twilio.rest
    from twilio.base.exceptions import TwilioRestException

    class _Call:
        def update(self, **_kwargs: Any) -> None:
            raise TwilioRestException(404, "https://api.twilio.com/x", "Call not found")

    class _FakeClient:
        def __init__(self, *_args: Any) -> None:
            pass

        def calls(self, _sid: str) -> _Call:
            return _Call()

    monkeypatch.setattr(twilio.rest, "Client", _FakeClient)
    monkeypatch.setattr(settings, "TWILIO_MODE", "live")
    monkeypatch.setattr(settings, "TWILIO_ACCOUNT_SID", "AC" + "0" * 32)
    monkeypatch.setattr(settings, "TWILIO_AUTH_TOKEN", "-".join(["fake", "token"]))
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        resp = await client.post(
            "/api/v1/calls/CA_GONE/transfer", headers=ADMIN, json={"target_number": SAFE_NUMBER}
        )
    assert resp.status_code == 502


async def test_agent_numbers_validated_on_create_and_update() -> None:
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        bad = await client.post(
            "/api/v1/agents",
            headers=ADMIN,
            json={"name": "A", "system_prompt": "p", "escalation_number": "999"},
        )
        assert bad.status_code == 422
        created = await client.post(
            "/api/v1/agents", headers=ADMIN, json={"name": "A", "system_prompt": "p"}
        )
        agent_id = created.json()["id"]
        bad_patch = await client.patch(
            f"/api/v1/agents/{agent_id}", headers=ADMIN, json={"phone_number": "abc"}
        )
        assert bad_patch.status_code == 422
        cleared = await client.patch(
            f"/api/v1/agents/{agent_id}", headers=ADMIN, json={"escalation_number": ""}
        )
        assert cleared.status_code == 200
        assert cleared.json()["escalation_number"] is None


async def test_callback_phone_must_be_e164_when_given() -> None:
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        bad = await client.post(
            "/api/v1/calls/CA_CB/callbacks",
            headers=ADMIN,
            json={"slot_iso": "2026-12-22T15:00:00+05:30", "phone_number": "12"},
        )
        assert bad.status_code == 422
        ok = await client.post(
            "/api/v1/calls/CA_CB/callbacks",
            headers=ADMIN,
            json={"slot_iso": "2026-12-22T15:00:00+05:30", "phone_number": "2025550143"},
        )
        assert ok.status_code == 422  # IN default region: a 10-digit US number is ambiguous
        ok = await client.post(
            "/api/v1/calls/CA_CB/callbacks",
            headers=ADMIN,
            json={"slot_iso": "2026-12-22T15:00:00+05:30", "phone_number": SAFE_NUMBER},
        )
        assert ok.status_code == 201
        assert ok.json()["phone"] == SAFE_NUMBER


async def test_call_turns_rejects_non_uuid_ids() -> None:
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        resp = await client.get("/api/v1/calls/not-a-uuid/turns", headers=ADMIN)
    assert resp.status_code == 422


# ── Recording proxy ───────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("url", "trusted"),
    [
        ("https://api.twilio.com/2010-04-01/Accounts/AC0/Recordings/RE0.mp3", True),
        ("https://API.TWILIO.COM/2010-04-01/Recordings/RE0.mp3", True),
        ("http://api.twilio.com/2010-04-01/Recordings/RE0.mp3", False),
        ("https://api.twilio.com.evil.example.invalid/RE0.mp3", False),
        ("https://user:pw@api.twilio.com/RE0.mp3", False),
        ("https://api.twilio.com:8443/RE0.mp3", False),
        ("https://169.254.169.254/latest/meta-data", False),
        ("file:///etc/passwd", False),
    ],
)
def test_recording_url_allowlist(url: str, trusted: bool) -> None:
    assert recordings._is_trusted_recording_url(url) is trusted


async def test_recording_proxy_refuses_untrusted_stored_url() -> None:
    assert db_session.AsyncSessionLocal is not None
    async with db_session.AsyncSessionLocal() as db:
        row = Call(
            call_sid="CA_SSRF",
            phone_number=SAFE_NUMBER,
            status="completed",
            recording_url="http://169.254.169.254/latest/meta-data",
        )
        db.add(row)
        await db.commit()
        call_id = str(row.id)

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        resp = await client.get(build_signed_recording_url(call_id))
        assert resp.status_code == 404
        unknown = await client.get(build_signed_recording_url(str(uuid.uuid4())))
        assert unknown.status_code == 404
        bad_id = await client.get(build_signed_recording_url("not-a-uuid"))
        assert bad_id.status_code == 422


async def test_unverified_recording_request_never_reaches_provider() -> None:
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        reply = await client.post(
            "/api/v1/calls/initiate",
            headers=ADMIN,
            json={"phone_number": SAFE_NUMBER, "record": True},
        )
    assert reply.status_code == 422
