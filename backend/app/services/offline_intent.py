"""Offline keyword intent classifier.

This is the app's offline intent path and the B1 keyword baseline (one implementation).
Decision 2026-11-30: the app uses this classifier when no live LLM is configured.

Measured on the synthetic test split (71 templates unused by the retired held-out set):
macro-F1 0.626, 95% CI 0.496 to 0.724 (evals/results/intent_eval_test_latest.json).

Confidence values are fixed per intent. They are not calibrated.
"""

from __future__ import annotations

import re

INTENT_KEYWORDS: dict[str, dict[str, list[str]]] = {
    "interested": {
        "en": [
            "interested",
            "tell me more",
            "apply",
            "want a loan",
            "loan of",
            "send me details",
            "interest rate",
            "emi",
            "need a loan",
            "want to know",
            "go ahead",
            "explain",
        ],
        "hi": ["रुचि", "बताइए", "लोन चाहिए", "आवेदन", "ब्याज", "emi", "विवरण", "समझाइए"],
        "hinglish": ["interested", "loan chahiye", "batao", "apply", "explain", "details"],
    },
    "confused": {
        "en": [
            "not sure",
            "repeat",
            "did not understand",
            "confused",
            "what does",
            "clarify",
            "explain again",
            "not clear",
            "who are you",
            "can you explain",
            "explain that",
            "how does this work",
            "say it again",
            "missed that",
            "processing fee",
            "emi",
            "what kind of",
        ],
        "hi": ["समझ नहीं", "दोबारा", "confused", "स्पष्ट", "क्या मतलब"],
        "hinglish": ["samajh nahi", "dobara", "confused", "explain karo", "clear nahi"],
    },
    "angry": {
        "en": [
            "stop calling",
            "harassment",
            "complain",
            "very angry",
            "do not bother",
            "remove my number",
            "irritating",
            "file a complaint",
            "TRAI",
            "leave me alone",
            "rude",
            "intrusive",
            "manager",
            "keep calling",
            "fifth time",
            "do not call",
        ],
        "hi": ["फोन करना बंद", "harassment", "शिकायत", "गुस्सा", "परेशान", "नंबर हटाइए", "TRAI"],
        "hinglish": [
            "call mat karo",
            "harassment",
            "complaint",
            "gusse",
            "irritating",
            "TRAI",
            "akela chod",
        ],
    },
    "spam_invalid": {
        "en": [
            "wrong number",
            "wrong person",
            "no one by that name",
            "business number",
            "who gave you",
            "never registered",
            "elderly",
            "fifteen years old",
            "school",
            "hospital",
            "payphone",
            "temporary number",
            "borrowed",
            "not on any",
            "verify your records",
            "incorrect",
            "no idea",
        ],
        "hi": [
            "गलत नंबर",
            "गलत व्यक्ति",
            "नाम का कोई नहीं",
            "व्यापारिक",
            "किसने दिया",
            "पंद्रह साल",
            "स्कूल",
            "अस्पताल",
        ],
        "hinglish": [
            "wrong number",
            "galat number",
            "galat person",
            "school",
            "hospital",
            "pandrah saal",
        ],
    },
    "high_ticket": {
        "en": [
            "fifty lakh",
            "crore",
            "one crore",
            "two crore",
            "three crore",
            "forty lakh",
            "thirty lakh",
            "fifteen lakh",
            "twenty five lakh",
            "commercial property",
            "factory",
            "senior relationship",
        ],
        "hi": [
            "पचास लाख",
            "करोड़",
            "चालीस लाख",
            "तीस लाख",
            "पंद्रह लाख",
            "कमर्शियल",
            "कारखाना",
            "सीनियर",
        ],
        "hinglish": [
            "pachaas lakh",
            "crore",
            "chalees lakh",
            "tees lakh",
            "pandrah lakh",
            "commercial",
            "factory",
            "senior",
        ],
    },
    "callback": {
        "en": [
            "call me back",
            "call back",
            "call after",
            "call tomorrow",
            "call next week",
            "call monday",
            "call saturday",
            "free tomorrow",
            "schedule a callback",
            "busy today",
            "reschedule",
            "call me again",
            "call me at",
            "call me on",
            "tomorrow",
            "good time to talk",
        ],
        "hi": ["वापस फोन", "बाद में", "कल", "सोमवार", "शनिवार", "callback", "व्यस्त", "पुनर्निर्धारित"],
        "hinglish": [
            "call back",
            "baad mein",
            "kal",
            "monday",
            "saturday",
            "callback",
            "busy",
            "reschedule",
        ],
    },
    "not_interested": {
        "en": [
            "not interested",
            "do not call",
            "do not call me",
            "already have a loan",
            "not looking",
            "remove my number",
            "no thank you",
            "no need",
            "do not contact",
            "do not call list",
            "debt free",
            "retired",
        ],
        "hi": [
            "रुचि नहीं",
            "फोन न करें",
            "पहले से लोन",
            "नहीं चाहिए",
            "हटाइए",
            "नहीं धन्यवाद",
            "कर्जमुक्त",
            "सेवानिवृत्त",
        ],
        "hinglish": [
            "interest nahi",
            "call mat karo",
            "pehle se loan",
            "nahi chahiye",
            "remove karo",
            "nahi shukriya",
            "debt free",
            "retired",
        ],
    },
}


