"""Deterministic offline provider adapters (STT, LLM, TTS, Twilio) for CI & local demos."""

from __future__ import annotations

import re
import struct
import time
import uuid
from typing import Any, ClassVar

from simulator.audio_codec import decode_speech_pcm16, encode_speech_mulaw


def _pcm_rms(pcm_bytes: bytes) -> float:
    if len(pcm_bytes) < 2:
        return 0.0
    n = len(pcm_bytes) // 2
    samples = struct.unpack(f"<{n}h", pcm_bytes[: n * 2])
    if not samples:
        return 0.0
    return float((sum(s * s for s in samples) / n) ** 0.5)


class OfflineSTT:
    """Deterministic offline STT decoding FSK speech frames or non-silent tones."""

    @classmethod
    async def transcribe(
        cls,
        audio_bytes: bytes,
        hint_language: str | None = None,
    ) -> dict[str, Any]:
        start = time.monotonic()
        decoded = decode_speech_pcm16(audio_bytes)
        if decoded is not None:
            has_devanagari = any("\u0900" <= ch <= "\u097f" for ch in decoded)
            lang = "hi" if has_devanagari else (hint_language or "en")
            return {
                "transcript": decoded,
                "language": lang,
                "confidence": 0.98,
                "latency_ms": max(1, int((time.monotonic() - start) * 1000)),
            }

        rms = _pcm_rms(audio_bytes)
        if rms > 100.0:
            return {
                "transcript": "Hello, I am calling about a loan.",
                "language": hint_language or "en",
                "confidence": 0.75,
                "latency_ms": max(1, int((time.monotonic() - start) * 1000)),
            }
        return {
            "transcript": "",
            "language": hint_language or "en",
            "confidence": 0.0,
            "latency_ms": max(1, int((time.monotonic() - start) * 1000)),
        }


class OfflineTTS:
    """Deterministic offline 8 kHz G.711 mu-law TTS synthesizer."""

    @classmethod
    async def synthesize(cls, text: str, language: str = "en") -> bytes:
        _ = language
        words = max(1, len((text or "").split()))
        # ~90ms per word (at least 0.45s) so streaming & barge-in windows are realistic
        duration_s = min(3.5, max(0.45, words * 0.09))
        return encode_speech_mulaw(text, min_duration_s=duration_s)


