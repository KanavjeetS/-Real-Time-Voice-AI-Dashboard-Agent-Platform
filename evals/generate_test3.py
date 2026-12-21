"""Pre-registered English test set (test3): angry, callback, confused, spam, and the other classes.

Written 2026-11-30, before any analysis of this round's dev errors.
Ten items per class, English only.
Labels are fixed here. A classifier change is measured on this set once, as a paired comparison.

Label definitions:
  - angry:          hostile or abusive about being called, or about the company.
  - callback:       asks to be called later, at another time, or on another day.
  - confused:       does not understand, asks for an explanation or a repeat.
  - spam_invalid:   wrong number or person, scam, fraud, minor, dead line, prank, telemarketing.
  - interested:     wants to proceed with a loan of any size under 10 lakh, or asks for the process.
  - high_ticket:    a loan or facility of 10 lakh or more (1 crore = 100 lakh).
  - not_interested: declines the loan, the offer or the calls.
  - neutral:        greetings, acknowledgements and small talk with no intent.

The set is synthetic. The same author wrote the labels and the classifier.

Run: python evals/generate_test3.py   (writes evals/data/intent_test3_en.jsonl)
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

OUT = Path(__file__).parent / "data" / "intent_test3_en.jsonl"

ITEMS: list[tuple[str, str]] = [
    # angry
    ("I am sick of these calls every single day", "angry"),
    ("Stop harassing me with your offers", "angry"),
    ("This is outrageous, I am very angry right now", "angry"),
    ("You people have no manners at all", "angry"),
    ("I am going to lodge a formal complaint today", "angry"),
    ("Don't ever call this number again, it's disgusting", "angry"),
    ("I'm furious, why are you disturbing me", "angry"),
    ("This is unacceptable behaviour from your company", "angry"),
    ("You are incompetent, get off my line", "angry"),
    ("I have had enough of your nonsense", "angry"),
    # callback
    ("Please ring back once the kids are asleep", "callback"),
    ("Can you contact me again after my shift ends", "callback"),
    ("Call me next Tuesday around noon", "callback"),
    ("I cannot talk now, try me in an hour", "callback"),
    ("Let us continue this conversation tomorrow", "callback"),
    ("Please give me a call back at a later time", "callback"),
    ("Can you phone again this weekend", "callback"),
    ("Give me some time and ring me after eight", "callback"),
    ("I'm in a meeting, call back afterwards", "callback"),
    ("Try me later today, I am driving", "callback"),
    # confused
    ("I did not follow what you just said", "confused"),
    ("Can you walk me through the process again", "confused"),
    ("I'm not sure I understand the offer", "confused"),
    ("Could you spell out the terms for me", "confused"),
    ("What do you mean by pre approved", "confused"),
    ("I'm lost, what is this call about", "confused"),
    ("Please explain what the charges are", "confused"),
    ("Can you tell me again what the rate is", "confused"),
    ("This is confusing, please simplify it", "confused"),
    ("What is the difference between these two plans", "confused"),
    # spam_invalid
    ("Wrong number, nobody here by that name", "spam_invalid"),
    ("I think this call is a scam", "spam_invalid"),
    ("This is a fraud attempt, I will not respond", "spam_invalid"),
    ("I am a minor, I cannot take a loan", "spam_invalid"),
    ("You have called a dead number", "spam_invalid"),
    ("This is a prank call, go away", "spam_invalid"),
    ("Nobody by this name lives here", "spam_invalid"),
    ("I received this call by mistake, wrong contact", "spam_invalid"),
    ("This is a telemarketing spam call", "spam_invalid"),
    ("You are calling a company number, not a person", "spam_invalid"),
    # interested
    ("I think a loan could really help us, tell me more", "interested"),
    ("Please send me the application for the personal loan", "interested"),
    ("I am ready to proceed with the loan process", "interested"),
    ("Count me in for the loan, I am interested", "interested"),
    ("I am thinking about a loan and would like details", "interested"),
    ("Let's go ahead and start the loan paperwork", "interested"),
    ("Yes, the loan offer sounds attractive to me", "interested"),
    ("I want to proceed with the car loan", "interested"),
    ("Interested in the business loan, please continue", "interested"),
    ("I need some money for a wedding, a loan would work", "interested"),
    # high_ticket
    ("We want a loan of thirty five lakh for the factory", "high_ticket"),
    ("Need one and a half crore for the new project", "high_ticket"),
    ("I want to borrow eighty lakhs for property", "high_ticket"),
    ("Looking for a sixty lakh loan against my building", "high_ticket"),
    ("Our company requires twenty lakhs in working capital", "high_ticket"),
    ("Please sanction a loan of seventy five lakh", "high_ticket"),
    ("I need a crore rupees for infrastructure", "high_ticket"),
    ("Give us a fifteen lakh credit line for the store", "high_ticket"),
    ("We are planning a loan of forty five lakh", "high_ticket"),
    ("A ten crore facility would suit our group", "high_ticket"),
    # not_interested
    ("Nothing from your side interests me, thanks", "not_interested"),
    ("We are not planning to borrow anything", "not_interested"),
    ("Please take my name off the list, I refuse", "not_interested"),
    ("I have zero interest in any loan", "not_interested"),
    ("Our business does not require financing", "not_interested"),
    ("Thanks but I'm going to pass on this", "not_interested"),
    ("No thank you, we have other arrangements", "not_interested"),
    ("I don't have any plans for borrowing", "not_interested"),
    ("Kindly stop, I am not taking any loans", "not_interested"),
    ("No, not at all interested in your products", "not_interested"),
    # neutral
    ("Hi, may I know your name", "neutral"),
    ("Is my voice coming through clearly", "neutral"),
    ("Sure", "neutral"),
    ("Mm-hmm", "neutral"),
    ("Please hold on a second", "neutral"),
    ("Good afternoon", "neutral"),
    ("Is this a recording", "neutral"),
    ("Hello hello", "neutral"),
    ("I'm sitting in a train", "neutral"),
    ("Let me check my phone", "neutral"),
]


def build_records() -> list[dict[str, Any]]:
    return [
        {"id": f"test3_{i:03d}", "text": text, "language": "en", "label": label}
        for i, (text, label) in enumerate(ITEMS, start=1)
    ]


def main() -> None:
    records = build_records()
    OUT.parent.mkdir(parents=True, exist_ok=True)
    with open(OUT, "w", encoding="utf-8") as f:
        for rec in records:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    sha = hashlib.sha256(OUT.read_bytes()).hexdigest()
    counts: dict[str, int] = {}
    for rec in records:
        counts[rec["label"]] = counts.get(rec["label"], 0) + 1
    print(f"Wrote {len(records)} items to {OUT}")
    print(f"SHA-256: {sha}")
    print(f"Label counts: {dict(sorted(counts.items()))}")


if __name__ == "__main__":
    main()
