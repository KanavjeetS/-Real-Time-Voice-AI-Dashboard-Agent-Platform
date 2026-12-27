"""Unit tests for state machine, prompt injection, slot confirmation, DNC, and summary check."""

from __future__ import annotations

import pytest

from app.conversation.memory import ConversationMemory, MemoryStore
from app.conversation.orchestrator import ConversationOrchestrator
from app.conversation.states import DialogueState, can_transition
from app.conversation.tools import is_phone_dnc
from app.core.config import settings
from app.observability.latency import TurnLatency
from app.services.llm import LLMService, verify_summary_against_transcript
from app.utils.voice import split_sentences


def test_dialogue_state_transitions() -> None:
    assert can_transition(DialogueState.GREETING, DialogueState.QUALIFY) is True
    assert can_transition(DialogueState.QUALIFY, DialogueState.ESCALATE) is True
    assert can_transition(DialogueState.CLOSE, DialogueState.QUALIFY) is False
    assert can_transition(DialogueState.ESCALATE, DialogueState.QUALIFY) is False


def test_llm_combined_parser_prevents_metadata_leak_and_parses_confidence() -> None:
    parsed = LLMService.parse_combined_response(
        "INTENT: interested\nACTION: continue_and_qualify\n"
        "CONFIDENCE: 0.91\nSAY: How much do you need?"
    )
    assert parsed["intent"] == "interested"
    assert parsed["intent_confidence"] == pytest.approx(0.91)
    assert parsed["response"] == "How much do you need?"

    # Malformed output missing SAY: must never leak INTENT:/ACTION:/CONFIDENCE:
    malformed = (
        "INTENT: angry\nACTION: de_escalate_and_offer_callback\n"
        "CONFIDENCE: 0.88\nI apologize for the issue."
    )
    parsed_bad = LLMService.parse_combined_response(malformed)
    assert "INTENT:" not in parsed_bad["response"]
    assert "ACTION:" not in parsed_bad["response"]
    assert "CONFIDENCE:" not in parsed_bad["response"]
    assert "I apologize for the issue." in parsed_bad["response"]


