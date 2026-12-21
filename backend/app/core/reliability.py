"""Reliability primitives: async timeout, jittered exponential retry, and circuit breaker."""

from __future__ import annotations

import asyncio
import inspect
import random
import threading
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from enum import StrEnum
from typing import Any, cast, overload


class CircuitState(StrEnum):
    """States for the circuit breaker finite state machine."""

    CLOSED = "CLOSED"
    OPEN = "OPEN"
    HALF_OPEN = "HALF_OPEN"


class CircuitOpenError(RuntimeError):
    """Raised when a circuit breaker blocks execution in OPEN or saturated HALF_OPEN state."""


class ExecutionTimeoutError(TimeoutError):
    """Raised when an operation exceeds its configured execution timeout."""


@dataclass(frozen=True, slots=True)
class RetryPolicy:
    """Bounded exponential backoff retry configuration with jitter."""

    max_attempts: int = 2
    base_delay_sec: float = 0.05
    max_delay_sec: float = 0.5
    jitter_ratio: float = 0.25

    def __post_init__(self) -> None:
        if self.max_attempts < 1:
            raise ValueError("max_attempts must be >= 1")
        if self.base_delay_sec < 0.0:
            raise ValueError("base_delay_sec must be >= 0")
        if self.max_delay_sec < self.base_delay_sec:
            raise ValueError("max_delay_sec must be >= base_delay_sec")
        if not 0.0 <= self.jitter_ratio <= 1.0:
            raise ValueError("jitter_ratio must be in [0.0, 1.0]")

    def compute_delay(self, attempt: int, rng: random.Random | None = None) -> float:
        """Compute bounded jittered backoff delay for 1-indexed failure ``attempt``."""
        if attempt < 1:
            raise ValueError("attempt must be >= 1")
        exponent = float(2 ** (attempt - 1))
        raw = min(self.max_delay_sec, self.base_delay_sec * exponent)
        if self.jitter_ratio == 0.0 or raw == 0.0:
            return raw
        generator = rng if rng is not None else random.SystemRandom()
        factor = 1.0 + generator.uniform(-self.jitter_ratio, self.jitter_ratio)
        return max(0.0, min(self.max_delay_sec, raw * factor))


class CircuitBreaker:
    """Thread-safe circuit breaker with injectable monotonic clock."""

    def __init__(
        self,
        name: str,
        *,
        failure_threshold: int = 5,
        recovery_timeout_sec: float = 15.0,
        half_open_max_calls: int = 2,
        clock: Callable[[], float] = time.monotonic,
        on_state_change: Callable[[CircuitState], None] | None = None,
    ) -> None:
        if failure_threshold < 1:
            raise ValueError("failure_threshold must be >= 1")
        if recovery_timeout_sec <= 0.0:
            raise ValueError("recovery_timeout_sec must be > 0")
        if half_open_max_calls < 1:
            raise ValueError("half_open_max_calls must be >= 1")

        self.name = name
        self._failure_threshold = failure_threshold
        self._recovery_timeout_sec = recovery_timeout_sec
        self._half_open_max_calls = half_open_max_calls
        self._clock = clock
        self._on_state_change = on_state_change

        self._lock = threading.Lock()
        self._state: CircuitState = CircuitState.CLOSED
        self._consecutive_failures = 0
        self._opened_at: float | None = None
        self._half_open_inflight = 0
        self._half_open_successes = 0

    def _set_state_locked(self, new_state: CircuitState) -> None:
        if self._state != new_state:
            self._state = new_state
            if self._on_state_change is not None:
                self._on_state_change(new_state)

    def _refresh_state_locked(self) -> CircuitState:
        if (
            self._state == CircuitState.OPEN
            and self._opened_at is not None
            and (self._clock() - self._opened_at) >= self._recovery_timeout_sec
        ):
            self._half_open_inflight = 0
            self._half_open_successes = 0
            self._set_state_locked(CircuitState.HALF_OPEN)
        return self._state

    @property
    def state(self) -> CircuitState:
        """Current circuit breaker state after evaluating recovery window."""
        with self._lock:
            return self._refresh_state_locked()

    def before_call(self) -> None:
        """Verify whether a call may proceed; transition OPEN -> HALF_OPEN when due."""
        with self._lock:
            current = self._refresh_state_locked()
            if current == CircuitState.OPEN:
                raise CircuitOpenError(f"Circuit breaker '{self.name}' is OPEN")
            if current == CircuitState.HALF_OPEN:
                if self._half_open_inflight >= self._half_open_max_calls:
                    raise CircuitOpenError(
                        f"Circuit breaker '{self.name}' HALF_OPEN probe capacity exhausted"
                    )
                self._half_open_inflight += 1

    def record_success(self) -> None:
        """Record a successful call and close the breaker if healthy."""
        with self._lock:
            self._consecutive_failures = 0
            if self._state == CircuitState.HALF_OPEN:
                self._half_open_inflight = max(0, self._half_open_inflight - 1)
                self._half_open_successes += 1
                self._opened_at = None
                self._set_state_locked(CircuitState.CLOSED)
            elif self._state == CircuitState.OPEN:
                self._opened_at = None
                self._set_state_locked(CircuitState.CLOSED)

    def record_failure(self) -> None:
        """Record a failed call and trip to OPEN when threshold is reached."""
        with self._lock:
            if self._state == CircuitState.HALF_OPEN:
                self._half_open_inflight = max(0, self._half_open_inflight - 1)
                self._opened_at = self._clock()
                self._consecutive_failures = self._failure_threshold
                self._set_state_locked(CircuitState.OPEN)
                return

            self._consecutive_failures += 1
            if self._consecutive_failures >= self._failure_threshold:
                self._opened_at = self._clock()
                self._set_state_locked(CircuitState.OPEN)

    def record_cancelled(self) -> None:
        """Release a HALF_OPEN probe slot for a call that was cancelled by the caller.

        Cancellation (e.g. barge-in aborting an in-flight LLM request) says nothing about the
        dependency's health, so it must neither count as a failure nor as a success.
        """
        with self._lock:
            if self._state == CircuitState.HALF_OPEN:
                self._half_open_inflight = max(0, self._half_open_inflight - 1)

    def reset(self) -> None:
        """Reset breaker back to CLOSED."""
        with self._lock:
            self._consecutive_failures = 0
            self._opened_at = None
            self._half_open_inflight = 0
            self._half_open_successes = 0
            self._set_state_locked(CircuitState.CLOSED)

    def snapshot(self) -> dict[str, Any]:
        """Return a thread-safe diagnostic snapshot of breaker state."""
        with self._lock:
            current = self._refresh_state_locked()
            return {
                "name": self.name,
                "state": current.value,
                "consecutive_failures": self._consecutive_failures,
                "failure_threshold": self._failure_threshold,
                "recovery_timeout_sec": self._recovery_timeout_sec,
            }


