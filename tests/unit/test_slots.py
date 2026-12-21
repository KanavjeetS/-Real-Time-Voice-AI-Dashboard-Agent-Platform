"""Loan-amount confirmation flow (G5: slot accuracy).

These tests pin the confirmation behaviour that the report flagged: a customer
must be able to correct a confirmed amount, and an affirmative must never
confirm an amount the customer has just changed.
"""

from __future__ import annotations

from app.conversation.memory import ConversationMemory
from app.conversation.orchestrator import ConversationOrchestrator


def _slots(memory: ConversationMemory, text: str) -> str | None:
    return ConversationOrchestrator._process_loan_and_callback_slots(memory, text)


def test_first_amount_is_staged_until_confirmed() -> None:
    memory = ConversationMemory(call_sid="slot-1", dialogue_state="qualify")

    event = _slots(memory, "I need a 5 lakh loan")

    assert event == "staged"
    assert memory.loan_amount_pending_confirm == "5 lakh"
    assert memory.loan_amount is None
    assert memory.loan_amount_confirmed is False


def test_affirmative_confirms_the_staged_amount() -> None:
    memory = ConversationMemory(
        call_sid="slot-2", dialogue_state="qualify", loan_amount_pending_confirm="5 lakh"
    )

    event = _slots(memory, "Yes, that's right")

    assert event == "confirmed"
    assert memory.loan_amount == "5 lakh"
    assert memory.loan_amount_confirmed is True


def test_correction_after_confirmation_is_staged_for_reconfirmation() -> None:
    # Regression: after confirmation, a customer correction was silently ignored.
    memory = ConversationMemory(
        call_sid="slot-3",
        dialogue_state="qualify",
        loan_amount="5 lakh",
        loan_amount_confirmed=True,
    )

    event = _slots(memory, "No, I actually need 10 lakh")

    assert event == "staged"
    assert memory.loan_amount_pending_confirm == "10 lakh"
    # The confirmed amount stays in force until the customer confirms the new one.
    assert memory.loan_amount == "5 lakh"


def test_affirmative_with_a_new_amount_does_not_confirm_the_old_one() -> None:
    # Regression: "Yes, make it 10 lakh" confirmed the old 5 lakh and dropped 10 lakh.
    memory = ConversationMemory(
        call_sid="slot-4", dialogue_state="qualify", loan_amount_pending_confirm="5 lakh"
    )

    _slots(memory, "Yes, make it 10 lakh")

    assert memory.loan_amount_confirmed is False
    assert memory.loan_amount is None
    assert memory.loan_amount_pending_confirm == "10 lakh"
