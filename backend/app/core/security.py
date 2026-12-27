"""Security primitives: RBAC auth, Twilio HMAC, WS tokens, PII redaction, and rate limiting."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import re
import secrets
import threading
import time
from collections import OrderedDict
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from enum import StrEnum
from typing import Any
from urllib.parse import urlencode
from xml.sax.saxutils import escape as xml_escape

import jwt
from fastapi import Header, HTTPException, Request

from app.core.config import settings


class Role(StrEnum):
    """RBAC roles supported across REST endpoints."""

    VIEWER = "viewer"
    OPERATOR = "operator"
    ADMIN = "admin"


_ROLE_RANK: dict[Role, int] = {
    Role.VIEWER: 1,
    Role.OPERATOR: 2,
    Role.ADMIN: 3,
}


@dataclass(frozen=True, slots=True)
class AuthPrincipal:
    """Authenticated caller identity attached to request handlers."""

    user_id: str
    username: str
    role: Role
    tenant_id: str = "default"
    auth_method: str = "jwt"


@dataclass(frozen=True, slots=True)
class UserAccount:
    """Internal user credential record."""

    user_id: str
    username: str
    password_hash: str
    role: Role
    tenant_id: str = "default"


# ── PII & Secret Redaction (with all 4 Stage 1 hardening fixes) ───────────

_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}\b")
_PHONE_RE = re.compile(
    r"(?<!\w)(?:"
    r"\+\d{1,3}[\s.\-]?(?:\(\d{2,4}\)|\d{2,5})[\s.\-]?\d{3,5}[\s.\-]?\d{3,5}"
    r"|\(\d{3}\)[\s.\-]?\d{3}[\s.\-]?\d{4}"
    r"|\b\d{3}[\-.\s]\d{3}[\-.\s]\d{4}\b"
    r"|\b[6-9]\d{9}\b"
    r")"
)
_SSN_RE = re.compile(r"\b\d{3}-\d{2}-\d{4}\b")
_CARD_RE = re.compile(r"(?<![0-9a-fA-F-])(?:\d{4}[-\s]?){3}\d{4}(?![0-9a-fA-F-])")
# Stage 1 Fix #3: include +/= base64 chars and provider prefixes (gsk_, AC, SK, dg_)
_SECRET_RE = re.compile(
    r"(?i)(?:"
    r"\b(?:bearer|token)\s+[A-Za-z0-9._\-+/=]{8,}|"
    r"\bsk-[A-Za-z0-9_\-]{8,}|"
    r"\bgsk_[A-Za-z0-9_\-]{10,}|"
    r"\bdg_[A-Za-z0-9_\-]{10,}|"
    r"\bAC[a-f0-9]{32}\b|"
    r"\bSK[a-f0-9]{32}\b|"
    r"\bghp_[A-Za-z0-9]{10,}|"
    r"\bAIza[0-9A-Za-z\-_]{35}|"
    r"\bAKIA[0-9A-Z]{16}"
    r")"
)

_SENSITIVE_KEYS = frozenset(
    {
        "api_key",
        "apikey",
        "x-api-key",
        "authorization",
        "password",
        "passwd",
        "secret",
        "secret_key",
        "token",
        "access_token",
        "refresh_token",
        "private_key",
        "transcript",
        "response",
        "user_text",
        "phone",
        "phone_number",
        "to",
        "from",
        "from_",
        "recording_url",
        "receipt",
        "contact_verifier_key",
        "sig",
    }
)

_UNICODE_BIDI_CONTROLS = frozenset(
    {
        "\u200e",
        "\u200f",
        "\u202a",
        "\u202b",
        "\u202c",
        "\u202d",
        "\u202e",
        "\u2066",
        "\u2067",
        "\u2068",
        "\u2069",
    }
)

_SAFE_AGENT_ID_RE = re.compile(r"^[A-Za-z0-9\-_]{1,64}$")


def redact_pii(text: str) -> str:
    """Redact common PII and credential patterns from arbitrary text."""
    redacted = _SECRET_RE.sub("[REDACTED_SECRET]", text)
    redacted = _EMAIL_RE.sub("[REDACTED_EMAIL]", redacted)
    redacted = _SSN_RE.sub("[REDACTED_SSN]", redacted)
    redacted = _CARD_RE.sub("[REDACTED_CARD]", redacted)
    redacted = _PHONE_RE.sub("[REDACTED_PHONE]", redacted)
    return redacted


def redact_and_truncate(text: str, max_chars: int = 120) -> str:
    """Stage 1 Fix #1: ALWAYS redact PII before slicing to ``max_chars``."""
    return redact_pii(text)[:max_chars]


