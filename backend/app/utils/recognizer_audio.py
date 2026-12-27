"""Clock-correct 16 kHz float input for ndarray-consuming recognizers."""

from __future__ import annotations

import numpy as np
from numpy.typing import NDArray

RECOGNIZER_RATE = 16_000


def pcm_for_recognizer(pcm: bytes, source_rate: int) -> NDArray[np.float32]:
    """Band-limit and resample signed little-endian mono, preserving duration.

    A symmetric windowed-sinc FIR has no group delay in this non-streaming
    utterance path. Phase tables repeat every 16k/gcd(16k, source_rate)
    output samples. Chunked gathers keep temporary memory bounded.
    """
    from math import gcd

    if not pcm or len(pcm) % 2 or not 8_000 <= source_rate <= 48_000:
        raise ValueError("expected nonempty mono int16 at 8-48 kHz")
    signal = np.frombuffer(pcm, dtype="<i2").astype(np.float32) / np.float32(32768)
    if source_rate == RECOGNIZER_RATE:
        return signal

    div = gcd(source_rate, RECOGNIZER_RATE)
    numerator, denominator = source_rate // div, RECOGNIZER_RATE // div
    count = (len(signal) * denominator + numerator - 1) // numerator
    out = np.empty(count, dtype=np.float32)
    # 48 taps at 1:1, proportionally more when decimating. Hann window tapers to 0.
    cutoff = min(1.0, RECOGNIZER_RATE / source_rate)
    radius = int(np.ceil(24 / cutoff))
    taps = np.arange(-radius + 1, radius + 1)
    for start in range(0, count, 1024):
        pos = np.arange(start, min(start + 1024, count), dtype=np.int64) * numerator
        centers, phases = np.divmod(pos, denominator)
        unique, inverse = np.unique(phases, return_inverse=True)
        delta = taps[None, :] - unique[:, None] / denominator
        window = (1 + np.cos(np.pi * delta / radius)) * 0.5
        coeff = cutoff * np.sinc(cutoff * delta) * window
        coeff /= coeff.sum(axis=1, keepdims=True)
        idx = np.clip(centers[:, None] + taps, 0, len(signal) - 1)
        out[start : start + len(pos)] = (signal[idx] * coeff[inverse]).sum(axis=1)
    return out
