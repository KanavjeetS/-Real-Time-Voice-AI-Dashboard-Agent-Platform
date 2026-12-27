"""AI Calling Agent — Multi-Tenant Agents API Routes."""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field, field_validator

from app.core.config import settings
from app.core.security import (
    AuthPrincipal,
    hash_api_key,
    require_admin,
    require_viewer,
    sanitize_input_text,
)
from app.services.crm import CRMService, clear_agent_cache
from app.utils.phone import normalize_phone_e164

router = APIRouter()


def _optional_e164(value: str | None) -> str | None:
    """Normalise an optional dialable number; an empty string clears the field."""
    if value is None or not value.strip():
        return value if value is None else ""
    return normalize_phone_e164(value, default_region=settings.DEFAULT_PHONE_REGION)


class AgentCreate(BaseModel):
    """Multi-tenant voice agent creation payload."""

    tenant_id: str = Field(default="default", min_length=1, max_length=64)
    name: str = Field(..., min_length=1, max_length=256)
    description: str | None = Field(default=None, max_length=1000)
    system_prompt: str = Field(..., min_length=1, max_length=16384)
    voice_english: str = Field(default="af_sarah", max_length=50)
    voice_hindi: str = Field(default="af_sky", max_length=50)
    language_mode: str = Field(default="auto", max_length=20)
    phone_number: str | None = Field(default=None, max_length=32)
    escalation_number: str | None = Field(default=None, max_length=32)
    api_key: str | None = Field(default=None, max_length=256)
    greeting_en: str | None = Field(default=None, max_length=500)
    greeting_hi: str | None = Field(default=None, max_length=500)

    @field_validator("phone_number", "escalation_number")
    @classmethod
    def _validate_numbers(cls, value: str | None) -> str | None:
        # escalation_number is dialed verbatim inside TwiML <Dial>, so it must be E.164.
        return _optional_e164(value)


class AgentUpdate(BaseModel):
    """Partial update payload for multi-tenant voice agent profiles."""

    name: str | None = Field(default=None, min_length=1, max_length=256)
    description: str | None = Field(default=None, max_length=1000)
    system_prompt: str | None = Field(default=None, min_length=1, max_length=16384)
    voice_english: str | None = Field(default=None, max_length=50)
    voice_hindi: str | None = Field(default=None, max_length=50)
    language_mode: str | None = Field(default=None, max_length=20)
    phone_number: str | None = Field(default=None, max_length=32)
    escalation_number: str | None = Field(default=None, max_length=32)
    api_key: str | None = Field(default=None, max_length=256)
    greeting_en: str | None = Field(default=None, max_length=500)
    greeting_hi: str | None = Field(default=None, max_length=500)
    is_active: bool | None = None

    @field_validator("phone_number", "escalation_number")
    @classmethod
    def _validate_numbers(cls, value: str | None) -> str | None:
        # escalation_number is dialed verbatim inside TwiML <Dial>, so it must be E.164.
        return _optional_e164(value)


@router.get("/agents")
async def list_agents(
    tenant_id: str | None = Query(default=None, max_length=64),
    _principal: AuthPrincipal = Depends(require_viewer),
) -> dict[str, Any]:
    """List all active agents (optionally scoped by tenant_id)."""
    if settings.is_production:
        if tenant_id is not None and tenant_id != settings.DEPLOYMENT_TENANT_ID:
            raise HTTPException(status_code=403, detail="Outside deployment scope")
        tenant_id = settings.DEPLOYMENT_TENANT_ID
    agents = await CRMService.get_all_agents(tenant_id=tenant_id)
    return {"agents": agents}


@router.get("/agents/{agent_id}")
async def get_agent(
    agent_id: str,
    _principal: AuthPrincipal = Depends(require_viewer),
) -> dict[str, Any]:
    """Get a specific agent by ID."""
    agent = await CRMService.get_agent(agent_id)
    if not agent or (
        settings.is_production and agent.get("tenant_id") != settings.DEPLOYMENT_TENANT_ID
    ):
        raise HTTPException(status_code=404, detail="Agent not found")
    return agent