def _sanitize_value(value: object) -> object:
    """Stage 1 Fix #4: Recursively sanitize nested dicts, lists, and tuples."""
    if isinstance(value, Mapping):
        return sanitize_dict(value)
    if isinstance(value, list):
        return [_sanitize_value(item) for item in value]
    if isinstance(value, tuple):
        return tuple(_sanitize_value(item) for item in value)
    if isinstance(value, str):
        return redact_pii(value)
    return value


def sanitize_dict(payload: Mapping[str, Any]) -> dict[str, Any]:
    """Recursively redact sensitive dictionary keys and PII inside nested structures."""
    cleaned: dict[str, Any] = {}
    for raw_key, value in payload.items():
        key = str(raw_key)
        lowered = key.lower()
        if lowered in _SENSITIVE_KEYS:
            if lowered in ("phone", "phone_number", "to", "from", "from_"):
                cleaned[key] = "[REDACTED_PHONE]"
            elif lowered in ("transcript", "response", "user_text"):
                cleaned[key] = f"[REDACTED_TEXT len={len(str(value))}]"
            elif lowered == "recording_url":
                cleaned[key] = "[REDACTED_URL]"
            else:
                cleaned[key] = "[REDACTED_SECRET]"
        else:
            cleaned[key] = _sanitize_value(value)
    return cleaned


def sanitize_input_text(text: str, max_length: int | None = None) -> str:
    """Stage 1 Fix #2 & #4: Reject null, DEL/C1 controls, bidi overrides; use Settings bounds."""
    effective_max = settings.MAX_TEXT_LENGTH if max_length is None else max_length
    if "\x00" in text:
        raise ValueError("Input text must not contain null bytes")
    filtered_chars: list[str] = []
    for ch in text:
        code = ord(ch)
        if code < 32 and ch not in ("\n", "\t", "\r"):
            raise ValueError("Input text must not contain ASCII control characters")
        if code == 0x7F or 0x80 <= code <= 0x9F:
            raise ValueError("Input text must not contain DEL or C1 control characters")
        if ch in _UNICODE_BIDI_CONTROLS:
            raise ValueError("Input text must not contain Unicode bidi override characters")
        filtered_chars.append(ch)
    cleaned = "".join(filtered_chars).strip()
    if not cleaned:
        raise ValueError("Input text must not be empty or whitespace-only")
    if len(cleaned) > effective_max:
        raise ValueError(f"Input text exceeds max length of {effective_max} characters")
    return cleaned


def validate_agent_id(agent_id: str) -> str:
    """Validate agent ID as UUID or safe slug before XML/URL interpolation."""
    cleaned = agent_id.strip()
    if not cleaned:
        return ""
    if not _SAFE_AGENT_ID_RE.match(cleaned):
        raise ValueError("Invalid agent_id format")
    return cleaned


def is_local_synthetic_peer(host: str | None) -> bool:
    """Require a loopback connection for the synthetic media protocol.

    This supplements, not replaces, private-network ingress controls: do not
    proxy a public provider through a loopback reverse proxy.
    """
    import ipaddress

    if host == "testclient" and not settings.is_production:
        return True  # Starlette in-process test transport, never a real remote socket.
    try:
        return ipaddress.ip_address(host or "").is_loopback
    except ValueError:
        return False


def escape_xml_attr(value: str) -> str:
    """Escape XML attribute values safely for TwiML generation."""
    return xml_escape(value, {'"': "&quot;", "'": "&apos;"})


# ── Password Hashing & JWT / API-Key Authentication ───────────────────────

_PBKDF2_ITERATIONS = 120_000


def hash_password(password: str, salt: bytes | None = None) -> str:
    """Hash a password with PBKDF2-SHA256 and a random 16-byte salt."""
    salt_bytes = salt if salt is not None else secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac(
        "sha256",
        password.encode("utf-8"),
        salt_bytes,
        _PBKDF2_ITERATIONS,
    )
    return f"pbkdf2_sha256${_PBKDF2_ITERATIONS}${salt_bytes.hex()}${digest.hex()}"


