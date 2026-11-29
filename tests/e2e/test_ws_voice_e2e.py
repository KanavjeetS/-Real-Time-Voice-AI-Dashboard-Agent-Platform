"""End-to-end WebSocket voice pipeline tests (auth, barge-in <=300ms, DNC, simulator)."""

from __future__ import annotations

import asyncio
import base64
import contextlib
import json
import socket
import time

import pytest
import uvicorn
import websockets
from simulator.audio_codec import encode_speech_mulaw, generate_silence_mulaw
from simulator.run import run_simulation_batch

from app.conversation.tools import is_phone_dnc
from app.core.security import create_stream_token


async def _start_local_ws_server() -> tuple[uvicorn.Server, asyncio.Task[None], int]:
    from main import app as fastapi_app

    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()

    started = asyncio.Event()

    class _Srv(uvicorn.Server):
        async def startup(self, sockets: list[socket.socket] | None = None) -> None:
            await super().startup(sockets=sockets)
            started.set()

    srv = _Srv(
        uvicorn.Config(
            fastapi_app,
            host="127.0.0.1",
            port=port,
            log_level="warning",
            ws="websockets-sansio",
        )
    )
    task = asyncio.create_task(srv.serve())
    await started.wait()
    return srv, task, port


async def test_ws_rejects_unauthenticated_connection() -> None:
    srv, srv_task, port = await _start_local_ws_server()
    try:
        with pytest.raises((websockets.InvalidHandshake, websockets.ConnectionClosed, OSError)):
            async with websockets.connect(f"ws://127.0.0.1:{port}/api/v1/ws/twilio") as ws:
                await ws.recv()
    finally:
        srv.should_exit = True
        with contextlib.suppress(Exception):
            await asyncio.wait_for(srv_task, timeout=5.0)


async def test_ws_barge_in_cancels_tts_within_300ms_and_dnc_opt_out() -> None:
    srv, srv_task, port = await _start_local_ws_server()
    try:
        token = create_stream_token(call_sid="CA-E2E-1")
        ws_url = f"ws://127.0.0.1:{port}/api/v1/ws/twilio?token={token}"
        phone = "+919000000888"

        outbound_chunks = 0
        clear_received = asyncio.Event()
        media_received = asyncio.Event()

        async with websockets.connect(ws_url) as ws:

            async def _recv() -> None:
                nonlocal outbound_chunks
                with contextlib.suppress(websockets.ConnectionClosed):
                    async for raw in ws:
                        evt = json.loads(raw)
                        if evt.get("event") == "media":
                            outbound_chunks += 1
                            media_received.set()
                        elif evt.get("event") == "clear":
                            clear_received.set()

            recv_task = asyncio.create_task(_recv())
            try:
                await ws.send(json.dumps({"event": "connected"}))
                await ws.send(
                    json.dumps(
                        {
                            "event": "start",
                            "streamSid": "MZ-E2E-1",
                            "start": {
                                "callSid": "CA-E2E-1",
                                "streamSid": "MZ-E2E-1",
                                "customParameters": {
                                    "agentId": "00000000-0000-0000-0000-000000000001",
                                    "to": phone,
                                },
                            },
                        }
                    )
                )

                # Wait for greeting audio chunks to start streaming (normal 20ms pacing)
                await asyncio.wait_for(media_received.wait(), timeout=2.0)

                # Send >150ms of sustained speech while greeting is playing -> barge-in
                speech = encode_speech_mulaw("Stop calling me right now.", min_duration_s=0.36)
                t0 = time.monotonic()
                for off in range(0, len(speech), 160):
                    await ws.send(
                        json.dumps(
                            {
                                "event": "media",
                                "streamSid": "MZ-E2E-1",
                                "media": {
                                    "payload": base64.b64encode(speech[off : off + 160]).decode(
                                        "ascii"
                                    )
                                },
                            }
                        )
                    )
                    await asyncio.sleep(0.01)

                await asyncio.wait_for(clear_received.wait(), timeout=1.0)
                barge_stop_ms = (time.monotonic() - t0) * 1000.0
                assert barge_stop_ms <= 300.0

                # Finish utterance with 320ms of silence frames so VAD triggers DNC opt-out turn
                silence = generate_silence_mulaw(duration_s=0.32)
                for off in range(0, len(silence), 160):
                    await ws.send(
                        json.dumps(
                            {
                                "event": "media",
                                "streamSid": "MZ-E2E-1",
                                "media": {
                                    "payload": base64.b64encode(silence[off : off + 160]).decode(
                                        "ascii"
                                    )
                                },
                            }
                        )
                    )
                await asyncio.sleep(0.4)
                with contextlib.suppress(websockets.ConnectionClosed):
                    await ws.send(json.dumps({"event": "stop", "streamSid": "MZ-E2E-1"}))
            finally:
                recv_task.cancel()
                with contextlib.suppress(asyncio.CancelledError, Exception):
                    await recv_task

        assert outbound_chunks > 0
        assert await is_phone_dnc(phone) is True
    finally:
        srv.should_exit = True
        with contextlib.suppress(Exception):
            await asyncio.wait_for(srv_task, timeout=5.0)


async def test_simulator_batch_e2e_completes_all_7_scenarios() -> None:
    report = await run_simulation_batch(num_calls=7, concurrency=3, seed=42)
    assert report["total_calls"] == 7
    assert report["completed_calls"] == 7
    assert report["task_completion_rate"] == 1.0
    assert report["barge_in_count"] >= 1
    assert report["p95_barge_in_stop_ms"] <= 300.0
    assert report["errors"] == []
