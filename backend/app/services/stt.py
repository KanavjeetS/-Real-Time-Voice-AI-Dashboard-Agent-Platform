"""AI Calling Agent — Speech-to-Text Service with Offline, Groq, and Faster-Whisper paths."""

from __future__ import annotations

import asyncio
import io
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Protocol, cast

import structlog

from app.core.config import settings
from app.core.errors import LLM_PROVIDER_ERRORS, record_dependency_failure
from app.core.reliability import RetryPolicy, execute_with_reliability, stt_circuit_breaker
from app.services.providers_offline import OfflineSTT
from app.utils.audio import pcm16_to_wav
from app.utils.recognizer_audio import pcm_for_recognizer

log = structlog.get_logger()

STT_SAMPLE_RATE = 8000


class _WhisperLike(Protocol):
    def transcribe(
        self,
        audio: object,
        *,
        beam_size: int,
        language: str | None,
        vad_filter: bool,
        vad_parameters: dict[str, int],
    ) -> tuple[Any, Any]: ...


_faster_whisper_model: _WhisperLike | None = None
_executor: ThreadPoolExecutor | None = None


def _get_executor() -> ThreadPoolExecutor:
    global _executor
    if _executor is None:
        _executor = ThreadPoolExecutor(
            max_workers=max(2, settings.MAX_CONCURRENT_CALLS // 2),
            thread_name_prefix="stt_worker",
        )
    return _executor


class STTService:
    """Speech-to-Text service supporting offline, Groq Whisper, and local faster-whisper."""

    @classmethod
    async def warm_up(cls) -> None:
        """Pre-load local Whisper model on startup if full tier is selected."""
        if settings.effective_stt_provider == "faster-whisper":
            log.info("stt.warming_up", tier=settings.MODEL_TIER)
            loop = asyncio.get_running_loop()
            await loop.run_in_executor(_get_executor(), cls._load_local_model)
            log.info("stt.warmed")

    @classmethod
    def _load_local_model(cls) -> _WhisperLike:
        global _faster_whisper_model
        if _faster_whisper_model is None:
            from faster_whisper import WhisperModel

            local_dir = settings.LOCAL_WHISPER_MODEL_DIR.strip()
            if local_dir and not Path(local_dir).is_dir():
                raise ValueError("LOCAL_WHISPER_MODEL_DIR must be an existing model directory")
            _faster_whisper_model = cast(
                _WhisperLike,
                WhisperModel(
                    local_dir or "large-v3",
                    local_files_only=bool(local_dir),
                    device="cpu",
                    compute_type="int8",
                    num_workers=2,
                ),
            )
            log.info("stt.local_model_loaded")
        return _faster_whisper_model

    @classmethod
    async def transcribe(
        cls,
        audio_bytes: bytes,
        hint_language: str | None = None,
        sample_rate: int = STT_SAMPLE_RATE,
    ) -> dict[str, Any]:
        """Transcribe 16-bit signed PCM mono audio."""
        start = time.monotonic()
        provider = settings.effective_stt_provider

        if provider == "offline":
            result = await OfflineSTT.transcribe(audio_bytes, hint_language=hint_language)
        elif provider == "faster-whisper":
            result = await cls._transcribe_local(audio_bytes, hint_language, sample_rate)
        else:
            result = await cls._transcribe_groq(audio_bytes, hint_language, sample_rate)

        result["latency_ms"] = max(1, int((time.monotonic() - start) * 1000))
        log.debug(
            "stt.transcribed",
            provider=provider,
            language=result["language"],
            latency_ms=result["latency_ms"],
            chars=len(str(result["transcript"])),
        )
        return result

    @classmethod
    async def _transcribe_groq(
        cls,
        audio_bytes: bytes,
        hint_language: str | None,
        sample_rate: int,
    ) -> dict[str, Any]:
        if not settings.GROQ_API_KEY:
            log.warning("stt.groq_missing_key_using_offline")
            return await OfflineSTT.transcribe(audio_bytes, hint_language=hint_language)

        from groq import AsyncGroq

        client = AsyncGroq(api_key=settings.GROQ_API_KEY)
        wav_bytes = pcm16_to_wav(audio_bytes, sample_rate=sample_rate)
        lang = hint_language or (settings.GROQ_STT_LANGUAGE or None)
        prompt_text: str | None = None
        if lang == "en":
            prompt_text = (
                "English phone call. Customer speaking English. Loan follow-up conversation."
            )
        elif lang == "hi":
            prompt_text = "Hindi phone call. Customer speaking Hindi."

        try:

            async def _invoke() -> object:
                if lang in ("en", "hi"):
                    return await client.audio.transcriptions.create(
                        file=("audio.wav", io.BytesIO(wav_bytes), "audio/wav"),
                        model=settings.GROQ_STT_MODEL,
                        response_format="verbose_json",
                        temperature=0.0,
                        language=lang,
                        prompt=prompt_text or "",
                    )
                return await client.audio.transcriptions.create(
                    file=("audio.wav", io.BytesIO(wav_bytes), "audio/wav"),
                    model=settings.GROQ_STT_MODEL,
                    response_format="verbose_json",
                    temperature=0.0,
                )

            transcript = await execute_with_reliability(
                _invoke,
                timeout_sec=8.0,
                retry_policy=RetryPolicy(max_attempts=2, base_delay_sec=0.05),
                circuit_breaker=stt_circuit_breaker,
            )
            text = ""
            language = "en"
            if hasattr(transcript, "text"):
                text = (str(transcript.text) or "").strip()
                language = str(getattr(transcript, "language", None) or "en")
            elif isinstance(transcript, dict):
                text = str(transcript.get("text") or "").strip()
                language = str(transcript.get("language") or "en")
            return {
                "transcript": text,
                "language": language,
                "confidence": 1.0,
            }
        except LLM_PROVIDER_ERRORS as exc:
            record_dependency_failure("stt", "groq_transcribe")
            log.error("stt.groq_error", error_type=type(exc).__name__, error=str(exc))
            return {"transcript": "", "language": "en", "confidence": 0.0}

    @classmethod
    async def _transcribe_local(
        cls,
        audio_bytes: bytes,
        hint_language: str | None,
        sample_rate: int,
    ) -> dict[str, Any]:
        # A naked ndarray is interpreted at the recognizer's native sample rate.
        # Convert raw PCM to 16 kHz float with its actual clock, before decoding.
        # Invalid audio must not trigger model loading, network access or inference.
        if not audio_bytes or len(audio_bytes) % 2 or not 8_000 <= sample_rate <= 48_000:
            return {"transcript": "", "language": hint_language or "en", "confidence": 0.0}
        loop = asyncio.get_running_loop()

        def _run() -> dict[str, Any]:
            model = cls._load_local_model()
            segments, info = model.transcribe(
                pcm_for_recognizer(audio_bytes, sample_rate),
                beam_size=5,
                language=hint_language or (settings.GROQ_STT_LANGUAGE or None),
                vad_filter=True,
                vad_parameters={"min_silence_duration_ms": 300},
            )
            text = " ".join(str(seg.text) for seg in segments).strip()
            return {
                "transcript": text,
                "language": str(info.language),
                "confidence": float(info.language_probability) if text else 0.0,
            }

        try:
            return await loop.run_in_executor(_get_executor(), _run)
        except Exception as exc:  # noqa: BLE001 - faster-whisper/ctranslate2 raise untyped errors
            record_dependency_failure("stt", "local_transcribe")
            log.error("stt.local_error", error_type=type(exc).__name__, error=str(exc))
            return {"transcript": "", "language": "en", "confidence": 0.0}
