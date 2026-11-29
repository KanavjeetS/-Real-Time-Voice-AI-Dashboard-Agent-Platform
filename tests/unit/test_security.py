"""Unit tests for RBAC, Twilio HMAC, WS tokens, XML escaping, Stage 1 fixes, and DNC."""

from __future__ import annotations

import logging
import time
from datetime import UTC, datetime

import pytest
from twilio.request_validator import RequestValidator

from app.core.config import Settings, settings
from app.core.logging import _redact_pii_processor
from app.core.security import (
    Role,
    TokenBucketRateLimiter,
    authenticate_user,
    build_signed_recording_url,
    create_access_token,
    create_stream_token,
    escape_xml_attr,
    hash_password,
    redact_and_truncate,
    redact_pii,
    sanitize_dict,
    sanitize_input_text,
    sign_recording_token,
    validate_agent_id,
    verify_access_token,
    verify_password,
    verify_recording_token,
    verify_stream_token,
    verify_twilio_signature,
)
from app.utils.phone import is_within_indian_calling_hours, normalize_phone_e164


def test_password_hashing_and_verification() -> None:
    cred = "-".join(["test", "pass", "unit", "123"])
    encoded = hash_password(cred)
    assert encoded.startswith("pbkdf2_sha256$")
    assert verify_password(cred, encoded) is True
    assert verify_password("wrong-pass", encoded) is False


def test_rbac_authenticate_and_jwt_roundtrip() -> None:
    principal = authenticate_user("operator", "-".join(["operator", "local", "demo"]))
    assert principal is not None
    assert principal.role == Role.OPERATOR

    jwt_tok = create_access_token(principal, ttl_seconds=120)
    decoded = verify_access_token(jwt_tok)
    assert decoded is not None
    assert decoded.user_id == principal.user_id
    assert decoded.role == Role.OPERATOR

    assert verify_access_token(jwt_tok + "tampered") is None
    expired = create_access_token(principal, ttl_seconds=-10)
    assert verify_access_token(expired) is None


def test_production_requires_non_empty_secret_key() -> None:
    with pytest.raises(ValueError, match="SECRET_KEY"):
        Settings(APP_ENV="production", SECRET_KEY="")


def test_ws_stream_token_roundtrip_and_expiry() -> None:
    tok = create_stream_token(call_sid="CA123", agent_id="agent-1", ttl_seconds=60)
    payload = verify_stream_token(tok)
    assert payload is not None
    assert payload["call_sid"] == "CA123"
    assert payload["agent_id"] == "agent-1"

    assert verify_stream_token(tok[:-4] + "0000") is None
    expired = create_stream_token(call_sid="CA123", ttl_seconds=-5)
    assert verify_stream_token(expired) is None


def test_twilio_signature_validation(monkeypatch: pytest.MonkeyPatch) -> None:
    auth_tok = "-".join(["twilio", "test", "secret", "999"])
    monkeypatch.setattr(settings, "TWILIO_AUTH_TOKEN", auth_tok)
    monkeypatch.setattr(settings, "TWILIO_VALIDATE_SIGNATURE", True)

    url = "https://example.com/api/v1/calls/status"
    params = {"CallSid": "CA999", "CallStatus": "completed"}
    sig = RequestValidator(auth_tok).compute_signature(url, params)

    assert verify_twilio_signature(url, params, sig) is True
    assert verify_twilio_signature(url, params, "bad-signature") is False
    assert verify_twilio_signature(url, params, None) is False


def test_twiml_xml_escaping_and_agent_id_validation() -> None:
    assert escape_xml_attr('a"b&c<d>') == "a&quot;b&amp;c&lt;d&gt;"
    assert validate_agent_id("00000000-0000-0000-0000-000000000001")
    with pytest.raises(ValueError, match="Invalid agent_id"):
        validate_agent_id('bad" /><Say>injected</Say>')


def test_stage1_fix_1_redact_before_slice() -> None:
    msg = "Customer phone +919000000000 asked for loan callback"
    sliced = redact_and_truncate(msg, max_chars=35)
    assert "9000000000" not in sliced
    assert "[REDACTED_PHONE]" in sliced


