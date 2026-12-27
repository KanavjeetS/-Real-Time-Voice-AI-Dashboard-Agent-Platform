"""AI Calling Agent — Text-to-Speech Service with Sentence-Level Streaming.

Providers:
- edge: Microsoft Edge TTS (~300-800 ms) + ffmpeg mulaw conversion
- kokoro: Local ONNX (optional local-models extra)
- offline: Deterministic 8 kHz G.711 mu-law synthesizer for CI & zero-key demos
"""

from __future__ import annotations

import asyncio
import hashlib
import shutil
import subprocess
import time
from collections.abc import AsyncIterator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Protocol, cast

import structlog

from app.core.config import settings
from app.core.errors import record_dependency_failure
from app.services.providers_offline import OfflineTTS
from app.utils.voice import split_sentences

log = structlog.get_logger()


class _KokoroLike(Protocol):
    def create(
        self,
        text: str,
        voice: str,
        speed: float,
        lang: str,
    ) -> tuple[Any, int]: ...


_kokoro_model: _KokoroLike | None = None
_executor: ThreadPoolExecutor | None = None
_phrase_cache: dict[str, bytes] = {}

_KOKORO_RELEASE = "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0"
_KOKORO_FILES = ("kokoro-v1.0.onnx", "voices-v1.0.bin")
_EDGE_GREETING = (
    "Hi, this is Priya, an AI assistant. I use a transcript to handle your request. How may I help?"
)


def _get_executor() -> ThreadPoolExecutor:
    global _executor
    if _executor is None:
        _executor = ThreadPoolExecutor(
            max_workers=max(4, settings.MAX_CONCURRENT_CALLS),
            thread_name_prefix="tts_worker",
        )
    return _executor


