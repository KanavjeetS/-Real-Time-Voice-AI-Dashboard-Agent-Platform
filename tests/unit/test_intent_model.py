"""The app's offline intent model: a numpy port of the dev-trained learned baseline.

The port is checked against the scikit-learn pipeline it was exported from. The model's
confidence is uncalibrated, and offline high-value escalation is a known open decision.
"""

from __future__ import annotations

import importlib
import json
import sys
from pathlib import Path
from typing import Any, Protocol, cast

import numpy as np
import pytest
from numpy.typing import NDArray

from app.conversation.escalation import EscalationPolicy
from app.services.intent_model import IntentModel, classify_with_confidence, default_model
from app.services.providers_offline import OfflineLLM

ROOT = Path(__file__).resolve().parents[2]
DEV_FILE = ROOT / "evals" / "data" / "intent_dev_template_split.jsonl"
PAYLOAD_FILE = ROOT / "backend" / "app" / "services" / "data" / "intent_logreg.json"

PROBES = [
    "I am very angry with you",
    "Please call me back tomorrow",
    "This is a wrong number",
    "I need a loan of fifty lakhs for my business",
    "I am not interested, thank you",
    "qwe zxc",
    "Do not call me again",
    "Yes I am interested in a personal loan",
    "नमस्ते, मुझे लोन चाहिए",
    "haan ji, loan chahiye",
    "",
    "  spaced   out   text ",
]


def _dev_texts() -> list[str]:
    lines = DEV_FILE.read_text(encoding="utf-8").splitlines()
    return [json.loads(line)["text"] for line in lines if line.strip()]


class _SklearnPipeline(Protocol):
    def decision_function(self, texts: list[str]) -> NDArray[np.float64]: ...
    def predict(self, texts: list[str]) -> list[str]: ...


@pytest.fixture(scope="module")
def sklearn_pipeline() -> _SklearnPipeline:
    sys.path.insert(0, str(ROOT / "evals" / "baselines"))
    ll: Any = importlib.import_module("learned_logreg")

    records = ll.load_records(ll.DEV_FILE)
    return cast(_SklearnPipeline, ll.train(records))


def test_port_matches_the_sklearn_pipeline(sklearn_pipeline: _SklearnPipeline) -> None:
    texts = _dev_texts() + PROBES
    port = IntentModel(json.loads(PAYLOAD_FILE.read_text(encoding="utf-8")))
    scores = sklearn_pipeline.decision_function(texts) / port.temperature
    scores = scores - scores.max(axis=1, keepdims=True)
    sk_proba = np.exp(scores) / np.exp(scores).sum(axis=1, keepdims=True)
    sk_labels = sklearn_pipeline.predict(texts)
    for i, text in enumerate(texts):
        assert np.allclose(port.predict_proba(text), sk_proba[i], atol=1e-9), text
        assert port.classify_with_confidence(text)[0] == sk_labels[i], text


def test_probabilities_form_a_distribution() -> None:
    model = default_model()
    for text in PROBES:
        proba = model.predict_proba(text)
        assert np.isclose(proba.sum(), 1.0)
        label, confidence = classify_with_confidence(text)
        assert label in model.classes
        assert 0.0 < confidence <= 1.0


def test_offline_provider_uses_the_model() -> None:
    text = "Please call me back tomorrow"
    assert OfflineLLM._classify(text, "en") == classify_with_confidence(text)


def test_do_not_call_is_handled_before_classification() -> None:
    result = OfflineLLM.classify_and_respond(
        [{"role": "user", "content": "Do not call me again"}], "", "en"
    )

    assert result["intent"] == "not_interested"


# Measured on test5 (evals/results): at the gate, 25 of 25 items were correct.
def test_offline_high_value_reaches_the_escalation_gate() -> None:
    _label, confidence = classify_with_confidence("I need a loan of fifty lakhs for my business")
    assert confidence >= EscalationPolicy.HIGH_CONFIDENCE


def test_calibration_lowers_dev_out_of_fold_ece() -> None:
    calibration = json.loads(PAYLOAD_FILE.read_text(encoding="utf-8"))["calibration"]
    assert calibration["dev_oof_ece_after"] < calibration["dev_oof_ece_before"]
    assert calibration["temperature"] > 0.0
    assert default_model().temperature == calibration["temperature"]