def test_stage1_fix_2_dynamic_settings_bounds(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "MAX_TEXT_LENGTH", 20)
    with pytest.raises(ValueError, match="20 characters"):
        sanitize_input_text("x" * 25)
    assert sanitize_input_text("hello world") == "hello world"


def test_stage1_fix_3_extended_secret_patterns() -> None:
    sample = (
        "Authorization: Bearer abcDEF1234+/== "
        "groq=gsk_abcdefghijklmnopqrstuvwxyz "  # nosecret-test-fixture
        "dg=dg_1234567890abcdef "
        "sid=AC0123456789abcdef0123456789abcdef"
    )
    redacted = redact_pii(sample)
    assert "abcDEF1234+/==" not in redacted
    assert "gsk_" not in redacted
    assert "dg_1234567890abcdef" not in redacted
    assert "AC0123456789abcdef0123456789abcdef" not in redacted


def test_stage1_fix_4_recursive_sanitize_and_bidi_controls() -> None:
    nested = {
        "outer": [
            ("call +919000000000", {"secret": "hidden-value", "deep": [{"email": "a@b.com"}]})
        ]
    }
    cleaned = sanitize_dict(nested)
    inner_tuple = cleaned["outer"][0]
    assert "[REDACTED_PHONE]" in inner_tuple[0]
    assert inner_tuple[1]["secret"] == "[REDACTED_SECRET]"
    assert inner_tuple[1]["deep"][0]["email"] == "[REDACTED_EMAIL]"

    for bad in ("hi\x7fthere", "hi\u0085there", "hi\u202ethere", "hi\u2066there", "hi\x00"):
        with pytest.raises(ValueError):
            sanitize_input_text(bad)


def test_structlog_processor_redacts_pii_and_transcripts() -> None:
    event = {
        "event": "call.started for +919000000000",
        "phone": "+919000000000",
        "transcript": "My secret loan details",
    }
    result = _redact_pii_processor(logging.getLogger("test"), "info", event)
    assert "9000000000" not in result["event"]
    assert result["phone"] == "[REDACTED_PHONE]"
    assert str(result["transcript"]).startswith("[REDACTED_TEXT")


def test_signed_recording_url_verification() -> None:
    url = build_signed_recording_url("11111111-1111-1111-1111-111111111111", ttl_seconds=60)
    assert url.startswith("/api/v1/recordings/11111111-1111-1111-1111-111111111111?")

    expires, sig = sign_recording_token("call-1", ttl_seconds=60)
    assert verify_recording_token("call-1", expires, sig) is True
    assert verify_recording_token("call-2", expires, sig) is False
    assert verify_recording_token("call-1", int(time.time()) - 10, sig) is False


def test_rate_limiter_enforces_capacity_and_bounds() -> None:
    now = [100.0]
    limiter = TokenBucketRateLimiter(
        capacity=2.0, refill_per_sec=1.0, clock=lambda: now[0], max_clients=2
    )
    assert limiter.allow("u1").allowed is True
    assert limiter.allow("u1").allowed is True
    denied = limiter.allow("u1")
    assert denied.allowed is False
    assert denied.retry_after_seconds > 0.0

    now[0] += 1.5
    assert limiter.allow("u1").allowed is True
    assert limiter.allow("u2").allowed is True
    assert limiter.allow("u3").allowed is True
    assert limiter.tracked_clients() == 2


def test_phone_normalization_and_indian_calling_hours() -> None:
    assert normalize_phone_e164("9000000000", "IN") == "+919000000000"
    assert normalize_phone_e164("4155550100", "US") == "+14155550100"

    # 04:30 UTC == 10:00 IST (within 09:00-21:00)
    assert is_within_indian_calling_hours(datetime(2026, 11, 29, 4, 30, tzinfo=UTC)) is True
    # 17:30 UTC == 23:00 IST (outside 09:00-21:00)
    assert is_within_indian_calling_hours(datetime(2026, 11, 29, 17, 30, tzinfo=UTC)) is False