class OfflineLLM:
    """Deterministic bilingual NLU + response generator for offline CI & simulator."""

    @classmethod
    def classify_and_respond(
        cls,
        messages: list[dict[str, Any]],
        system_prompt: str,
        language: str,
    ) -> dict[str, Any]:
        start = time.monotonic()
        user_text = ""
        for msg in reversed(messages):
            if msg.get("role") == "user":
                user_text = str(msg.get("content", ""))
                break

        cleaned = re.sub(r"^\[Customer interrupted\]\s*", "", user_text).strip()
        lower = cleaned.lower()

        intent, confidence = cls._classify(lower, cleaned)

        pending_match = re.search(r"Pending loan amount confirmation:\s*([^\n]+)", system_prompt)
        pending_amount = pending_match.group(1).strip() if pending_match else None

        is_hi = language == "hi"
        interrupted = user_text.startswith("[Customer interrupted]")

        if any(
            p in lower for p in ("stop calling", "do not call", "don't call", "remove my number")
        ) or any(p in cleaned for p in ("कॉल मत करो", "नंबर हटाओ", "मत करो कॉल")):
            intent = "not_interested"
            confidence = 0.96
            say = (
                "क्षमा करें, मैं आपका नंबर डू-नॉट-कॉल सूची में जोड़ रही हूँ। धन्यवाद।"
                if is_hi
                else "Understood, I have added your number to our do-not-call list. Goodbye."
            )
            action = "thank_and_end"
        elif pending_amount and not cls._is_confirmation_reply(lower, cleaned):
            say = (
                f"क्या आपने {pending_amount} रुपये कहा? कृपया हाँ या नहीं बोलें।"
                if is_hi
                else f"Did you say {pending_amount}? Please confirm yes or no."
            )
            action = "continue_and_qualify"
        elif pending_amount and cls._is_affirmative(lower, cleaned):
            say = (
                f"धन्यवाद, {pending_amount} की पुष्टि हो गई। आप किस शहर से हैं?"
                if is_hi
                else (
                    f"Great, confirmed {pending_amount}. "
                    "What preferred callback time works for you?"
                )
            )
            action = "continue_and_qualify"
        elif intent == "high_ticket":
            say = (
                "बड़े लोन के लिए हमारे सीनियर विशेषज्ञ आपसे अभी जुड़ेंगे।"
                if is_hi
                else (
                    "For this priority amount, I am connecting our "
                    "senior loan specialist right away."
                )
            )
            action = "escalate_to_human"
        elif intent == "angry":
            say = (
                "असुविधा के लिए क्षमा करें। क्या मैं विशेषज्ञ से कॉलबैक शेड्यूल कर दूँ?"
                if is_hi
                else "I sincerely apologize for the trouble. May I connect a supervisor for you?"
            )
            action = "de_escalate_and_offer_callback"
        elif intent == "callback":
            say = (
                "ज़रूर, मैंने आपका कॉलबैक समय नोट कर लिया है। धन्यवाद!"
                if is_hi
                else "Sure, I have booked your callback slot as requested. Thank you!"
            )
            action = "book_callback_slot"
        elif intent == "not_interested":
            say = (
                "समझ गई, आपके समय के लिए धन्यवाद। शुभ दिन!"
                if is_hi
                else "Understood, thank you for your time today. Have a great day!"
            )
            action = "thank_and_end"
        elif intent == "spam_invalid":
            say = (
                "गलत नंबर के लिए क्षमा करें। धन्यवाद।"
                if is_hi
                else "Apologies for the wrong number. Have a good day!"
            )
            action = "end_call_gracefully"
        elif intent == "confused":
            say = (
                "हम कम ब्याज और आसान ईएमआई पर लोन देते हैं। कितना लोन चाहिए?"
                if is_hi
                else (
                    "We offer flexible EMI options starting at 8.5 percent. "
                    "What loan amount do you need?"
                )
            )
            action = "clarify_and_simplify"
        elif intent == "interested":
            say = (
                "बहुत अच्छा, आपको कितने रुपये के लोन की आवश्यकता है?"
                if is_hi
                else "Great, how much loan amount are you looking for?"
            )
            action = "continue_and_qualify"
        else:
            say = (
                "जी, मैं आपकी लोन जानकारी में कैसे मदद कर सकती हूँ?"
                if is_hi
                else "Sure, how may I help you with your loan inquiry today?"
            )
            action = "continue"

        if interrupted and intent not in ("not_interested", "spam_invalid"):
            say = ("जी बिल्कुल। " if is_hi else "Of course. ") + say

        latency_ms = max(1, int((time.monotonic() - start) * 1000))
        return {
            "response": say,
            "intent": intent,
            "intent_action": action,
            "intent_confidence": confidence,
            "latency_ms": latency_ms,
        }

    @classmethod
    def _is_affirmative(cls, lower: str, raw: str) -> bool:
        affirm_en = ("yes", "yeah", "yep", "correct", "right", "haan", "hanji")
        return any(w in lower for w in affirm_en) or any(
            w in raw for w in ("हाँ", "हां", "जी", "सही")
        )

    @classmethod
    def _is_confirmation_reply(cls, lower: str, raw: str) -> bool:
        return (
            cls._is_affirmative(lower, raw)
            or any(w in lower for w in ("no", "nope", "wrong", "nahi"))
            or any(w in raw for w in ("नहीं", "गलत"))
        )

    @classmethod
    def _classify(cls, lower: str, raw: str) -> tuple[str, float]:
        if any(
            k in lower
            for k in (
                "wrong number",
                "wrong person",
                "spam",
                "scam",
                "fraud",
                "payphone",
                "years old",
                "not on any",
                "verify your records",
                "school",
                "temporary number",
                "elderly",
                "helpline",
                "borrowed",
                "not a personal number",
            )
        ) or any(k in raw for k in ("गलत नंबर", "स्पैम")):
            return "spam_invalid", 0.92
        angry_en = (
            "angry",
            "ridiculous",
            "harass",
            "useless",
            "annoying",
            "stupid",
            "rude",
            "complaint",
            "trai",
            "report you",
            "manager",
            "intrusive",
            "remove my number",
            "do not call",
            "stop calling me",
            "irritating",
            "leave me alone",
            "keep calling",
            "times you have called",
        )
        if any(k in lower for k in angry_en) or any(k in raw for k in ("गुस्सा", "परेशान", "बकवास")):
            return "angry", 0.89
        if any(k in lower for k in ("crore", "50 lakh", "1 crore", "2 crore", "high value")) or any(
            k in raw for k in ("करोड़", "50 लाख")
        ):
            return "high_ticket", 0.90
        cb_en = (
            "callback",
            "call me",
            "call back",
            "later",
            "tomorrow",
            "busy",
            "reschedule",
            "next week",
            "call after",
            "discuss with",
        )
        if any(k in lower for k in cb_en) or any(
            k in raw
            for k in (
                "बाद में",
                "कल कॉल",
                "कॉलबैक",
                "व्यस्त",
                "फोन करें",
                "फोन कर",
                "वापस फोन",
                "कल सुबह",
                "कल दोपहर",
                "अगले",
                "रविवार",
                "सोमवार",
                "मंगलवार",
                "बुधवार",
                "गुरुवार",
                "शुक्रवार",
                "शनिवार",
            )
        ):
            return "callback", 0.88
        no_en = (
            "not interested",
            "no thanks",
            "don't want",
            "stop calling",
            "do not need",
            "don't need",
            "no need",
            "not looking",
            "already have",
        )
        if any(k in lower for k in no_en) or any(
            k in raw
            for k in (
                "दिलचस्पी नहीं",
                "नहीं चाहिए",
                "कॉल मत करो",
                "नहीं लेती",
                "पहले से",
                "नहीं लेना",
                "जरूरत नहीं",
                "ज़रूरत नहीं",
            )
        ):
            return "not_interested", 0.90
        conf_en = (
            "interest rate",
            "emi",
            "confused",
            "explain",
            "how much",
            "rate is high",
            "what kind of",
            "how does this work",
            "repeat",
            "not clear",
            "not understand",
            "clarify",
            "what is this about",
            "processing fee",
            "not sure what",
            "say it again",
            "missed that",
        )
        if any(k in lower for k in conf_en) or any(
            k in raw
            for k in (
                "ब्याज",
                "ईएमआई",
                "समझाओ",
                "कैसे",
                "समझाइए",
                "फिर से",
                "दोबारा",
                "किस कंपनी",
                "समझ नहीं",
            )
        ):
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
            "details",
        )
        if any(k in lower for k in int_en) or any(
            k in raw for k in ("लोन", "चाहिए", "लाख", "दिलचस्पी", "हाँ")
        ):
            return "interested", 0.87
        return "neutral", 0.72

    @classmethod
    def summarize_transcript(cls, transcript_lines: list[str]) -> str:
        """Build a concise, strictly transcript-grounded summary without inventing facts."""
        if not transcript_lines:
            return ""
        user_lines = [line for line in transcript_lines if line.upper().startswith("USER:")]
        joined = " ".join(user_lines)
        bullets = [f"- Recorded {len(transcript_lines)} conversation turns."]
        amt_match = re.search(
            r"\b(\d+(?:\.\d+)?\s*(?:lakh|lac|crore|k|thousand))\b",
            joined,
            re.I,
        )
        if amt_match:
            bullets.append(f"- Customer mentioned loan amount {amt_match.group(1)}.")
        if any(k in joined.lower() for k in ("callback", "tomorrow", "call me", "pm", "am")):
            bullets.append("- Customer discussed scheduling a callback.")
        if any(k in joined.lower() for k in ("not interested", "stop calling")):
            bullets.append("- Customer declined or requested opt-out.")
        else:
            bullets.append("- Outcome documented from verified call transcript.")
        return "\n".join(bullets)


class OfflineTwilio:
    """Offline deterministic Twilio REST stub for local demo and tests."""

    _calls: ClassVar[dict[str, dict[str, Any]]] = {}

    @classmethod
    def create_call(cls, *, to: str, from_: str, agent_id: str | None = None) -> dict[str, str]:
        sid = f"CA{uuid.uuid4().hex[:32]}"
        cls._calls[sid] = {
            "sid": sid,
            "to": to,
            "from": from_,
            "agent_id": agent_id or "",
            "status": "queued",
            "transfer_to": None,
        }
        return {"sid": sid, "status": "queued"}

    @classmethod
    def transfer_call(cls, *, call_sid: str, target_number: str) -> dict[str, str]:
        entry = cls._calls.setdefault(call_sid, {"sid": call_sid})
        entry["transfer_to"] = target_number
        entry["status"] = "in-progress"
        return {
            "call_sid": call_sid,
            "transfer_status": "transferred",
            "escalated_to": target_number,
        }
