"""Pre-registered English test set (test2) for the two known offline defects.

Written 2026-11-30, before any fix. The classifier must not be tuned on these items.
Hindi and Hinglish are not covered by this set.

Label definitions, fixed before the fix:
  - not_interested: a negated interest ("not interested", "no interest in loans").
  - high_ticket:    a loan amount of 10 lakh or more (1 crore = 100 lakh), with a loan word.
  - interested:     a loan amount under 10 lakh, with a loan word, or a general interest.
  - other intents:  ordinary phrasings for each class, written for this set.

The set is synthetic. The same author wrote the labels and the classifier.

Run: python evals/generate_test2.py   (writes evals/data/intent_test2_en.jsonl)
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

OUT = Path(__file__).parent / "data" / "intent_test2_en.jsonl"

ITEMS: list[tuple[str, str]] = [
    # interested (general)
    ("Yes, I am interested in a personal loan", "interested"),
    ("Sounds good, please tell me more about the loan", "interested"),
    ("I would like to apply for a loan", "interested"),
    ("Yes please, go ahead with the loan details", "interested"),
    ("I am open to a home loan, what are the options", "interested"),
    ("I want to take a loan for my car", "interested"),
    ("Okay I am keen on the loan offer", "interested"),
    ("Yes I need a loan for my education", "interested"),
    # interested (boundary: loan amounts under 10 lakh)
    ("I need a loan of 5 lakh", "interested"),
    ("I want an eight lakh personal loan", "interested"),
    ("Looking for a loan of three lakh", "interested"),
    ("I need a loan of 9 lakh", "interested"),
    ("Can you arrange a loan of seven lakh rupees", "interested"),
    # confused
    ("I do not understand what you are offering", "confused"),
    ("Can you explain how this loan works", "confused"),
    ("What exactly is this offer about", "confused"),
    ("Sorry, I did not catch that, please say again", "confused"),
    ("I am confused about the repayment terms", "confused"),
    ("Could you clarify the eligibility", "confused"),
    ("What is the monthly installment going to be", "confused"),
    ("I am not clear what you mean by processing", "confused"),
    # angry
    ("This is harassment, stop it now", "angry"),
    ("I am furious that you keep calling me", "angry"),
    ("You are wasting my time, this is ridiculous", "angry"),
    ("How dare you call me at this hour", "angry"),
    ("This is a terrible service and I am annoyed", "angry"),
    ("Stop bothering me, I am really upset", "angry"),
    ("I will complain to the authorities about this", "angry"),
    ("You people are useless and rude", "angry"),
    # spam_invalid
    ("You called the wrong number", "spam_invalid"),
    ("This is a scam call", "spam_invalid"),
    ("I am not the person you want, wrong contact", "spam_invalid"),
    ("I am a child, I am only twelve", "spam_invalid"),
    ("This is a fake offer, fraud", "spam_invalid"),
    ("I do not have any loan account with you", "spam_invalid"),
    ("This is a robocall, nobody is here", "spam_invalid"),
    ("This is the wrong person, not me", "spam_invalid"),
    # callback
    ("Can you ring me again tomorrow morning", "callback"),
    ("Please call me after lunch", "callback"),
    ("I am busy now, call me later", "callback"),
    ("Let us talk on Monday", "callback"),
    ("Please try again next Thursday", "callback"),
    ("I will be free after seven tonight", "callback"),
    ("Call me back in the evening", "callback"),
    ("Can we speak another day", "callback"),
    # not_interested (general)
    ("No thanks, I do not want a loan", "not_interested"),
    ("I do not need any credit", "not_interested"),
    ("Please do not offer me anything", "not_interested"),
    ("We are fine, no need for loans", "not_interested"),
    ("I have enough money, I am good", "not_interested"),
    ("Don't want this, thanks", "not_interested"),
    ("Stop calling about loans", "not_interested"),
    ("I am not looking for any financing", "not_interested"),
    # not_interested (negated interest: the known defect)
    ("I am not interested, thank you", "not_interested"),
    ("Not interested at all", "not_interested"),
    ("I'm not interested in this offer", "not_interested"),
    ("No I am not interested", "not_interested"),
    ("I have no interest in loans", "not_interested"),
    ("I am not interested in loans right now", "not_interested"),
    ("Honestly I'm not interested", "not_interested"),
    ("That is not something I am interested in", "not_interested"),
    # high_ticket (amounts of 10 lakh or more: the known defect)
    ("I need a loan of 15 lakh for my business", "high_ticket"),
    ("I want to borrow twenty lakh rupees", "high_ticket"),
    ("Can you give me a 25 lakh business loan", "high_ticket"),
    ("I need one crore for my company", "high_ticket"),
    ("We need a loan of forty lakh for expansion", "high_ticket"),
    ("My shop needs funding of twelve lakh", "high_ticket"),
    ("I am looking for a loan of 50 lakh", "high_ticket"),
    ("Approve me for a ten lakh loan", "high_ticket"),
    ("I need a loan of 1.5 crore", "high_ticket"),
    ("I need fifty lakhs for working capital", "high_ticket"),
    # neutral (no intent)
    ("Hello, who is this", "neutral"),
    ("Hmm", "neutral"),
    ("I can hear you fine", "neutral"),
    ("Okay", "neutral"),
    ("Good morning", "neutral"),
    ("Is the line clear", "neutral"),
    ("What time is it", "neutral"),
    ("I am at the office right now", "neutral"),
]


def build_records() -> list[dict[str, Any]]:
    records = []
    for i, (text, label) in enumerate(ITEMS, start=1):
        records.append({"id": f"test2_{i:03d}", "text": text, "language": "en", "label": label})
    return records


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