def verify_password(password: str, encoded_hash: str) -> bool:
    """Verify password against PBKDF2-SHA256 hash using constant-time comparison."""
    try:
        scheme, iter_raw, salt_hex, digest_hex = encoded_hash.split("$", 3)
        if scheme != "pbkdf2_sha256":
            return False
        iterations = int(iter_raw)
        salt_bytes = bytes.fromhex(salt_hex)
        expected = bytes.fromhex(digest_hex)
    except (ValueError, TypeError):
        return False
    candidate = hashlib.pbkdf2_hmac(
        "sha256",
        password.encode("utf-8"),
        salt_bytes,
        iterations,
    )
    return hmac.compare_digest(candidate, expected)


def hash_api_key(raw_key: str) -> str:
    """Hash an API key using SHA-256 hex digest for storage."""
    return hashlib.sha256(raw_key.encode("utf-8")).hexdigest()


def _dev_demo_credential(role_name: str) -> str:
    # Constructed dynamically for non-prod demo accounts only; disabled in production.
    return "-".join([role_name, "local", "demo"])


def _load_configured_users() -> dict[str, UserAccount]:
    users: dict[str, UserAccount] = {}
    raw_json = settings.AUTH_DEMO_USERS_JSON.strip()
    if raw_json:
        loaded = json.loads(raw_json)
        if isinstance(loaded, list):
            for idx, item in enumerate(loaded):
                if not isinstance(item, dict):
                    continue
                uname = str(item.get("username", "")).strip()
                pw = str(item.get("password", ""))
                role_str = str(item.get("role", "viewer")).lower()
                if uname and pw and role_str in Role._value2member_map_:
                    users[uname] = UserAccount(
                        user_id=str(item.get("user_id") or f"user-{idx + 1}"),
                        username=uname,
                        password_hash=hash_password(pw),
                        role=Role(role_str),
                        tenant_id=str(item.get("tenant_id") or "default"),
                    )
        return users

    if not settings.is_production:
        for idx, role in enumerate((Role.ADMIN, Role.OPERATOR, Role.VIEWER), start=1):
            users[role.value] = UserAccount(
                user_id=f"demo-{role.value}-{idx}",
                username=role.value,
                password_hash=hash_password(_dev_demo_credential(role.value)),
                role=role,
                tenant_id="default",
            )
    return users


_USER_CACHE_LOCK = threading.Lock()
_USER_CACHE_SOURCE: str | None = None
_USER_CACHE: dict[str, UserAccount] = {}


def get_user_store() -> dict[str, UserAccount]:
    """Return cached user store keyed by username (reloaded if env config changes)."""
    global _USER_CACHE_SOURCE, _USER_CACHE
    cache_key = f"{settings.APP_ENV}:{settings.AUTH_DEMO_USERS_JSON}"
    with _USER_CACHE_LOCK:
        if cache_key != _USER_CACHE_SOURCE:
            _USER_CACHE = _load_configured_users()
            _USER_CACHE_SOURCE = cache_key
        return _USER_CACHE


def authenticate_user(username: str, password: str) -> AuthPrincipal | None:
    """Authenticate username/password using constant-time PBKDF2 verification."""
    user = get_user_store().get(username.strip())
    if user is None or (settings.is_production and user.tenant_id != settings.DEPLOYMENT_TENANT_ID):
        return None
    if not verify_password(password, user.password_hash):
        return None
    return AuthPrincipal(
        user_id=user.user_id,
        username=user.username,
        role=user.role,
        tenant_id=user.tenant_id,
        auth_method="jwt",
    )


def create_access_token(
    principal: AuthPrincipal,
    *,
    ttl_seconds: int | None = None,
) -> str:
    """Create a short-lived HS256 JWT access token."""
    now = int(time.time())
    ttl = settings.AUTH_TOKEN_TTL_SECONDS if ttl_seconds is None else ttl_seconds
    payload = {
        "sub": principal.user_id,
        "username": principal.username,
        "role": principal.role.value,
        "tenant_id": principal.tenant_id,
        "type": "access",
        "iat": now,
        "exp": now + ttl,
    }
    return str(jwt.encode(payload, settings.effective_secret_key, algorithm="HS256"))


def verify_access_token(token: str) -> AuthPrincipal | None:
    """Decode and validate an HS256 JWT access token."""
    try:
        payload = jwt.decode(token, settings.effective_secret_key, algorithms=["HS256"])
    except jwt.PyJWTError:
        return None
    if payload.get("type") != "access":
        return None
    role_raw = str(payload.get("role", ""))
    if role_raw not in Role._value2member_map_:
        return None
    sub = str(payload.get("sub", "")).strip()
    username = str(payload.get("username", "")).strip()
    if not sub or not username:
        return None
    return AuthPrincipal(
        user_id=sub,
        username=username,
        role=Role(role_raw),
        tenant_id=str(payload.get("tenant_id") or "default"),
        auth_method="jwt",
    )


