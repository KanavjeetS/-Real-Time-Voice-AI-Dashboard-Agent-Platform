"""AI Calling Agent — FastAPI Application Entry Point."""

from __future__ import annotations

import os
import re
import time
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager

import structlog
from fastapi import FastAPI, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from app.api.routes import (
    agents,
    analytics,
    auth,
    calls,
    dashboard,
    debug,
    dnc,
    health,
    recordings,
    simulator_routes,
    ws_twilio,
)
from app.core.config import settings
from app.core.errors import DependencyUnavailableError, record_dependency_failure
from app.core.logging import configure_logging
from app.core.security import redact_pii
from app.db.redis_client import close_redis
from app.db.session import close_db, init_db
from app.observability.tracing import configure_tracing, get_tracer, shutdown_tracing

# Required on Windows when loading UTF-8 vocab assets.
os.environ.setdefault("PYTHONUTF8", "1")

configure_logging()
log = structlog.get_logger()

_SAFE_REQUEST_ID_RE = re.compile(r"^[A-Za-z0-9\-_.]{1,64}$")


def _normalize_request_id(raw_id: str | None) -> str:
    if raw_id is not None and _SAFE_REQUEST_ID_RE.match(raw_id.strip()):
        return raw_id.strip()
    return uuid.uuid4().hex


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    """Startup and shutdown lifecycle."""
    configure_tracing(settings)
    if settings.using_dev_secret_fallback:
        log.warning(
            "security.dev_secret_key_fallback",
            hint="Set SECRET_KEY in .env; non-prod deterministic fallback active.",
        )
    log.info(
        "vahanai.startup",
        env=settings.APP_ENV,
        tier=settings.MODEL_TIER,
        llm_provider=settings.effective_llm_provider,
        stt_provider=settings.effective_stt_provider,
    )
    await init_db()
    if settings.STARTUP_WARM_MODELS and settings.synthetic_media_enabled:
        from app.services.tts import TTSService

        await TTSService.warm_up()
        log.info("vahanai.models_warmed")
    elif settings.STARTUP_WARM_MODELS:
        log.warning("vahanai.external_provider_warmup_disabled")
    yield
    log.info("vahanai.shutdown")
    await close_db()
    await close_redis()
    shutdown_tracing()


app = FastAPI(
    title="AI Calling Agent API",
    version=settings.APP_VERSION,
    description="Bilingual AI Voice Calling Agent — Loan Follow-Up & Customer Support",
    lifespan=lifespan,
    docs_url="/docs" if not settings.is_production else None,
    redoc_url=None,
)


@app.exception_handler(RequestValidationError)
async def _validation_error_handler(
    request: Request,
    exc: RequestValidationError,
) -> JSONResponse:
    req_id = getattr(request.state, "request_id", "-")
    first_err = exc.errors()[0] if exc.errors() else {"msg": "Invalid request"}
    safe_detail = redact_pii(str(first_err.get("msg", "Invalid request")))
    return JSONResponse(
        status_code=422,
        content={"error": "validation_error", "detail": safe_detail, "request_id": req_id},
    )


@app.exception_handler(DependencyUnavailableError)
async def _dependency_unavailable_handler(
    request: Request,
    exc: DependencyUnavailableError,
) -> JSONResponse:
    """Map typed dependency outages (CRM, DNC registry) to 503 with Retry-After."""
    req_id = getattr(request.state, "request_id", "-")
    return JSONResponse(
        status_code=503,
        content={
            "error": "dependency_unavailable",
            "dependency": exc.dependency,
            "detail": f"{exc.dependency} is temporarily unavailable; retry shortly.",
            "request_id": req_id,
        },
        headers={"Retry-After": "30"},
    )


