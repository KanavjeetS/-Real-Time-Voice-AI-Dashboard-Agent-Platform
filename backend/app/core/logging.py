"""AI Calling Agent — Structured PII-Redacting Logging Configuration."""

from __future__ import annotations

import logging
from collections.abc import MutableMapping
from typing import Any

import structlog

from app.core.config import settings
from app.core.security import redact_pii, sanitize_dict


def _redact_pii_processor(
    _logger: object,
    _method_name: str,
    event_dict: MutableMapping[str, Any],
) -> MutableMapping[str, Any]:
    """Redact phone numbers, transcripts, tokens, and secrets across all log events."""
    if "event" in event_dict and isinstance(event_dict["event"], str):
        event_dict["event"] = redact_pii(event_dict["event"])
    cleaned = sanitize_dict(event_dict)
    event_dict.clear()
    event_dict.update(cleaned)
    return event_dict


def configure_logging() -> None:
    """Configure structlog with mandatory PII/secret redaction."""
    log_level = getattr(logging, settings.LOG_LEVEL.upper(), logging.INFO)

    processors: list[structlog.types.Processor] = [
        structlog.contextvars.merge_contextvars,
        structlog.processors.add_log_level,
        structlog.processors.TimeStamper(fmt="iso", utc=True),
        structlog.processors.StackInfoRenderer(),
    ]
    if settings.is_production:
        # JSON logs need the traceback rendered to a string field before serialisation.
        processors += [
            structlog.processors.format_exc_info,
            _redact_pii_processor,
            structlog.processors.JSONRenderer(),
        ]
    else:
        # ConsoleRenderer formats exc_info itself; adding format_exc_info as well makes
        # structlog warn on every logged exception.
        processors += [_redact_pii_processor, structlog.dev.ConsoleRenderer(colors=True)]

    structlog.configure(
        processors=processors,
        wrapper_class=structlog.make_filtering_bound_logger(log_level),
        context_class=dict,
        logger_factory=structlog.PrintLoggerFactory(),
        cache_logger_on_first_use=True,
    )

    for logger_name in ("uvicorn.access", "httpx", "httpcore"):
        logging.getLogger(logger_name).setLevel(logging.WARNING)
