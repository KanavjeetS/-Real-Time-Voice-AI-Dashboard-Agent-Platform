"""API endpoint to trigger offline synthetic-audio WebSocket call simulations."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from simulator.run import run_simulation_batch

from app.core.config import settings
from app.core.security import AuthPrincipal, require_operator

router = APIRouter()


class SimulatorRunRequest(BaseModel):
    """Configuration for launching an offline simulator run."""

    calls: int = Field(default=5, ge=1, le=100)
    concurrency: int = Field(default=2, ge=1, le=10)
    seed: int = Field(default=42)


@router.post("/simulator/run")
async def trigger_simulator_run(
    request: Request,
    payload: SimulatorRunRequest,
    _principal: AuthPrincipal = Depends(require_operator),
) -> dict[str, Any]:
    """Run synthetic audio WS simulation batch (operator+ only)."""
    if not settings.synthetic_media_enabled:
        raise HTTPException(
            status_code=503, detail="Synthetic simulator requires offline providers"
        )
    if payload.calls > 50 and request.app is not None:
        raise HTTPException(status_code=422, detail="Maximum 50 calls via HTTP API")
    return await run_simulation_batch(
        num_calls=payload.calls,
        concurrency=payload.concurrency,
        seed=payload.seed,
    )
