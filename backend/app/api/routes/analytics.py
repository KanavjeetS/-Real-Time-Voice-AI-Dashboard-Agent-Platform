"""Layer 3 — Analytics & latency reporting."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends

from app.core.security import AuthPrincipal, require_viewer
from app.observability.latency import LatencyAggregator
from app.services.crm import CRMService

router = APIRouter()


@router.get("/analytics/latency")
async def latency_breakdown(
    _principal: AuthPrincipal = Depends(require_viewer),
) -> dict[str, Any]:
    """Latency breakdown for dashboard (STT, LLM, TTS, playback, p50/p95)."""
    return LatencyAggregator.summary()


@router.get("/analytics/overview")
async def analytics_overview(
    _principal: AuthPrincipal = Depends(require_viewer),
) -> dict[str, Any]:
    """Combined CRM stats + latency metrics."""
    stats = await CRMService.get_dashboard_stats()
    latency = LatencyAggregator.summary()
    return {
        "crm": stats,
        "latency": latency,
        "architecture_version": "4-layer-v2",
    }