def _configured_api_keys() -> list[tuple[str, Role]]:
    raw = settings.API_KEYS.strip()
    entries: list[tuple[str, Role]] = []
    if raw:
        items: list[str]
        if raw.startswith("["):
            loaded = json.loads(raw)
            items = [str(x) for x in loaded] if isinstance(loaded, list) else []
        else:
            items = [part.strip() for part in raw.split(",") if part.strip()]
        for item in items:
            if ":" in item:
                maybe_role, maybe_key = item.split(":", 1)
                if maybe_role.lower() in Role._value2member_map_ and maybe_key:
                    entries.append((maybe_key, Role(maybe_role.lower())))
                    continue
            entries.append((item, Role.ADMIN))
    elif not settings.is_production:
        entries.append(("-".join(["voice", "dev", "key", "local"]), Role.ADMIN))
    return entries


def verify_api_key_principal(candidate: str | None) -> AuthPrincipal | None:
    """Verify ``X-API-Key`` in constant time and return mapped principal."""
    if not candidate:
        return None
    entries = _configured_api_keys()
    matched_role: Role | None = None
    for valid_key, role in entries:
        if hmac.compare_digest(candidate, valid_key):
            matched_role = role
    if matched_role is None:
        return None
    cid = client_identifier(candidate)
    return AuthPrincipal(
        user_id=f"apikey-{cid}",
        username=f"api-key-{cid[:8]}",
        role=matched_role,
        tenant_id=settings.DEPLOYMENT_TENANT_ID,
        auth_method="api_key",
    )


def extract_bearer_or_api_key(
    x_api_key: str | None,
    authorization: str | None,
) -> tuple[str | None, str | None]:
    """Return (api_key, bearer_token) extracted from request headers."""
    api_key = x_api_key.strip() if x_api_key and x_api_key.strip() else None
    bearer: str | None = None
    if authorization:
        parts = authorization.strip().split(None, 1)
        if len(parts) == 2 and parts[0].lower() == "bearer" and parts[1].strip():
            bearer = parts[1].strip()
    return api_key, bearer


def _deployment_principal(principal: AuthPrincipal) -> AuthPrincipal:
    # Roles scope capabilities; the CRM DB itself is intentionally single-organization.
    if settings.is_production and principal.tenant_id != settings.DEPLOYMENT_TENANT_ID:
        raise HTTPException(status_code=403, detail="Credentials are outside this deployment")
    return principal


async def get_current_principal(
    x_api_key: str | None = Header(default=None, alias="X-API-Key"),
    authorization: str | None = Header(default=None, alias="Authorization"),
) -> AuthPrincipal:
    """FastAPI dependency authenticating Bearer JWT or X-API-Key."""
    if not settings.AUTH_ENABLED:
        return AuthPrincipal(
            user_id="auth-disabled",
            username="local-admin",
            role=Role.ADMIN,
            tenant_id="default",
            auth_method="disabled",
        )

    api_key, bearer = extract_bearer_or_api_key(x_api_key, authorization)
    if bearer:
        principal = verify_access_token(bearer)
        if principal is not None:
            return _deployment_principal(principal)
        # Allow X-API-Key style keys passed via Authorization: Bearer <key> too
        api_principal = verify_api_key_principal(bearer)
        if api_principal is not None:
            return _deployment_principal(api_principal)
        raise HTTPException(status_code=401, detail="Invalid or expired bearer token")

    if api_key:
        api_principal = verify_api_key_principal(api_key)
        if api_principal is not None:
            return _deployment_principal(api_principal)
        raise HTTPException(status_code=403, detail="Invalid API key")

    raise HTTPException(status_code=401, detail="Authentication credentials required")


def require_role(minimum_role: Role) -> Callable[..., Any]:
    """Build a FastAPI dependency enforcing minimum RBAC role."""

    async def _dependency(
        x_api_key: str | None = Header(default=None, alias="X-API-Key"),
        authorization: str | None = Header(default=None, alias="Authorization"),
    ) -> AuthPrincipal:
        principal = await get_current_principal(x_api_key=x_api_key, authorization=authorization)
        if _ROLE_RANK[principal.role] < _ROLE_RANK[minimum_role]:
            raise HTTPException(
                status_code=403,
                detail=(
                    f"Role '{principal.role.value}' lacks required '{minimum_role.value}' access"
                ),
            )
        return principal

    return _dependency


