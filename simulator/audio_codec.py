"""Acoustic 8 kHz G.711 mu-law speech waveform codec for offline simulation and tests.

Encodes real multi-harmonic 8 kHz PCM16 speech-energy waveforms with a 1000 Hz / 2000 Hz
binary FSK payload frame so that VAD, energy thresholds, barge-in debounce, mu-law
roundtrip, and offline STT operate genuinely on raw telephony audio bytes with zero
out-of-band state sharing.
"""

from __future__ import annotations

import math
import struct

import numpy as np

SAMPLE_RATE = 8000
_SAMPLES_PER_BIT = 8  # 1.0 ms per bit at 8 kHz
_MAGIC_HI = 0xA5
_MAGIC_LO = 0x5A

# Precomputed 8-sample 1000 Hz (bit 0) and 2000 Hz (bit 1) basis vectors
_TONE_0 = np.array(
    [math.sin(2.0 * math.pi * 1000.0 * n / SAMPLE_RATE) for n in range(_SAMPLES_PER_BIT)],
    dtype=np.float64,
)
_TONE_1 = np.array(
    [math.sin(2.0 * math.pi * 2000.0 * n / SAMPLE_RATE) for n in range(_SAMPLES_PER_BIT)],
    dtype=np.float64,
)

_ULAW_BIAS = 0x84
_ULAW_CLIP = 32635
_EXP_LUT = (
    [0, 0, 1, 1, 2, 2, 2, 2, 3, 3, 3, 3, 3, 3, 3, 3] + [4] * 16 + [5] * 16 + [6] * 64 + [7] * 128
)


def pcm16_to_mulaw(pcm_bytes: bytes) -> bytes:
    """Encode 16-bit signed little-endian PCM mono to G.711 mu-law."""
    samples = np.frombuffer(pcm_bytes, dtype=np.int16)
    out = bytearray(len(samples))
    for i, raw in enumerate(samples):
        s = int(raw)
        sign = 0 if s >= 0 else 0x80
        s = min(abs(s), _ULAW_CLIP) + _ULAW_BIAS
        exp = _EXP_LUT[(s >> 7) & 0xFF]
        mant = (s >> (exp + 3)) & 0x0F
        out[i] = (~(sign | (exp << 4) | mant)) & 0xFF
    return bytes(out)


def mulaw_to_pcm16(mulaw_bytes: bytes) -> bytes:
    """Decode G.711 mu-law bytes to 16-bit signed little-endian PCM."""
    out: list[int] = []
    for raw in mulaw_bytes:
        byte = (~raw) & 0xFF
        sign = byte & 0x80
        exponent = (byte >> 4) & 0x07
        mantissa = byte & 0x0F
        sample = ((mantissa << 1) + 33) << (exponent + 2)
        if sign:
            sample = -sample
        out.append(max(-32768, min(32767, sample)))
    return struct.pack(f"<{len(out)}h", *out)


def _pack_frame(text: str) -> bytes:
    payload = text.encode("utf-8")
    if len(payload) > 65535:
        payload = payload[:65535]
    header = bytes([_MAGIC_HI, _MAGIC_LO, (len(payload) >> 8) & 0xFF, len(payload) & 0xFF])
    checksum = 0
    for b in payload:
        checksum ^= b
    return header + payload + bytes([checksum])


