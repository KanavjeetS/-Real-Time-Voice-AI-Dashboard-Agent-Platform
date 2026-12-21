"""Circuit breaker, retry/timeout wrapper, phone normalisation and language resolution."""

from __future__ import annotations

import asyncio
import random
from datetime import UTC, datetime

import pytest

from app.core.config import settings
from app.core.reliability import (
    CircuitBreaker,
    CircuitOpenError,
    CircuitState,
    ExecutionTimeoutError,
    RetryPolicy,
    execute_with_reliability,
)
from app.utils.language import language_from_transcript, resolve_conversation_language
from app.utils.phone import (
    format_twilio_error,
    is_within_indian_calling_hours,
    normalize_phone_e164,
)


class _Clock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


# ── Circuit breaker ───────────────────────────────────────────────────────


def test_breaker_open_half_open_closed_cycle() -> None:
    clock = _Clock()
    changes: list[CircuitState] = []
    breaker = CircuitBreaker(
        "t",
        failure_threshold=2,
        recovery_timeout_sec=10.0,
        half_open_max_calls=1,
        clock=clock,
        on_state_change=changes.append,
    )
    breaker.record_failure()
    assert breaker.snapshot()["state"] == "CLOSED"
    breaker.record_failure()
    assert breaker.snapshot()["state"] == "OPEN"
    with pytest.raises(CircuitOpenError):
        breaker.before_call()

    clock.now = 10.0
    breaker.before_call()  # first probe allowed
    with pytest.raises(CircuitOpenError, match="probe capacity"):
        breaker.before_call()
    breaker.record_failure()  # failed probe re-opens
    assert breaker.snapshot()["state"] == "OPEN"

    clock.now = 20.0
    breaker.before_call()
    breaker.record_success()
    assert breaker.snapshot()["state"] == "CLOSED"
    assert changes == [
        CircuitState.OPEN,
        CircuitState.HALF_OPEN,
        CircuitState.OPEN,
        CircuitState.HALF_OPEN,
        CircuitState.CLOSED,
    ]
    snap = breaker.snapshot()
    assert snap["state"] == "CLOSED"
    assert snap["consecutive_failures"] == 0


def test_breaker_rejects_invalid_config() -> None:
    with pytest.raises(ValueError):
        CircuitBreaker("bad", failure_threshold=0)
    with pytest.raises(ValueError):
        CircuitBreaker("bad", recovery_timeout_sec=0.0)
    with pytest.raises(ValueError):
        CircuitBreaker("bad", half_open_max_calls=0)


def test_retry_policy_validation_and_delay_bounds() -> None:
    with pytest.raises(ValueError):
        RetryPolicy(max_attempts=0)
    with pytest.raises(ValueError):
        RetryPolicy(base_delay_sec=-1.0)
    with pytest.raises(ValueError):
        RetryPolicy(base_delay_sec=1.0, max_delay_sec=0.5)
    with pytest.raises(ValueError):
        RetryPolicy(jitter_ratio=2.0)
    policy = RetryPolicy(max_attempts=5, base_delay_sec=0.1, max_delay_sec=0.3, jitter_ratio=0.0)
    assert [policy.compute_delay(n) for n in (1, 2, 3, 4)] == [0.1, 0.2, 0.3, 0.3]
    with pytest.raises(ValueError):
        policy.compute_delay(0)
    jittered = RetryPolicy(base_delay_sec=0.1, max_delay_sec=0.5, jitter_ratio=0.25)
    delay = jittered.compute_delay(1, rng=random.Random(7))  # noqa: S311
    assert 0.075 <= delay <= 0.125


async def test_execute_retries_transient_errors_then_succeeds() -> None:
    attempts = {"n": 0}
    retried: list[int] = []

    async def _flaky() -> str:
        attempts["n"] += 1
        if attempts["n"] < 3:
            raise ConnectionResetError("blip")
        return "ok"

    out = await execute_with_reliability(
        _flaky,
        timeout_sec=1.0,
        retry_policy=RetryPolicy(max_attempts=3, base_delay_sec=0.0, max_delay_sec=0.0),
        on_retry=lambda attempt, _exc: retried.append(attempt),
    )
    assert out == "ok"
    assert retried == [1, 2]


async def test_execute_does_not_retry_non_transient_errors() -> None:
    breaker = CircuitBreaker("t2", failure_threshold=5)

    async def _bad() -> None:
        raise ValueError("bad input")

    with pytest.raises(ValueError):
        await execute_with_reliability(
            _bad,
            timeout_sec=1.0,
            retry_policy=RetryPolicy(max_attempts=3),
            circuit_breaker=breaker,
        )
    assert breaker.snapshot()["consecutive_failures"] == 1


async def test_execute_timeout_and_sync_callables() -> None:
    async def _slow() -> None:
        await asyncio.sleep(1.0)

    with pytest.raises(ExecutionTimeoutError):
        await execute_with_reliability(
            _slow, timeout_sec=0.01, retry_policy=RetryPolicy(max_attempts=1)
        )

    result = await execute_with_reliability(
        lambda: 21 * 2, timeout_sec=1.0, retry_policy=RetryPolicy(max_attempts=1)
    )
    assert result == 42
    with pytest.raises(ValueError):
        await execute_with_reliability(
            lambda: 1, timeout_sec=0.0, retry_policy=RetryPolicy(max_attempts=1)
        )