@overload
async def execute_with_reliability[T](
    fn: Callable[[], Awaitable[T]],
    *,
    timeout_sec: float,
    retry_policy: RetryPolicy,
    circuit_breaker: CircuitBreaker | None = None,
    retry_on: tuple[type[BaseException], ...] = (TimeoutError, ConnectionError, OSError),
    rng: random.Random | None = None,
    on_retry: Callable[[int, BaseException], None] | None = None,
) -> T: ...


@overload
async def execute_with_reliability[T](
    fn: Callable[[], T],
    *,
    timeout_sec: float,
    retry_policy: RetryPolicy,
    circuit_breaker: CircuitBreaker | None = None,
    retry_on: tuple[type[BaseException], ...] = (TimeoutError, ConnectionError, OSError),
    rng: random.Random | None = None,
    on_retry: Callable[[int, BaseException], None] | None = None,
) -> T: ...


async def execute_with_reliability[T](
    fn: Callable[[], T] | Callable[[], Awaitable[T]],
    *,
    timeout_sec: float,
    retry_policy: RetryPolicy,
    circuit_breaker: CircuitBreaker | None = None,
    retry_on: tuple[type[BaseException], ...] = (TimeoutError, ConnectionError, OSError),
    rng: random.Random | None = None,
    on_retry: Callable[[int, BaseException], None] | None = None,
) -> T:
    """Execute sync or async ``fn`` with circuit breaker, timeout, and exponential backoff."""
    if timeout_sec <= 0.0:
        raise ValueError("timeout_sec must be > 0")

    last_exc: BaseException | None = None
    for attempt in range(1, retry_policy.max_attempts + 1):
        if circuit_breaker is not None:
            circuit_breaker.before_call()

        try:
            if inspect.iscoroutinefunction(fn):
                coro = cast(Callable[[], Awaitable[T]], fn)()
            else:
                sync_fn = cast(Callable[[], T], fn)
                coro = asyncio.to_thread(sync_fn)
            result = await asyncio.wait_for(coro, timeout=timeout_sec)
        except TimeoutError as exc:
            timeout_exc = ExecutionTimeoutError(f"Operation timed out after {timeout_sec:.3f}s")
            timeout_exc.__cause__ = exc
            if circuit_breaker is not None:
                circuit_breaker.record_failure()
            last_exc = timeout_exc
            if attempt >= retry_policy.max_attempts or not isinstance(timeout_exc, retry_on):
                raise timeout_exc from exc
        except asyncio.CancelledError:
            if circuit_breaker is not None:
                circuit_breaker.record_cancelled()
            raise
        except BaseException as exc:
            if circuit_breaker is not None:
                circuit_breaker.record_failure()
            last_exc = exc
            if attempt >= retry_policy.max_attempts or not isinstance(exc, retry_on):
                raise
        else:
            if circuit_breaker is not None:
                circuit_breaker.record_success()
            return result

        if on_retry is not None and last_exc is not None:
            on_retry(attempt, last_exc)
        delay = retry_policy.compute_delay(attempt, rng=rng)
        if delay > 0.0:
            await asyncio.sleep(delay)

    if last_exc is None:  # pragma: no cover
        raise RuntimeError("Retry loop terminated unexpectedly")
    raise last_exc  # pragma: no cover


llm_circuit_breaker = CircuitBreaker("groq_llm", failure_threshold=5, recovery_timeout_sec=15.0)
stt_circuit_breaker = CircuitBreaker("stt", failure_threshold=5, recovery_timeout_sec=15.0)