@app.exception_handler(SQLAlchemyError)
async def _database_error_handler(request: Request, exc: SQLAlchemyError) -> JSONResponse:
    """Last-resort mapping for database errors raised directly from route handlers.

    Driver messages can contain SQL and connection details, so they are logged server-side
    and never returned to the client.
    """
    req_id = getattr(request.state, "request_id", "-")
    if isinstance(exc, IntegrityError):
        return JSONResponse(
            status_code=409,
            content={
                "error": "conflict",
                "detail": "The change conflicts with existing data.",
                "request_id": req_id,
            },
        )
    record_dependency_failure("crm", "route_query")
    log.error(
        "db.route_error",
        path=request.url.path,
        error_type=type(exc).__name__,
        error=str(exc),
        request_id=req_id,
    )
    return JSONResponse(
        status_code=503,
        content={
            "error": "dependency_unavailable",
            "dependency": "crm",
            "detail": "crm is temporarily unavailable; retry shortly.",
            "request_id": req_id,
        },
        headers={"Retry-After": "30"},
    )


@app.middleware("http")
async def _request_context_middleware(
    request: Request,
    call_next: Callable[[Request], Awaitable[Response]],
) -> Response:
    req_id = _normalize_request_id(request.headers.get("X-Request-ID"))
    request.state.request_id = req_id
    start = time.perf_counter()

    content_length_raw = request.headers.get("Content-Length")
    if content_length_raw is not None:
        try:
            content_length = int(content_length_raw)
        except ValueError:
            content_length = -1
        if content_length > settings.MAX_BODY_BYTES:
            resp = JSONResponse(
                status_code=413,
                content={
                    "error": "payload_too_large",
                    "detail": f"Payload exceeds max_body_bytes={settings.MAX_BODY_BYTES}",
                    "request_id": req_id,
                },
            )
            resp.headers["X-Request-ID"] = req_id
            return resp

    if request.method in ("POST", "PUT", "PATCH"):
        body = await request.body()
        if len(body) > settings.MAX_BODY_BYTES:
            resp = JSONResponse(
                status_code=413,
                content={
                    "error": "payload_too_large",
                    "detail": f"Payload exceeds max_body_bytes={settings.MAX_BODY_BYTES}",
                    "request_id": req_id,
                },
            )
            resp.headers["X-Request-ID"] = req_id
            return resp

    tracer = get_tracer()
    with tracer.start_as_current_span(f"{request.method} {request.url.path}"):
        response = await call_next(request)
        response.headers["X-Request-ID"] = req_id
        duration_ms = round((time.perf_counter() - start) * 1000.0, 2)
        log.debug(
            "http.request",
            method=request.method,
            path=request.url.path,
            status_code=response.status_code,
            duration_ms=duration_ms,
            request_id=req_id,
        )
        return response


# ── Tight Explicit CORS (no wildcard *.vercel.app with allow_credentials=True) ──
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type", "X-API-Key", "X-Request-ID"],
)


# ── Prometheus metrics ────────────────────────
@app.get("/metrics", include_in_schema=False)
async def metrics_endpoint() -> Response:
    """Prometheus metrics exposition endpoint."""
    return Response(content=generate_latest(), media_type=CONTENT_TYPE_LATEST)


# ── Routers ───────────────────────────────────
app.include_router(health.router, tags=["Health"])
app.include_router(auth.router, prefix="/api/v1", tags=["Auth"])
app.include_router(calls.router, prefix="/api/v1", tags=["Calls"])
app.include_router(dnc.router, prefix="/api/v1", tags=["DNC"])
app.include_router(recordings.router, prefix="/api/v1", tags=["Recordings"])
app.include_router(dashboard.router, prefix="/api/v1", tags=["Dashboard"])
app.include_router(analytics.router, prefix="/api/v1", tags=["Analytics"])
app.include_router(agents.router, prefix="/api/v1", tags=["Agents"])
app.include_router(simulator_routes.router, prefix="/api/v1", tags=["Simulator"])
app.include_router(ws_twilio.router, prefix="/api/v1", tags=["Twilio WebSocket"])

if not settings.is_production:
    app.include_router(debug.router, prefix="/api/v1/debug", tags=["Debug"])
