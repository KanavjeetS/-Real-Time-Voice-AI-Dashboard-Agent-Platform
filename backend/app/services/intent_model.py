"""Offline intent model: TF-IDF features and logistic regression, in numpy.

Loads backend/app/services/data/intent_logreg.json, exported from the dev split by
evals/export_intent_model.py. Runtime needs no pickle and no scikit-learn. Tests check the
arithmetic against the scikit-learn pipeline it came from.

Measured (evals/results/intent_eval_test4_latest.json): macro-F1 0.732 on test4, 80 synthetic
English items. Not measured on real speech, Hindi or Hinglish on a clean set.
"""

from __future__ import annotations

import json
import math
import re
from functools import lru_cache
from pathlib import Path
from typing import Any

import numpy as np
from numpy.typing import NDArray

_DATA_FILE = Path(__file__).resolve().parent / "data" / "intent_logreg.json"
_TOKEN_RE = re.compile(r"(?u)\b\w\w+\b")
_WHITESPACE_RE = re.compile(r"\s\s+")


def _char_wb_ngrams(text: str, n_min: int, n_max: int) -> list[str]:
    """Character n-grams inside word boundaries, as sklearn's analyzer='char_wb' builds them."""
    text = _WHITESPACE_RE.sub(" ", text)
    grams: list[str] = []
    for word in text.split():
        padded = " " + word + " "
        length = len(padded)
        for n in range(n_min, n_max + 1):
            offset = 0
            grams.append(padded[offset : offset + n])
            while offset + n < length:
                offset += 1
                grams.append(padded[offset : offset + n])
            if offset == 0:
                break
    return grams


def _word_ngrams(text: str, n_min: int, n_max: int) -> list[str]:
    tokens = _TOKEN_RE.findall(text)
    grams: list[str] = []
    for n in range(n_min, n_max + 1):
        for i in range(len(tokens) - n + 1):
            grams.append(" ".join(tokens[i : i + n]))
    return grams


class IntentModel:
    """Scores one text. Returns the label and the softmax probability of that label."""

    def __init__(self, payload: dict[str, Any]) -> None:
        if payload.get("format") != "intent-logreg-v1":
            raise ValueError("unsupported intent model format")
        self.classes: list[str] = payload["classes"]
        self._char: dict[str, Any] = payload["features"][0]
        self._word: dict[str, Any] = payload["features"][1]
        if self._char["analyzer"] != "char_wb" or self._word["analyzer"] != "word":
            raise ValueError("unexpected feature layout")
        self._char_size = len(self._char["vocabulary"])
        calibration = payload.get("calibration") or {}
        self.temperature = float(calibration.get("temperature", 1.0))
        if not self.temperature > 0.0:
            raise ValueError("temperature must be positive")
        self._coef = np.asarray(payload["coef"], dtype=np.float64)
        self._intercept = np.asarray(payload["intercept"], dtype=np.float64)
        width = self._char_size + len(self._word["vocabulary"])
        if self._coef.shape != (len(self.classes), width):
            raise ValueError("coefficient shape does not match the feature layout")

    def _block(
        self,
        grams: list[str],
        spec: dict[str, Any],
        offset: int,
        vector: NDArray[np.float64],
    ) -> None:
        counts: dict[int, int] = {}
        vocabulary = spec["vocabulary"]
        for gram in grams:
            index = vocabulary.get(gram)
            if index is not None:
                counts[index] = counts.get(index, 0) + 1
        idf = spec["idf"]
        block = {idx: (1.0 + math.log(c)) * idf[idx] for idx, c in counts.items()}
        norm = math.sqrt(sum(v * v for v in block.values()))
        if norm == 0.0:
            return
        for idx, value in block.items():
            vector[offset + idx] = value / norm

    def features(self, text: str) -> NDArray[np.float64]:
        lower = text.lower()
        vector = np.zeros(self._coef.shape[1], dtype=np.float64)
        char_grams = _char_wb_ngrams(lower, *self._char["ngram_range"])
        word_grams = _word_ngrams(lower, *self._word["ngram_range"])
        self._block(char_grams, self._char, 0, vector)
        self._block(word_grams, self._word, self._char_size, vector)
        return vector

    def predict_proba(self, text: str) -> NDArray[np.float64]:
        scores: NDArray[np.float64] = (
            self._coef @ self.features(text) + self._intercept
        ) / self.temperature
        scores -= scores.max()
        exp: NDArray[np.float64] = np.exp(scores)
        return np.asarray(exp / exp.sum(), dtype=np.float64)

    def classify_with_confidence(self, text: str) -> tuple[str, float]:
        proba = self.predict_proba(text)
        index = int(np.argmax(proba))
        return self.classes[index], float(proba[index])


@lru_cache(maxsize=1)
def default_model() -> IntentModel:
    return IntentModel(json.loads(_DATA_FILE.read_text(encoding="utf-8")))


def classify_with_confidence(text: str) -> tuple[str, float]:
    """Label and probability for one utterance, from the shipped model."""
    return default_model().classify_with_confidence(text)