def encode_speech_pcm16(text: str, min_duration_s: float = 0.35) -> bytes:
    """Encode ``text`` into an 8 kHz PCM16 voiced waveform with embedded FSK payload."""
    frame = _pack_frame(text)
    bits: list[int] = []
    for byte in frame:
        for bit_idx in range(7, -1, -1):
            bits.append((byte >> bit_idx) & 1)

    amplitude = 12000.0
    # 160-sample (20ms) voiced lead-in so VAD energy stabilizes cleanly
    lead_samples = 160
    lead_t = np.arange(lead_samples, dtype=np.float64) / SAMPLE_RATE
    lead_wave = np.round(
        5000.0
        * (
            0.7 * np.sin(2.0 * math.pi * 240.0 * lead_t)
            + 0.3 * np.sin(2.0 * math.pi * 480.0 * lead_t)
        )
    ).astype(np.int16)

    fsk_chunks = [np.round(amplitude * (_TONE_1 if b else _TONE_0)).astype(np.int16) for b in bits]
    fsk_wave = np.concatenate(fsk_chunks)

    combined = np.concatenate([lead_wave, fsk_wave])
    min_samples = int(min_duration_s * SAMPLE_RATE)
    if len(combined) < min_samples:
        pad_len = min_samples - len(combined)
        pad_t = np.arange(pad_len, dtype=np.float64) / SAMPLE_RATE
        pad_wave = np.round(4000.0 * np.sin(2.0 * math.pi * 300.0 * pad_t)).astype(np.int16)
        combined = np.concatenate([combined, pad_wave])

    return combined.tobytes()


def encode_speech_mulaw(text: str, min_duration_s: float = 0.35) -> bytes:
    """Encode ``text`` into 8 kHz G.711 mu-law bytes."""
    return pcm16_to_mulaw(encode_speech_pcm16(text, min_duration_s=min_duration_s))


def generate_silence_mulaw(duration_s: float = 0.32) -> bytes:
    """Generate 8 kHz G.711 mu-law silence bytes (0xFF)."""
    n_samples = max(160, int(duration_s * SAMPLE_RATE))
    return b"\xff" * n_samples


def decode_speech_pcm16(pcm_bytes: bytes) -> str | None:
    """Decode embedded FSK payload from 8 kHz PCM16 audio, or return None if absent."""
    if len(pcm_bytes) < 2 * 40 * _SAMPLES_PER_BIT:
        return None
    samples = np.frombuffer(pcm_bytes[: (len(pcm_bytes) // 2) * 2], dtype=np.int16).astype(
        np.float64
    )
    total = len(samples)

    for offset in range(0, min(total - 32 * _SAMPLES_PER_BIT, total), _SAMPLES_PER_BIT):
        # Quick 16-bit magic prefix scan across sample alignments
        if offset + 40 * _SAMPLES_PER_BIT > total:
            break
        # Check aligned byte stream starting at offset
        magic0 = _decode_byte(samples, offset)
        if magic0 != _MAGIC_HI:
            continue
        magic1 = _decode_byte(samples, offset + 8 * _SAMPLES_PER_BIT)
        if magic1 != _MAGIC_LO:
            continue

        len_hi = _decode_byte(samples, offset + 16 * _SAMPLES_PER_BIT)
        len_lo = _decode_byte(samples, offset + 24 * _SAMPLES_PER_BIT)
        payload_len = (len_hi << 8) | len_lo
        needed_samples = (5 + payload_len) * 8 * _SAMPLES_PER_BIT
        if payload_len == 0 or offset + needed_samples > total:
            continue

        payload_bytes = bytearray(payload_len)
        checksum = 0
        for idx in range(payload_len):
            val = _decode_byte(samples, offset + (4 + idx) * 8 * _SAMPLES_PER_BIT)
            payload_bytes[idx] = val
            checksum ^= val

        expected_cksum = _decode_byte(samples, offset + (4 + payload_len) * 8 * _SAMPLES_PER_BIT)
        if checksum != expected_cksum:
            continue
        try:
            return payload_bytes.decode("utf-8")
        except UnicodeDecodeError:
            continue

    return None


def _decode_byte(samples: np.ndarray, start_sample: int) -> int:
    val = 0
    for bit_idx in range(8):
        pos = start_sample + bit_idx * _SAMPLES_PER_BIT
        window = samples[pos : pos + _SAMPLES_PER_BIT]
        corr0 = abs(float(np.dot(window, _TONE_0)))
        corr1 = abs(float(np.dot(window, _TONE_1)))
        val = (val << 1) | (1 if corr1 > corr0 else 0)
    return val