async def test_cancellation_does_not_trip_the_breaker() -> None:
    # Regression: barge-in cancels in-flight LLM calls. Each cancellation used to be
    # recorded as a provider failure, so a few interruptions in a row opened the LLM
    # breaker (and failed /readyz) although the provider was healthy.
    breaker = CircuitBreaker("barge", failure_threshold=2)
    started = asyncio.Event()

    async def _long_call() -> None:
        started.set()
        await asyncio.sleep(10)

    for _ in range(3):
        # Fails fast (instead of hanging on ``started``) if a cancellation tripped the breaker.
        assert breaker.state == CircuitState.CLOSED
        started.clear()
        task = asyncio.create_task(
            execute_with_reliability(
                _long_call,
                timeout_sec=5.0,
                retry_policy=RetryPolicy(max_attempts=1),
                circuit_breaker=breaker,
            )
        )
        await started.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    assert breaker.state == CircuitState.CLOSED
    assert breaker.snapshot()["consecutive_failures"] == 0


async def test_cancellation_releases_half_open_probe_slot() -> None:
    clock = _Clock()
    breaker = CircuitBreaker(
        "probe", failure_threshold=1, recovery_timeout_sec=1.0, half_open_max_calls=1, clock=clock
    )
    breaker.record_failure()
    clock.now = 1.0
    started = asyncio.Event()

    async def _long_call() -> None:
        started.set()
        await asyncio.sleep(10)

    task = asyncio.create_task(
        execute_with_reliability(
            _long_call,
            timeout_sec=5.0,
            retry_policy=RetryPolicy(max_attempts=1),
            circuit_breaker=breaker,
        )
    )
    await asyncio.wait_for(started.wait(), timeout=2.0)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    breaker.before_call()  # the slot is free again; would raise if it leaked
    assert breaker.state == CircuitState.HALF_OPEN


# ── Phone numbers & calling hours ─────────────────────────────────────────


@pytest.mark.parametrize(
    ("raw", "region", "expected"),
    [
        ("9000000000", "IN", "+919000000000"),
        ("919000000000", "IN", "+919000000000"),
        ("09000000000", "IN", "+919000000000"),
        ("+91 90000-00000", "IN", "+919000000000"),
        ("2025550143", "US", "+12025550143"),
        ("12025550143", "US", "+12025550143"),
        ("+1 (202) 555-0143", "IN", "+12025550143"),
        ("+442079460018", "IN", "+442079460018"),
    ],
)
def test_normalize_phone_valid(raw: str, region: str, expected: str) -> None:
    assert normalize_phone_e164(raw, default_region=region) == expected


@pytest.mark.parametrize(
    "raw",
    [
        "",
        "   ",
        "+",
        "+0123456789",  # country codes never start with 0
        "+1234567890123456",  # longer than 15 digits
        "+915000000000",  # Indian mobiles start 6-9
        "+1202555014",  # US needs 10 digits after +1
        "5000000000",  # not an Indian mobile
        "x" * 40,  # over MAX_PHONE_LENGTH
    ],
)
def test_normalize_phone_invalid(raw: str) -> None:
    with pytest.raises(ValueError):
        normalize_phone_e164(raw, default_region="IN")


def test_calling_hours_window_uses_ist() -> None:
    assert settings.CALLING_HOURS_START_IST == 9
    # 03:30 UTC = 09:00 IST (open); 15:30 UTC = 21:00 IST (closed).
    assert is_within_indian_calling_hours(datetime(2026, 1, 5, 3, 30, tzinfo=UTC)) is True
    assert is_within_indian_calling_hours(datetime(2026, 1, 5, 3, 29, tzinfo=UTC)) is False
    assert is_within_indian_calling_hours(datetime(2026, 1, 5, 15, 30)) is False  # naive = UTC


def test_twilio_error_messages_are_user_safe() -> None:
    assert "not verified" in format_twilio_error(Exception("Error 21219 unverified"))
    assert "E.164" in format_twilio_error(Exception("21211 Invalid 'To' Phone Number"))
    assert "From number" in format_twilio_error(Exception("21608"))
    assert format_twilio_error(Exception("other")) == "other"


# ── Language resolution ───────────────────────────────────────────────────


def test_language_from_transcript_script() -> None:
    assert language_from_transcript("") is None
    assert language_from_transcript("मुझे लोन चाहिए") == "hi"
    assert language_from_transcript("I need a loan") == "en"
    assert language_from_transcript("ok yes loan please हाँ") == "en"  # mostly Latin words
    assert language_from_transcript("12345") is None


@pytest.mark.parametrize(
    ("transcript", "whisper", "session", "expected"),
    [
        ("नमस्ते", "en", "en", "hi"),
        ("hello", "hi", "hi", "en"),
        ("...", "hindi", "en", "hi"),
        ("...", "eng", "hi", "en"),
        ("...", "fr", "hi", "en"),
        ("...", None, "hi", "en"),
    ],
)
def test_resolve_conversation_language(
    transcript: str, whisper: str | None, session: str, expected: str
) -> None:
    assert resolve_conversation_language(transcript, whisper, session) == expected
