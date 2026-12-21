"""Structured trace context and OpenTelemetry tracer management."""

from __future__ import annotations

import contextvars
import uuid

import structlog
from opentelemetry import trace
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import (
    ConsoleSpanExporter,
    SimpleSpanProcessor,
    SpanExporter,
)
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from app.core.config import Settings, settings

trace_id_var: contextvars.ContextVar[str] = contextvars.ContextVar("trace_id", default="")
call_sid_var: contextvars.ContextVar[str] = contextvars.ContextVar("call_sid", default="")

_tracer_provider: TracerProvider | None = None
_memory_exporter: InMemorySpanExporter | None = None
_tracer: trace.Tracer | None = None


def configure_tracing(
    cfg: Settings | None = None,
) -> tuple[TracerProvider, InMemorySpanExporter | None]:
    """Initialize OpenTelemetry TracerProvider according to ``cfg.OTEL_EXPORTER``."""
    global _tracer_provider, _memory_exporter, _tracer
    active_cfg = cfg if cfg is not None else settings

    resource = Resource.create(
        {
            "service.name": active_cfg.OTEL_SERVICE_NAME,
            "service.version": active_cfg.APP_VERSION,
            "deployment.environment": active_cfg.APP_ENV,
        }
    )
    provider = TracerProvider(resource=resource)
    mem_exporter: InMemorySpanExporter | None = None

    if active_cfg.OTEL_ENABLED and active_cfg.OTEL_EXPORTER != "none":
        exporter: SpanExporter
        if active_cfg.OTEL_EXPORTER == "memory":
            mem_exporter = InMemorySpanExporter()
            exporter = mem_exporter
        elif active_cfg.OTEL_EXPORTER == "console":
            exporter = ConsoleSpanExporter()
        elif active_cfg.OTEL_EXPORTER == "otlp":
            from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter

            endpoint = active_cfg.OTEL_OTLP_ENDPOINT
            exporter = OTLPSpanExporter(endpoint=endpoint) if endpoint else OTLPSpanExporter()
        else:  # pragma: no cover
            raise ValueError(f"Unsupported OTEL_EXPORTER: {active_cfg.OTEL_EXPORTER}")
        provider.add_span_processor(SimpleSpanProcessor(exporter))

    _tracer_provider = provider
    _memory_exporter = mem_exporter
    _tracer = provider.get_tracer(active_cfg.OTEL_SERVICE_NAME, active_cfg.APP_VERSION)
    return provider, mem_exporter


def get_tracer() -> trace.Tracer:
    """Return active OpenTelemetry tracer, lazily initializing if needed."""
    global _tracer
    if _tracer is None:
        configure_tracing(settings)
    if _tracer is None:
        raise RuntimeError("OpenTelemetry tracer failed to initialize")
    return _tracer


def get_memory_exporter() -> InMemorySpanExporter | None:
    """Return the in-memory span exporter when ``OTEL_EXPORTER=memory``."""
    if _tracer is None:
        configure_tracing(settings)
    return _memory_exporter


def shutdown_tracing() -> None:
    """Flush and shut down the configured TracerProvider."""
    global _tracer_provider, _memory_exporter, _tracer
    if _tracer_provider is not None:
        _tracer_provider.shutdown()
    _tracer_provider = None
    _memory_exporter = None
    _tracer = None


def bind_call_context(call_sid: str) -> str:
    """Bind trace_id and call_sid into structlog and contextvars."""
    trace_id = uuid.uuid4().hex[:16]
    trace_id_var.set(trace_id)
    call_sid_var.set(call_sid)
    structlog.contextvars.clear_contextvars()
    structlog.contextvars.bind_contextvars(trace_id=trace_id, call_sid=call_sid)
    return trace_id


def clear_call_context() -> None:
    """Clear call-scoped contextvars."""
    structlog.contextvars.clear_contextvars()
    trace_id_var.set("")
    call_sid_var.set("")
