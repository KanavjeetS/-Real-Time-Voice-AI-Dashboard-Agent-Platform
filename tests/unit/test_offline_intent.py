"""Offline intent path: the keyword classifier the app uses when no live LLM is configured.

Covers the keyword baseline (evals only): its two rules that run before keyword scores,
a refusal of interest and a loan amount of 10 lakh or more.
The rules were measured on the pre-registered test2 set (evals/run_test2.py).
"""

from __future__ import annotations

import pytest

from app.services.offline_intent import (
    INTENT_CONFIDENCE,
    classify,
    classify_with_confidence,
    max_amount_lakh,
)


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


@pytest.mark.parametrize(
    "text",
    [
        "I am not interested, thank you",
        "No I am not interested",
        "I have no interest in loans",
        "not something I am interested in",
    ],
)
def test_negated_interest_is_a_refusal(text: str) -> None:
    assert classify(text, "en") == "not_interested"


@pytest.mark.parametrize(
    "text",
    ["I am not sure about the interest rate", "Yes I am interested in a personal loan"],
)
def test_uncertainty_and_interest_are_not_refusals(text: str) -> None:
    assert classify(text, "en") != "not_interested"


@pytest.mark.parametrize(
    ("text", "lakh"),
    [
        ("I need a loan of fifty lakhs for my business", 50.0),
        ("twenty five lakh loan", 25.0),
        ("one crore for my company", 100.0),
        ("I need 1.5 crore", 150.0),
        ("I need a loan of 9 lakh", 9.0),
    ],
)
def test_loan_amounts_are_read_in_lakh(text: str, lakh: float) -> None:
    assert max_amount_lakh(text.lower()) == lakh


@pytest.mark.parametrize(
    ("text", "intent"),
    [
        ("I need a loan of fifty lakhs for my business", "high_ticket"),
        ("one crore for my company", "high_ticket"),
        ("I need a loan of 9 lakh", "interested"),
    ],
)
def test_high_value_lead_is_detected_offline(text: str, intent: str) -> None:
    assert classify(text, "en") == intent
