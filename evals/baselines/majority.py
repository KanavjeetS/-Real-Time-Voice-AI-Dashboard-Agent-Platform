"""Majority class baseline — always predicts the most frequent class."""

from __future__ import annotations

MAJORITY_CLASS = "not_interested"  # Determined from dataset distribution (locked)


def classify(text: str, language: str) -> str:
    return MAJORITY_CLASS
