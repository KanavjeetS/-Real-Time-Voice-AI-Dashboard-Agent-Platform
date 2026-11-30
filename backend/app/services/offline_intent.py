"""Offline keyword intent classifier.

This is the app's offline intent path and the B1 keyword baseline (one implementation).
Decision 2026-11-30: the app uses this classifier when no live LLM is configured.

Measured on the synthetic test split (71 templates unused by the retired held-out set):
macro-F1 0.626, 95% CI 0.496 to 0.724 (evals/results/intent_eval_test_latest.json).

Confidence values are fixed per intent. They are not calibrated.
"""

from __future__ import annotations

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

    best_intent = max(scores, key=lambda k: scores[k])
    if scores[best_intent] == 0:
        return "neutral"
    return best_intent


def classify_with_confidence(text: str, language: str) -> tuple[str, float]:
    intent = classify(text, language)
    return intent, INTENT_CONFIDENCE[intent]
