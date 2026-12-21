"""Typed failure modes for external dependencies (database, Redis, Twilio, Slack).

Every module that talks to an external system catches only the exception families listed
here, records a ``vahanai_dependency_failures_total`` sample, and then either re-raises a
:class:`DependencyUnavailableError` subclass (so the HTTP layer answers ``503``) or degrades
explicitly where the live call must keep running. Programming errors (``TypeError``,
``KeyError``, ...) are never swallowed by these handlers.
"""

from __future__ import annotations

from typing import Final

from groq import GroqError
from redis.exceptions import RedisError
from sqlalchemy.exc import SQLAlchemyError

from app.core.reliability import CircuitOpenError
from app.observability.latency import DEPENDENCY_FAILURES

DB_ERRORS: Final[tuple[type[Exception], ...]] = (SQLAlchemyError, OSError, TimeoutError)
"""Errors raised when the CRM database is unreachable, times out, or rejects a statement."""

REDIS_ERRORS: Final[tuple[type[Exception], ...]] = (RedisError, OSError, TimeoutError)
"""Errors raised when Redis is unreachable or a command fails."""


LLM_PROVIDER_ERRORS: Final[tuple[type[Exception], ...]] = (
    GroqError,
    CircuitOpenError,
    TimeoutError,
    OSError,
    IndexError,  # an empty ``choices`` list from the provider
)
"""Errors from the hosted LLM/STT provider: API errors, open breaker, timeouts, transport."""


class DependencyUnavailableError(Exception):
    """An external dependency failed; the caller should degrade or answer 503."""

    dependency: str = "dependency"

    def __init__(self, operation: str, cause: BaseException | None = None) -> None:
        self.operation = operation
        self.cause_type = type(cause).__name__ if cause is not None else None
        super().__init__(f"{self.dependency} unavailable during {operation}")


class CRMUnavailableError(DependencyUnavailableError):
    """The CRM database could not complete an operation."""

    dependency = "crm"


class DNCCheckUnavailableError(DependencyUnavailableError):
    """The Do-Not-Call registry could not be consulted, so dialing must not proceed."""

    dependency = "dnc"


class RedisNotConfiguredError(RuntimeError):
    """``REDIS_URL`` is empty, so Redis-backed features run in local fallback mode."""


def record_dependency_failure(dependency: str, operation: str) -> None:
    """Increment the Prometheus counter for a failed dependency call."""
    DEPENDENCY_FAILURES.labels(dependency=dependency, operation=operation).inc()
