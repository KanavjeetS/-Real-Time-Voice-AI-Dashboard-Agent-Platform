"""Dialogue state machine for loan follow-up voice agents."""

from __future__ import annotations

from enum import StrEnum


class DialogueState(StrEnum):
    """Finite set of conversation states."""

    GREETING = "greeting"
    QUALIFY = "qualify"
    HANDLE_OBJECTION = "handle_objection"
    BOOK_CALLBACK = "book_callback"
    DE_ESCALATE = "de_escalate"
    ESCALATE = "escalate"
    CLOSE = "close"


# Allowed transitions: current -> set of allowed next states
TRANSITIONS: dict[DialogueState, set[DialogueState]] = {
    DialogueState.GREETING: {
        DialogueState.QUALIFY,
        DialogueState.HANDLE_OBJECTION,
        DialogueState.BOOK_CALLBACK,
        DialogueState.DE_ESCALATE,
        DialogueState.ESCALATE,
        DialogueState.CLOSE,
    },
    DialogueState.QUALIFY: {
        DialogueState.QUALIFY,
        DialogueState.HANDLE_OBJECTION,
        DialogueState.BOOK_CALLBACK,
        DialogueState.DE_ESCALATE,
        DialogueState.ESCALATE,
        DialogueState.CLOSE,
    },
    DialogueState.HANDLE_OBJECTION: {
        DialogueState.QUALIFY,
        DialogueState.HANDLE_OBJECTION,
        DialogueState.BOOK_CALLBACK,
        DialogueState.DE_ESCALATE,
        DialogueState.ESCALATE,
        DialogueState.CLOSE,
    },
    DialogueState.BOOK_CALLBACK: {
        DialogueState.BOOK_CALLBACK,
        DialogueState.QUALIFY,
        DialogueState.ESCALATE,
        DialogueState.CLOSE,
    },
    DialogueState.DE_ESCALATE: {
        DialogueState.DE_ESCALATE,
        DialogueState.QUALIFY,
        DialogueState.BOOK_CALLBACK,
        DialogueState.ESCALATE,
        DialogueState.CLOSE,
    },
    DialogueState.ESCALATE: {
        DialogueState.ESCALATE,
        DialogueState.CLOSE,
    },
    DialogueState.CLOSE: {
        DialogueState.CLOSE,
    },
}


def can_transition(from_state: DialogueState, to_state: DialogueState) -> bool:
    """Return True if transitioning from ``from_state`` to ``to_state`` is valid."""
    return to_state in TRANSITIONS.get(from_state, set())
