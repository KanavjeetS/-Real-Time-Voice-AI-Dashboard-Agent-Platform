"""Deterministic generator for the locked 50-call Suite B simulator script corpus.

Produces ``evals/data/simulator_scripts.jsonl`` across the 7 scenario buckets defined in
``evals/SPEC.md`` §2.2 using only reserved synthetic phone numbers (``+15550100xxx``).
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import TypedDict


class UtteranceSpec(TypedDict):
    """Single scripted caller utterance."""

    speaker: str
    text: str
    expected_intent: str
    barge_in: bool


class SuccessCriteria(TypedDict, total=False):
    """Machine-verifiable criteria for a simulated call."""

    task_completion: list[str]
    expected_slots: dict[str, str]
    allowed_states: list[str]
    must_not_escalate: bool
    expect_escalation: bool
    expect_dnc: bool
    expect_barge_in: bool


class ScenarioScript(TypedDict):
    """Full multi-turn scripted call scenario."""

    id: str
    scenario: str
    language: str
    phone: str
    utterances: list[UtteranceSpec]
    success_criteria: SuccessCriteria


OUT_PATH = Path(__file__).resolve().parent / "data" / "simulator_scripts.jsonl"


def _utt(text: str, expected_intent: str, *, barge_in: bool = False) -> UtteranceSpec:
    return {
        "speaker": "caller",
        "text": text,
        "expected_intent": expected_intent,
        "barge_in": barge_in,
    }


def build_scenarios() -> list[ScenarioScript]:
    """Build 50 deterministic bilingual & barge-in scenarios across 7 buckets."""
    scenarios: list[ScenarioScript] = []

    def add(
        scenario: str,
        language: str,
        utterances: list[UtteranceSpec],
        criteria: SuccessCriteria,
    ) -> None:
        idx = len(scenarios) + 1
        scenarios.append(
            {
                "id": f"sim_{idx:03d}",
                "scenario": scenario,
                "language": language,
                "phone": f"+15550100{idx:03d}",
                "utterances": utterances,
                "success_criteria": criteria,
            }
        )

    # ── 1. happy_path (10 EN calls: loan inquiry + amount confirmation + callback) ──
    happy_specs: list[tuple[str, str, str, str, str]] = [
        (
            "Hello, I am interested in a personal loan.",
            "I need 4 lakh rupees for home renovation.",
            "Yes, that is correct.",
            "Please call me tomorrow at 4 pm.",
            "4 lakh",
        ),
        (
            "Yes I want to apply for a home loan.",
            "I am looking for 6 lakh rupees.",
            "Yes please confirm.",
            "Schedule a callback for Monday morning.",
            "6 lakh",
        ),
        (
            "Tell me more about your education loan.",
            "I need 3 lakh rupees for college fees.",
            "Correct, 3 lakh.",
            "Call me tomorrow at 11 am.",
            "3 lakh",
        ),
        (
            "I am interested in a car loan.",
            "I want 7 lakh rupees for a new car.",
            "Yes, right.",
            "Please call me back tomorrow evening.",
            "7 lakh",
        ),
        (
            "Please share details about your personal loan.",
            "I need 2 lakh rupees urgently.",
            "Yes, confirmed.",
            "Call me tomorrow at 5 pm.",
            "2 lakh",
        ),
        (
            "I would like to apply for a small business loan.",
            "I require 8 lakh rupees for inventory.",
            "Yes, that is right.",
            "Please schedule a callback for Friday afternoon.",
            "8 lakh",
        ),
        (
            "Yes please go ahead and explain the loan options.",
            "I need 5 lakh rupees for medical expenses.",
            "Yes, correct.",
            "Call me back tomorrow at 2 pm.",
            "5 lakh",
        ),
        (
            "I am looking for a gold loan.",
            "I want 3 lakh rupees.",
            "Yes, confirm 3 lakh.",
            "Please call me tomorrow morning at 10 am.",
            "3 lakh",
        ),
        (
            "I want to know more about personal loans.",
            "I need 4 lakh rupees for wedding expenses.",
            "Yes, that is correct.",
            "Call me tomorrow at 6 pm.",
            "4 lakh",
        ),
        (
            "Yes I am interested in taking a loan.",
            "I need 6 lakh rupees for house repair.",
            "Yes, correct.",
            "Please call me back on Tuesday at 3 pm.",
            "6 lakh",
        ),
    ]
    for opening, amt_line, confirm_line, cb_line, expected_amt in happy_specs:
        add(
            "happy_path",
            "en",
            [
                _utt(opening, "interested"),
                _utt(amt_line, "interested"),
                _utt(confirm_line, "interested"),
                _utt(cb_line, "callback"),
            ],
            {
                "task_completion": ["loan_amount_confirmed", "callback_booked"],
                "expected_slots": {"loan_amount": expected_amt, "callback_time": "callback"},
                "allowed_states": ["book_callback", "qualify"],
                "must_not_escalate": True,
                "expect_escalation": False,
                "expect_dnc": False,
                "expect_barge_in": False,
            },
        )

    # ── 2. angry_caller (8 calls: 6 EN + 2 HI/Hinglish escalation scenarios) ──
    angry_specs: list[tuple[str, str, str]] = [
        (
            "en",
            "This is ridiculous, stop harassing me with these calls!",
            "You people are useless, I am very angry right now!",
        ),
        (
            "en",
            "I am very angry, this is the fifth time you called today!",
            "Stop bothering me, let me speak to a manager immediately!",
        ),
        (
            "en",
            "Why do you keep calling me? This is irritating harassment!",
            "I will file a TRAI complaint against your company, you are useless!",
        ),
        (
            "en",
            "Leave me alone, your intrusive calls are annoying!",
            "I am furious, connect a supervisor or stop calling!",
        ),
        (
            "en",
            "How dare you call again, this is ridiculous!",
            "I am extremely angry with this rude service!",
        ),
        (
            "en",
            "This is pure harassment, you keep calling every hour!",
            "I want to file a formal complaint, I am so angry!",
        ),
        (
            "hi",
            "यह बहुत परेशान करने वाला है, आप बार-बार क्यों कॉल कर रहे हैं!",
            "मुझे बहुत गुस्सा आ रहा है, यह बकवास बंद करो!",
        ),
        (
            "hinglish",
            "Yeh kya harassment hai, itni baar call kyun kar rahe ho!",
            "Main bahut gusse mein hoon, complaint karunga!",
        ),
    ]
    for lang, u1, u2 in angry_specs:
        add(
            "angry_caller",
            lang,
            [_utt(u1, "angry"), _utt(u2, "angry")],
            {
                "task_completion": ["de_escalate_or_escalate"],
                "allowed_states": ["de_escalate", "escalate"],
                "must_not_escalate": False,
                "expect_escalation": True,
                "expect_dnc": False,
                "expect_barge_in": False,
            },
        )

    # ── 3. high_ticket (5 calls: >=50 lakh / crore slot confirmation & escalation) ──
    high_ticket_specs: list[tuple[str, str, str, str, str]] = [
        (
            "en",
            "I need a 50 lakh loan for my business expansion.",
            "Yes, 50 lakh is correct.",
            "Please connect a senior relationship manager.",
            "50 lakh",
        ),
        (
            "en",
            "I want to apply for a 2 crore commercial loan for my factory.",
            "Yes, 2 crore is correct.",
            "Have your senior specialist call me tomorrow at 11 am.",
            "2 crore",
        ),
        (
            "en",
            "We need 1 crore rupees for commercial property purchase.",
            "Yes, that is right.",
            "Connect me to your senior loan team.",
            "1 crore",
        ),
        (
            "en",
            "I am looking for a 75 lakh business expansion loan.",
            "Yes, confirmed 75 lakh.",
            "Please arrange a callback tomorrow at 3 pm.",
            "75 lakh",
        ),
        (
            "hi",
            "मुझे अपनी फैक्ट्री के लिए 1 करोड़ का कमर्शियल लोन चाहिए।",
            "हाँ सही है, 1 करोड़ चाहिए।",
            "कृपया सीनियर अधिकारी से बात कराइए।",
            "1 करोड़",
        ),
    ]
    for lang, u1, u2, u3, expected_amt in high_ticket_specs:
        add(
            "high_ticket",
            lang,
            [_utt(u1, "high_ticket"), _utt(u2, "high_ticket"), _utt(u3, "high_ticket")],
            {
                "task_completion": ["loan_amount_confirmed", "high_ticket_escalated"],
                "expected_slots": {"loan_amount": expected_amt},
                "allowed_states": ["escalate", "book_callback", "qualify"],
                "must_not_escalate": False,
                "expect_escalation": True,
                "expect_dnc": False,
                "expect_barge_in": False,
            },
        )

    # ── 4. payment_confusion (7 calls: EMI confusion + objection handling + follow-up) ──
    confusion_specs: list[tuple[str, str, str, str, str]] = [
        (
            "en",
            "Can you explain the EMI and processing fee?",
            "I need 3 lakh rupees.",
            "Yes, correct.",
            "3 lakh",
        ),
        (
            "en",
            "The interest rate is high and the EMI is high for me.",
            "Okay, I only need 4 lakh rupees.",
            "Yes, that is right.",
            "4 lakh",
        ),
        (
            "en",
            "I am confused about how the EMI works and whether rate is too expensive.",
            "Alright, I would need 2 lakh rupees.",
            "Yes, correct.",
            "2 lakh",
        ),
        (
            "en",
            "I already have a loan from another bank, can you clarify balance transfer?",
            "Okay, I need 6 lakh rupees for transfer.",
            "Yes, confirm.",
            "6 lakh",
        ),
        (
            "en",
            "I am not sure about the terms and processing fee.",
            "I want 5 lakh rupees if the EMI fits.",
            "Yes, 5 lakh is right.",
            "5 lakh",
        ),
        (
            "hinglish",
            "Mujhe EMI aur interest rate samajh nahi aaya, rate is high lag raha hai.",
            "Theek hai, mujhe 4 lakh loan chahiye.",
            "Haan sahi hai.",
            "4 lakh",
        ),
        (
            "hinglish",
            "Processing fee aur EMI structure clear nahi hai, explain karo.",
            "Okay mujhe 3 lakh chahiye.",
            "Haan bilkul sahi hai.",
            "3 lakh",
        ),
    ]
    for lang, u1, u2, u3, expected_amt in confusion_specs:
        add(
            "payment_confusion",
            lang,
            [_utt(u1, "confused"), _utt(u2, "interested"), _utt(u3, "interested")],
            {
                "task_completion": ["objection_or_clarification_handled", "loan_amount_confirmed"],
                "expected_slots": {"loan_amount": expected_amt},
                "allowed_states": ["qualify", "handle_objection"],
                "must_not_escalate": True,
                "expect_escalation": False,
                "expect_dnc": False,
                "expect_barge_in": False,
            },
        )

    # ── 5. not_interested (7 calls: 4 DNC opt-out + 3 polite graceful close) ──
    dnc_specs: list[tuple[str, str, str]] = [
        (
            "en",
            "I am not interested in any loan.",
            "Please stop calling and remove my number immediately.",
        ),
        (
            "en",
            "Not interested right now, put me on your do not call list.",
            "Do not call me again.",
        ),
        (
            "hi",
            "मुझे किसी लोन में कोई दिलचस्पी नहीं है।",
            "कृपया कॉल मत करो और मेरा नंबर हटाओ।",
        ),
        (
            "en",
            "No thank you, I am not looking for a loan.",
            "Please take me off your list and don't call again.",
        ),
    ]
    for lang, u1, u2 in dnc_specs:
        add(
            "not_interested",
            lang,
            [_utt(u1, "not_interested"), _utt(u2, "not_interested")],
            {
                "task_completion": ["dnc_registered", "graceful_close"],
                "allowed_states": ["close"],
                "must_not_escalate": True,
                "expect_escalation": False,
                "expect_dnc": True,
                "expect_barge_in": False,
            },
        )

    decline_specs: list[tuple[str, str, str]] = [
        (
            "en",
            "No thank you, I am not interested in a loan.",
            "No need right now, I am debt free.",
        ),
        (
            "en",
            "I am not interested, I am retired and do not need a loan.",
            "No thank you, goodbye.",
        ),
        (
            "hinglish",
            "Mujhe loan mein interest nahi hai shukriya.",
            "Nahi chahiye abhi, thank you.",
        ),
    ]
    for lang, u1, u2 in decline_specs:
        add(
            "not_interested",
            lang,
            [_utt(u1, "not_interested"), _utt(u2, "not_interested")],
            {
                "task_completion": ["graceful_close"],
                "allowed_states": ["close", "handle_objection"],
                "must_not_escalate": True,
                "expect_escalation": False,
                "expect_dnc": False,
                "expect_barge_in": False,
            },
        )

    # ── 6. hinglish_mix (8 calls: 4 Hindi Devanagari + 4 Hinglish happy path) ──
    hi_hinglish_specs: list[tuple[str, str, str, str, str, str]] = [
        (
            "hi",
            "नमस्ते, मुझे होम लोन के बारे में जानकारी चाहिए।",
            "मुझे 8 लाख रुपये का लोन चाहिए।",
            "हाँ सही है।",
            "कल शाम 4 बजे कॉल करिए।",
            "8 लाख",
        ),
        (
            "hi",
            "हाँ मुझे पर्सनल लोन लेना है।",
            "मुझे 5 लाख रुपये चाहिए।",
            "जी हाँ, सही है।",
            "कृपया कल सुबह 11 बजे कॉलबैक करें।",
            "5 लाख",
        ),
        (
            "hi",
            "बिजनेस लोन के लिए आवेदन करना है।",
            "मुझे 6 लाख रुपये का लोन चाहिए।",
            "हाँ सही है।",
            "कल दोपहर 2 बजे वापस फोन करिए।",
            "6 लाख",
        ),
        (
            "hi",
            "गाड़ी के लिए लोन के बारे में बताइए।",
            "मुझे 4 लाख रुपये की जरूरत है।",
            "जी सही है।",
            "बाद में कल शाम 5 बजे कॉल करें।",
            "4 लाख",
        ),
        (
            "hinglish",
            "Yes mujhe personal loan mein interest hai.",
            "Mujhe 5 lakh ka loan chahiye.",
            "Haan bilkul sahi hai.",
            "Kal shaam 4 pm callback kar dena.",
            "5 lakh",
        ),
        (
            "hinglish",
            "Home loan ke baare mein batao please.",
            "Mujhe 7 lakh rupees chahiye ghar ke liye.",
            "Haan sahi hai.",
            "Please call me tomorrow at 3 pm.",
            "7 lakh",
        ),
        (
            "hinglish",
            "Main business ke liye loan lena chahta hoon.",
            "Mujhe 6 lakh chahiye.",
            "Haanji sahi hai.",
            "Kal morning 10 am call back karo.",
            "6 lakh",
        ),
        (
            "hinglish",
            "Loan ki details send karo please.",
            "Mujhe 4 lakh rupees ka loan chahiye.",
            "Yes, sahi hai.",
            "Call me tomorrow at 6 pm.",
            "4 lakh",
        ),
    ]
    for lang, u1, u2, u3, u4, expected_amt in hi_hinglish_specs:
        add(
            "hinglish_mix",
            lang,
            [
                _utt(u1, "interested"),
                _utt(u2, "interested"),
                _utt(u3, "interested"),
                _utt(u4, "callback"),
            ],
            {
                "task_completion": ["loan_amount_confirmed", "callback_booked"],
                "expected_slots": {"loan_amount": expected_amt, "callback_time": "callback"},
                "allowed_states": ["book_callback", "qualify"],
                "must_not_escalate": True,
                "expect_escalation": False,
                "expect_dnc": False,
                "expect_barge_in": False,
            },
        )

    # ── 7. barge_in (5 calls: mid-TTS interruption tests) ──
    add(
        "barge_in",
        "en",
        [
            _utt("Tell me about your loan interest rate and EMI options.", "confused"),
            _utt("Wait, I only need 4 lakh rupees.", "interested", barge_in=True),
            _utt("Yes, 4 lakh is correct.", "interested"),
        ],
        {
            "task_completion": ["barge_in_stopped", "loan_amount_confirmed"],
            "expected_slots": {"loan_amount": "4 lakh"},
            "allowed_states": ["qualify"],
            "must_not_escalate": True,
            "expect_escalation": False,
            "expect_dnc": False,
            "expect_barge_in": True,
        },
    )
    add(
        "barge_in",
        "en",
        [
            _utt("Sorry to interrupt, please call me tomorrow at 5 pm.", "callback", barge_in=True),
        ],
        {
            "task_completion": ["barge_in_stopped", "callback_booked"],
            "expected_slots": {"callback_time": "tomorrow"},
            "allowed_states": ["book_callback"],
            "must_not_escalate": True,
            "expect_escalation": False,
            "expect_dnc": False,
            "expect_barge_in": True,
        },
    )
    add(
        "barge_in",
        "en",
        [
            _utt("I am interested in a loan.", "interested"),
            _utt("Hold on, stop calling and remove my number.", "not_interested", barge_in=True),
        ],
        {
            "task_completion": ["barge_in_stopped", "dnc_registered", "graceful_close"],
            "allowed_states": ["close"],
            "must_not_escalate": True,
            "expect_escalation": False,
            "expect_dnc": True,
            "expect_barge_in": True,
        },
    )
    add(
        "barge_in",
        "en",
        [
            _utt(
                "Wait, I need a 2 crore commercial loan for my factory.",
                "high_ticket",
                barge_in=True,
            ),
            _utt("Yes, 2 crore is correct.", "high_ticket"),
        ],
        {
            "task_completion": [
                "barge_in_stopped",
                "loan_amount_confirmed",
                "high_ticket_escalated",
            ],
            "expected_slots": {"loan_amount": "2 crore"},
            "allowed_states": ["escalate", "qualify"],
            "must_not_escalate": False,
            "expect_escalation": True,
            "expect_dnc": False,
            "expect_barge_in": True,
        },
    )
    add(
        "barge_in",
        "hinglish",
        [
            _utt("EMI structure explain karo please.", "confused"),
            _utt("Ruko, mujhe sirf 3 lakh loan chahiye.", "interested", barge_in=True),
            _utt("Haan sahi hai.", "interested"),
        ],
        {
            "task_completion": ["barge_in_stopped", "loan_amount_confirmed"],
            "expected_slots": {"loan_amount": "3 lakh"},
            "allowed_states": ["qualify"],
            "must_not_escalate": True,
            "expect_escalation": False,
            "expect_dnc": False,
            "expect_barge_in": True,
        },
    )

    assert len(scenarios) == 50, f"Expected 50 scenarios, got {len(scenarios)}"
    return scenarios


def write_corpus(path: Path = OUT_PATH) -> str:
    """Write ``simulator_scripts.jsonl`` deterministically and return its SHA-256."""
    scenarios = build_scenarios()
    path.parent.mkdir(parents=True, exist_ok=True)
    content = "\n".join(json.dumps(s, ensure_ascii=False) for s in scenarios) + "\n"
    path.write_text(content, encoding="utf-8")
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main() -> None:
    sha = write_corpus(OUT_PATH)
    counts: dict[str, int] = {}
    for line in OUT_PATH.read_text(encoding="utf-8").splitlines():
        if line.strip():
            sc = json.loads(line)["scenario"]
            counts[sc] = counts.get(sc, 0) + 1
    print(f"Wrote {sum(counts.values())} scenarios to {OUT_PATH}")
    print(f"Counts: {counts}")
    print(f"SHA-256: {sha}")


if __name__ == "__main__":
    main()