require_viewer = require_role(Role.VIEWER)
require_operator = require_role(Role.OPERATOR)
require_admin = require_role(Role.ADMIN)


# ── Twilio HMAC Validation & WS Stream Tokens ─────────────────────────────


def _b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode("ascii").rstrip("=")


def _b64url_decode(raw: str) -> bytes:
    padding = "=" * (-len(raw) % 4)
    return base64.urlsafe_b64decode(raw + padding)


def create_stream_token(
    call_sid: str = "",
    agent_id: str = "",
    *,
    ttl_seconds: int | None = None,
    phone_number: str = "",
) -> str:
    """Create a short-lived HMAC-SHA256 token for authenticating ``WS /api/v1/ws/twilio``."""
    ttl = settings.STREAM_TOKEN_TTL_SECONDS if ttl_seconds is None else ttl_seconds
    payload = {
        "call_sid": call_sid,
        "agent_id": agent_id,
        "phone": phone_number,
        "exp": int(time.time()) + ttl,
        "nonce": secrets.token_hex(8),
    }
    encoded = _b64url_encode(json.dumps(payload, separators=(",", ":")).encode("utf-8"))
    sig = hmac.new(
        settings.effective_secret_key.encode(),
        f"ws_stream:{encoded}".encode(),
        hashlib.sha256,
    ).hexdigest()
    return f"{encoded}.{sig}"


def verify_stream_token(token: str | None) -> dict[str, Any] | None:
    """Verify short-lived HMAC-SHA256 WebSocket stream token."""
    if not token or not token.isascii() or len(token) >= 500 or "." not in token:
        return None
    try:
        encoded, sig = token.split(".", 1)
    except ValueError:
        return None
    expected_sig = hmac.new(
        settings.effective_secret_key.encode(),
        f"ws_stream:{encoded}".encode(),
        hashlib.sha256,
    ).hexdigest()
    if not hmac.compare_digest(sig, expected_sig):
        return None
    try:
        payload = json.loads(_b64url_decode(encoded).decode("utf-8"))
    except (ValueError, UnicodeDecodeError, json.JSONDecodeError):
        return None
    if not isinstance(payload, dict):
        return None
    exp = payload.get("exp")
    if not isinstance(exp, int) or exp < int(time.time()):
        return None
    return payload


def reconstruct_twilio_request_url(request: Request) -> str:
    """Reconstruct the public request URL as Twilio signed it (supporting reverse proxies)."""
    proto = request.headers.get("X-Forwarded-Proto") or request.url.scheme
    host = request.headers.get("X-Forwarded-Host") or request.headers.get("Host")
    if host:
        base = f"{proto}://{host}{request.url.path}"
        return f"{base}?{request.url.query}" if request.url.query else base
    return str(request.url)


def verify_twilio_signature(
    url: str,
    params: Mapping[str, str],
    signature: str | None,
) -> bool:
    """Validate ``X-Twilio-Signature`` using ``twilio.request_validator.RequestValidator``."""
    if not settings.TWILIO_VALIDATE_SIGNATURE and not settings.is_production:
        return True
    token = settings.TWILIO_AUTH_TOKEN.strip()
    if not token or not signature:
        return False
    from twilio.request_validator import RequestValidator

    validator = RequestValidator(token)
    return bool(validator.validate(url, dict(params), signature))


# ── Signed Recording Links ────────────────────────────────────────────────


def sign_recording_token(
    call_id: str,
    *,
    ttl_seconds: int | None = None,
) -> tuple[int, str]:
    """Generate (expires_epoch, hmac_sha256_hex) for a call recording playback URL."""
    ttl = settings.RECORDING_URL_TTL_SECONDS if ttl_seconds is None else ttl_seconds
    expires = int(time.time()) + ttl
    msg = f"recording:{call_id}:{expires}".encode()
    sig = hmac.new(
        settings.effective_secret_key.encode(),
        msg,
        hashlib.sha256,
    ).hexdigest()
    return expires, sig