class TTSService:
    """Bilingual TTS service with sentence-level streaming and phrase cache."""

    @classmethod
    def _active_provider(cls) -> str:
        prov = settings.TTS_PROVIDER.lower().strip()
        if prov == "offline":
            return "offline"
        if prov == "auto":
            if not settings.is_production and shutil.which("ffmpeg") is None:
                return "offline"
            return "edge"
        return prov

    @classmethod
    async def warm_up(cls) -> None:
        provider = cls._active_provider()
        log.info("tts.warming_up", provider=provider)
        if provider == "kokoro":
            loop = asyncio.get_running_loop()
            await loop.run_in_executor(_get_executor(), cls._load_kokoro_model)
        elif provider == "edge":
            if shutil.which("ffmpeg") is None:
                log.warning("tts.ffmpeg_missing", hint="Install ffmpeg or use TTS_PROVIDER=offline")
                return
            probe = await cls.synthesize("Hello.", "en", skip_cache=True)
            if not probe:
                log.error("tts.edge_warm_failed")
                return
        key = cls._cache_key(_EDGE_GREETING, "en")
        if key not in _phrase_cache:
            _phrase_cache[key] = await cls.synthesize(_EDGE_GREETING, "en", skip_cache=True)
        log.info("tts.warmed", provider=provider)

    @classmethod
    def _cache_key(cls, text: str, language: str) -> str:
        return hashlib.sha256(f"{cls._active_provider()}:{language}:{text}".encode()).hexdigest()

    @classmethod
    async def synthesize_streaming(
        cls,
        text: str,
        language: str = "en",
    ) -> AsyncIterator[bytes]:
        """Yield 8 kHz mu-law audio per sentence as soon as each sentence is synthesized."""
        sentences = split_sentences(text)
        if not sentences:
            return
        for sentence in sentences:
            audio = await cls.synthesize(sentence, language=language)
            if audio:
                yield audio

    @classmethod
    async def synthesize(
        cls,
        text: str,
        language: str = "en",
        skip_cache: bool = False,
    ) -> bytes:
        """Synthesize ``text`` to 8 kHz G.711 mu-law mono bytes."""
        if not text.strip():
            return b""

        cache_key = cls._cache_key(text, language)
        if not skip_cache and cache_key in _phrase_cache:
            log.debug("tts.cache_hit", chars=len(text))
            return _phrase_cache[cache_key]

        start = time.monotonic()
        provider = cls._active_provider()

        try:
            if provider == "offline":
                audio_bytes = await OfflineTTS.synthesize(text, language=language)
            elif provider == "edge":
                audio_bytes = await cls._synthesize_edge(text, language)
            else:
                loop = asyncio.get_running_loop()
                voice = settings.TTS_VOICE_HINDI if language == "hi" else settings.TTS_VOICE_ENGLISH
                audio_bytes = await loop.run_in_executor(
                    _get_executor(),
                    lambda: cls._synthesize_kokoro_sync(text, voice),
                )
        except Exception as exc:
            # Provider boundary: a TTS engine failure must degrade the turn, not drop the call.
            record_dependency_failure("tts", provider)
            log.error(
                "tts.synthesize_failed",
                provider=provider,
                error_type=type(exc).__name__,
                error=str(exc),
                exc_info=True,
            )
            if not settings.is_production:
                audio_bytes = await OfflineTTS.synthesize(text, language=language)
            else:
                return b""

        latency = int((time.monotonic() - start) * 1000)
        log.info(
            "tts.synthesized",
            provider=provider,
            language=language,
            latency_ms=latency,
            bytes=len(audio_bytes),
        )

        if len(text) < 120 and audio_bytes:
            _phrase_cache[cache_key] = audio_bytes
        return audio_bytes

    @classmethod
    async def _synthesize_edge(cls, text: str, language: str) -> bytes:
        import edge_tts

        voice = (
            settings.TTS_EDGE_VOICE_HINDI if language == "hi" else settings.TTS_EDGE_VOICE_ENGLISH
        )
        communicate = edge_tts.Communicate(text, voice, rate="+8%")
        mp3 = bytearray()
        async for chunk in communicate.stream():
            if chunk.get("type") == "audio":
                data = chunk.get("data")
                if isinstance(data, (bytes, bytearray)):
                    mp3.extend(data)
        if not mp3:
            raise RuntimeError("edge-tts returned empty audio")
        loop = asyncio.get_running_loop()
        return await loop.run_in_executor(_get_executor(), cls._mp3_to_mulaw, bytes(mp3))

    @classmethod
    def _mp3_to_mulaw(cls, mp3_bytes: bytes) -> bytes:
        ffmpeg_bin = shutil.which("ffmpeg")
        if ffmpeg_bin is None:
            raise RuntimeError("ffmpeg binary not found on PATH")
        proc = subprocess.run(  # noqa: S603
            [
                ffmpeg_bin,
                "-hide_banner",
                "-loglevel",
                "error",
                "-i",
                "pipe:0",
                "-ar",
                "8000",
                "-ac",
                "1",
                "-f",
                "mulaw",
                "pipe:1",
            ],
            input=mp3_bytes,
            capture_output=True,
            check=False,
        )
        if proc.returncode != 0 or not proc.stdout:
            raise RuntimeError(f"ffmpeg mulaw conversion failed: {proc.stderr.decode()[:200]}")
        return proc.stdout

    @classmethod
    def _model_dir(cls) -> Path:
        return Path(__file__).resolve().parents[2] / "models" / "kokoro"

    @classmethod
    def _ensure_kokoro_files(cls) -> tuple[str, str]:
        import urllib.request

        model_dir = cls._model_dir()
        model_dir.mkdir(parents=True, exist_ok=True)
        paths: list[str] = []
        for name in _KOKORO_FILES:
            dest = model_dir / name
            if not dest.is_file():
                url = f"{_KOKORO_RELEASE}/{name}"
                log.info("tts.downloading_model", file=name, url=url)
                urllib.request.urlretrieve(url, dest)  # noqa: S310
            paths.append(str(dest))
        return paths[0], paths[1]

    @classmethod
    def _load_kokoro_model(cls) -> _KokoroLike:
        global _kokoro_model
        if _kokoro_model is None:
            import os
            import sys

            os.environ.setdefault("PYTHONUTF8", "1")
            if sys.platform == "win32":
                os.environ.setdefault("PYTHONIOENCODING", "utf-8")
            from kokoro_onnx import Kokoro

            onnx_path, voices_path = cls._ensure_kokoro_files()
            _kokoro_model = cast(_KokoroLike, Kokoro(onnx_path, voices_path))
            log.info("tts.model_loaded", onnx=onnx_path)
        return _kokoro_model

    @classmethod
    def _synthesize_kokoro_sync(cls, text: str, voice: str) -> bytes:
        import numpy as np
        import scipy.signal

        model = cls._load_kokoro_model()
        samples, sample_rate = model.create(text, voice=voice, speed=1.05, lang="en-us")
        target_rate = 8000
        if sample_rate != target_rate:
            num_samples = int(len(samples) * target_rate / sample_rate)
            samples = scipy.signal.resample(samples, num_samples)
        samples_int16 = (np.clip(samples, -1.0, 1.0) * 32767).astype(np.int16)
        return audioop_ulaw_encode(samples_int16.tobytes(), 2)


def audioop_ulaw_encode(data: bytes, width: int) -> bytes:
    """Encode PCM16 bytes into G.711 mu-law."""
    _ = width
    import numpy as np

    samples = np.frombuffer(data, dtype=np.int16)
    bias = 0x84
    clip = 32635
    exp_lut = (
        [0, 0, 1, 1, 2, 2, 2, 2, 3, 3, 3, 3, 3, 3, 3, 3]
        + [4] * 16
        + [5] * 16
        + [6] * 64
        + [7] * 128
    )
    result = bytearray(len(samples))
    for i, raw_sample in enumerate(samples):
        sample_val = int(raw_sample)
        sign = 0 if sample_val >= 0 else 0x80
        magnitude = min(abs(sample_val), clip) + bias
        exponent = exp_lut[(magnitude >> 7) & 0xFF]
        mantissa = (magnitude >> (exponent + 3)) & 0x0F
        result[i] = (~(sign | (exponent << 4) | mantissa)) & 0xFF
    return bytes(result)
