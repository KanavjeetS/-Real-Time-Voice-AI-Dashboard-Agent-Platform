"""AI Calling Agent — Twilio Media Stream WebSocket Handler.

Hardened real-time audio pipeline:
- Signed Twilio start custom parameter; identities validated before external work
- Bilingual AI/transcript disclosure greeting
- Sustained-speech barge-in debounce (>=150ms) cancelling active_turn_task & TTS chunk loop
- Sentence-level streaming TTS (Edge / Kokoro / Offline)
- Deepgram 8s stall watchdog falling back cleanly to batch STT without double-triggering VAD
- Unified turn finalization (Slack alerts, DNC opt-out, warm transfer, DB persistence)
"""

from __future__ import annotations

import asyncio
import base64
import binascii
import contextlib
import json
import struct
import time
import uuid
from typing import Any

import structlog
from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from simulator.audio_codec import mulaw_to_pcm16

from app.conversation.contact_permission import (
    PermissionUnavailable,
    begin_signed_contact,
    end_signed_contact,
)
from app.conversation.memory import MemoryStore
from app.conversation.orchestrator import ConversationOrchestrator
from app.conversation.tools import trigger_warm_transfer
from app.core.config import settings
from app.core.errors import CRMUnavailableError
from app.core.security import is_local_synthetic_peer, redact_and_truncate, verify_stream_token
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


# Admission below is per event-loop worker. The configured call-row unique key is
# the cross-worker session claim; use a shared transactional DB for multiple workers.
_HANDSHAKE_SECONDS = 5.0
_MAX_EVENT_CHARS = 32_768
_MAX_MEDIA_BYTES = 16_000
_MAX_UTTERANCE_BYTES = 8_000 * 2 * 30
_connections: set[WebSocket] = set()
_active_sids: set[str] = set()


class _ProtocolError(Exception):
    """A frame violates the media-stream contract; do not log its contents."""


class CallSession:
    """Per-call state container."""

    def __init__(self, call_sid: str, agent_id: str | None = None) -> None:
        self.call_sid = call_sid
        self.agent_id = agent_id or DEFAULT_AGENT_ID
        self.call_db_id: uuid.UUID | None = None
        self.phone_number: str = ""
        self.contact_started: bool = False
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

    @property
    def recognition_hint(self) -> str | None:
        """For auto mode do not force the first buffered turn into English."""
        if self.language_mode in ("en", "hi"):
            return self.language_mode
        return self.detected_language if self.turn_index else None

    def track_background_task(self, task: asyncio.Task[Any]) -> None:
        self._background_tasks.add(task)
        task.add_done_callback(self._background_tasks.discard)


@router.websocket("/ws/twilio")
async def twilio_media_stream(
    websocket: WebSocket,
) -> None:
    """Authenticate the first start frame inside a bounded, side-effect-free handshake."""
    if (
        not settings.synthetic_media_enabled
        or not is_local_synthetic_peer(websocket.client.host if websocket.client else None)
        or len(_connections) >= settings.MAX_CONCURRENT_CALLS
        or websocket.query_params
    ):
        await websocket.close(code=1008)
        return
    _connections.add(websocket)
    state: dict[str, CallSession | None] = {"session": None}
    try:
        await websocket.accept()
        with contextlib.ExitStack() as claims:
            try:
                await asyncio.wait_for(
                    _handle_call(websocket, state, claims),
                    timeout=settings.CALL_TIMEOUT_SECONDS,
                )
            except _ProtocolError:
                with contextlib.suppress(RuntimeError, OSError):
                    await websocket.close(code=1008)
            except TimeoutError:
                with contextlib.suppress(RuntimeError, OSError):
                    await websocket.close(code=1000)
            except WebSocketDisconnect:
                pass
            finally:
                if state["session"] is not None:
                    owned = state["session"]
                    try:
                        await _finalize_call(owned)
                    finally:
                        if owned.contact_started:
                            try:
                                await end_signed_contact(owned.phone_number, owned.call_sid)
                            except PermissionUnavailable:
                                log.warning(
                                    "contact.media_close_unreconciled", call_sid=owned.call_sid
                                )
    finally:
        _connections.discard(websocket)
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

    # Wall-clock onset to completed local socket send, NOT media duration or carrier playout.
    if await send_clear(websocket, stream_sid):
        stop_ms = (time.monotonic() - onset) * 1000.0
        record_barge_in_stop(stop_ms)
        log.info("turn.barge_in_triggered", call_sid=session.call_sid, stop_ms=round(stop_ms, 2))
    if active is not None:
        with contextlib.suppress(asyncio.CancelledError):
            await active


