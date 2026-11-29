"""Authentication & RBAC endpoints (login, current principal)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from app.core.config import settings
from app.core.security import (
    AuthPrincipal,
    authenticate_user,
    create_access_token,
    get_current_principal,
    sanitize_input_text,
)

router = APIRouter()


class LoginRequest(BaseModel):
    """Username/password login payload."""

    username: str = Field(..., min_length=1, max_length=128)
    password: str = Field(..., min_length=1, max_length=256)


class LoginResponse(BaseModel):
    """Bearer token response with RBAC role metadata."""

    access_token: str
    token_type: str = "bearer"  # noqa: S105
    expires_in: int
    user_id: str
    username: str
    role: str
    tenant_id: str


class MeResponse(BaseModel):
    """Current authenticated principal profile."""

    user_id: str
    username: str
    role: str
    tenant_id: str
    auth_method: str


@router.post("/auth/login", response_model=LoginResponse)
async def login(payload: LoginRequest) -> LoginResponse:
    """Authenticate credentials and issue a short-lived signed bearer JWT."""
    try:
        clean_username = sanitize_input_text(
            payload.username,
            max_length=min(128, settings.MAX_TEXT_LENGTH),
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    principal = authenticate_user(clean_username, payload.password)
    if principal is None:
        raise HTTPException(status_code=401, detail="Invalid username or password")

    token = create_access_token(principal)
    return LoginResponse(
        access_token=token,
        expires_in=settings.AUTH_TOKEN_TTL_SECONDS,
        user_id=principal.user_id,
        username=principal.username,
        role=principal.role.value,
        tenant_id=principal.tenant_id,
    )


@router.get("/auth/me", response_model=MeResponse)
async def auth_me(
    principal: AuthPrincipal = Depends(get_current_principal),
) -> MeResponse:
    """Return authenticated principal identity and RBAC role."""
    return MeResponse(
        user_id=principal.user_id,
        username=principal.username,
        role=principal.role.value,
        tenant_id=principal.tenant_id,
        auth_method=principal.auth_method,
    )
