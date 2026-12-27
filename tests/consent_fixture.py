"""Synthetic only external verifier fixture. Never app runtime or a production issuer."""

from __future__ import annotations

import time
import uuid
from typing import Any

import httpx
import jwt

from app.core.security import AuthPrincipal, Role, create_access_token
from app.services.defaults import DEFAULT_AGENT_ID
from app.utils.phone import normalize_phone_e164


def auth(role: Role, user: str = "", deployment: str = "default") -> dict[str, str]:
    actor = user or role.value
    return {
        "Authorization": "Bearer "
        + create_access_token(AuthPrincipal(actor, actor, role, deployment))
    }


def receipt(secret: str, target: str, *, deployment: str = "default", **overrides: Any) -> str:
    now = int(time.time())
    claims: dict[str, Any] = {
        "iss": "voice-contact-verifier",
        "aud": "voice-contact-permission",
        "deployment": deployment,
        "phone": normalize_phone_e164(target),
        "agent_id": DEFAULT_AGENT_ID,
        "channel": "voice",
        "purpose": "loan_followup",
        "affirmative": True,
        "evidence_ref": "test-only-verifier-event",
        "jti": str(uuid.uuid4()),
        "iat": now,
        "exp": now + 120,
        "review_of": None,
    }
    claims.update(overrides)
    return jwt.encode(claims, secret, algorithm="HS256")


async def approve(
    client: httpx.AsyncClient,
    secret: str,
    phone: str,
    *,
    deployment: str = "default",
    base: str = "",
    **overrides: Any,
) -> str:
    response = await client.post(
        base + "/api/v1/contact-permissions",
        headers=auth(Role.ADMIN, "named-approver", deployment),
        json={"receipt": receipt(secret, phone, deployment=deployment, **overrides)},
    )
    assert response.status_code == 201, response.text
    return str(response.json()["permission_id"])
