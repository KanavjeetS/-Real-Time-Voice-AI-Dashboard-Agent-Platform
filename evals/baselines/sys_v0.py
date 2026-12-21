"""Frozen copy of the offline intent rules as they stood before tuning (2026-11-30).

Comparison only. Do not edit. It lets the tuned rules be measured against exactly
the rules that were in place before tuning. Source: backend/app/services/providers_offline.py
at commit 46f4dfc, OfflineLLM._classify.
"""

from __future__ import annotations


def classify(lower: str, raw: str) -> tuple[str, float]:
    if any(k in lower for k in ("wrong number", "spam", "scam", "fraud")) or any(
        k in raw for k in ("गलत नंबर", "स्पैम")
    ):
        return "spam_invalid", 0.92
    angry_en = ("angry", "ridiculous", "harass", "useless", "annoying", "stupid")
    if any(k in lower for k in angry_en) or any(k in raw for k in ("गुस्सा", "परेशान", "बकवास")):
        return "angry", 0.89
    if any(k in lower for k in ("crore", "50 lakh", "1 crore", "2 crore", "high value")) or any(
        k in raw for k in ("करोड़", "50 लाख")
    ):
        return "high_ticket", 0.90
    cb_en = ("callback", "call me", "call back", "later", "tomorrow", "busy")
    if any(k in lower for k in cb_en) or any(
        k in raw for k in ("बाद में", "कल कॉल", "कॉलबैक", "व्यस्त")
    ):
        return "callback", 0.88
    no_en = ("not interested", "no thanks", "don't want", "stop calling")
    if any(k in lower for k in no_en) or any(
        k in raw for k in ("दिलचस्पी नहीं", "नहीं चाहिए", "कॉल मत करो")
    ):
        return "not_interested", 0.90
    conf_en = ("interest rate", "emi", "confused", "explain", "how much", "rate is high")
    if any(k in lower for k in conf_en) or any(k in raw for k in ("ब्याज", "ईएमआई", "समझाओ", "कैसे")):
        return "confused", 0.84
    int_en = (
        "interested",
        "loan",
        "lakh",
        "home loan",
        "personal loan",
        "apply",
        "yes",
        "haan",
    )
    if any(k in lower for k in int_en) or any(
        k in raw for k in ("लोन", "चाहिए", "लाख", "दिलचस्पी", "हाँ")
    ):
        return "interested", 0.87
    return "neutral", 0.72