def verify_recording_token(call_id: str, expires: int, sig: str) -> bool:
    """Verify recording playback HMAC signature and expiration timestamp."""
    if not sig or expires < int(time.time()):
        return False
    msg = f"recording:{call_id}:{expires}".encode()
    expected = hmac.new(
        settings.effective_secret_key.encode(),
        msg,
        hashlib.sha256,
    ).hexdigest()
    return hmac.compare_digest(sig, expected)


def build_signed_recording_url(call_id: str, *, ttl_seconds: int | None = None) -> str:
    """Build signed relative playback URL for a call recording."""
    expires, sig = sign_recording_token(call_id, ttl_seconds=ttl_seconds)
    qs = urlencode({"expires": expires, "sig": sig})
    return f"/api/v1/recordings/{call_id}?{qs}"


# ── Bounded Per-Client & Global Token-Bucket Rate Limiter ─────────────────


def client_identifier(raw_identity: str) -> str:
    """Derive a non-reversible short client identifier for rate limiting and telemetry."""
    return hashlib.sha256(raw_identity.encode("utf-8")).hexdigest()[:16]


@dataclass(frozen=True, slots=True)
class RateLimitDecision:
    """Result of evaluating a token-bucket rate limit check."""

    allowed: bool
    remaining: float
    retry_after_seconds: float
    limit: float


@dataclass(slots=True)
class _BucketState:
    tokens: float
    last_refill: float


class TokenBucketRateLimiter:
    """Thread-safe, bounded per-client token-bucket rate limiter."""

    def __init__(
        self,
        capacity: float,
        refill_per_sec: float,
        *,
        clock: Callable[[], float] = time.monotonic,
        max_clients: int = 10_000,
    ) -> None:
        if capacity <= 0.0:
            raise ValueError("capacity must be > 0")
        if refill_per_sec <= 0.0:
            raise ValueError("refill_per_sec must be > 0")
        if max_clients < 1:
            raise ValueError("max_clients must be >= 1")
        self._capacity = float(capacity)
        self._refill_per_sec = float(refill_per_sec)
        self._clock = clock
        self._max_clients = max_clients
        self._lock = threading.Lock()
        self._buckets: OrderedDict[str, _BucketState] = OrderedDict()

    def allow(self, client_id: str, cost: float = 1.0) -> RateLimitDecision:
        """Consume ``cost`` tokens for ``client_id`` or return denial with Retry-After."""
        if cost <= 0.0:
            raise ValueError("cost must be > 0")
        now = self._clock()
        with self._lock:
            state = self._buckets.get(client_id)
            if state is None:
                state = _BucketState(tokens=self._capacity, last_refill=now)
                self._buckets[client_id] = state
                while len(self._buckets) > self._max_clients:
                    self._buckets.popitem(last=False)
            else:
                self._buckets.move_to_end(client_id)
                elapsed = max(0.0, now - state.last_refill)
                state.tokens = min(
                    self._capacity,
                    state.tokens + elapsed * self._refill_per_sec,
                )
                state.last_refill = now

            if state.tokens >= cost:
                state.tokens -= cost
                return RateLimitDecision(
                    allowed=True,
                    remaining=state.tokens,
                    retry_after_seconds=0.0,
                    limit=self._capacity,
                )

            deficit = cost - state.tokens
            retry_after = deficit / self._refill_per_sec
            return RateLimitDecision(
                allowed=False,
                remaining=max(0.0, state.tokens),
                retry_after_seconds=retry_after,
                limit=self._capacity,
            )

    def reset(self) -> None:
        """Clear all tracked client buckets (used in tests)."""
        with self._lock:
            self._buckets.clear()

    def tracked_clients(self) -> int:
        """Return the number of client buckets currently tracked."""
        with self._lock:
            return len(self._buckets)


user_call_rate_limiter = TokenBucketRateLimiter(
    capacity=settings.RATE_LIMIT_USER_CAPACITY,
    refill_per_sec=settings.RATE_LIMIT_USER_REFILL_PER_SEC,
)
global_call_rate_limiter = TokenBucketRateLimiter(
    capacity=settings.RATE_LIMIT_GLOBAL_CAPACITY,
    refill_per_sec=settings.RATE_LIMIT_GLOBAL_REFILL_PER_SEC,
)
webhook_rate_limiter = TokenBucketRateLimiter(
    capacity=max(settings.RATE_LIMIT_GLOBAL_CAPACITY * 2.0, 60.0),
    refill_per_sec=max(settings.RATE_LIMIT_GLOBAL_REFILL_PER_SEC * 2.0, 10.0),
)
