"""Offline intent path: the keyword classifier the app uses when no live LLM is configured.

Two known defects are pinned as strict expected failures (xfail). They document behaviour
that the measured classifier does not yet have. Fixing them changes the measured
classifier, so the fix must be measured on a new test split before it is claimed.
"""

from __future__ import annotations

import pytest

from app.services.offline_intent import INTENT_CONFIDENCE, classify, classify_with_confidence
from app.services.providers_offline import OfflineLLM


@pytest.mark.parametrize(
    ("text", "intent"),
    [
        ("I am very angry with you", "angry"),
        ("Please call me back tomorrow", "callback"),
        ("This is a wrong number", "spam_invalid"),
        ("qwe zxc", "neutral"),
    ],
)
def test_clear_phrases_map_to_their_intent(text: str, intent: str) -> None:
    assert classify(text, "en") == intent


def test_confidence_is_fixed_per_intent() -> None:
    intent, confidence = classify_with_confidence("Please call me back tomorrow", "en")

    assert intent == "callback"
    assert confidence == INTENT_CONFIDENCE["callback"]


def test_high_ticket_confidence_clears_the_escalation_threshold() -> None:
    # escalation.HIGH_CONFIDENCE is 0.75; a high-ticket label must be able to escalate.
    assert INTENT_CONFIDENCE["high_ticket"] >= 0.75


def test_provider_uses_the_shared_classifier() -> None:
    for text in ["I am very angry with you", "Please call me back tomorrow", "qwe zxc"]:
        assert OfflineLLM._classify(text, "en") == classify_with_confidence(text, "en")


def test_do_not_call_is_handled_before_classification() -> None:
    result = OfflineLLM.classify_and_respond(
        [{"role": "user", "content": "Do not call me again"}], "", "en"
    )

    assert result["intent"] == "not_interested"


@pytest.mark.xfail(
    strict=True,
    reason="Known defect: 'interested' matches inside 'not interested' and wins the score.",
)
def test_negated_interest_is_not_read_as_interest() -> None:
    assert classify("I am not interested, thank you", "en") == "not_interested"


@pytest.mark.xfail(
    strict=True,
    reason="Known defect: one high-ticket keyword ties with generic loan words offline.",
)
def test_high_value_lead_is_detected_offline() -> None:
    assert classify("I need a loan of fifty lakhs for my business", "en") == "high_ticket"
