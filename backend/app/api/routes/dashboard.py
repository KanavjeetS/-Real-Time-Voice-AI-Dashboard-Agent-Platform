"""AI Calling Agent — Dashboard API Routes."""

from __future__ import annotations

from typing import Any

import structlog
from fastapi import APIRouter, Depends, Query

from app.core.config import settings
from app.core.errors import DB_ERRORS, CRMUnavailableError, record_dependency_failure
from app.core.security import AuthPrincipal, require_viewer
from app.services.crm import CRMService

log = structlog.get_logger()
router = APIRouter()


@router.get("/dashboard/stats")
async def dashboard_stats(
    _principal: AuthPrincipal = Depends(require_viewer),
) -> dict[str, Any]:
    """Return aggregated dashboard metrics."""
    return await CRMService.get_dashboard_stats()


@router.get("/crm/leads")
async def list_leads(
    limit: int = Query(default=50, ge=1, le=200),
    _principal: AuthPrincipal = Depends(require_viewer),
) -> dict[str, Any]:
    """List CRM leads."""
    if not settings.db_configured:
        return {"leads": [], "warning": "Database not configured"}

    from sqlalchemy import select

    from app.db.session import AsyncSessionLocal
    from app.models.call import Lead

    if AsyncSessionLocal is None:
        return {"leads": [], "warning": "Database session not initialized"}

    try:
        async with AsyncSessionLocal() as db:
            result = await db.execute(select(Lead).order_by(Lead.created_at.desc()).limit(limit))
            leads = result.scalars().all()
    except DB_ERRORS as exc:
        # Previously the raw driver message (which can contain SQL and connection details)
        # was returned to any viewer; now it is logged server-side and the client gets 503.
        record_dependency_failure("crm", "list_leads")
        log.error("crm.operation_failed", operation="list_leads", error_type=type(exc).__name__)
        raise CRMUnavailableError("list_leads", exc) from exc
    return {
        "leads": [
            {
                "id": str(lead.id),
                "phone": lead.phone,
                "name": lead.name,
                "status": lead.status,
                "loan_type": lead.loan_type,
                "loan_amount": float(lead.loan_amount) if lead.loan_amount else None,
                "callback_time": lead.callback_time,
            }
            for lead in leads
        ]
    }
