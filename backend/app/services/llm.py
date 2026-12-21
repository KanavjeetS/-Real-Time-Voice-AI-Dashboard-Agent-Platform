"""AI Calling Agent — LLM Orchestration Service.

Supports Groq Llama inference and deterministic offline fallback, leak-proof combined-turn
parsing with calibrated confidence, and transcript-verified post-call summary checking.
"""

from __future__ import annotations

import asyncio
import re
import time
from typing import Any, cast

import structlog

from app.core.config import settings
from app.core.errors import LLM_PROVIDER_ERRORS, record_dependency_failure
from app.core.reliability import RetryPolicy, execute_with_reliability, llm_circuit_breaker
from app.services.providers_offline import OfflineLLM
from app.utils.voice import truncate_for_voice

log = structlog.get_logger()

INTENT_LABELS: dict[str, str] = {
    "interested": "Customer is interested in the loan product",
    "confused": "Customer is confused and needs clarification",
    "angry": "Customer is frustrated or hostile",
    "spam_invalid": "Wrong number or not a valid lead",
    "high_ticket": "High-value lead — immediate escalation needed",
    "callback": "Customer wants a callback at a different time",
    "not_interested": "Customer has clearly declined",
    "neutral": "No strong signal yet",
}

INTENT_ACTIONS: dict[str, str] = {
    "interested": "continue_and_qualify",
    "confused": "clarify_and_simplify",
    "angry": "de_escalate_and_offer_callback",
    "spam_invalid": "end_call_gracefully",
    "high_ticket": "escalate_to_human",
    "callback": "book_callback_slot",
    "not_interested": "thank_and_end",
    "neutral": "continue",
}

_META_PREFIX_RE = re.compile(r"^\s*(?:INTENT|ACTION|CONFIDENCE|SAY)\s*:\s*", re.I)
_SUMMARY_AMOUNT_RE = re.compile(
    r"\b(\d+(?:[.,]\d+)?)\s*(lakh|lac|lakhs|lacs|crore|crores|k|thousand|%|percent)\b",
    re.I,
)


def _strip_meta_prefixes(raw: str) -> str:
    """Ensure INTENT:/ACTION:/CONFIDENCE: labels never leak into spoken output."""
    kept_lines: list[str] = []
    for line in raw.splitlines():
        upper = line.strip().upper()
        if upper.startswith(("INTENT:", "ACTION:", "CONFIDENCE:")):
            continue
        cleaned = _META_PREFIX_RE.sub("", line).strip()
        if cleaned:
            kept_lines.append(cleaned)
    fallback = " ".join(kept_lines).strip()
    return fallback or "How may I assist you with your loan inquiry today?"


def verify_summary_against_transcript(
    summary: str,
    transcript_lines: list[str],
) -> dict[str, Any]:
    """Verify key factual claims (amounts/percentages) in ``summary`` against transcripts."""
    if not summary.strip():
        return {"summary": "", "verified": True, "ungrounded_claims": []}

    joined_transcript = " ".join(transcript_lines).lower()
    ungrounded: list[str] = []

    for match in _SUMMARY_AMOUNT_RE.finditer(summary):
        num = match.group(1).replace(",", "")
        unit = match.group(2).lower()
        phrase = match.group(0).strip()
        # Check whether the numeric token and unit stem appear in the transcript
        unit_stem = unit[:4] if len(unit) >= 4 else unit
        if num not in joined_transcript and (
            phrase.lower() not in joined_transcript
            or (unit_stem not in joined_transcript and unit not in joined_transcript)
        ):
            ungrounded.append(phrase)

    return {
        "summary": summary,
        "verified": len(ungrounded) == 0,
        "ungrounded_claims": ungrounded,
    }


