"""Exercise the actual STT entry point, without model weights or external calls."""

import hashlib
import struct
from collections.abc import Iterator
from types import SimpleNamespace

import numpy as np
import pytest
from numpy.typing import NDArray

from app.core.config import settings
from app.services.stt import STTService
from app.utils.recognizer_audio import pcm_for_recognizer


@pytest.mark.parametrize("rate", [8000, 16000, 24000, 48000])
async def test_local_stt_preserves_source_clock_and_pcm(
    monkeypatch: pytest.MonkeyPatch, rate: int
) -> None:
    monkeypatch.setattr(settings, "STT_PROVIDER", "faster-whisper")
    pcm = struct.pack("<h", -257) * (rate // 4)
    observed: list[NDArray[np.float32]] = []

    class Model:
        def transcribe(
            self, audio: NDArray[np.float32], **options: object
        ) -> tuple[Iterator[SimpleNamespace], SimpleNamespace]:
            observed.append(audio)
            return iter([SimpleNamespace(text=" received ")]), SimpleNamespace(
                language="hi", language_probability=0.85
            )

    monkeypatch.setattr(STTService, "_load_local_model", staticmethod(Model))
    result = await STTService.transcribe(pcm, "hi", rate)
    assert result["transcript"] == "received"
    assert len(observed) == 1 and observed[0].shape == (4000,)
    assert observed[0].dtype == np.float32
    np.testing.assert_allclose(observed[0], -257 / 32768, atol=1e-7)


@pytest.mark.parametrize("pcm,rate", [(b"", 8000), (b"x", 8000), (b"xx", 0), (b"xx", 96000)])
async def test_invalid_local_pcm_is_not_recognized(
    monkeypatch: pytest.MonkeyPatch, pcm: bytes, rate: int
) -> None:
    monkeypatch.setattr(settings, "STT_PROVIDER", "faster-whisper")
    calls: list[bool] = []
    monkeypatch.setattr(STTService, "_load_local_model", staticmethod(lambda: calls.append(True)))
    result = await STTService.transcribe(pcm, "hi", rate)
    assert not calls
    assert (result["transcript"], result["confidence"], result["language"]) == ("", 0.0, "hi")


async def test_offline_unknown_non_silent_does_not_fabricate_speech(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "STT_PROVIDER", "offline")
    result = await STTService.transcribe(struct.pack("<h", 2000) * 8000, "en")
    assert (result["transcript"], result["confidence"]) == ("", 0.0)


def test_all_g711_codewords_match_independent_pcm_reference() -> None:
    from simulator.audio_codec import mulaw_to_pcm16

    # Independent FFmpeg pcm_mulaw decoder on bytes(range(256)), signed LE 16-bit output.
    pcm = mulaw_to_pcm16(bytes(range(256)))
    assert hashlib.sha256(pcm).hexdigest() == (
        "3dab54339e520bb2c924826e3b72a917a2b612e9fd12fc867500f1d983a75827"
    )
    assert struct.unpack("<4h", mulaw_to_pcm16(bytes([0, 127, 128, 255]))) == (-32124, 0, 32124, 0)


def test_g711_encoder_covers_full_pcm16_range_and_roundtrips_codebook() -> None:
    from simulator.audio_codec import mulaw_to_pcm16, pcm16_to_mulaw

    assert len(pcm16_to_mulaw(struct.pack("<65536h", *range(-32768, 32768)))) == 65536
    # G.711 has two signed encodings of zero; the encoder canonicalizes it to +0.
    codes = bytes(range(256))
    assert pcm16_to_mulaw(mulaw_to_pcm16(codes)) == codes[:127] + b"\xff" + codes[128:]


@pytest.mark.parametrize("source", [8000, 11025, 16000, 44100, 48000])
def test_resample_preserves_real_time_frequency_and_passband_gain(source: int) -> None:
    t = np.arange(source) / source
    pcm = np.rint(8000 * np.sin(2 * np.pi * 750 * t)).astype("<i2").tobytes()
    y = pcm_for_recognizer(pcm, source)
    assert y.size == 16000
    target = 8000 / 32768 * np.sin(2 * np.pi * 750 * np.arange(16000) / 16000)
    assert np.max(np.abs(y[128:-128] - target[128:-128])) < 0.001


def test_decimation_rejects_out_of_band_tone() -> None:
    pcm = np.rint(8000 * np.sin(2 * np.pi * 12000 * np.arange(48000) / 48000)).astype("<i2")
    y = pcm_for_recognizer(pcm.tobytes(), 48000)
    assert np.max(np.abs(y[128:-128])) < 0.001
