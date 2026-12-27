"""Offline Synthetic Audio WebSocket Call Simulator.

Connects to real ``WS /api/v1/ws/twilio`` (either a running server or an
in-process ASGI/uvicorn server), streams real 8 kHz G.711 mu-law speech frames and
barge-in interruptions, captures outbound media & ``clear`` events, and reports
task completion, barge-in stop latency, and per-stage latency percentiles.
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import contextlib
import json
import sys
import time
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

import websockets

from simulator.audio_codec import encode_speech_mulaw, generate_silence_mulaw

_REPO_ROOT = Path(__file__).resolve().parents[1]
_BACKEND_DIR = _REPO_ROOT / "backend"
if str(_BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(_BACKEND_DIR))

MULAW_CHUNK_BYTES = 160


@dataclass(frozen=True, slots=True)
class SimulatedTurn:
    """Single scripted caller utterance inside a simulated call."""

    text: str
    expected_intent: str
    barge_in: bool = False


@dataclass(frozen=True, slots=True)
class SimulatedScenario:
    """Multi-turn scripted call scenario."""

    scenario_id: str
    category: str
    language: str
    turns: tuple[SimulatedTurn, ...]
    expect_barge_in: bool = False


@dataclass
class SimulatedCallResult:
    """Measured outcome and timings for one simulated call."""

    call_sid: str
    scenario_id: str
    category: str
    completed: bool
    outbound_media_chunks: int = 0
    clear_events: int = 0
    barge_in_stop_ms: list[float] = field(default_factory=list)
    duration_ms: int = 0
    error: str | None = None


def default_scenarios(count: int = 50, seed: int = 42) -> list[SimulatedScenario]:
    """Generate ``count`` deterministic bilingual & barge-in scripted call scenarios."""
    _ = seed
    templates: list[SimulatedScenario] = [
        SimulatedScenario(
            scenario_id="happy_loan_confirm",
            category="happy_path",
            language="en",
            turns=(
                SimulatedTurn("I am interested in a personal loan.", "interested"),
                SimulatedTurn("I need 5 lakh rupees for home renovation.", "interested"),
                SimulatedTurn("Yes, correct.", "interested"),
                SimulatedTurn("Please call me tomorrow at 4 pm.", "callback"),
            ),
        ),
        SimulatedScenario(
            scenario_id="hindi_loan_confirm",
            category="hinglish_hi",
            language="hi",
            turns=(
                SimulatedTurn("मुझे होम लोन के बारे में जानकारी चाहिए।", "interested"),
                SimulatedTurn("मुझे 10 लाख रुपये का लोन चाहिए।", "interested"),
                SimulatedTurn("हाँ सही है।", "interested"),
            ),
        ),
        SimulatedScenario(
            scenario_id="angry_escalation",
            category="angry_caller",
            language="en",
            turns=(
                SimulatedTurn("This is ridiculous, stop harassing me!", "angry"),
                SimulatedTurn("You people are useless, I am very angry!", "angry"),
            ),
        ),
        SimulatedScenario(
            scenario_id="high_ticket_lead",
            category="high_ticket",
            language="en",
            turns=(
                SimulatedTurn("I want to apply for a 2 crore commercial loan.", "high_ticket"),
                SimulatedTurn("Yes, 2 crore is correct.", "high_ticket"),
            ),
        ),
        SimulatedScenario(
            scenario_id="confused_emi",
            category="payment_confusion",
            language="en",
            turns=(
                SimulatedTurn("Can you explain the EMI and interest rate?", "confused"),
                SimulatedTurn("Okay, I need 3 lakh rupees.", "interested"),
            ),
        ),
        SimulatedScenario(
            scenario_id="not_interested_dnc",
            category="not_interested",
            language="en",
            turns=(
                SimulatedTurn("Not interested right now.", "not_interested"),
                SimulatedTurn("Please stop calling and remove my number.", "not_interested"),
            ),
        ),
        SimulatedScenario(
            scenario_id="barge_in_interrupt",
            category="barge_in",
            language="en",
            turns=(
                SimulatedTurn("Tell me about your loan interest rate.", "confused"),
                SimulatedTurn("Wait, I only need 4 lakh rupees.", "interested", barge_in=True),
                SimulatedTurn("Yes, that is right.", "interested"),
            ),
            expect_barge_in=True,
        ),
    ]

    scenarios: list[SimulatedScenario] = []
    for idx in range(count):
        base = templates[idx % len(templates)]
        scenarios.append(
            SimulatedScenario(
                scenario_id=f"{base.scenario_id}_{idx + 1:03d}",
                category=base.category,
                language=base.language,
                turns=base.turns,
                expect_barge_in=base.expect_barge_in,
            )
        )
    return scenarios


class _WsConn(Protocol):
    async def send(self, message: str | bytes) -> object: ...
    def __aiter__(self) -> AsyncIterator[str | bytes]: ...


async def _send_audio_frames(
    ws: _WsConn,
    stream_sid: str,
    mulaw_bytes: bytes,
    *,
    pace_sec: float = 0.002,
) -> None:
    for offset in range(0, len(mulaw_bytes), MULAW_CHUNK_BYTES):
        chunk = mulaw_bytes[offset : offset + MULAW_CHUNK_BYTES]
        await ws.send(
            json.dumps(
                {
                    "event": "media",
                    "streamSid": stream_sid,
                    "media": {"payload": base64.b64encode(chunk).decode("ascii")},
                }
            )
        )
        if pace_sec > 0:
            await asyncio.sleep(pace_sec)


async def run_single_ws_call(
    ws_url: str,
    scenario: SimulatedScenario,
    *,
    stream_token: str,
    call_sid: str,
    chunk_pace_sec: float = 0.002,
    turn_wait_sec: float = 2.0,
) -> SimulatedCallResult:
    """Execute one full call scenario over a real WebSocket connection."""
    stream_sid = f"MZ-{uuid.uuid4().hex[:16]}"

    start = time.monotonic()
    result = SimulatedCallResult(
        call_sid=call_sid,
        scenario_id=scenario.scenario_id,
        category=scenario.category,
        completed=False,
    )

    outbound_media_event = asyncio.Event()
    clear_event = asyncio.Event()
    last_media_at = 0.0
    last_clear_at = 0.0
    server_closed = False

    async def _wait_for_agent_turn_done(timeout_s: float = 3.0) -> None:
        max_steps = max(1, int(timeout_s / 0.02))
        for _ in range(max_steps):
            if server_closed:
                return
            if outbound_media_event.is_set() and (time.monotonic() - last_media_at) >= 0.12:
                return
            await asyncio.sleep(0.02)

    async def _receiver(ws: _WsConn) -> None:
        nonlocal last_media_at, last_clear_at, server_closed
        try:
            async for raw in ws:
                data = json.loads(raw)
                evt = data.get("event")
                if evt == "media":
                    result.outbound_media_chunks += 1
                    last_media_at = time.monotonic()
                    outbound_media_event.set()
                elif evt == "clear":
                    last_clear_at = time.monotonic()
                    result.clear_events += 1
                    clear_event.set()
        except websockets.ConnectionClosed:
            server_closed = True

    try:
        async with websockets.connect(ws_url) as ws:
            recv_task = asyncio.create_task(_receiver(ws))
            try:
                await ws.send(json.dumps({"event": "connected"}))
                await ws.send(
                    json.dumps(
                        {
                            "event": "start",
                            "streamSid": stream_sid,
                            "start": {
                                "callSid": call_sid,
                                "streamSid": stream_sid,
                                "customParameters": {
                                    "agentId": "00000000-0000-0000-0000-000000000001",
                                    "streamToken": stream_token,
                                    "fastPace": "1",
                                },
                            },
                        }
                    )
                )

                # Wait for greeting outbound audio to complete before caller speaks
                await _wait_for_agent_turn_done(turn_wait_sec)

                try:
                    for idx, turn in enumerate(scenario.turns):
                        if server_closed:
                            break
                        next_is_barge_in = (
                            idx + 1 < len(scenario.turns) and scenario.turns[idx + 1].barge_in
                        )
                        if turn.barge_in:
                            if not outbound_media_event.is_set():
                                with contextlib.suppress(TimeoutError):
                                    await asyncio.wait_for(outbound_media_event.wait(), timeout=0.5)
                            clear_event.clear()
                            speech_bytes = encode_speech_mulaw(turn.text, min_duration_s=0.36)
                            barge_start = time.monotonic()
                            await _send_audio_frames(ws, stream_sid, speech_bytes, pace_sec=0.004)
                            with contextlib.suppress(TimeoutError):
                                await asyncio.wait_for(clear_event.wait(), timeout=1.0)
                            if clear_event.is_set():
                                result.barge_in_stop_ms.append(
                                    round((last_clear_at - barge_start) * 1000.0, 2)
                                )
                            outbound_media_event.clear()
                            silence = generate_silence_mulaw(duration_s=0.32)
                            await _send_audio_frames(
                                ws, stream_sid, silence, pace_sec=chunk_pace_sec
                            )
                            if next_is_barge_in:
                                with contextlib.suppress(TimeoutError):
                                    await asyncio.wait_for(
                                        outbound_media_event.wait(), timeout=turn_wait_sec
                                    )
                            else:
                                await _wait_for_agent_turn_done(turn_wait_sec)
                        else:
                            outbound_media_event.clear()
                            speech_bytes = encode_speech_mulaw(turn.text, min_duration_s=0.36)
                            await _send_audio_frames(
                                ws, stream_sid, speech_bytes, pace_sec=chunk_pace_sec
                            )
                            silence = generate_silence_mulaw(duration_s=0.32)
                            await _send_audio_frames(
                                ws, stream_sid, silence, pace_sec=chunk_pace_sec
                            )
                            if next_is_barge_in:
                                with contextlib.suppress(TimeoutError):
                                    await asyncio.wait_for(
                                        outbound_media_event.wait(), timeout=turn_wait_sec
                                    )
                            else:
                                await _wait_for_agent_turn_done(turn_wait_sec)

                    if not server_closed:
                        with contextlib.suppress(websockets.ConnectionClosed):
                            await ws.send(json.dumps({"event": "stop", "streamSid": stream_sid}))
                except websockets.ConnectionClosedOK:
                    server_closed = True
                result.completed = result.outbound_media_chunks > 0 and (
                    not scenario.expect_barge_in or result.clear_events > 0
                )
            finally:
                recv_task.cancel()
                with contextlib.suppress(asyncio.CancelledError, Exception):
                    await recv_task
    except Exception as exc:  # noqa: BLE001 - harness boundary: record the failure per scenario
        result.error = str(exc)

    result.duration_ms = int((time.monotonic() - start) * 1000)
    return result


async def run_simulation_batch(
    *,
    num_calls: int = 50,
    ws_url: str | None = None,
    concurrency: int = 5,
    seed: int = 42,
    offline_providers: bool = True,
) -> dict[str, Any]:
    """Run ``num_calls`` simulated WebSocket calls and return aggregated metrics."""
    from app.core.config import settings
    from app.core.security import create_stream_token
    from app.observability.latency import LatencyAggregator

    if offline_providers and ws_url is None:
        if not settings.GROQ_API_KEY.strip():
            settings.LLM_PROVIDER = "offline"
            settings.STT_PROVIDER = "offline"
        if settings.TTS_PROVIDER in ("auto", "edge") and not settings.is_production:
            settings.TTS_PROVIDER = "offline"

    started = time.monotonic()
    scenarios = default_scenarios(count=num_calls, seed=seed)

    # Start embedded local uvicorn server if no external ws_url was supplied
    server_task: asyncio.Task[Any] | None = None
    uvicorn_server: Any = None
    target_ws_url = ws_url

    if target_ws_url is None:
        import socket

        import uvicorn

        from main import app as fastapi_app

        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        sock.close()

        started_evt = asyncio.Event()

        class _SignalingServer(uvicorn.Server):
            async def startup(self, sockets: list[socket.socket] | None = None) -> None:
                await super().startup(sockets=sockets)
                started_evt.set()

        config = uvicorn.Config(
            fastapi_app,
            host="127.0.0.1",
            port=port,
            log_level="warning",
            ws="websockets-sansio",
        )
        uvicorn_server = _SignalingServer(config)
        server_task = asyncio.create_task(uvicorn_server.serve())
        await started_evt.wait()
        target_ws_url = f"ws://127.0.0.1:{port}/api/v1/ws/twilio"

    sem = asyncio.Semaphore(max(1, concurrency))
    LatencyAggregator.clear()

    async def _run_one(sc: SimulatedScenario) -> SimulatedCallResult:
        async with sem:
            call_sid = f"SIM-{uuid.uuid4().hex[:16]}"
            token = create_stream_token(
                call_sid=call_sid, phone_number=f"+120255501{int(call_sid[4:], 16) % 100:02d}"
            )
            return await run_single_ws_call(
                target_ws_url, sc, stream_token=token, call_sid=call_sid
            )

    try:
        results = await asyncio.gather(*(_run_one(s) for s in scenarios))
    finally:
        if uvicorn_server is not None:
            uvicorn_server.should_exit = True
        if server_task is not None:
            with contextlib.suppress(Exception):
                await asyncio.wait_for(server_task, timeout=5.0)

    completed_count = sum(1 for r in results if r.completed)
    barge_samples = [ms for r in results for ms in r.barge_in_stop_ms]
    barge_sorted = sorted(barge_samples)
    p50_barge = barge_sorted[len(barge_sorted) // 2] if barge_sorted else 0.0
    p95_barge = (
        barge_sorted[min(int(len(barge_sorted) * 0.95), len(barge_sorted) - 1)]
        if barge_sorted
        else 0.0
    )

    latency_summary = LatencyAggregator.summary()
    total_wall_s = round(time.monotonic() - started, 2)

    return {
        "total_calls": len(results),
        "completed_calls": completed_count,
        "task_completion_rate": round(completed_count / max(1, len(results)), 4),
        "barge_in_count": len(barge_samples),
        "p50_barge_in_stop_ms": round(p50_barge, 2),
        "p95_barge_in_stop_ms": round(p95_barge, 2),
        "avg_stt_ms": latency_summary["avg_stt_ms"],
        "avg_llm_ms": latency_summary["avg_llm_ms"],
        "avg_tts_ms": latency_summary["avg_tts_ms"],
        "avg_playback_ms": latency_summary["avg_playback_ms"],
        "p50_total_ms": latency_summary["p50_total_ms"],
        "p95_total_ms": latency_summary["p95_total_ms"],
        "wall_time_seconds": total_wall_s,
        "errors": [r.error for r in results if r.error],
    }


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint: ``python -m simulator.run --calls 50``."""
    parser = argparse.ArgumentParser(description="Offline WebSocket voice call simulator")
    parser.add_argument("--calls", type=int, default=50, help="Number of simulated calls")
    parser.add_argument("--ws-url", type=str, default=None, help="Target WS URL (optional)")
    parser.add_argument("--concurrency", type=int, default=5, help="Concurrent calls")
    parser.add_argument("--seed", type=int, default=42, help="Scenario seed")
    parser.add_argument("--out", type=str, default=None, help="Optional output JSON path")
    args = parser.parse_args(argv)

    summary = asyncio.run(
        run_simulation_batch(
            num_calls=args.calls,
            ws_url=args.ws_url,
            concurrency=args.concurrency,
            seed=args.seed,
        )
    )
    rendered = json.dumps(summary, indent=2)
    print(rendered)
    if args.out:
        out_path = Path(args.out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(rendered + "\n", encoding="utf-8")
    return 0 if summary["completed_calls"] == summary["total_calls"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