class LLMService:
    """Groq-based LLM with circuit breaker, retry, confidence parsing, and offline mode."""

    @classmethod
    async def generate_response(
        cls,
        messages: list[dict[str, Any]],
        system_prompt: str,
        detected_language: str = "en",
        max_tokens: int = 150,
        skip_intent_classification: bool = False,
    ) -> dict[str, Any]:
        """Generate conversational response (two-call or explicit non-low-latency mode)."""
        start = time.monotonic()

        if settings.effective_llm_provider == "offline":
            res = OfflineLLM.classify_and_respond(messages, system_prompt, detected_language)
            if skip_intent_classification:
                res["intent"] = "neutral"
            return res

        lang_instruction = cls._language_instruction(detected_language)
        full_system = f"{system_prompt}\n\n{lang_instruction}"

        response_text = await cls._call_groq_with_retry(
            messages=messages,
            system_prompt=full_system,
            max_tokens=max_tokens,
        )

        user_text = ""
        for msg in reversed(messages):
            if msg.get("role") == "user":
                user_text = str(msg.get("content", ""))
                break

        intent = "neutral"
        if not skip_intent_classification:
            intent = await cls._classify_intent(user_text, detected_language)
        latency_ms = int((time.monotonic() - start) * 1000)

        log.debug(
            "llm.response_generated",
            intent=intent,
            latency_ms=latency_ms,
            language=detected_language,
        )

        return {
            "response": response_text,
            "intent": intent,
            "intent_action": INTENT_ACTIONS.get(intent, "continue"),
            "latency_ms": latency_ms,
        }

    @classmethod
    async def classify_intent_with_confidence(
        cls,
        user_text: str,
        language: str,
    ) -> tuple[str, float]:
        """Return ``(intent_label, confidence)`` in ``[0.0, 1.0]``."""
        if not user_text.strip():
            return "neutral", 0.5
        if settings.effective_llm_provider == "offline" or not settings.GROQ_API_KEY:
            res = OfflineLLM.classify_and_respond(
                [{"role": "user", "content": user_text}],
                "",
                language,
            )
            return str(res["intent"]), float(res["intent_confidence"])

        prompt = f"""Classify intent. Reply with exactly two lines:
Line1: one label from [{", ".join(INTENT_LABELS.keys())}]
Line2: confidence score 0.0 to 1.0

Utterance: "{user_text}"
Language: {language}"""

        try:
            from groq import AsyncGroq

            client = AsyncGroq(api_key=settings.GROQ_API_KEY)

            async def _invoke() -> object:
                return await client.chat.completions.create(
                    model=settings.groq_intent_model,
                    messages=[{"role": "user", "content": prompt}],
                    max_tokens=20,
                    temperature=0.0,
                )

            response = cast(
                Any,
                await execute_with_reliability(
                    _invoke,
                    timeout_sec=3.0,
                    retry_policy=RetryPolicy(max_attempts=1),
                    circuit_breaker=llm_circuit_breaker,
                ),
            )
            content = str(response.choices[0].message.content or "").strip()
            lines = content.splitlines()
            label = lines[0].strip().lower().split()[0] if lines and lines[0].strip() else "neutral"
            if label not in INTENT_LABELS:
                label = "neutral"
            confidence = 0.7
            if len(lines) > 1:
                try:
                    confidence = float(lines[1].strip().split()[-1])
                    confidence = max(0.0, min(1.0, confidence))
                except (ValueError, IndexError):
                    pass
            return label, confidence
        except LLM_PROVIDER_ERRORS as exc:
            record_dependency_failure("llm", "classify_intent_with_confidence")
            log.warning(
                "llm.intent_confidence_fallback", error_type=type(exc).__name__, error=str(exc)
            )
            label = await cls._classify_intent(user_text, language)
            return label, 0.65

    @classmethod
    async def generate_call_summary(cls, transcript_lines: list[str], language: str) -> str:
        """Generate post-call CRM summary."""
        _ = language
        if not transcript_lines:
            return ""
        if settings.effective_llm_provider == "offline" or not settings.GROQ_API_KEY:
            return OfflineLLM.summarize_transcript(transcript_lines)

        body = "\n".join(transcript_lines[-30:])
        prompt = f"""Summarize this phone call in 3-4 bullet points for a loan sales CRM.
Include ONLY facts stated in the transcript: outcome, interest, amount, objections, next step.
Language of summary: English.

Transcript:
{body}"""
        return await cls._call_groq_with_retry(
            messages=[{"role": "user", "content": prompt}],
            system_prompt="You are a concise, factual CRM analyst.",
            max_tokens=200,
        )

    @classmethod
    async def generate_verified_call_summary(
        cls,
        transcript_lines: list[str],
        language: str,
    ) -> dict[str, Any]:
        """Generate post-call summary and verify factual grounding against transcripts."""
        summary = await cls.generate_call_summary(transcript_lines, language)
        return verify_summary_against_transcript(summary, transcript_lines)

    @classmethod
    def _language_instruction(cls, language: str) -> str:
        if language == "hi":
            return (
                "LANGUAGE: Customer is using Hindi. Reply ONLY in Hindi (Devanagari). "
                "Do not mention language barriers."
            )
        return (
            "LANGUAGE: Customer is using English. Reply ONLY in English. "
            "Do not mention language barriers, translation, or switching languages."
        )

    @classmethod
    async def _call_groq_with_retry(
        cls,
        messages: list[dict[str, Any]],
        system_prompt: str,
        max_tokens: int = 150,
        retries: int = 3,
        temperature: float = 0.7,
        timeout_sec: float = 10.0,
    ) -> str:
        """Call Groq with exponential backoff and circuit breaker."""
        if settings.effective_llm_provider == "offline" or not settings.GROQ_API_KEY:
            res = OfflineLLM.classify_and_respond(messages, system_prompt, "en")
            return str(res["response"])

        from groq import AsyncGroq, RateLimitError

        client = AsyncGroq(api_key=settings.GROQ_API_KEY)
        last_error: BaseException | None = None

        for attempt in range(retries):
            try:

                async def _invoke() -> object:
                    all_msgs = [{"role": "system", "content": system_prompt}, *messages]
                    return await client.chat.completions.create(
                        model=settings.GROQ_LLM_MODEL,
                        messages=cast(Any, all_msgs),
                        max_tokens=max_tokens,
                        temperature=temperature,
                        stream=False,
                    )

                response = cast(
                    Any,
                    await execute_with_reliability(
                        _invoke,
                        timeout_sec=timeout_sec,
                        retry_policy=RetryPolicy(max_attempts=1),
                        circuit_breaker=llm_circuit_breaker,
                    ),
                )
                return str(response.choices[0].message.content or "").strip()
            except RateLimitError as exc:
                wait = 2**attempt
                log.warning("llm.rate_limited", attempt=attempt, wait_s=wait)
                await asyncio.sleep(wait)
                last_error = exc
            except TimeoutError as exc:
                log.error("llm.timeout", attempt=attempt)
                last_error = exc
            except LLM_PROVIDER_ERRORS as exc:
                log.error(
                    "llm.error", error_type=type(exc).__name__, error=str(exc), attempt=attempt
                )
                last_error = exc
                break

        record_dependency_failure("llm", "generate")
        log.error("llm.failed_all_retries", error=str(last_error))
        return "I apologize, I'm having a technical issue. Could you please hold for a moment?"

    @classmethod
    async def _classify_intent(cls, user_text: str, language: str) -> str:
        """Classify caller intent from utterance text."""
        if not user_text.strip():
            return "neutral"
        if settings.effective_llm_provider == "offline" or not settings.GROQ_API_KEY:
            res = OfflineLLM.classify_and_respond(
                [{"role": "user", "content": user_text}],
                "",
                language,
            )
            return str(res["intent"])

        prompt = (
            "Classify the caller's intent from this utterance into ONE of these labels:\n"
            f"{chr(10).join(f'- {k}: {v}' for k, v in INTENT_LABELS.items())}\n\n"
            f'Utterance: "{user_text}"\n'
            f"Language: {language}\n\n"
            "Respond with ONLY the label name, nothing else."
        )

        try:
            from groq import AsyncGroq

            client = AsyncGroq(api_key=settings.GROQ_API_KEY)
            response = await asyncio.wait_for(
                client.chat.completions.create(
                    model=settings.groq_intent_model,
                    messages=[{"role": "user", "content": prompt}],
                    max_tokens=10,
                    temperature=0.0,
                ),
                timeout=3.0,
            )
            label = str(response.choices[0].message.content or "").strip().lower()
            return label if label in INTENT_LABELS else "neutral"
        except LLM_PROVIDER_ERRORS as exc:
            record_dependency_failure("llm", "classify_intent")
            log.warning("llm.intent_fallback_neutral", error_type=type(exc).__name__)
            return "neutral"

    @classmethod
    def parse_combined_response(cls, raw: str) -> dict[str, Any]:
        """Parse ``INTENT / ACTION / CONFIDENCE / SAY`` safely without leaking metadata."""
        intent = "neutral"
        intent_action = INTENT_ACTIONS.get(intent, "continue")
        intent_confidence = 0.5
        say_text: str | None = None

        for line in raw.splitlines():
            upper = line.strip().upper()
            if upper.startswith("INTENT:"):
                tokens = line.split(":", 1)[1].strip().lower().split()
                if tokens and tokens[0] in INTENT_LABELS:
                    intent = tokens[0]
                    intent_action = INTENT_ACTIONS.get(intent, "continue")
            elif upper.startswith("ACTION:"):
                action = line.split(":", 1)[1].strip().lower().replace(" ", "_")
                if action in INTENT_ACTIONS.values():
                    intent_action = action
            elif upper.startswith("CONFIDENCE:"):
                tokens = line.split(":", 1)[1].strip().split()
                if tokens:
                    try:
                        val = float(tokens[0])
                        intent_confidence = max(0.0, min(1.0, val))
                    except ValueError:
                        pass
            elif upper.startswith("SAY:"):
                candidate = line.split(":", 1)[1].strip()
                if candidate:
                    say_text = candidate

        spoken = say_text if say_text is not None else _strip_meta_prefixes(raw)
        spoken = truncate_for_voice(spoken, max_words=24, max_sentences=2)
        return {
            "response": spoken,
            "intent": intent,
            "intent_action": intent_action,
            "intent_confidence": intent_confidence,
        }

    @classmethod
    async def generate_turn_combined(
        cls,
        conversation_history: list[dict[str, Any]],
        system_prompt: str,
        language: str,
        max_tokens: int = 60,
    ) -> dict[str, Any]:
        """Single fast call returning intent, action, confidence, and spoken response."""
        if settings.effective_llm_provider == "offline":
            return OfflineLLM.classify_and_respond(
                conversation_history,
                system_prompt,
                language,
            )

        labels = ", ".join(INTENT_LABELS.keys())
        actions = ", ".join(sorted(set(INTENT_ACTIONS.values())))
        lang_name = "Hindi (Devanagari)" if language == "hi" else "English"
        compact_system = f"""{system_prompt}

Live phone call. Customer language: {lang_name}.
Reply in 1-2 short spoken sentences (max 24 words total). No preamble.

Reply format (exactly four lines):
INTENT: <one of {labels}>
ACTION: <one of {actions}>
CONFIDENCE: <float 0.0-1.0>
SAY: <spoken reply>

Never output extra lines or commentary."""

        start = time.monotonic()
        raw = await cls._call_groq_with_retry(
            messages=conversation_history[-6:],
            system_prompt=compact_system,
            max_tokens=max_tokens,
            temperature=0.4,
            timeout_sec=4.0,
            retries=2,
        )
        latency_ms = int((time.monotonic() - start) * 1000)

        parsed = cls.parse_combined_response(raw)
        log.info(
            "llm.turn_combined",
            intent=parsed["intent"],
            confidence=parsed["intent_confidence"],
            latency_ms=latency_ms,
            chars=len(str(parsed["response"])),
        )
        return {
            **parsed,
            "latency_ms": latency_ms,
        }