async def _receive_text_frame(websocket: WebSocket) -> str:
    message = await websocket.receive()
    if message["type"] == "websocket.disconnect":
        raise WebSocketDisconnect(message.get("code", 1000))
    text = message.get("text")
    if not isinstance(text, str):
        raise _ProtocolError
    return text


async def _handle_call(
    websocket: WebSocket,
    state: dict[str, CallSession | None],
    claims: contextlib.ExitStack,
) -> None:
    """Main Twilio Media Streams event loop."""
    session: CallSession | None = None
    stream_sid: str | None = None

    handshake_deadline = asyncio.get_running_loop().time() + _HANDSHAKE_SECONDS
    connected_seen = False
    while True:
        if session is None:
            try:
                async with asyncio.timeout_at(handshake_deadline):
                    raw_msg = await _receive_text_frame(websocket)
            except TimeoutError:
                raise _ProtocolError from None
        else:
            raw_msg = await _receive_text_frame(websocket)
        if len(raw_msg) > _MAX_EVENT_CHARS:
            raise _ProtocolError
        try:
            msg = json.loads(raw_msg)
        except (ValueError, RecursionError):
            raise _ProtocolError from None
        if not isinstance(msg, dict):
            raise _ProtocolError
        event = msg.get("event")
        if session is None and event not in ("connected", "start"):
            raise _ProtocolError
        if session is not None and msg.get("streamSid") not in (None, stream_sid):
            raise _ProtocolError

        if event == "connected":
            if connected_seen or session is not None:
                raise _ProtocolError
            connected_seen = True

        elif event == "start":
            if session is not None:
                raise _ProtocolError
            start_data = msg.get("start")
            if not isinstance(start_data, dict):
                raise _ProtocolError
            call_sid = start_data.get("callSid")
            stream_sid = start_data.get("streamSid") or msg.get("streamSid")
            if (
                not isinstance(call_sid, str)
                or not 1 <= len(call_sid) <= 50
                or not isinstance(stream_sid, str)
                or not 1 <= len(stream_sid) <= 64
                or msg.get("streamSid") not in (None, stream_sid)
            ):
                raise _ProtocolError
            custom_params = _parse_custom_parameters(start_data.get("customParameters"))
            if settings.AUTH_ENABLED:
                token = custom_params.get("streamToken", "")
                if not token.isascii() or len(token) + len("streamToken") >= 500:
                    raise _ProtocolError
                signed = verify_stream_token(token)
                if not signed or signed.get("call_sid") != call_sid:
                    raise _ProtocolError
                agent_id = str(signed.get("agent_id") or DEFAULT_AGENT_ID)
                if custom_params.get("agentId", agent_id) != agent_id:
                    raise _ProtocolError
                # Bound to the signed outbound webhook, never an in-stream caller override.
                phone = str(signed.get("phone") or "")
            else:
                agent_id = custom_params.get("agentId") or DEFAULT_AGENT_ID
                phone = custom_params.get("to", "")
            if call_sid in _active_sids:
                raise _ProtocolError
            _active_sids.add(call_sid)
            claims.callback(_active_sids.discard, call_sid)
            session = CallSession(call_sid=call_sid, agent_id=agent_id)
            if (
                settings.TWILIO_MODE == "offline"
                and not settings.is_production
                and custom_params.get("fastPace") == "1"
            ):
                session.chunk_pace_sec = 0.005
            session.phone_number = phone
            # A failed or duplicate durable claim must not start providers or finalize a
            # session this connection does not own. Hold the local claim until cleanup.
            try:
                await CRMService.create_call_record(session)
            except CRMUnavailableError:
                await websocket.close(code=1013)
                return
            if (settings.db_configured or settings.is_production) and session.call_db_id is None:
                await websocket.close(code=1013)
                return
            if settings.AUTH_ENABLED and phone and settings.db_configured:
                try:
                    session.contact_started = await begin_signed_contact(phone, call_sid)
                except PermissionUnavailable:
                    await websocket.close(code=1013)
                    return
                if not session.contact_started:
                    await websocket.close(code=1013)
                    return
            state["session"] = session
            bind_call_context(call_sid)

            log.info(
                "call.started",
                call_sid=call_sid,
                agent_id=agent_id,
            )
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

            if session.language_mode in ("en", "hi"):
                session.detected_language = session.language_mode
            if (
                settings.ENABLE_STREAMING_STT
                and settings.DEEPGRAM_API_KEY
                and settings.effective_stt_provider in ("auto", "deepgram")
            ):
                stream = DeepgramStreamingSession(
                    call_sid=call_sid,
                    hint_language=session.recognition_hint,
                )
                if await stream.start():
                    session.stt_stream = stream

            greeting = session.greeting_hi if session.language_mode == "hi" else session.greeting_en
            greet_lang = "hi" if session.language_mode == "hi" else "en"
            session.active_turn_task = asyncio.create_task(
                _send_greeting(websocket, session, stream_sid, greeting, language=greet_lang)
            )

        elif event == "media" and session and stream_sid:
            media = msg.get("media")
            if not isinstance(media, dict) or msg.get("streamSid") != stream_sid:
                raise _ProtocolError
            payload = media.get("payload")
            if not isinstance(payload, str) or not payload:
                raise _ProtocolError
            try:
                mulaw_audio = base64.b64decode(payload, validate=True)
            except (ValueError, binascii.Error):
                raise _ProtocolError from None
            if not 1 <= len(mulaw_audio) <= _MAX_MEDIA_BYTES:
                raise _ProtocolError
            pcm_audio = mulaw_to_pcm16(mulaw_audio)
            streaming_healthy = session.stt_stream is not None and session.stt_stream.is_healthy
            if streaming_healthy and session.stt_stream is not None:
                await session.stt_stream.send_audio(pcm_audio)

            energy = compute_rms(pcm_audio)
            frame_ms = len(pcm_audio) / 16.0  # 8 kHz PCM16 mono -> 16 bytes/ms
            now = time.monotonic()

            if energy > settings.VAD_ENERGY_THRESHOLD:
                if len(session.audio_buffer) + len(pcm_audio) > _MAX_UTTERANCE_BYTES:
                    raise _ProtocolError
                session.audio_buffer.extend(pcm_audio)
                if session.speech_onset_time is None:
                    session.speech_onset_time = now
                    session.voiced_speech_ms = 0.0
                session.is_speaking = True
                session.voiced_speech_ms += frame_ms
                session.audio_silence_ms = 0.0
                session.last_speech_time = now

                if session.voiced_speech_ms >= settings.BARGE_IN_DEBOUNCE_MS and (
                    session.tts_playing
                    or (
                        session.active_turn_task is not None and not session.active_turn_task.done()
                    )
                ):
                    await _trigger_barge_in(websocket, session, stream_sid)

            elif session.is_speaking:
                # Debounce uninterrupted speech, not separate sounds across silence.
                session.speech_onset_time = None
                session.voiced_speech_ms = 0.0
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
    interrupted = session.was_interrupted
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
        interrupted=interrupted,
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
        session._slack_sent = True  # once-per-session synthetic diagnostic only
        log.info("turn.external_alert_suppressed", call_sid=session.call_sid)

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
                hint_language=session.recognition_hint,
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


async def send_clear(websocket: WebSocket, stream_sid: str) -> bool:
    """Send Twilio Media Streams ``clear`` event to flush buffered playback."""
    try:
        await websocket.send_json({"event": "clear", "streamSid": stream_sid})
    except (WebSocketDisconnect, OSError, RuntimeError):
        return False
    return True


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


def compute_rms(pcm_bytes: bytes) -> float:
    """Compute RMS energy of 16-bit PCM mono audio."""
    if len(pcm_bytes) < 2:
        return 0.0
    n = len(pcm_bytes) // 2
    samples = struct.unpack(f"<{n}h", pcm_bytes[: n * 2])
    if not samples:
        return 0.0
    return float((sum(s * s for s in samples) / len(samples)) ** 0.5)
