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
                await ws.send(
                    json.dumps(
                        {"event": "start", "start": {"callSid": "CA-E2E-1", "streamSid": "MZ-1"}}
                    )
                )
                await ws.recv()
    finally:
        srv.should_exit = True
        with contextlib.suppress(Exception):
            await asyncio.wait_for(srv_task, timeout=5.0)


async def test_ws_barge_in_cancels_tts_within_300ms_and_dnc_opt_out() -> None:
    srv, srv_task, port = await _start_local_ws_server()
    try:
        phone = "+919000000888"
        token = create_stream_token(call_sid="CA-E2E-1", phone_number=phone)
        ws_url = f"ws://127.0.0.1:{port}/api/v1/ws/twilio"

        outbound_chunks = 0
        clear_at = 0.0
        clear_received = asyncio.Event()
        media_received = asyncio.Event()

        async with websockets.connect(ws_url) as ws:

            async def _recv() -> None:
                nonlocal outbound_chunks, clear_at
                with contextlib.suppress(websockets.ConnectionClosed):
                    async for raw in ws:
                        evt = json.loads(raw)
                        if evt.get("event") == "media":
                            outbound_chunks += 1
                            media_received.set()
                        elif evt.get("event") == "clear":
                            clear_at = time.monotonic()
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
                                    "streamToken": token,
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
                barge_stop_ms = (clear_at - t0) * 1000.0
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


async def test_concurrent_signed_calls_bind_phone_and_only_interrupt_their_own_stream(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Six real loopback sockets, offline FSK audio only; no carrier/ASR quality claim."""
    from xml.etree import ElementTree as ET

    import httpx
    from sqlalchemy import select
    from twilio.request_validator import RequestValidator

    from app.core.config import settings
    from app.db import session as db_session
    from app.models.call import Call, DNCEntry

    srv, server, port = await _start_local_ws_server()
    base = f"http://127.0.0.1:{port}"
    path = "/api/v1/ws/twilio/twiml"
    key = "test-webhook-signature-local"
    monkeypatch.setattr(settings, "TWILIO_AUTH_TOKEN", key)
    monkeypatch.setattr(settings, "TWILIO_WEBHOOK_BASE_URL", base)
    # Create all call sessions and receive each greeting before starting any speech.
    barrier = asyncio.Barrier(6)
    outcomes: dict[int, list[float]] = {}
    greeted: dict[int, int] = {}
    signed_phones = {f"CA-gated-{i}": f"+120255501{i:02d}" for i in range(6)}

    async def call(i: int, http: httpx.AsyncClient) -> None:
        sid, stream = f"CA-gated-{i}", f"MZ-gated-{i}"
        form = {"CallSid": sid, "To": signed_phones[sid]}
        resp = await http.post(
            base + path,
            data=form,
            headers={
                "X-Twilio-Signature": RequestValidator(key).compute_signature(base + path, form)
            },
        )
        assert resp.status_code == 200, resp.status_code
        node = ET.fromstring(resp.content).find("./Connect/Stream")  # noqa: S314 - local fixture
        assert node is not None and node.attrib["url"] == f"wss://127.0.0.1:{port}/api/v1/ws/twilio"
        params = {p.attrib["name"]: p.attrib["value"] for p in node.findall("Parameter")}
        # Only transport changes on loopback; the TwiML path and parameters are unchanged.
        async with websockets.connect(node.attrib["url"].replace("wss://", "ws://", 1)) as ws:
            await ws.send(json.dumps({"event": "connected"}))
            await ws.send(
                json.dumps(
                    {
                        "event": "start",
                        "streamSid": stream,
                        "start": {"callSid": sid, "streamSid": stream, "customParameters": params},
                    }
                )
            )
            ready = asyncio.Event()
            outcomes[i], greeted[i] = [], 0

            async def receive() -> None:
                async for packet in ws:
                    event = json.loads(packet)
                    assert event["streamSid"] == stream
                    if event["event"] == "media":
                        greeted[i] += 1
                        ready.set()
                    if event["event"] == "clear":
                        outcomes[i].append(time.monotonic())

            reader = asyncio.create_task(receive())
            try:
                await asyncio.wait_for(ready.wait(), 5)
                await asyncio.wait_for(barrier.wait(), 5)
                if i % 2 == 0:
                    start = time.monotonic()
                    phrases = {
                        0: "Please stop calling me.",
                        2: "Never phone this number again.",
                        4: "मुझे दोबारा फोन मत करो।",
                    }
                    audio = encode_speech_mulaw(phrases[i]) + generate_silence_mulaw(0.36)
                    for offset in range(0, len(audio), 160):
                        await ws.send(
                            json.dumps(
                                {
                                    "event": "media",
                                    "streamSid": stream,
                                    "media": {
                                        "payload": base64.b64encode(
                                            audio[offset : offset + 160]
                                        ).decode("ascii")
                                    },
                                }
                            )
                        )
                        await asyncio.sleep(0.020)
                    assert len(outcomes[i]) == 1
                    outcomes[i][0] = (outcomes[i][0] - start) * 1000
                else:
                    if i in (1, 3):
                        # Short distinct noises separated by quiet frames are not one interruption.
                        for fragment in (
                            [True] * 3 + [False] * 3 + [True] * 3 + [False] * 2 + [True] * 3
                        ):
                            chunk = (b"\x10" if fragment else b"\xff") * 160
                            await ws.send(
                                json.dumps(
                                    {
                                        "event": "media",
                                        "streamSid": stream,
                                        "media": {
                                            "payload": base64.b64encode(chunk).decode("ascii")
                                        },
                                    }
                                )
                            )
                            await asyncio.sleep(0.020)
                    await asyncio.sleep(0.4)
                await ws.send(json.dumps({"event": "stop", "streamSid": stream}))
            finally:
                await ws.close()
                await asyncio.wait_for(reader, 4)

    try:
        async with (
            httpx.AsyncClient(trust_env=False, timeout=4) as http,
            asyncio.TaskGroup() as group,
        ):
            for i in range(6):
                group.create_task(call(i, http))
        assert db_session.AsyncSessionLocal is not None
        async with db_session.AsyncSessionLocal() as db:
            rows = (await db.execute(select(Call.call_sid, Call.phone_number))).all()
            bindings = {sid: phone for sid, phone in rows}
            blocked = set((await db.scalars(select(DNCEntry.phone))).all())
        assert bindings == signed_phones
        assert blocked == {signed_phones[f"CA-gated-{i}"] for i in (0, 2, 4)}
        assert all(greeted[i] > 0 for i in range(6))
        assert all(not outcomes[i] for i in (1, 3, 5))
        values = [round(outcomes[i][0], 2) for i in (0, 2, 4)]
        print("six-client loopback clear receipt (ms):", json.dumps(values))
        assert all(0 < v <= 300 for v in values), values
    finally:
        srv.should_exit = True
        await asyncio.wait_for(server, 5)