@router.post("/agents", status_code=201)
async def create_agent(
    req: AgentCreate,
    _principal: AuthPrincipal = Depends(require_admin),
) -> dict[str, Any]:
    """Create a new multi-tenant agent profile (admin only)."""
    if not settings.db_configured:
        raise HTTPException(status_code=503, detail="Database not configured")

    try:
        clean_name = sanitize_input_text(req.name, max_length=settings.MAX_AGENT_NAME_LENGTH)
        clean_prompt = sanitize_input_text(
            req.system_prompt,
            max_length=settings.MAX_SYSTEM_PROMPT_LENGTH,
        )
        clean_tenant = sanitize_input_text(req.tenant_id, max_length=64)
        if settings.is_production and clean_tenant != settings.DEPLOYMENT_TENANT_ID:
            raise HTTPException(status_code=403, detail="Outside deployment scope")
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    from app.db.session import AsyncSessionLocal
    from app.models.call import Agent

    if AsyncSessionLocal is None:
        raise HTTPException(status_code=503, detail="Database session not initialized")

    async with AsyncSessionLocal() as db:
        agent = Agent(
            tenant_id=clean_tenant,
            name=clean_name,
            description=req.description,
            system_prompt=clean_prompt,
            voice_english=req.voice_english,
            voice_hindi=req.voice_hindi,
            language_mode=req.language_mode,
            phone_number=req.phone_number or None,
            escalation_number=req.escalation_number or None,
            api_key_hash=hash_api_key(req.api_key) if req.api_key else None,
            greeting_en=req.greeting_en,
            greeting_hi=req.greeting_hi,
        )
        db.add(agent)
        await db.commit()
        clear_agent_cache()
        return CRMService._agent_to_dict(agent)


@router.patch("/agents/{agent_id}")
async def update_agent(
    agent_id: str,
    req: AgentUpdate,
    _principal: AuthPrincipal = Depends(require_admin),
) -> dict[str, Any]:
    """Update multi-tenant agent settings (admin only)."""
    if not settings.db_configured:
        raise HTTPException(status_code=503, detail="Database not configured")

    try:
        agent_uuid = uuid.UUID(agent_id)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="Invalid agent_id UUID") from exc

    from sqlalchemy import select

    from app.db.session import AsyncSessionLocal
    from app.models.call import Agent

    if AsyncSessionLocal is None:
        raise HTTPException(status_code=503, detail="Database session not initialized")

    async with AsyncSessionLocal() as db:
        agent = await db.scalar(
            select(Agent).where(
                Agent.id == agent_uuid,
                *(
                    (Agent.tenant_id == settings.DEPLOYMENT_TENANT_ID,)
                    if settings.is_production
                    else ()
                ),
            )
        )
        if agent is None:
            raise HTTPException(status_code=404, detail="Agent not found")

        try:
            if req.name is not None:
                agent.name = sanitize_input_text(
                    req.name, max_length=settings.MAX_AGENT_NAME_LENGTH
                )
            if req.system_prompt is not None:
                agent.system_prompt = sanitize_input_text(
                    req.system_prompt,
                    max_length=settings.MAX_SYSTEM_PROMPT_LENGTH,
                )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

        if req.description is not None:
            agent.description = req.description
        if req.voice_english is not None:
            agent.voice_english = req.voice_english
        if req.voice_hindi is not None:
            agent.voice_hindi = req.voice_hindi
        if req.language_mode is not None:
            agent.language_mode = req.language_mode
        if req.phone_number is not None:
            agent.phone_number = req.phone_number or None
        if req.escalation_number is not None:
            agent.escalation_number = req.escalation_number or None
        if req.api_key is not None:
            agent.api_key_hash = hash_api_key(req.api_key) if req.api_key else None
        if req.greeting_en is not None:
            agent.greeting_en = req.greeting_en
        if req.greeting_hi is not None:
            agent.greeting_hi = req.greeting_hi
        if req.is_active is not None:
            agent.is_active = req.is_active

        await db.commit()
        clear_agent_cache()
        return CRMService._agent_to_dict(agent)


@router.delete("/agents/{agent_id}")
async def deactivate_agent(
    agent_id: str,
    _principal: AuthPrincipal = Depends(require_admin),
) -> dict[str, Any]:
    """Soft-deactivate an agent profile (admin only)."""
    if not settings.db_configured:
        raise HTTPException(status_code=503, detail="Database not configured")

    try:
        agent_uuid = uuid.UUID(agent_id)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="Invalid agent_id UUID") from exc

    from sqlalchemy import select

    from app.db.session import AsyncSessionLocal
    from app.models.call import Agent

    if AsyncSessionLocal is None:
        raise HTTPException(status_code=503, detail="Database session not initialized")

    async with AsyncSessionLocal() as db:
        agent = await db.scalar(
            select(Agent).where(
                Agent.id == agent_uuid,
                *(
                    (Agent.tenant_id == settings.DEPLOYMENT_TENANT_ID,)
                    if settings.is_production
                    else ()
                ),
            )
        )
        if agent is None:
            raise HTTPException(status_code=404, detail="Agent not found")
        agent.is_active = False
        await db.commit()
        clear_agent_cache()
        return {"id": str(agent.id), "is_active": False}
