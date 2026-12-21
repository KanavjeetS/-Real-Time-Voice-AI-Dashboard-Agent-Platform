"""Helpers for low-latency voice responses and sentence-level TTS streaming."""

from __future__ import annotations

import re

_ABBREVIATIONS = frozenset(
    {
        "rs.",
        "dr.",
        "mr.",
        "mrs.",
        "ms.",
        "prof.",
        "sr.",
        "jr.",
        "st.",
        "no.",
        "approx.",
        "e.g.",
        "i.e.",
        "p.a.",
        "emi.",
        "etc.",
    }
)

_DECIMAL_RE = re.compile(r"\d+\.\d+$")


def split_sentences(text: str) -> list[str]:
    """Split bilingual EN/HI text on sentence boundaries (``.``, ``?``, ``!``, ``।``).

    Guards common abbreviations (``Rs.``, ``Dr.``, ``Mr.``) and decimal numbers (``5.5``).
    """
    cleaned = (text or "").strip()
    if not cleaned:
        return []

    sentences: list[str] = []
    start = 0
    length = len(cleaned)

    for idx, ch in enumerate(cleaned):
        if ch not in (".", "?", "!", "।"):
            continue

        # Must be at end of text or followed by whitespace/quote/closing paren
        if idx + 1 < length and not cleaned[idx + 1].isspace():
            continue

        segment = cleaned[start : idx + 1].strip()
        if not segment:
            continue

        if ch == ".":
            last_token = segment.split()[-1].lower() if segment.split() else ""
            if last_token in _ABBREVIATIONS:
                continue
            # Also guard decimals like "5.5"
            if _DECIMAL_RE.search(last_token):
                continue

        sentences.append(segment)
        start = idx + 1

    remainder = cleaned[start:].strip()
    if remainder:
        sentences.append(remainder)

    return sentences


def truncate_for_voice(
    text: str,
    max_words: int = 12,
    *,
    max_sentences: int = 1,
) -> str:
    """Keep TTS input short — up to ``max_sentences`` sentences and ``max_words`` words."""
    cleaned = (text or "").strip()
    if not cleaned:
        return cleaned

    sentences = split_sentences(cleaned)
    selected = " ".join(sentences[: max(1, max_sentences)]) if sentences else cleaned

    words = selected.split()
    if len(words) > max_words:
        selected = " ".join(words[:max_words]).rstrip(",;:")
        if selected and selected[-1] not in ".?!।":
            selected += "."
    return selected
