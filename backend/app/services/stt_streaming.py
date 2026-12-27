"""Realtime streaming STT session using Deepgram WebSocket API with stall watchdog."""

from __future__ import annotations

import asyncio
import contextlib
import json
import time
from typing import Any

import structlog
import websockets
from websockets.exceptions import WebSocketException

from app.core.config import settings
from app.core.errors import record_dependency_failure

# Transport failures from the Deepgram socket: handshake/protocol errors, network, timeouts.
_STREAM_ERRORS: tuple[type[Exception], ...] = (
    WebSocketException,
    OSError,
    TimeoutError,
)

log = structlog.get_logger()


class DeepgramStreamingSession:
    """Streaming Deepgram session with 8s inactivity/stall watchdog and clean batch fallback."""

    def __init__(
        self,
        call_sid: str,
        hint_language: str | None = None,
        *,
        stall_timeout_s: float | None = None,
    ) -> None:
        self.call_sid = call_sid
        self.hint_language = hint_language
        self.stall_timeout_s = (
            settings.DEEPGRAM_STALL_TIMEOUT_S if stall_timeout_s is None else stall_timeout_s
        )
        self.ws: Any = None
        self._reader_task: asyncio.Task[None] | None = None
        self._watchdog_task: asyncio.Task[None] | None = None
        self._final_transcripts: asyncio.Queue[str] = asyncio.Queue()
        self._closed = False
        self._stalled = False
        self._last_recv_at: float = time.monotonic()
        self._last_audio_at: float | None = None
        self._awaiting_response: bool = False

    @property
    def stalled(self) -> bool:
        """True if Deepgram stream stalled or errored out."""
        return self._stalled

    @property
    def is_healthy(self) -> bool:
        """True if streaming session is open and has not stalled."""
        return not self._closed and not self._stalled and self.ws is not None

    async def start(self) -> bool:
        if not settings.DEEPGRAM_API_KEY:
            return False
        query = (
            "model=nova-2"
            "&encoding=linear16"
            "&sample_rate=8000"
            "&channels=1"
            "&interim_results=true"
            f"&endpointing={settings.STT_STREAM_ENDPOINTING_MS}"
            "&vad_events=true"
            "&smart_format=true"
        )
        lang = self.hint_language or settings.GROQ_STT_LANGUAGE
        if lang in ("en", "hi"):
            query += f"&language={lang}"
        url = f"wss://api.deepgram.com/v1/listen?{query}"
        try:
            self.ws = await websockets.connect(
                url,
                additional_headers={"Authorization": f"Token {settings.DEEPGRAM_API_KEY}"},
                ping_interval=15,
                ping_timeout=20,
            )
            self._last_recv_at = time.monotonic()
            self._reader_task = asyncio.create_task(self._reader())
            self._watchdog_task = asyncio.create_task(self._watchdog())
            log.info("stt.stream_started", call_sid=self.call_sid)
            return True
        except _STREAM_ERRORS as exc:
            record_dependency_failure("deepgram", "stream_start")
            log.warning("stt.stream_start_failed", call_sid=self.call_sid, error=str(exc))
            self._stalled = True
            return False

    async def send_audio(self, pcm_audio: bytes) -> None:
        if not self.is_healthy:
            return
        try:
            await self.ws.send(pcm_audio)
            now = time.monotonic()
            if not self._awaiting_response:
                self._awaiting_response = True
                self._last_audio_at = now
        except _STREAM_ERRORS as exc:
            log.warning("stt.stream_send_failed", call_sid=self.call_sid, error=str(exc))
            await self.mark_stalled("send_failed")

    async def pop_final_transcript(self) -> str | None:
        try:
            return self._final_transcripts.get_nowait()
        except asyncio.QueueEmpty:
            return None

    async def finalize(self) -> None:
        if not self.is_healthy:
            return
        try:
            await self.ws.send(json.dumps({"type": "Finalize"}))
        except _STREAM_ERRORS as exc:
            log.debug("stt.stream_finalize_failed", call_sid=self.call_sid, error=str(exc))

    async def mark_stalled(self, reason: str = "watchdog_timeout") -> None:
        """Mark stream stalled and close socket cleanly so caller falls back to batch STT."""
        if self._stalled:
            return
        self._stalled = True
        log.warning(
            "stt.stream_stalled_fallback",
            call_sid=self.call_sid,
            reason=reason,
            timeout_s=self.stall_timeout_s,
        )
        await self.close()

    async def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        if self.ws is not None:
            with contextlib.suppress(Exception):
                await self.ws.close()
        current_task = asyncio.current_task()
        pending = [
            task
            for task in (self._reader_task, self._watchdog_task)
            if task is not None and task is not current_task and not task.done()
        ]
        for task in pending:
            task.cancel()
        if pending:
            # gather(return_exceptions=True) absorbs the children's CancelledError (a
            # BaseException that ``suppress(Exception)`` let escape when a child was cancelled
            # before it first ran), while still propagating cancellation of *this* task.
            await asyncio.gather(*pending, return_exceptions=True)
        log.info("stt.stream_closed", call_sid=self.call_sid)

    async def _watchdog(self) -> None:
        """Monitor Deepgram inactivity while audio is flowing and trigger batch fallback."""
        check_interval = min(0.5, max(0.05, self.stall_timeout_s / 4.0))
        try:
            while not self._closed and not self._stalled:
                await asyncio.sleep(check_interval)
                if self._awaiting_response and self._last_audio_at is not None:
                    elapsed_since_recv = time.monotonic() - max(
                        self._last_recv_at, self._last_audio_at
                    )
                    if elapsed_since_recv >= self.stall_timeout_s:
                        await self.mark_stalled("inactivity_timeout")
                        return
        except asyncio.CancelledError:
            return

    async def _reader(self) -> None:
        if self.ws is None:
            return
        try:
            async for raw in self.ws:
                self._last_recv_at = time.monotonic()
                self._awaiting_response = False
                try:
                    evt = json.loads(raw)
                except ValueError as exc:
                    log.debug("stt.stream_invalid_json", call_sid=self.call_sid, error=str(exc))
                    continue
                if evt.get("type") != "Results":
                    continue
                alts = (evt.get("channel") or {}).get("alternatives") or []
                if not alts:
                    continue
                transcript = str(alts[0].get("transcript") or "").strip()
                if not transcript:
                    continue
                if evt.get("is_final") or evt.get("speech_final"):
                    await self._final_transcripts.put(transcript)
                    log.debug("stt.stream_final", call_sid=self.call_sid, chars=len(transcript))
        except asyncio.CancelledError:
            return
        except _STREAM_ERRORS as exc:
            record_dependency_failure("deepgram", "stream_read")
            log.warning("stt.stream_reader_error", call_sid=self.call_sid, error=str(exc))
            await self.mark_stalled("reader_error")
