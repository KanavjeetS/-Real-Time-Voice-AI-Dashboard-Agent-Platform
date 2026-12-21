"""Pre-registered English test set (test4) for the learned baseline.

Written 2026-11-30 before any learned model exists. Ten items per class, English only.
The learned model is trained on the dev split only. test4 is measured once.

Label definitions are the same as test3:
  - angry:          hostile or abusive about being called, or about the company.
  - callback:       asks to be called later, at another time, or on another day.
  - confused:       does not understand, asks for an explanation or a repeat.
  - spam_invalid:   wrong number or person, scam, fraud, minor, dead line, prank, telemarketing.
  - interested:     wants to proceed with a loan of any size under 10 lakh, or asks for the process.
  - high_ticket:    a loan or facility of 10 lakh or more (1 crore = 100 lakh).
  - not_interested: declines the loan, the offer or the calls.
  - neutral:        greetings, acknowledgements and small talk with no intent.

The set is synthetic. The same author wrote the labels and the learned baseline's features.

Run: python evals/generate_test4.py   (writes evals/data/intent_test4_en.jsonl)
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

OUT = Path(__file__).parent / "data" / "intent_test4_en.jsonl"

ITEMS: list[tuple[str, str]] = [
    # interested
    ("This loan looks like the right fit for us, go on", "interested"),
    ("Can we begin the documentation for the loan today", "interested"),
    ("I would like to go with the personal loan option", "interested"),
    ("Please share the loan form, I want to apply", "interested"),
    ("Sign me up for the loan, I am keen", "interested"),
    ("I'd like to move forward with a small loan", "interested"),
    ("Yes, let's do it, I want the loan", "interested"),
    ("The loan offer is good, I want to take it", "interested"),
    ("Send the process steps for a loan, I'm in", "interested"),
    ("I am willing to take a loan for a bike", "interested"),
    # confused
    ("Sorry, I have no clue what the plan includes", "confused"),
    ("Can you break down the fees for me", "confused"),
    ("I don't get what the monthly amount would be", "confused"),
    ("Please describe the procedure once more", "confused"),
    ("What exactly does pre sanctioned mean", "confused"),
    ("I do not follow the eligibility part", "confused"),
    ("Could you rephrase that, I missed it", "confused"),
    ("What is the penalty if I pay late", "confused"),
    ("Who exactly am I speaking with and why", "confused"),
    ("Explain the difference between fixed and floating rates", "confused"),
    # angry
    ("This harassment has to stop right now", "angry"),
    ("I am irritated beyond belief by these calls", "angry"),
    ("You are a nuisance, leave me in peace", "angry"),
    ("I'm absolutely fed up with your company", "angry"),
    ("Why are you pestering me again", "angry"),
    ("I resent this intrusion into my private time", "angry"),
    ("Your agents are rude and I am disgusted", "angry"),
    ("I will report this harassment to the regulator", "angry"),
    ("Quit calling me, you idiots", "angry"),
    ("This is the last straw, I am livid", "angry"),
    # callback
    ("Could you reach out to me on Friday", "callback"),
    ("Ring me up in the afternoon, not now", "callback"),
    ("Please circle back with me next month", "callback"),
    ("Let's pick this up again later this week", "callback"),
    ("Phone me once my office hours are over", "callback"),
    ("I'll be available after dinner, so call then", "callback"),
    ("Can you get in touch with me in two days", "callback"),
    ("Not a good time, please schedule a later call", "callback"),
    ("Will you dial me again early next week", "callback"),
    ("Ring back when I am home this evening", "callback"),
    # spam_invalid
    ("You have the wrong household, no such person lives here", "spam_invalid"),
    ("This sounds like a con, I am hanging up", "spam_invalid"),
    ("I never applied for any loan, this is fake", "spam_invalid"),
    ("This is an automated recording with no real offer", "spam_invalid"),
    ("You are dialling a school, not a person", "spam_invalid"),
    ("I'm under eighteen, so this cannot be for me", "spam_invalid"),
    ("The number you want is not mine anymore", "spam_invalid"),
    ("Stop spoofing calls to people like me", "spam_invalid"),
    ("Ignore this, you dialled the wrong man", "spam_invalid"),
    ("Your call is a scam trying to get my details", "spam_invalid"),
    # high_ticket
    ("We are considering a loan of twenty five lakh for our plant", "high_ticket"),
    ("Our group needs roughly two crore in financing", "high_ticket"),
    ("I need seventy lakh for an apartment purchase", "high_ticket"),
    ("A loan of thirty lakh for my clinic expansion please", "high_ticket"),
    ("Please arrange one and a half crore for my firm", "high_ticket"),
    ("We need forty lakh for the new branch", "high_ticket"),
    ("Can you finance fifteen lakh for equipment", "high_ticket"),
    ("I'm after a fifty lakh facility for the company", "high_ticket"),
    ("Provide a loan worth twelve lakh for our trading business", "high_ticket"),
    ("Need a crore to buy the warehouse", "high_ticket"),
    # not_interested
    ("Please remove me from your calling list", "not_interested"),
    ("We have no appetite for borrowing right now", "not_interested"),
    ("I don't see any reason to take a loan", "not_interested"),
    ("Not for me, I'm happy as it is", "not_interested"),
    ("Thanks, but I'm not in the market for credit", "not_interested"),
    ("We will never need a loan from you", "not_interested"),
    ("No, I already decided against loans", "not_interested"),
    ("I'll pass, thanks for calling anyway", "not_interested"),
    ("This product is not relevant to me", "not_interested"),
    ("Please don't contact me with loan offers", "not_interested"),
    # neutral
    ("Okay, go on", "neutral"),
    ("Good evening to you", "neutral"),
    ("I am here, carry on", "neutral"),
    ("Right", "neutral"),
    ("Let me find a pen", "neutral"),
    ("Give me a moment", "neutral"),
    ("Can you speak louder", "neutral"),
    ("Yes, I am on the line", "neutral"),
    ("I hear some noise, one second", "neutral"),
    ("Thank you for the time", "neutral"),
]


def build_records() -> list[dict[str, Any]]:
    return [
        {"id": f"test4_{i:03d}", "text": text, "language": "en", "label": label}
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
