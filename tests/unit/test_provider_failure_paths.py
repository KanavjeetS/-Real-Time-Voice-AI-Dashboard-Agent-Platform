"""Provider paths (Groq LLM/STT, edge-tts, Deepgram streaming) exercised with in-process fakes.

No network: each test swaps the SDK entry point for a scripted fake, then checks both the
happy path and the specific failure the service is expected to absorb.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from types import SimpleNamespace
from typing import Any, ClassVar

import groq
import httpx
import pytest
from prometheus_client import REGISTRY

from app.core.config import settings
from app.core.reliability import llm_circuit_breaker
from app.services.llm import LLMService
from app.services.stt import STTService
from app.services.tts import TTSService, _phrase_cache

_REQ = httpx.Request("POST", "https://api.groq.example.invalid/v1/chat/completions")


def _failures(dependency: str, operation: str) -> float:
    value = REGISTRY.get_sample_value(
        "vahanai_dependency_failures_total",
        {"dependency": dependency, "operation": operation},
    )
    return float(value or 0.0)


def _completion(text: str) -> SimpleNamespace:
    return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=text))])


class _FakeGroq:
    """Scripted stand-in for ``groq.AsyncGroq``; each item is a result or an exception."""

    script: ClassVar[list[Any]] = []
    calls: ClassVar[int] = 0

    def __init__(self, **_kwargs: Any) -> None:
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._next))
        self.audio = SimpleNamespace(transcriptions=SimpleNamespace(create=self._next))

    async def _next(self, **_kwargs: Any) -> Any:
        type(self).calls += 1
        item = type(self).script.pop(0)
        if isinstance(item, BaseException):
            raise item
        return item


@pytest.fixture
def fake_groq(monkeypatch: pytest.MonkeyPatch) -> type[_FakeGroq]:
    monkeypatch.setattr(groq, "AsyncGroq", _FakeGroq)
    monkeypatch.setattr(settings, "GROQ_API_KEY", "-".join(["test", "groq", "key"]))
    monkeypatch.setattr(settings, "LLM_PROVIDER", "groq")
    monkeypatch.setattr(settings, "STT_PROVIDER", "groq")

    async def _no_sleep(_seconds: float) -> None:
        return None

    monkeypatch.setattr(asyncio, "sleep", _no_sleep)
    _FakeGroq.script = []
    _FakeGroq.calls = 0
    llm_circuit_breaker.reset()
    return _FakeGroq


# ── LLM ──────────────────────────────────────────────────────────────────


async def test_combined_turn_parses_groq_reply(fake_groq: type[_FakeGroq]) -> None:
    fake_groq.script = [
        _completion("INTENT: interested\nACTION: qualify_lead\nCONFIDENCE: 0.91\nSAY: Great!")
    ]
    res = await LLMService.generate_turn_combined(
        [{"role": "user", "content": "yes I want the loan"}], "Base", "en"
    )
    assert res["intent"] == "interested"
    assert res["intent_confidence"] == pytest.approx(0.91)
    assert res["response"] == "Great!"


async def test_rate_limit_is_retried_then_succeeds(fake_groq: type[_FakeGroq]) -> None:
    rate_limited = groq.RateLimitError(
        "slow down", response=httpx.Response(429, request=_REQ), body=None
    )
    fake_groq.script = [rate_limited, _completion("hello there")]
    out = await LLMService._call_groq_with_retry(
        messages=[{"role": "user", "content": "hi"}], system_prompt="s", retries=3
    )
    assert out == "hello there"
    assert fake_groq.calls == 2


async def test_connection_error_returns_holding_line_and_counts(
    fake_groq: type[_FakeGroq],
) -> None:
    before = _failures("llm", "generate")
    fake_groq.script = [groq.APIConnectionError(request=_REQ)]
    out = await LLMService._call_groq_with_retry(
        messages=[{"role": "user", "content": "hi"}], system_prompt="s", retries=3
    )
    assert "technical issue" in out
    assert fake_groq.calls == 1  # non-retryable: stop after the first transport failure
    assert _failures("llm", "generate") == before + 1


async def test_programming_errors_are_not_swallowed(fake_groq: type[_FakeGroq]) -> None:
    fake_groq.script = [KeyError("unexpected")]
    with pytest.raises(KeyError):
        await LLMService._call_groq_with_retry(
            messages=[{"role": "user", "content": "hi"}], system_prompt="s", retries=1
        )


async def test_generate_response_two_call_mode(fake_groq: type[_FakeGroq]) -> None:
    fake_groq.script = [_completion("Sure, let me help."), _completion("interested")]
    res = await LLMService.generate_response(
        [{"role": "user", "content": "I need a loan"}], "Base", detected_language="hi"
    )
    assert res["response"] == "Sure, let me help."
    assert res["intent"] == "interested"


async def test_intent_classifier_falls_back_to_neutral(fake_groq: type[_FakeGroq]) -> None:
    fake_groq.script = [groq.APIConnectionError(request=_REQ)]
    assert await LLMService._classify_intent("hello", "en") == "neutral"
    fake_groq.script = [_completion("not-a-label")]
    assert await LLMService._classify_intent("hello", "en") == "neutral"
    assert await LLMService._classify_intent("   ", "en") == "neutral"


async def test_intent_with_confidence_paths(fake_groq: type[_FakeGroq]) -> None:
    fake_groq.script = [_completion("callback\nconfidence: 0.8")]
    assert await LLMService.classify_intent_with_confidence("call me later", "en") == (
        "callback",
        0.8,
    )
    fake_groq.script = [_completion("callback\nconfidence: lots")]
    label, conf = await LLMService.classify_intent_with_confidence("call me later", "en")
    assert (label, conf) == ("callback", 0.7)
    # Provider down for both calls -> neutral with the documented fallback confidence.
    fake_groq.script = [
        groq.APIConnectionError(request=_REQ),
        groq.APIConnectionError(request=_REQ),
    ]
    assert await LLMService.classify_intent_with_confidence("hmm", "en") == ("neutral", 0.65)


async def test_call_summary_uses_groq_and_verifies(fake_groq: type[_FakeGroq]) -> None:
    fake_groq.script = [_completion("- Customer interested in 5 lakh loan")]
    lines = ["USER: I want a 5 lakh loan", "AGENT: Noted"]
    res = await LLMService.generate_verified_call_summary(lines, "en")
    assert "5 lakh" in str(res["summary"])
    assert await LLMService.generate_call_summary([], "en") == ""


# ── STT ──────────────────────────────────────────────────────────────────


async def test_groq_stt_success_and_failure(fake_groq: type[_FakeGroq]) -> None:
    pcm = b"\x00\x01" * 1600
    fake_groq.script = [SimpleNamespace(text=" namaste ", language="hi")]
    ok = await STTService.transcribe(pcm, hint_language="hi")
    assert ok["transcript"] == "namaste"
    assert ok["language"] == "hi"

    fake_groq.script = [{"text": "hello", "language": "en"}]
    as_dict = await STTService.transcribe(pcm, hint_language=None)
    assert as_dict["transcript"] == "hello"

    before = _failures("stt", "groq_transcribe")
    fake_groq.script = [groq.APIConnectionError(request=_REQ)] * 2
    failed = await STTService.transcribe(pcm, hint_language="en")
    assert failed["transcript"] == ""
    assert failed["confidence"] == 0.0
    assert _failures("stt", "groq_transcribe") == before + 1


async def test_groq_stt_without_key_uses_offline(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "STT_PROVIDER", "groq")
    monkeypatch.setattr(settings, "GROQ_API_KEY", "")
    res = await STTService.transcribe(b"\x00\x00" * 800)
    assert "transcript" in res


# ── TTS ──────────────────────────────────────────────────────────────────


class _FakeCommunicate:
    chunks: ClassVar[list[dict[str, Any]]] = []

    def __init__(self, *_args: Any, **_kwargs: Any) -> None:
        pass

    async def stream(self) -> AsyncIterator[dict[str, Any]]:
        for chunk in type(self).chunks:
            yield chunk


async def test_edge_tts_success_and_degraded_fallback(monkeypatch: pytest.MonkeyPatch) -> None:
    import edge_tts

    monkeypatch.setattr(settings, "TTS_PROVIDER", "edge")
    monkeypatch.setattr(edge_tts, "Communicate", _FakeCommunicate)
    monkeypatch.setattr(TTSService, "_mp3_to_mulaw", classmethod(lambda _cls, mp3: b"\xff" * 160))
    _phrase_cache.clear()

    _FakeCommunicate.chunks = [{"type": "audio", "data": b"ID3fake"}, {"type": "WordBoundary"}]
    audio = await TTSService.synthesize("Hello there.", "en")
    assert audio == b"\xff" * 160
    assert await TTSService.synthesize("Hello there.", "en") == audio  # served from cache

    before = _failures("tts", "edge")
    _FakeCommunicate.chunks = []  # edge-tts returned no audio
    degraded = await TTSService.synthesize("Different sentence.", "hi", skip_cache=True)
    assert degraded  # development falls back to offline audio rather than silence
    assert _failures("tts", "edge") == before + 1

    monkeypatch.setattr(settings, "APP_ENV", "production")
    assert await TTSService.synthesize("Third sentence.", "en", skip_cache=True) == b""


async def test_tts_streaming_and_empty_text() -> None:
    assert await TTSService.synthesize("   ") == b""
    chunks = [c async for c in TTSService.synthesize_streaming("One. Two.", "en")]
    assert len(chunks) == 2
    assert [c async for c in TTSService.synthesize_streaming("", "en")] == []


def test_tts_provider_resolution(monkeypatch: pytest.MonkeyPatch) -> None:
    import shutil

    monkeypatch.setattr(settings, "TTS_PROVIDER", "auto")
    monkeypatch.setattr(shutil, "which", lambda _name: None)
    assert TTSService._active_provider() == "offline"
    monkeypatch.setattr(shutil, "which", lambda _name: "/usr/bin/ffmpeg")
    assert TTSService._active_provider() == "edge"
    monkeypatch.setattr(settings, "TTS_PROVIDER", "kokoro")
    assert TTSService._active_provider() == "kokoro"


def test_mp3_conversion_requires_ffmpeg(monkeypatch: pytest.MonkeyPatch) -> None:
    import shutil

    monkeypatch.setattr(shutil, "which", lambda _name: None)
    with pytest.raises(RuntimeError, match="ffmpeg"):
        TTSService._mp3_to_mulaw(b"ID3")


# ── Deepgram streaming STT ───────────────────────────────────────────────


class _FakeDeepgramSocket:
    """Async-iterable socket yielding scripted server messages, recording what was sent."""

    def __init__(self, messages: list[str]) -> None:
        self.messages = messages
        self.sent: list[Any] = []
        self.closed = False

    async def send(self, data: Any) -> None:
        self.sent.append(data)

    async def close(self) -> None:
        self.closed = True

    def __aiter__(self) -> _FakeDeepgramSocket:
        return self

    async def __anext__(self) -> str:
        if not self.messages:
            await asyncio.sleep(3600)
        return self.messages.pop(0)


def _result(text: str, *, final: bool) -> str:
    return json.dumps(
        {
            "type": "Results",
            "is_final": final,
            "channel": {"alternatives": [{"transcript": text}]},
        }
    )


async def test_deepgram_stream_collects_final_transcripts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import websockets

    from app.services.stt_streaming import DeepgramStreamingSession

    socket = _FakeDeepgramSocket(
        [
            "not json",
            json.dumps({"type": "Metadata"}),
            json.dumps({"type": "Results", "channel": {"alternatives": []}}),
            _result("", final=True),
            _result("partial", final=False),
            _result("I want a loan", final=True),
        ]
    )

    async def _connect(*_args: Any, **_kwargs: Any) -> _FakeDeepgramSocket:
        assert "language=hi" in _args[0]
        return socket

    monkeypatch.setattr(websockets, "connect", _connect)
    monkeypatch.setattr(settings, "DEEPGRAM_API_KEY", "-".join(["dg", "test"]))
    session = DeepgramStreamingSession(call_sid="CA_DG", hint_language="hi")
    assert await session.start() is True
    await session.send_audio(b"\x00" * 320)
    await session.finalize()
    for _ in range(50):
        text = await session.pop_final_transcript()
        if text:
            break
        await asyncio.sleep(0.01)
    assert text == "I want a loan"
    assert await session.pop_final_transcript() is None
    await session.close()
    assert socket.closed


async def test_deepgram_start_failure_marks_stream_stalled(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import websockets

    from app.services.stt_streaming import DeepgramStreamingSession

    async def _refuse(*_args: Any, **_kwargs: Any) -> None:
        raise ConnectionRefusedError("refused")

    monkeypatch.setattr(websockets, "connect", _refuse)
    monkeypatch.setattr(settings, "DEEPGRAM_API_KEY", "-".join(["dg", "test"]))
    session = DeepgramStreamingSession(call_sid="CA_DG2")
    before = _failures("deepgram", "stream_start")
    assert await session.start() is False
    assert session.is_healthy is False
    assert _failures("deepgram", "stream_start") == before + 1
    await session.send_audio(b"\x00" * 320)  # no-op on an unhealthy stream
    await session.close()


async def test_deepgram_send_failure_falls_back(monkeypatch: pytest.MonkeyPatch) -> None:
    import websockets

    from app.services.stt_streaming import DeepgramStreamingSession

    class _BrokenSend(_FakeDeepgramSocket):
        async def send(self, data: Any) -> None:
            _ = data
            raise OSError("broken pipe")

    socket = _BrokenSend([])

    async def _connect(*_args: Any, **_kwargs: Any) -> _BrokenSend:
        return socket

    monkeypatch.setattr(websockets, "connect", _connect)
    monkeypatch.setattr(settings, "DEEPGRAM_API_KEY", "-".join(["dg", "test"]))
    session = DeepgramStreamingSession(call_sid="CA_DG3")
    assert await session.start() is True
    await session.send_audio(b"\x00" * 320)
    assert session.is_healthy is False
    await session.close()
