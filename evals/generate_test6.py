"""Pre-registered English test set (test6) for the refitted calibration.

Written 2026-11-30 before any refit. Ten items per class, English only.
The refit uses dev out-of-fold predictions plus the labelled test4 and test5 sets. test6 is
not used for fitting, and it is measured once.

Label definitions are the same as test3 to test5:
  - angry:          hostile or abusive about being called, or about the company.
  - callback:       asks to be called later, at another time, or on another day.
  - confused:       does not understand, asks for an explanation or a repeat.
  - spam_invalid:   wrong number or person, scam, fraud, minor, dead line, prank, telemarketing.
  - interested:     wants to proceed with a loan of any size under 10 lakh, or asks for the process.
  - high_ticket:    a loan or facility of 10 lakh or more (1 crore = 100 lakh).
  - not_interested: declines the loan, the offer or the calls.
  - neutral:        greetings, acknowledgements and small talk with no intent.

The set is synthetic. The same author wrote the labels.

Run: python evals/generate_test6.py   (writes evals/data/intent_test6_en.jsonl)
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

OUT = Path(__file__).parent / "data" / "intent_test6_en.jsonl"

ITEMS: list[tuple[str, str]] = [
    # interested
    ("I'd be glad to go ahead with a loan from you", "interested"),
    ("Please open a loan account for me", "interested"),
    ("Let us move forward, I want a personal loan", "interested"),
    ("I'm inclined to accept the loan offer", "interested"),
    ("Could you proceed with the loan for my car", "interested"),
    ("I want to take up the loan, what next", "interested"),
    ("Interested, so what are the next steps", "interested"),
    ("The loan works for us, please continue", "interested"),
    ("I'll sign up for a small loan today", "interested"),
    ("Yes, I'd like to apply for the loan", "interested"),
    # confused
    ("I'm not clear what this promotion involves", "confused"),
    ("Please explain the terms in simple words", "confused"),
    ("I cannot tell what the fine print means", "confused"),
    ("What do you mean by credit score here", "confused"),
    ("Could you clarify the penalty clause", "confused"),
    ("I'm baffled by the numbers you quoted", "confused"),
    ("Say that again, the part about interest", "confused"),
    ("I did not understand the tenure you mentioned", "confused"),
    ("Which lender is this and what product", "confused"),
    ("Can you walk me through the documents needed", "confused"),
    # angry
    ("Stop this nonsense, I'm sick of you people", "angry"),
    ("You're harassing my family with these calls", "angry"),
    ("I'm getting angrier with every call", "angry"),
    ("This is a disgrace, how dare you", "angry"),
    ("Take me off your list right now, you're rude", "angry"),
    ("I am incensed by your constant calls", "angry"),
    ("Your team is unprofessional and I'm furious", "angry"),
    ("Enough, stop bothering me this instant", "angry"),
    ("I'm reporting you for these repeated calls", "angry"),
    ("You people are pests, go away", "angry"),
    # callback
    ("Call me back after the holidays", "callback"),
    ("Could you ring me around noon tomorrow", "callback"),
    ("Let's reconnect on Wednesday please", "callback"),
    ("Contact me again once I'm off duty", "callback"),
    ("Please call after my appointment ends", "callback"),
    ("Give me a call in a couple of hours", "callback"),
    ("Ring me again on the weekend", "callback"),
    ("I'll pick up when you call me later", "callback"),
    ("Can you try again next Friday evening", "callback"),
    ("I'm tied up now, phone me afterwards", "callback"),
    # spam_invalid
    ("This is a scam operation, I know it", "spam_invalid"),
    ("Nobody with my name has a loan here", "spam_invalid"),
    ("You dialled a number that's not in service", "spam_invalid"),
    ("I'm a child and I can't sign any loan", "spam_invalid"),
    ("Who gave you this number, it's wrong", "spam_invalid"),
    ("This is an automated scam recording", "spam_invalid"),
    ("I haven't got any account with your bank", "spam_invalid"),
    ("You are impersonating a lender, that's fraud", "spam_invalid"),
    ("Stop calling this disconnected line", "spam_invalid"),
    ("I'm not the target, this is a mistake", "spam_invalid"),
    # high_ticket
    ("We need a facility of forty eight lakh", "high_ticket"),
    ("Kindly arrange a loan of three crore", "high_ticket"),
    ("Our manufacturing unit needs twenty six lakh", "high_ticket"),
    ("I want fifty five lakh for buying land", "high_ticket"),
    ("We are looking for a loan around one crore and a half", "high_ticket"),
    ("Please provide a sixteen lakh loan for the shop", "high_ticket"),
    ("Our group seeks a seventy lakh credit facility", "high_ticket"),
    ("Could you finance twelve lakh for our clinic", "high_ticket"),
    ("We require a twenty crore project loan", "high_ticket"),
    ("Need thirty eight lakh for expanding our fleet", "high_ticket"),
    # not_interested
    ("We are fully funded, no loan needed", "not_interested"),
    ("Count us out, we don't want credit", "not_interested"),
    ("I have no requirement for any borrowing", "not_interested"),
    ("Kindly stop, borrowing is not for us", "not_interested"),
    ("This offer holds no interest for me", "not_interested"),
    ("I'm not in need of any personal finance product", "not_interested"),
    ("Please don't send me any more offers", "not_interested"),
    ("I refuse any loan you propose", "not_interested"),
    ("No, I am not keen on taking a loan", "not_interested"),
    ("Our business doesn't borrow, thanks", "not_interested"),
    # neutral
    ("Good day", "neutral"),
    ("Ahh, I see", "neutral"),
    ("Thanks, that is clear", "neutral"),
    ("Okay, pausing the video now", "neutral"),
    ("Hello, is anyone there", "neutral"),
    ("I'll be right back", "neutral"),
    ("Noted", "neutral"),
    ("That's a noise on my side", "neutral"),
    ("One second, the door is ringing", "neutral"),
    ("I hear you clearly now", "neutral"),
]


def build_records() -> list[dict[str, Any]]:
    return [
        {"id": f"test6_{i:03d}", "text": text, "language": "en", "label": label}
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