async def test_low_latency_mode_injects_context_and_respects_transitions(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured_prompts: list[str] = []

    async def _fake_combined(
        conversation_history: list[dict[str, object]],
        system_prompt: str,
        language: str,
        max_tokens: int = 60,
    ) -> dict[str, object]:
        _ = (conversation_history, language, max_tokens)
        captured_prompts.append(system_prompt)
        return {
            "response": "We offer flexible EMI options.",
            "intent": "confused",
            "intent_action": "clarify_and_simplify",
            "intent_confidence": 0.85,
            "latency_ms": 12,
        }

    monkeypatch.setattr(settings, "LOW_LATENCY_MODE", True)
    monkeypatch.setattr(LLMService, "generate_turn_combined", _fake_combined)

    mem = ConversationMemory(call_sid="call-ctx", dialogue_state="qualify", loan_amount="5 lakh")
    await MemoryStore.save(mem)

    res = await ConversationOrchestrator.process_turn(
        call_sid="call-ctx",
        turn_index=1,
        user_text="The rate is high and I cannot afford this EMI.",
        language="en",
        conversation_history=[{"role": "user", "content": "The rate is high"}],
        system_prompt="Base prompt",
        latency=TurnLatency(call_sid="call-ctx", turn_index=1),
    )

    assert captured_prompts
    assert "Loan interest: 5 lakh" in captured_prompts[0]
    assert "OBJECTION HANDLING:" in captured_prompts[0]
    assert res.dialogue_state == DialogueState.HANDLE_OBJECTION.value


def test_loan_amount_extractor_ignores_times_and_durations() -> None:
    assert ConversationOrchestrator.extract_loan_amount("Call me at 2 pm tomorrow") is None
    assert ConversationOrchestrator.extract_loan_amount("Wait 10 minutes please") is None
    assert ConversationOrchestrator.extract_loan_amount("I need a 5 lakh loan") == "5 lakh"
    assert ConversationOrchestrator.extract_loan_amount("Looking for 2.5 crore") == "2.5 crore"


async def test_loan_amount_confirmation_flow() -> None:
    call_sid = "call-confirm-1"
    # Turn 1: user states amount -> staged & asks "Did you say 5 lakh?"
    res1 = await ConversationOrchestrator.process_turn(
        call_sid=call_sid,
        turn_index=0,
        user_text="I want a 5 lakh personal loan.",
        language="en",
        conversation_history=[{"role": "user", "content": "I want a 5 lakh personal loan."}],
        system_prompt="Base prompt",
        latency=TurnLatency(call_sid=call_sid, turn_index=0),
        phone_number="+919000000011",
    )
    assert res1.loan_amount_pending_confirm == "5 lakh"
    assert "did you say 5 lakh" in res1.response.lower()

    # Turn 2: user confirms -> persisted as confirmed loan_amount
    res2 = await ConversationOrchestrator.process_turn(
        call_sid=call_sid,
        turn_index=1,
        user_text="Yes, that is correct.",
        language="en",
        conversation_history=[
            {"role": "user", "content": "I want a 5 lakh personal loan."},
            {"role": "assistant", "content": res1.response},
            {"role": "user", "content": "Yes, that is correct."},
        ],
        system_prompt="Base prompt",
        latency=TurnLatency(call_sid=call_sid, turn_index=1),
        phone_number="+919000000011",
    )
    assert res2.loan_amount == "5 lakh"
    assert res2.loan_amount_pending_confirm is None


async def test_dnc_opt_out_during_call_registers_phone() -> None:
    call_sid = "call-dnc-1"
    phone = "+919000000022"
    res = await ConversationOrchestrator.process_turn(
        call_sid=call_sid,
        turn_index=0,
        user_text="Please stop calling and remove my number.",
        language="en",
        conversation_history=[{"role": "user", "content": "Please stop calling"}],
        system_prompt="Base prompt",
        latency=TurnLatency(call_sid=call_sid, turn_index=0),
        phone_number=phone,
    )
    assert res.dnc_opt_out is True
    assert res.should_end_call is True
    assert await is_phone_dnc(phone) is True


def test_split_sentences_protects_abbreviations_decimals_and_hindi() -> None:
    en = "Dr. Sharma approved Rs. 5.5 lakh loan. Will you confirm tomorrow? Yes!"
    assert split_sentences(en) == [
        "Dr. Sharma approved Rs. 5.5 lakh loan.",
        "Will you confirm tomorrow?",
        "Yes!",
    ]
    hi = "नमस्ते जी। क्या आपको 5 लाख रुपये का लोन चाहिए?"
    assert split_sentences(hi) == [
        "नमस्ते जी।",
        "क्या आपको 5 लाख रुपये का लोन चाहिए?",
    ]


def test_verify_summary_against_transcript_catches_hallucinations() -> None:
    transcript = [
        "USER: I need a 5 lakh home loan.",
        "AGENT: Great, confirmed 5 lakh.",
    ]
    grounded = verify_summary_against_transcript(
        "- Customer requested 5 lakh home loan.",
        transcript,
    )
    assert grounded["verified"] is True
    assert grounded["ungrounded_claims"] == []

    hallucinated = verify_summary_against_transcript(
        "- Customer requested 25 lakh loan at 12% rate.",
        transcript,
    )
    assert hallucinated["verified"] is False
    assert "25 lakh" in hallucinated["ungrounded_claims"]


@pytest.mark.parametrize(
    "phone,durable", [("", False), ("+12025550100", False), ("+12025550100", True)]
)
async def test_opt_out_reports_only_verified_storage(
    monkeypatch: pytest.MonkeyPatch, phone: str, durable: bool
) -> None:
    from unittest.mock import AsyncMock

    from app.conversation import orchestrator

    save = AsyncMock(return_value={"registered": True, "persisted": durable})
    model = AsyncMock(side_effect=AssertionError("explicit opt-out should never reach a model"))
    monkeypatch.setattr(orchestrator, "register_dnc_opt_out", save)
    monkeypatch.setattr(LLMService, "generate_turn_combined", model)
    result = await ConversationOrchestrator.process_turn(
        "CA-test-opt-out",
        0,
        "Please stop calling me",
        "en",
        [],
        "hello",
        TurnLatency(call_sid="CA-test-opt-out", turn_index=0),
        phone_number=phone,
    )
    assert result.dnc_opt_out and result.should_end_call and not result.trigger_warm_transfer
    assert ("added" in result.response) == durable
    assert ("can't confirm" in result.response) != durable
    assert save.await_count == int(bool(phone))
    model.assert_not_awaited()


@pytest.mark.parametrize(
    "request_text", ["Don't stop calling me", "Don't call me before 3 pm", "Call me tomorrow"]
)
def test_temporarily_restricting_calls_is_not_a_permanent_optout(request_text: str) -> None:
    assert not ConversationOrchestrator._detect_dnc_opt_out(request_text)


async def test_model_without_receipt_cannot_announce_saved_suppression(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from unittest.mock import AsyncMock

    monkeypatch.setattr(settings, "LOW_LATENCY_MODE", True)
    monkeypatch.setattr(
        LLMService,
        "generate_turn_combined",
        AsyncMock(
            return_value={
                "response": "I have removed your number from our calling list.",
                "latency_ms": 2,
                "intent": "angry",
                "intent_confidence": 0.97,
            }
        ),
    )
    result = await ConversationOrchestrator.process_turn(
        "CA-no-receipt",
        0,
        "What are your opening hours?",
        "en",
        [],
        "hello",
        TurnLatency(call_sid="CA-no-receipt", turn_index=0),
    )
    assert not result.dnc_opt_out and not result.should_end_call
    assert "haven't changed" in result.response
