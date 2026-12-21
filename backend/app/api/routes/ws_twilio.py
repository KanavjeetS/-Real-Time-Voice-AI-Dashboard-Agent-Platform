"""AI Calling Agent — Twilio Media Stream WebSocket Handler.

Hardened real-time audio pipeline:
- HMAC stream token verification (?token=...)
- Bilingual recording consent greeting
- Sustained-speech barge-in debounce (>=150ms) cancelling active_turn_task & TTS chunk loop
- Sentence-level streaming TTS (Edge / Kokoro / Offline)
- Deepgram 8s stall watchdog falling back cleanly to batch STT without double-triggering VAD
- Unified turn finalization (Slack alerts, DNC opt-out, warm transfer, DB persistence)
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import json
import struct
import time
import uuid
from typing import Any

import structlog
from fastapi import APIRouter, Query, WebSocket, WebSocketDisconnect

from app.conversation.memory import MemoryStore
from app.conversation.orchestrator import ConversationOrchestrator
from app.conversation.tools import trigger_warm_transfer
from app.core.config import settings
from app.core.errors import CRMUnavailableError
from app.core.security import redact_and_truncate, verify_stream_token
from app.observability.latency import LatencyAggregator, TurnLatency, record_barge_in_stop
from app.observability.tracing import bind_call_context, clear_call_context
from app.services.crm import CRMService
from app.services.defaults import (
    DEFAULT_AGENT_ID,
    DEFAULT_GREETING_EN,
    DEFAULT_GREETING_HI,
    DEFAULT_SYSTEM_PROMPT,
)
from app.services.stt import STTService
from app.services.stt_streaming import DeepgramStreamingSession
from app.services.tts import TTSService
from app.utils.language import resolve_conversation_language
from app.workers.queue import JobType, enqueue

log = structlog.get_logger()
router = APIRouter()

_inference_semaphore = asyncio.Semaphore(settings.MAX_CONCURRENT_CALLS)
MULAW_CHUNK_BYTES = 160  # 20 ms @ 8 kHz G.711


class CallSession:
    """Per-call state container."""

    def __init__(self, call_sid: str, agent_id: str | None = None) -> None:
        self.call_sid = call_sid
        self.agent_id = agent_id or DEFAULT_AGENT_ID
        self.call_db_id: uuid.UUID | None = None
        self.phone_number: str = ""
        self.turn_index: int = 0
        self.conversation_history: list[dict[str, Any]] = []
        self.detected_language: str = "en"
        self.current_intent: str = "neutral"
        self.follow_up_action: str = "continue"
        self.audio_buffer: bytearray = bytearray()
        self.is_speaking: bool = False
        self.voiced_speech_ms: float = 0.0
        self.audio_silence_ms: float = 0.0
        self.speech_onset_time: float | None = None
        self.last_speech_time: float = time.monotonic()
        self.call_start_time: float = time.monotonic()
        self.tts_playing: bool = False
        self.tts_cancel_event: asyncio.Event = asyncio.Event()
        self.active_turn_task: asyncio.Task[None] | None = None
        self._slack_sent: bool = False
        self.lead_score: float = 0.0
        self.intent_confidence: float = 0.0
        self.dialogue_state: str = "greeting"
        self.was_interrupted: bool = False
        self.system_prompt: str = DEFAULT_SYSTEM_PROMPT
        self.escalation_number: str | None = None
        self.greeting_en: str = DEFAULT_GREETING_EN
        self.greeting_hi: str = DEFAULT_GREETING_HI
        self.language_mode: str = "auto"
        self._processing_turn: bool = False
        self.stt_stream: DeepgramStreamingSession | None = None
        self.chunk_pace_sec: float = 0.02
        self._background_tasks: set[asyncio.Task[Any]] = set()

    def track_background_task(self, task: asyncio.Task[Any]) -> None:
        self._background_tasks.add(task)
        task.add_done_callback(self._background_tasks.discard)


@router.websocket("/ws/twilio")
async def twilio_media_stream(
    websocket: WebSocket,
    token: str | None = Query(default=None),
) -> None:
    """Authenticated Twilio Media Streams WebSocket endpoint."""
    token_payload: dict[str, Any] | None = None
    if settings.AUTH_ENABLED:
        token_payload = verify_stream_token(token)
        if token_payload is None:
            log.warning("ws.rejected_invalid_token")
            await websocket.close(code=1008)
            return

    await websocket.accept()
    state: dict[str, CallSession | None] = {"session": None}

    try:
        await asyncio.wait_for(
            _handle_call(websocket, state, token_payload=token_payload),
            timeout=settings.CALL_TIMEOUT_SECONDS,
        )
    except TimeoutError:
        sid = state["session"].call_sid if state["session"] else "unknown"
        log.warning("call.timeout", call_sid=sid)
        with contextlib.suppress(Exception):
            await websocket.close(code=1000)
    except WebSocketDisconnect:
        sid = state["session"].call_sid if state["session"] else "unknown"
        log.info("call.disconnected", call_sid=sid)
    except Exception as exc:
        log.error("call.error", error=str(exc), exc_info=True)
    finally:
        if state["session"] is not None:
            await _finalize_call(state["session"])
        clear_call_context()


async def _trigger_barge_in(
    websocket: WebSocket,
    session: CallSession,
    stream_sid: str,
) -> None:
    """Immediately stop TTS playback, cancel active generation task, and emit clear."""
    onset = session.speech_onset_time or time.monotonic()
    session.tts_cancel_event.set()
    session.tts_playing = False
    session.was_interrupted = True

    active = session.active_turn_task
    if active is not None and not active.done():
        active.cancel()
    session.active_turn_task = None
    session._processing_turn = False

    await send_clear(websocket, stream_sid)
    stop_ms = min((time.monotonic() - onset) * 1000.0, session.voiced_speech_ms)
    record_barge_in_stop(stop_ms)
    log.info("turn.barge_in_triggered", call_sid=session.call_sid, stop_ms=round(stop_ms, 2))


async def _handle_call(
    websocket: WebSocket,
    state: dict[str, CallSession | None],
    *,
    token_payload: dict[str, Any] | None = None,
) -> None:
    """Main Twilio Media Streams event loop."""
    session: CallSession | None = None
    stream_sid: str | None = None

    async for raw_msg in websocket.iter_text():
        try:
            msg = json.loads(raw_msg)
        except json.JSONDecodeError:
            continue

        event = msg.get("event")

        if event == "connected":
            log.info("twilio.connected")

        elif event == "start":
            start_data = msg.get("start") or {}
            token_call_sid = str(token_payload.get("call_sid") or "") if token_payload else ""
            token_agent_id = str(token_payload.get("agent_id") or "") if token_payload else ""

            call_sid = str(
                start_data.get("callSid") or token_call_sid or f"local-{uuid.uuid4().hex[:8]}"
            )
            stream_sid = str(start_data.get("streamSid") or msg.get("streamSid") or "")
            custom_params = _parse_custom_parameters(start_data.get("customParameters"))
            agent_id = custom_params.get("agentId") or token_agent_id or DEFAULT_AGENT_ID

            session = CallSession(call_sid=call_sid, agent_id=agent_id)
            if custom_params.get("fastPace") == "1":
                session.chunk_pace_sec = 0.005
            session.phone_number = str(
                custom_params.get("to") or start_data.get("to", "") or start_data.get("from", "")
            )
            state["session"] = session
            bind_call_context(call_sid)

            if (
                settings.ENABLE_STREAMING_STT
                and settings.DEEPGRAM_API_KEY
                and settings.effective_stt_provider in ("auto", "deepgram")
            ):
                stream = DeepgramStreamingSession(
                    call_sid=call_sid,
                    hint_language=session.detected_language,
                )
                if await stream.start():
                    session.stt_stream = stream

            log.info(
                "call.started",
                call_sid=call_sid,
                phone=session.phone_number,
                agent_id=agent_id,
            )
            # The CRM is best-effort for a live call: when it is down the caller still gets the
            # default agent, and the failure is logged and counted by CRMService.
            try:
                await CRMService.create_call_record(session)
            except CRMUnavailableError:
                log.warning("call.crm_record_degraded", call_sid=call_sid)

            try:
                agent = await CRMService.get_agent(agent_id)
            except CRMUnavailableError:
                log.warning("call.agent_lookup_degraded", call_sid=call_sid, agent_id=agent_id)
                agent = None
            if agent:
                session.system_prompt = str(agent.get("system_prompt") or DEFAULT_SYSTEM_PROMPT)
                session.escalation_number = (
                    str(agent["escalation_number"]) if agent.get("escalation_number") else None
                )
                session.language_mode = str(agent.get("language_mode") or "auto")
                if agent.get("greeting_en"):
                    session.greeting_en = str(agent["greeting_en"])
                if agent.get("greeting_hi"):
                    session.greeting_hi = str(agent["greeting_hi"])

            greeting = session.greeting_hi if session.language_mode == "hi" else session.greeting_en
            greet_lang = "hi" if session.language_mode == "hi" else "en"
            session.active_turn_task = asyncio.create_task(
                _send_greeting(websocket, session, stream_sid, greeting, language=greet_lang)
            )

        elif event == "media" and session and stream_sid:
            payload = (msg.get("media") or {}).get("payload", "")
            if not payload:
                continue

            mulaw_audio = base64.b64decode(payload)
            pcm_audio = mulaw_to_pcm16(mulaw_audio)
            streaming_healthy = session.stt_stream is not None and session.stt_stream.is_healthy
            if streaming_healthy and session.stt_stream is not None:
                await session.stt_stream.send_audio(pcm_audio)

            energy = compute_rms(pcm_audio)
            frame_ms = len(pcm_audio) / 16.0  # 8 kHz PCM16 mono -> 16 bytes/ms
            now = time.monotonic()

            if energy > settings.VAD_ENERGY_THRESHOLD:
                session.audio_buffer.extend(pcm_audio)
                if not session.is_speaking:
                    session.speech_onset_time = now
                    session.voiced_speech_ms = 0.0
                session.is_speaking = True
                session.voiced_speech_ms += frame_ms
                session.audio_silence_ms = 0.0
                session.last_speech_time = now

                onset = session.speech_onset_time or now
                sustained_ms = max((now - onset) * 1000.0, session.voiced_speech_ms)
                if sustained_ms >= settings.BARGE_IN_DEBOUNCE_MS and (
                    session.tts_playing
                    or (
                        session.active_turn_task is not None and not session.active_turn_task.done()
                    )
                ):
                    await _trigger_barge_in(websocket, session, stream_sid)

            elif session.is_speaking:
                session.audio_silence_ms += frame_ms
                silence_ms = max(
                    (now - session.last_speech_time) * 1000.0,
                    session.audio_silence_ms,
                )
                if (
                    silence_ms >= settings.VAD_SILENCE_THRESHOLD_MS
                    and len(session.audio_buffer) >= settings.VAD_MIN_UTTERANCE_BYTES
                ):
                    if session.stt_stream is not None and session.stt_stream.is_healthy:
                        # Deepgram handles finalization; do not spawn duplicate VAD turn.
                        await session.stt_stream.finalize()
                        session.is_speaking = False
                        session.speech_onset_time = None
                        session.voiced_speech_ms = 0.0
                        session.audio_silence_ms = 0.0
                    elif not session._processing_turn:
                        utterance_audio = bytes(session.audio_buffer)
                        session.audio_buffer.clear()
                        session.is_speaking = False
                        session.speech_onset_time = None
                        session.voiced_speech_ms = 0.0
                        session.audio_silence_ms = 0.0
                        session._processing_turn = True
                        session.active_turn_task = asyncio.create_task(
                            _process_utterance(websocket, session, stream_sid, utterance_audio)
                        )
            else:
                session.speech_onset_time = None
                session.voiced_speech_ms = 0.0
                session.audio_silence_ms = 0.0

            # Streaming path: process Deepgram finalized transcript immediately.
            if (
                session.stt_stream is not None
                and session.stt_stream.is_healthy
                and not session._processing_turn
            ):
                streamed_text = await session.stt_stream.pop_final_transcript()
                if streamed_text:
                    session.audio_buffer.clear()
                    session.is_speaking = False
                    session.speech_onset_time = None
                    session._processing_turn = True
                    session.active_turn_task = asyncio.create_task(
                        _process_streamed_transcript(websocket, session, stream_sid, streamed_text)
                    )

        elif event == "stop" and session:
            log.info("call.stop_received", call_sid=session.call_sid)
            break


async def _execute_turn_pipeline(
    websocket: WebSocket,
    session: CallSession,
    stream_sid: str,
    transcript: str,
    latency: TurnLatency,
) -> None:
    """Shared orchestration, sentence-streaming TTS, Slack alert, warm transfer, and hangup."""
    cleaned = transcript.strip()
    if not cleaned:
        return

    language = resolve_conversation_language(cleaned, None, session.detected_language)
    session.detected_language = language
    if session.was_interrupted:
        cleaned = f"[Customer interrupted] {cleaned}"
        session.was_interrupted = False

    log.info(
        "turn.user_speech",
        call_sid=session.call_sid,
        preview=redact_and_truncate(cleaned, 100),
        language=language,
    )

    session.conversation_history.append({"role": "user", "content": cleaned})

    orch = await ConversationOrchestrator.process_turn(
        call_sid=session.call_sid,
        turn_index=session.turn_index,
        user_text=cleaned,
        language=language,
        conversation_history=session.conversation_history,
        system_prompt=session.system_prompt,
        latency=latency,
        phone_number=session.phone_number,
    )

    response_text = orch.response
    session.current_intent = orch.intent
    session.follow_up_action = orch.intent_action
    session.intent_confidence = orch.intent_confidence
    session.dialogue_state = orch.dialogue_state
    session.lead_score = orch.lead_score
    session.conversation_history.append({"role": "assistant", "content": response_text})

    log.info(
        "turn.agent_response",
        call_sid=session.call_sid,
        preview=redact_and_truncate(response_text, 100),
        intent=orch.intent,
        confidence=orch.intent_confidence,
        state=orch.dialogue_state,
        lead_score=orch.lead_score,
    )

    await _generate_and_send_tts(
        websocket,
        session,
        stream_sid,
        response_text,
        language=language,
        latency=latency,
    )

    breakdown = latency.finish()
    LatencyAggregator.record(breakdown)
    turn_idx = session.turn_index
    session.turn_index += 1

    save_task = asyncio.create_task(
        _persist_turn(
            session,
            cleaned,
            response_text,
            language,
            int(breakdown["total_ms"]),
            turn_index=turn_idx,
        )
    )
    session.track_background_task(save_task)

    if orch.notify_slack and not session._slack_sent:
        session._slack_sent = True
        await enqueue(
            JobType.SLACK_ALERT,
            {
                "call_sid": session.call_sid,
                "phone": session.phone_number,
                "transcript": redact_and_truncate(cleaned, 180),
                "intent": orch.intent,
                "language": language,
            },
        )

    if orch.trigger_warm_transfer:
        target = session.escalation_number or settings.WARM_TRANSFER_NUMBER
        if target:
            await trigger_warm_transfer(call_sid=session.call_sid, target_number=target)

    if orch.should_end_call:
        await asyncio.sleep(0.1 if session.chunk_pace_sec < 0.01 else 1.5)
        with contextlib.suppress(Exception):
            await websocket.close(code=1000)


async def _persist_turn(
    session: CallSession,
    user_text: str,
    agent_text: str,
    language: str,
    latency_ms: int,
    *,
    turn_index: int,
) -> None:
    """Persist one turn without letting a CRM outage surface inside the media loop."""
    try:
        await CRMService.save_turn(
            session, user_text, agent_text, language, latency_ms, turn_index=turn_index
        )
    except CRMUnavailableError:
        log.warning("turn.persist_degraded", call_sid=session.call_sid, turn_index=turn_index)


async def _process_utterance(
    websocket: WebSocket,
    session: CallSession,
    stream_sid: str,
    audio_bytes: bytes,
) -> None:
    """Layer 1+2 buffered STT -> Conversation Engine -> sentence-streaming TTS."""
    try:
        async with _inference_semaphore:
            latency = TurnLatency(call_sid=session.call_sid, turn_index=session.turn_index)
            stt_result = await STTService.transcribe(
                audio_bytes,
                hint_language=session.detected_language,
            )
            latency.mark_stt(int(stt_result["latency_ms"]))
            transcript = str(stt_result.get("transcript") or "")
            if not transcript.strip():
                return
            await _execute_turn_pipeline(websocket, session, stream_sid, transcript, latency)
    except asyncio.CancelledError:
        log.info("turn.cancelled_by_barge_in", call_sid=session.call_sid)
        raise
    except Exception as exc:
        log.error("turn.process_error", call_sid=session.call_sid, error=str(exc), exc_info=True)
    finally:
        session._processing_turn = False


async def _process_streamed_transcript(
    websocket: WebSocket,
    session: CallSession,
    stream_sid: str,
    transcript: str,
) -> None:
    """Process Deepgram finalized transcript with full Slack/transfer/hangup parity."""
    try:
        async with _inference_semaphore:
            latency = TurnLatency(call_sid=session.call_sid, turn_index=session.turn_index)
            latency.mark_stt(1)
            await _execute_turn_pipeline(websocket, session, stream_sid, transcript, latency)
    except asyncio.CancelledError:
        log.info("turn.stream_cancelled_by_barge_in", call_sid=session.call_sid)
        raise
    except Exception as exc:
        log.error(
            "turn.stream_process_error",
            call_sid=session.call_sid,
            error=str(exc),
            exc_info=True,
        )
    finally:
        session._processing_turn = False


async def _send_greeting(
    websocket: WebSocket,
    session: CallSession,
    stream_sid: str | None,
    greeting: str,
    *,
    language: str = "en",
) -> None:
    try:
        await _generate_and_send_tts(websocket, session, stream_sid, greeting, language=language)
    except asyncio.CancelledError:
        log.info("call.greeting_interrupted", call_sid=session.call_sid)
        raise
    except Exception as exc:
        log.error("call.greeting_tts_failed", error=str(exc), exc_info=True)


async def _generate_and_send_tts(
    websocket: WebSocket,
    session: CallSession,
    stream_sid: str | None,
    text: str,
    language: str = "en",
    latency: TurnLatency | None = None,
) -> None:
    """Synthesize TTS sentence-by-sentence and stream 20 ms mu-law chunks with barge-in guard."""
    if not stream_sid:
        log.warning("tts.skip_no_stream_sid", call_sid=session.call_sid)
        return

    session.tts_cancel_event.clear()
    session.tts_playing = True
    tts_ms_total = 0
    playback_start: float | None = None
    total_bytes = 0

    try:
        synth_start = time.monotonic()
        first_sentence = True
        async for sentence_audio in TTSService.synthesize_streaming(text, language=language):
            if session.tts_cancel_event.is_set() or not session.tts_playing:
                break
            if first_sentence:
                tts_ms_total = int((time.monotonic() - synth_start) * 1000)
                first_sentence = False
                playback_start = time.monotonic()

            total_bytes += len(sentence_audio)
            for i in range(0, len(sentence_audio), MULAW_CHUNK_BYTES):
                if session.tts_cancel_event.is_set() or not session.tts_playing:
                    break
                chunk = sentence_audio[i : i + MULAW_CHUNK_BYTES]
                await websocket.send_json(
                    {
                        "event": "media",
                        "streamSid": stream_sid,
                        "media": {"payload": base64.b64encode(chunk).decode("utf-8")},
                    }
                )
                await asyncio.sleep(session.chunk_pace_sec)

        if latency is not None:
            latency.mark_tts(tts_ms_total)
            if playback_start is not None:
                latency.mark_playback(int((time.monotonic() - playback_start) * 1000))

        log.info(
            "tts.streamed",
            call_sid=session.call_sid,
            bytes=total_bytes,
            cancelled=session.tts_cancel_event.is_set(),
        )
    except asyncio.CancelledError:
        session.tts_playing = False
        raise
    except (WebSocketDisconnect, RuntimeError, OSError) as exc:
        # Twilio hung up or the socket closed mid-playback.
        log.warning("tts.stream_interrupted", call_sid=session.call_sid, error=str(exc))
    finally:
        session.tts_playing = False


async def send_clear(websocket: WebSocket, stream_sid: str) -> None:
    """Send Twilio Media Streams ``clear`` event to flush buffered playback."""
    with contextlib.suppress(Exception):
        await websocket.send_json({"event": "clear", "streamSid": stream_sid})


async def _finalize_call(session: CallSession) -> None:
    if session.active_turn_task is not None and not session.active_turn_task.done():
        session.active_turn_task.cancel()
        with contextlib.suppress(asyncio.CancelledError, Exception):
            await session.active_turn_task
    for bg in list(session._background_tasks):
        with contextlib.suppress(Exception):
            await bg
    if session.stt_stream is not None:
        await session.stt_stream.close()
    try:
        await CRMService.finalize_call(session)
    except CRMUnavailableError:
        log.warning("call.finalize_degraded", call_sid=session.call_sid)
    await MemoryStore.delete(session.call_sid)
    if session.call_db_id is not None:
        await enqueue(
            JobType.POST_CALL_SUMMARY,
            {
                "call_db_id": str(session.call_db_id),
                "call_sid": session.call_sid,
                "language": session.detected_language,
            },
        )
        await enqueue(
            JobType.LEAD_SCORE_SYNC,
            {
                "call_db_id": str(session.call_db_id),
                "lead_score": session.lead_score,
                "intent": session.current_intent,
            },
        )


def _parse_custom_parameters(raw: object) -> dict[str, str]:
    """Twilio may send customParameters as dict or list of {name, value}."""
    if not raw:
        return {}
    if isinstance(raw, dict):
        return {str(k): str(v) for k, v in raw.items()}
    if isinstance(raw, list):
        out: dict[str, str] = {}
        for item in raw:
            if isinstance(item, dict) and "name" in item and "value" in item:
                out[str(item["name"])] = str(item["value"])
        return out
    return {}


def mulaw_to_pcm16(mulaw_bytes: bytes) -> bytes:
    """Decode G.711 mu-law bytes to 16-bit signed PCM."""
    result: list[int] = []
    for raw in mulaw_bytes:
        byte = (~raw) & 0xFF
        sign = byte & 0x80
        exponent = (byte >> 4) & 0x07
        mantissa = byte & 0x0F
        sample = ((mantissa << 1) + 33) << (exponent + 2)
        if sign:
            sample = -sample
        result.append(max(-32768, min(32767, sample)))
    return struct.pack(f"<{len(result)}h", *result)


def compute_rms(pcm_bytes: bytes) -> float:
    """Compute RMS energy of 16-bit PCM mono audio."""
    if len(pcm_bytes) < 2:
        return 0.0
    n = len(pcm_bytes) // 2
    samples = struct.unpack(f"<{n}h", pcm_bytes[: n * 2])
    if not samples:
        return 0.0
    return float((sum(s * s for s in samples) / len(samples)) ** 0.5)
