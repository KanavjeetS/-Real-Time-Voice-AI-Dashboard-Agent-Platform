"""Unit tests for audio codec, Deepgram watchdog, sentence TTS, OTel telemetry, and breaker."""

from __future__ import annotations

import asyncio

import pytest
from simulator.audio_codec import encode_speech_mulaw, mulaw_to_pcm16

from app.core.reliability import (
    CircuitBreaker,
    CircuitOpenError,
    CircuitState,
    RetryPolicy,
    execute_with_reliability,
)
from app.observability.latency import TurnLatency
from app.observability.tracing import get_memory_exporter
from app.services.providers_offline import OfflineSTT
from app.services.stt_streaming import DeepgramStreamingSession
from app.services.tts import TTSService


async def test_fsk_mulaw_audio_codec_roundtrip_en_and_hi() -> None:
    for text in ("I need a 5 lakh home loan.", "मुझे 10 लाख रुपये का लोन चाहिए"):
        mulaw = encode_speech_mulaw(text, min_duration_s=0.4)
        pcm = mulaw_to_pcm16(mulaw)
        stt = await OfflineSTT.transcribe(pcm)
        assert stt["transcript"] == text
        assert stt["confidence"] > 0.9


async def test_sentence_level_tts_streaming_yields_multiple_chunks() -> None:
    chunks: list[bytes] = []
    async for audio in TTSService.synthesize_streaming(
        "Hello, welcome to VahanAI. How much loan do you need?",
        language="en",
    ):
        chunks.append(audio)
    assert len(chunks) == 2
    assert all(len(c) > 0 for c in chunks)


async def test_deepgram_stall_watchdog_triggers_fallback() -> None:
    class _FakeDeadWs:
        def __init__(self) -> None:
            self.sent: list[object] = []
            self.closed = False

        async def send(self, data: object) -> None:
            self.sent.append(data)

        async def close(self) -> None:
            self.closed = True

        def __aiter__(self) -> _FakeDeadWs:
            return self

        async def __anext__(self) -> str:
            await asyncio.sleep(10)
            raise StopAsyncIteration

    session = DeepgramStreamingSession(call_sid="dg-stall-1", stall_timeout_s=0.12)
    session.ws = _FakeDeadWs()
    session._reader_task = asyncio.create_task(session._reader())
    session._watchdog_task = asyncio.create_task(session._watchdog())

    await session.send_audio(b"\x01\x02" * 160)
    await asyncio.sleep(0.25)

    assert session.stalled is True
    assert session.is_healthy is False
    await session.close()


def test_turn_latency_records_playback_and_otel_span() -> None:
    exporter = get_memory_exporter()
    assert exporter is not None
    exporter.clear()

    lat = TurnLatency(call_sid="otel-call-1", turn_index=2)
    lat.mark_stt(45)
    lat.mark_llm(85)
    lat.mark_tts(30)
    lat.mark_playback(120)
    breakdown = lat.finish()

    assert breakdown["playback_ms"] == 120
    assert breakdown["stt_ms"] == 45

    spans = exporter.get_finished_spans()
    voice_spans = [s for s in spans if s.name == "voice.turn"]
    assert len(voice_spans) >= 1
    attrs = dict(voice_spans[-1].attributes or {})
    assert attrs["voice.call_sid"] == "otel-call-1"
    assert attrs["voice.playback_ms"] == 120


async def test_circuit_breaker_and_retry_policy() -> None:
    now = [0.0]
    breaker = CircuitBreaker(
        "test",
        failure_threshold=2,
        recovery_timeout_sec=5.0,
        clock=lambda: now[0],
    )

    async def _fail() -> None:
        raise ConnectionError("down")

    for _ in range(2):
        with pytest.raises(ConnectionError):
            await execute_with_reliability(
                _fail,
                timeout_sec=1.0,
                retry_policy=RetryPolicy(max_attempts=1),
                circuit_breaker=breaker,
            )

    assert breaker.state == CircuitState.OPEN
    with pytest.raises(CircuitOpenError):
        breaker.before_call()

    now[0] += 6.0
    half_open_state: CircuitState = breaker.state
    assert half_open_state == CircuitState.HALF_OPEN
    breaker.record_success()
    closed_state: CircuitState = breaker.state
    assert closed_state == CircuitState.CLOSED
