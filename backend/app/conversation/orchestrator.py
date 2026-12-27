"""Layer 2 — Advanced Conversation Engine.

Provides:
- State machine transition enforcement (no bypasses)
- Redis-backed memory & full prompt injection even in LOW_LATENCY_MODE
- Objection flows & DNC opt-out detection
- Structured loan-amount extraction & confirmation ("Did you say 5 lakh?")
- Callback booking & CRM tool execution
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass
from typing import Any

import structlog

from app.conversation.contact_policy import (
    contact_clarification,
    explicit_call_opt_out,
    mentions_contact_change,
    needs_contact_review,
    promises_contact_change,
)
from app.conversation.contact_review import hold_for_review
from app.conversation.escalation import EscalationPolicy
from app.conversation.memory import ConversationMemory, MemoryStore
from app.conversation.objections import detect_objection, objection_prompt
from app.conversation.states import DialogueState, can_transition
from app.conversation.tools import book_callback, register_dnc_opt_out, update_crm_outcome
from app.core.config import settings
from app.core.errors import CRMUnavailableError
from app.observability.latency import TurnLatency
from app.services.llm import INTENT_ACTIONS, LLMService

log = structlog.get_logger()

_LOAN_UNIT_RE = re.compile(
    r"\b(\d+(?:[.,]\d+)?)\s*(lakh|lac|lakhs|lacs|crore|crores|k|thousand|rupees|rs|inr|लाख|करोड़)\b",
    re.I,
)
_LOAN_CONTEXT_RE = re.compile(
    r"(?:loan|amount|need|want|borrow|rs\.?|₹)\s*(?:of|for)?\s*(\d[\d,]{3,})\b",
    re.I,
)
_TIME_DURATION_SUFFIX_RE = re.compile(
    r"^\s*(?:pm|am|o'clock|min|mins|minute|minutes|hr|hrs|hour|hours|day|days|week|weeks|month|months|year|years|baje|बजे)\b",
    re.I,
)
_CALLBACK_TIME_RE = re.compile(
    r"(?:tomorrow|today|kal|aaj|monday|tuesday|wednesday|thursday|friday|saturday|sunday|"
    r"\d{1,2}(?::\d{2})?\s*(?:am|pm|baje|बजे)|morning|evening|afternoon|sham|subah)",
    re.I,
)
_AFFIRM_EN = ("yes", "yeah", "yep", "correct", "right", "confirmed", "confirm", "haan", "hanji")
_AFFIRM_HI = ("हाँ", "हां", "जी", "सही", "ठीक है")
_DENY_EN = ("no", "nope", "wrong", "incorrect", "nahi", "not")
_DENY_HI = ("नहीं", "गलत")


@dataclass
class OrchestratorResult:
    """Turn orchestration outcome consumed by the media stream handler."""

    response: str
    intent: str
    intent_confidence: float
    intent_action: str
    dialogue_state: str
    should_end_call: bool
    notify_slack: bool
    objection_key: str | None = None
    lead_score: float = 0.0
    latency_ms: int = 0
    loan_amount: str | None = None
    loan_amount_pending_confirm: str | None = None
    callback_time: str | None = None
    dnc_opt_out: bool = False
    trigger_warm_transfer: bool = False


class ConversationOrchestrator:
    """Structured dialogue orchestration for a single voice turn."""

    @classmethod
    async def process_turn(
        cls,
        call_sid: str,
        turn_index: int,
        user_text: str,
        language: str,
        conversation_history: list[dict[str, Any]],
        system_prompt: str,
        latency: TurnLatency,
        *,
        phone_number: str = "",
        lead_id: str | None = None,
        interrupted: bool = False,
    ) -> OrchestratorResult:
        _ = turn_index
        orch_start = time.monotonic()
        memory = await MemoryStore.load(call_sid)
        memory.turn_count += 1

        # 1. Pre-LLM slot/objection/DNC extraction so context is ALWAYS injected
        dnc_requested = cls._detect_dnc_opt_out(user_text)
        if dnc_requested:
            # A clear opt-out is not a generative decision. Write before confirming,
            # and never tell a caller an in-memory fallback survived a restart.
            receipt = (
                await register_dnc_opt_out(
                    phone_number, reason="caller_opt_out", source="opt_out_call"
                )
                if phone_number
                else {}
            )
            durable = receipt.get("persisted") is True
            memory.dnc_requested = True
            cls._apply_transition(memory, DialogueState.CLOSE)
            await MemoryStore.save(memory)
            if durable:
                response = (
                    "आपका नंबर डू-नॉट-कॉल सूची में जोड़ दिया गया है। धन्यवाद।"
                    if language == "hi"
                    else "I've added your number to our do-not-call list. Goodbye."
                )
            else:
                log.warning("turn.opt_out_not_durable", call_sid=call_sid)
                response = (
                    "मैं अभी आपका अनुरोध दर्ज होने की पुष्टि नहीं कर सकती। मैं यह कॉल समाप्त कर रही हूँ।"
                    if language == "hi"
                    else "I can't confirm your opt-out was saved. I'll end this call now."
                )
            return OrchestratorResult(
                response=response,
                intent="not_interested",
                intent_confidence=1.0,
                intent_action="thank_and_end",
                dialogue_state=memory.dialogue_state,
                should_end_call=True,
                notify_slack=False,
                dnc_opt_out=True,
            )

        review = needs_contact_review(user_text)
        if review:
            held = await hold_for_review(phone_number, call_sid, turn_index)
            if language == "hi":
                review_message = (
                    "समीक्षा पूरी होने तक अगली कॉल रोक दी गई है।"
                    if held
                    else "मैं अनुरोध दर्ज होने की पुष्टि नहीं कर सकती।"
                )
            else:
                review_message = (
                    "Future outbound calls are paused for human review."
                    if held
                    else "I can't confirm your preference was saved."
                )
            await MemoryStore.save(memory)
            return OrchestratorResult(
                response=review_message,
                intent="contact_review",
                intent_confidence=0.0,
                intent_action="thank_and_end",
                dialogue_state=memory.dialogue_state,
                should_end_call=True,
                notify_slack=False,
            )
        if mentions_contact_change(user_text):
            # Ambiguous, negated, temporary, or third-party request. Neither a
            # classifier nor a model is authorized to persist or claim a change.
            await MemoryStore.save(memory)
            return OrchestratorResult(
                response=contact_clarification(language),
                intent="clarification",
                intent_confidence=0.0,
                intent_action="continue",
                dialogue_state=memory.dialogue_state,
                should_end_call=False,
                notify_slack=False,
            )

        slot_event = cls._process_loan_and_callback_slots(memory, user_text)
        objection = detect_objection(user_text, language)
        if objection and objection.key not in memory.objections_raised:
            memory.objections_raised.append(objection.key)

        current_ds = DialogueState(memory.dialogue_state)
        pre_guidance = cls._state_guidance(current_ds, language)
        objection_guidance = objection_prompt(objection, language) if objection else ""
        confirm_guidance = ""
        if memory.loan_amount_pending_confirm:
            confirm_guidance = (
                f"CONFIRMATION REQUIRED: Ask the customer to confirm the loan amount: "
                f"'Did you say {memory.loan_amount_pending_confirm}?'"
                if language != "hi"
                else f"CONFIRMATION REQUIRED: ग्राहक से लोन राशि की पुष्टि करें: "
                f"'क्या आपने {memory.loan_amount_pending_confirm} कहा?'"
            )

        augmented_system = cls._build_augmented_system(
            system_prompt=system_prompt,
            memory=memory,
            state_guidance=pre_guidance,
            objection_guidance=objection_guidance,
            confirm_guidance=confirm_guidance,
            language=language,
        )

        if interrupted:
            augmented_system += "\nThe caller interrupted the previous turn."
        # 2. Inference (single combined call or two-call mode)
        if settings.LOW_LATENCY_MODE:
            llm_result = await LLMService.generate_turn_combined(
                conversation_history=conversation_history,
                system_prompt=augmented_system,
                language=language,
                max_tokens=settings.LLM_MAX_RESPONSE_TOKENS,
            )
            llm_ms = int(llm_result["latency_ms"])
            latency.mark_llm(llm_ms)
            intent = str(llm_result["intent"])
            confidence = float(llm_result["intent_confidence"])
            response_text = str(llm_result["response"])
            intent_action = str(
                llm_result.get("intent_action") or INTENT_ACTIONS.get(intent, "continue")
            )
        else:
            intent, confidence = await LLMService.classify_intent_with_confidence(
                user_text, language
            )
            latency.orchestration_ms = int((time.monotonic() - orch_start) * 1000)
            llm_start = time.monotonic()
            llm_result = await LLMService.generate_response(
                messages=conversation_history,
                system_prompt=augmented_system,
                detected_language=language,
                max_tokens=settings.LLM_MAX_RESPONSE_TOKENS,
                skip_intent_classification=True,
            )
            llm_ms = int((time.monotonic() - llm_start) * 1000)
            latency.mark_llm(llm_ms)
            response_text = str(llm_result["response"])
            intent_action = INTENT_ACTIONS.get(intent, "continue")

        # Generative replies can't attest registry writes. The only affirmative
        # registry receipt is the explicit, committed branch above.
        if promises_contact_change(response_text):
            response_text = contact_clarification(language)
            intent, confidence, intent_action = "clarification", 0.0, "continue"

        # 3. Update counters & enforce transition table (never bypass can_transition!)
        angry_turns = int(memory.facts.get("angry_turns", 0))
        if intent == "angry":
            angry_turns += 1
            memory.facts["angry_turns"] = angry_turns

        if intent == "not_interested":
            memory.not_interested_count += 1

        proposed_state = cls._next_state(
            memory=memory,
            intent=intent,
            confidence=confidence,
            objection_key=objection.key if objection else None,
            dnc_requested=dnc_requested,
        )
        cls._apply_transition(memory, proposed_state)

        escalation = EscalationPolicy.evaluate(
            intent=intent,
            confidence=confidence,
            memory_not_interested=memory.not_interested_count,
            memory_angry_turns=angry_turns,
        )
        if escalation.new_state is not None:
            cls._apply_transition(memory, escalation.new_state)

        # Guarantee confirmation question is spoken when loan amount was newly staged
        if slot_event == "staged" and memory.loan_amount_pending_confirm:
            amt = memory.loan_amount_pending_confirm
            if not any(
                marker in response_text.lower()
                for marker in ("did you say", "confirm", "क्या आपने", "पुष्टि")
            ):
                response_text = (
                    f"क्या आपने {amt} कहा? कृपया हाँ या नहीं बोलें।"
                    if language == "hi"
                    else f"Did you say {amt}? Please confirm yes or no."
                )

        lead_score = cls._compute_lead_score(intent, confidence, memory)
        await MemoryStore.save(memory)

        # 4. Execute CRM / Compliance / Callback tool side effects
        # CRM writes are best-effort inside a live turn: a database outage must not stop the
        # caller from hearing the reply. Failures are already logged and counted in tools.py.
        if (intent == "callback" or slot_event == "callback_extracted") and memory.callback_time:
            try:
                await book_callback(
                    lead_id=lead_id,
                    phone=phone_number,
                    slot_iso=memory.callback_time,
                    notes=f"Booked via voice turn (intent={intent})",
                    call_sid=call_sid,
                )
            except CRMUnavailableError:
                log.warning("turn.callback_not_persisted", call_sid=call_sid)

        if (
            slot_event == "confirmed"
            or memory.callback_time
            or intent in ("interested", "high_ticket", "callback", "not_interested", "angry")
        ):
            try:
                await update_crm_outcome(
                    phone=phone_number,
                    call_sid=call_sid,
                    intent=intent,
                    follow_up_action=intent_action,
                    loan_amount=memory.loan_amount if memory.loan_amount_confirmed else None,
                    callback_time=memory.callback_time,
                )
            except CRMUnavailableError:
                log.warning("turn.crm_outcome_not_persisted", call_sid=call_sid)

        if intent_action not in INTENT_ACTIONS.values():
            intent_action = INTENT_ACTIONS.get(intent, "continue")

        should_end = (
            dnc_requested
            or escalation.end_call
            or intent_action in ("end_call_gracefully", "thank_and_end")
        )
        should_transfer = (
            escalation.escalate
            and memory.dialogue_state == DialogueState.ESCALATE.value
            and not dnc_requested
        )

        return OrchestratorResult(
            response=response_text,
            intent=intent,
            intent_confidence=confidence,
            intent_action=intent_action,
            dialogue_state=memory.dialogue_state,
            should_end_call=should_end,
            notify_slack=escalation.notify_slack or intent in ("high_ticket", "interested"),
            objection_key=objection.key if objection else None,
            lead_score=lead_score,
            latency_ms=llm_ms,
            loan_amount=memory.loan_amount,
            loan_amount_pending_confirm=memory.loan_amount_pending_confirm,
            callback_time=memory.callback_time,
            dnc_opt_out=dnc_requested,
            trigger_warm_transfer=should_transfer,
        )

    @classmethod
    def _apply_transition(cls, memory: ConversationMemory, target: DialogueState) -> bool:
        current_ds = DialogueState(memory.dialogue_state)
        if can_transition(current_ds, target):
            memory.dialogue_state = target.value
            return True
        log.debug(
            "state.transition_blocked",
            current=memory.dialogue_state,
            requested=target.value,
        )
        return False

    @classmethod
    def _build_augmented_system(
        cls,
        *,
        system_prompt: str,
        memory: ConversationMemory,
        state_guidance: str,
        objection_guidance: str,
        confirm_guidance: str,
        language: str,
    ) -> str:
        parts = [
            system_prompt,
            "",
            "--- CONVERSATION ORCHESTRATION ---",
            memory.context_block(),
            state_guidance,
        ]
        if objection_guidance:
            parts.append(f"OBJECTION HANDLING: {objection_guidance}")
        if confirm_guidance:
            parts.append(confirm_guidance)
        parts.extend(
            [
                f"Customer language for this turn: {language} (en=English only, hi=Hindi only).",
                "Max 1-2 short sentences (phone call). Never mention language barriers.",
                "If customer interrupted you, acknowledge briefly first.",
            ]
        )
        return "\n".join(parts)

    @classmethod
    def _detect_dnc_opt_out(cls, text: str) -> bool:
        return explicit_call_opt_out(text)

    @classmethod
    def extract_loan_amount(cls, text: str) -> str | None:
        """Extract loan amount while ignoring times (``2 pm``) and durations (``10 minutes``)."""
        cleaned = re.sub(r"^\[Customer interrupted\]\s*", "", text).strip()
        unit_match = _LOAN_UNIT_RE.search(cleaned)
        if unit_match:
            tail = cleaned[unit_match.end() :]
            if not _TIME_DURATION_SUFFIX_RE.match(tail):
                return f"{unit_match.group(1)} {unit_match.group(2).lower()}"

        ctx_match = _LOAN_CONTEXT_RE.search(cleaned)
        if ctx_match:
            tail = cleaned[ctx_match.end() :]
            if not _TIME_DURATION_SUFFIX_RE.match(tail):
                return ctx_match.group(1)
        return None

    @classmethod
    def _is_affirmative(cls, text: str) -> bool:
        lower = text.lower()
        return any(re.search(rf"\b{re.escape(w)}\b", lower) for w in _AFFIRM_EN) or any(
            w in text for w in _AFFIRM_HI
        )

    @classmethod
    def _is_negative(cls, text: str) -> bool:
        lower = text.lower()
        return any(re.search(rf"\b{re.escape(w)}\b", lower) for w in _DENY_EN) or any(
            w in text for w in _DENY_HI
        )

    @classmethod
    def _process_loan_and_callback_slots(
        cls,
        memory: ConversationMemory,
        text: str,
    ) -> str | None:
        event: str | None = None
        lower = text.lower()
        extracted_amount = cls.extract_loan_amount(text)
        # The amount the customer was last asked to accept, or has already accepted.
        reference = memory.loan_amount_pending_confirm or (
            memory.loan_amount if memory.loan_amount_confirmed else None
        )

        if extracted_amount and extracted_amount != reference:
            # A new amount is always staged for confirmation. It never confirms the old one.
            memory.loan_amount_pending_confirm = extracted_amount
            event = "staged"
        elif memory.loan_amount_pending_confirm:
            if cls._is_affirmative(text):
                memory.loan_amount = memory.loan_amount_pending_confirm
                memory.loan_amount_confirmed = True
                memory.loan_amount_pending_confirm = None
                event = "confirmed"
            elif cls._is_negative(text):
                memory.loan_amount_pending_confirm = None
                event = "rejected"

        if any(
            k in lower for k in ("call me", "callback", "call back", "tomorrow", "later")
        ) or any(k in text for k in ("बाद में", "कल", "कॉलबैक")):
            time_match = _CALLBACK_TIME_RE.search(text)
            slot_val = time_match.group(0).strip() if time_match else text.strip()[:80]
            memory.callback_time = slot_val
            if event is None:
                event = "callback_extracted"

        return event

    @classmethod
    def _next_state(
        cls,
        memory: ConversationMemory,
        intent: str,
        confidence: float,
        objection_key: str | None,
        *,
        dnc_requested: bool = False,
    ) -> DialogueState:
        if dnc_requested:
            return DialogueState.CLOSE

        current = DialogueState(memory.dialogue_state)
        if current == DialogueState.GREETING:
            return DialogueState.QUALIFY

        if objection_key:
            return DialogueState.HANDLE_OBJECTION
        if intent == "callback":
            return DialogueState.BOOK_CALLBACK
        if intent == "angry":
            return DialogueState.DE_ESCALATE
        if intent == "high_ticket" and confidence >= 0.75:
            return DialogueState.ESCALATE
        if intent in ("not_interested", "spam_invalid"):
            return DialogueState.CLOSE
        if intent == "interested":
            return DialogueState.QUALIFY
        return current

    @classmethod
    def _state_guidance(cls, state: DialogueState, language: str) -> str:
        guides = {
            DialogueState.GREETING: "Warm greeting; confirm identity.",
            DialogueState.QUALIFY: "Ask about loan need, amount, timeline. One question at a time.",
            DialogueState.HANDLE_OBJECTION: (
                "Empathize first; address objection; do not push aggressively."
            ),
            DialogueState.BOOK_CALLBACK: "Confirm date/time; repeat back; thank them.",
            DialogueState.DE_ESCALATE: (
                "Lower pace; apologize for frustration; offer supervisor callback."
            ),
            DialogueState.ESCALATE: "Inform human specialist is being connected now.",
            DialogueState.CLOSE: "Thank them; polite goodbye; no new questions.",
        }
        base = guides.get(state, "")
        if language == "hi":
            return base + " Respond in Hindi (Devanagari) unless customer mixes Hinglish."
        return base + " Respond in clear professional English."

    @classmethod
    def _compute_lead_score(
        cls,
        intent: str,
        confidence: float,
        memory: ConversationMemory,
    ) -> float:
        weights = {
            "high_ticket": 0.95,
            "interested": 0.85,
            "callback": 0.65,
            "confused": 0.45,
            "neutral": 0.35,
            "not_interested": 0.1,
            "angry": 0.15,
            "spam_invalid": 0.0,
        }
        score = weights.get(intent, 0.3) * max(confidence, 0.5)
        if memory.loan_amount_confirmed:
            score = min(1.0, score + 0.15)
        elif memory.loan_amount or memory.loan_amount_pending_confirm:
            score = min(1.0, score + 0.08)
        if memory.callback_time:
            score = min(1.0, score + 0.05)
        return round(score, 3)
