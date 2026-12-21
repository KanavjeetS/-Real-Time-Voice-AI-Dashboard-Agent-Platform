"""Per-turn latency breakdown, OpenTelemetry spans, and Prometheus metrics."""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, ClassVar

from prometheus_client import Counter, Histogram

from app.observability.tracing import get_tracer

# Layer 1 pipeline latency (seconds)
STT_LATENCY = Histogram(
    "vahanai_stt_latency_seconds",
    "STT transcription latency",
    buckets=(0.05, 0.1, 0.25, 0.5, 1.0, 2.0, 5.0),
)
LLM_LATENCY = Histogram(
    "vahanai_llm_latency_seconds",
    "LLM orchestration latency",
    buckets=(0.05, 0.1, 0.25, 0.5, 1.0, 2.0, 5.0, 10.0),
)
TTS_LATENCY = Histogram(
    "vahanai_tts_latency_seconds",
    "TTS synthesis latency",
    buckets=(0.05, 0.1, 0.25, 0.5, 1.0, 2.0, 5.0),
)
PLAYBACK_LATENCY = Histogram(
    "vahanai_playback_latency_seconds",
    "Audio chunk WebSocket playback latency",
    buckets=(0.05, 0.1, 0.25, 0.5, 1.0, 2.0, 5.0),
)
TURN_TOTAL_LATENCY = Histogram(
    "vahanai_turn_total_latency_seconds",
    "End-to-end turn latency (STT+LLM+TTS+playback)",
    buckets=(0.1, 0.25, 0.5, 1.0, 1.5, 2.0, 3.0, 5.0, 10.0, 20.0),
)
BARGE_IN_STOP_LATENCY = Histogram(
    "vahanai_barge_in_stop_seconds",
    "Barge-in detection to Twilio clear latency",
    buckets=(0.02, 0.05, 0.1, 0.15, 0.2, 0.3, 0.5, 1.0),
)
RATE_LIMIT_DROPPED = Counter(
    "vahanai_rate_limit_dropped_total",
    "Total requests dropped by rate limiter",
    labelnames=("scope",),
)
DEPENDENCY_FAILURES = Counter(
    "vahanai_dependency_failures_total",
    "Failed calls to external dependencies (crm, dnc, redis, slack, twilio)",
    labelnames=("dependency", "operation"),
)


@dataclass
class TurnLatency:
    """Tracks per-stage millisecond timings for a single voice turn."""

    call_sid: str
    turn_index: int
    stt_ms: int = 0
    llm_ms: int = 0
    tts_ms: int = 0
    playback_ms: int = 0
    orchestration_ms: int = 0
    total_ms: int = 0
    _started: float = field(default_factory=time.monotonic)

    def mark_stt(self, ms: int) -> None:
        self.stt_ms = max(0, int(ms))
        STT_LATENCY.observe(self.stt_ms / 1000.0)

    def mark_llm(self, ms: int) -> None:
        self.llm_ms = max(0, int(ms))
        LLM_LATENCY.observe(self.llm_ms / 1000.0)

    def mark_tts(self, ms: int) -> None:
        self.tts_ms = max(0, int(ms))
        TTS_LATENCY.observe(self.tts_ms / 1000.0)

    def mark_playback(self, ms: int) -> None:
        self.playback_ms = max(0, int(ms))
        PLAYBACK_LATENCY.observe(self.playback_ms / 1000.0)

    def finish(self) -> dict[str, Any]:
        self.total_ms = max(0, int((time.monotonic() - self._started) * 1000))
        TURN_TOTAL_LATENCY.observe(self.total_ms / 1000.0)

        tracer = get_tracer()
        with tracer.start_as_current_span("voice.turn") as span:
            span.set_attribute("voice.call_sid", self.call_sid)
            span.set_attribute("voice.turn_index", self.turn_index)
            span.set_attribute("voice.stt_ms", self.stt_ms)
            span.set_attribute("voice.llm_ms", self.llm_ms)
            span.set_attribute("voice.tts_ms", self.tts_ms)
            span.set_attribute("voice.playback_ms", self.playback_ms)
            span.set_attribute("voice.orchestration_ms", self.orchestration_ms)
            span.set_attribute("voice.total_ms", self.total_ms)

        return {
            "call_sid": self.call_sid,
            "turn_index": self.turn_index,
            "stt_ms": self.stt_ms,
            "llm_ms": self.llm_ms,
            "tts_ms": self.tts_ms,
            "playback_ms": self.playback_ms,
            "orchestration_ms": self.orchestration_ms,
            "total_ms": self.total_ms,
        }


def record_barge_in_stop(ms: float) -> None:
    """Record barge-in cancellation latency in Prometheus and OTel."""
    clamped_ms = max(0.0, float(ms))
    BARGE_IN_STOP_LATENCY.observe(clamped_ms / 1000.0)
    tracer = get_tracer()
    with tracer.start_as_current_span("voice.barge_in") as span:
        span.set_attribute("voice.barge_in_stop_ms", round(clamped_ms, 2))


class LatencyAggregator:
    """Rolling in-memory latency stats for dashboard (last N turns)."""

    _recent: ClassVar[list[dict[str, Any]]] = []
    _max: ClassVar[int] = 200

    @classmethod
    def record(cls, breakdown: dict[str, Any]) -> None:
        cls._recent.append(breakdown)
        if len(cls._recent) > cls._max:
            cls._recent = cls._recent[-cls._max :]

    @classmethod
    def clear(cls) -> None:
        cls._recent.clear()

    @classmethod
    def summary(cls) -> dict[str, Any]:
        if not cls._recent:
            return {
                "sample_count": 0,
                "avg_stt_ms": 0,
                "avg_llm_ms": 0,
                "avg_tts_ms": 0,
                "avg_playback_ms": 0,
                "avg_total_ms": 0,
                "p50_total_ms": 0,
                "p95_total_ms": 0,
                "recent": [],
            }
        n = len(cls._recent)
        totals = sorted(int(r.get("total_ms", 0)) for r in cls._recent)
        p50_idx = min(int(n * 0.50), n - 1)
        p95_idx = min(int(n * 0.95), n - 1)
        return {
            "sample_count": n,
            "avg_stt_ms": round(sum(int(r.get("stt_ms", 0)) for r in cls._recent) / n),
            "avg_llm_ms": round(sum(int(r.get("llm_ms", 0)) for r in cls._recent) / n),
            "avg_tts_ms": round(sum(int(r.get("tts_ms", 0)) for r in cls._recent) / n),
            "avg_playback_ms": round(sum(int(r.get("playback_ms", 0)) for r in cls._recent) / n),
            "avg_total_ms": round(sum(int(r.get("total_ms", 0)) for r in cls._recent) / n),
            "p50_total_ms": totals[p50_idx],
            "p95_total_ms": totals[p95_idx],
            "recent": cls._recent[-10:],
        }