# Fixed per-intent confidence used by the app's escalation thresholds. Not calibrated.
INTENT_CONFIDENCE: dict[str, float] = {
    "spam_invalid": 0.92,
    "angry": 0.89,
    "high_ticket": 0.90,
    "callback": 0.88,
    "not_interested": 0.90,
    "confused": 0.84,
    "interested": 0.87,
    "neutral": 0.72,
}


HIGH_TICKET_LAKH = 10.0

# A refusal of interest: "not interested", "no interest in loans",
# "not something I am interested in".
_NEGATED_INTEREST_RE = re.compile(
    r"\b(not|no|never)\s+((?:\w+\s+){0,4}?)interest(?:ed)?\b(?!\s+rates?\b)"
)
# Words that make the sentence about knowledge rather than refusal ("not sure about the interest").
_UNCERTAINTY_WORDS = {"sure", "clear", "aware", "certain", "about", "rate", "rates"}

# A number (digits or up to two number words) followed by a lakh or crore unit.
_AMOUNT_RE = re.compile(r"\b(\d+(?:\.\d+)?|[a-z]+(?:[ -][a-z]+)?)\s+(lakhs?|lacs?|crores?)\b")
_UNIT_WORDS = {
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7,
    "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13,
    "fourteen": 14, "fifteen": 15, "sixteen": 16, "seventeen": 17, "eighteen": 18,
    "nineteen": 19,
}  # fmt: skip
_TENS_WORDS = {
    "twenty": 20, "thirty": 30, "forty": 40, "fifty": 50,
    "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90,
}  # fmt: skip


def _negated_interest(lower: str) -> bool:
    """True for a refusal such as 'not interested', not for 'not sure about the interest'."""
    for match in _NEGATED_INTEREST_RE.finditer(lower):
        between = set(match.group(2).split())
        if not between & _UNCERTAINTY_WORDS:
            return True
    return False


def _number_from_words(words: list[str]) -> float | None:
    """Convert digits, one number word, or 'tens unit' (for example 'twenty five') to a number."""
    if len(words) == 1:
        word = words[0]
        if word in _UNIT_WORDS:
            return float(_UNIT_WORDS[word])
        if word in _TENS_WORDS:
            return float(_TENS_WORDS[word])
        try:
            return float(word)
        except ValueError:
            return None
    if len(words) == 2 and words[0] in _TENS_WORDS and _UNIT_WORDS.get(words[1], 10) < 10:
        return float(_TENS_WORDS[words[0]] + _UNIT_WORDS[words[1]])
    return None


def max_amount_lakh(lower: str) -> float | None:
    """Largest loan amount in the text, in lakh (1 crore = 100 lakh), or None."""
    amounts: list[float] = []
    for match in _AMOUNT_RE.finditer(lower):
        words = match.group(1).split()
        value = None
        # Try the last two words, then the last word, so 'of fifty lakhs' reads 50.
        for candidate in (words[-2:], words[-1:]):
            if candidate:
                value = _number_from_words(candidate)
                if value is not None:
                    break
        if value is None:
            continue
        unit = match.group(2)
        amounts.append(value * (100.0 if unit.startswith("crore") else 1.0))
    return max(amounts) if amounts else None


def classify(text: str, language: str) -> str:
    """Return predicted intent label."""
    lower = text.lower()
    lang_key = language if language in ("en", "hi") else "hinglish"

    scores: dict[str, int] = {}
    for intent, lang_kws in INTENT_KEYWORDS.items():
        kws = lang_kws.get(lang_key, lang_kws.get("en", []))
        score = sum(1 for kw in kws if kw.lower() in lower)
        # Also check English keywords for Hinglish
        if lang_key == "hinglish":
            score += sum(1 for kw in lang_kws.get("en", []) if kw.lower() in lower)
        scores[intent] = score

    # Rules that override keyword scores, unless a spam keyword matched.
    if scores.get("spam_invalid", 0) == 0:
        if _negated_interest(lower):
            return "not_interested"
        amount = max_amount_lakh(lower)
        if amount is not None and amount >= HIGH_TICKET_LAKH:
            return "high_ticket"

    best_intent = max(scores, key=lambda k: scores[k])
    if scores[best_intent] == 0:
        return "neutral"
    return best_intent


def classify_with_confidence(text: str, language: str) -> tuple[str, float]:
    intent = classify(text, language)
    return intent, INTENT_CONFIDENCE[intent]
