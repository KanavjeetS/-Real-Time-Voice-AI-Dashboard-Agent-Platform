"""Pre-registered English test set (test5) for calibrating the learned offline model.

Written 2026-11-30 before any calibration is fitted. Ten items per class, English only.
Calibration is fitted on dev only (out-of-fold). test5 is measured once.

Label definitions are the same as test3 and test4:
  - angry:          hostile or abusive about being called, or about the company.
  - callback:       asks to be called later, at another time, or on another day.
  - confused:       does not understand, asks for an explanation or a repeat.
  - spam_invalid:   wrong number or person, scam, fraud, minor, dead line, prank, telemarketing.
  - interested:     wants to proceed with a loan of any size under 10 lakh, or asks for the process.
  - high_ticket:    a loan or facility of 10 lakh or more (1 crore = 100 lakh).
  - not_interested: declines the loan, the offer or the calls.
  - neutral:        greetings, acknowledgements and small talk with no intent.

The set is synthetic. The same author wrote the labels.

Run: python evals/generate_test5.py   (writes evals/data/intent_test5_en.jsonl)
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

OUT = Path(__file__).parent / "data" / "intent_test5_en.jsonl"

ITEMS: list[tuple[str, str]] = [
    # interested
    ("Okay, that deal seems good, I'd like the loan", "interested"),
    ("I could take a loan, what do I need to submit", "interested"),
    ("Let's get the loan started, I am interested", "interested"),
    ("Please register me for the personal loan scheme", "interested"),
    ("I'm willing to hear the offer for a loan", "interested"),
    ("Go ahead and set up the loan for me", "interested"),
    ("I might go for the loan, tell me the steps", "interested"),
    ("I am keen on a small loan for my shop", "interested"),
    ("Yes, please process the loan application", "interested"),
    ("The loan sounds useful, I'll take it", "interested"),
    # confused
    ("I can't make sense of the charges you mentioned", "confused"),
    ("Run that by me again, I did not get it", "confused"),
    ("Which plan are you actually talking about", "confused"),
    ("What do the letters in this offer stand for", "confused"),
    ("Can you simplify the repayment schedule", "confused"),
    ("I don't understand the word collateral", "confused"),
    ("How is the interest calculated, I'm lost", "confused"),
    ("Please tell me what this offer really means", "confused"),
    ("Could you go slower, I'm not following", "confused"),
    ("What is the meaning of the processing charge", "confused"),
    # angry
    ("Why on earth do you keep disturbing me", "angry"),
    ("I'm tired of these pointless calls from you", "angry"),
    ("Your company is a menace, stop this now", "angry"),
    ("I'm seriously annoyed, leave me alone", "angry"),
    ("This is an outrage, I won't tolerate it", "angry"),
    ("You're making me very upset with these calls", "angry"),
    ("I've complained before and you still call", "angry"),
    ("This kind of pestering is completely unacceptable", "angry"),
    ("How dare you keep ringing my phone", "angry"),
    ("You are a bunch of frauds, stop calling", "angry"),
    # callback
    ("Could we speak again on Thursday afternoon", "callback"),
    ("I'll be free next Monday, ring then", "callback"),
    ("Please call me once I'm back from travel", "callback"),
    ("Give me a ring after the weekend", "callback"),
    ("Can you call me back at seven", "callback"),
    ("Let's talk again when the children are at school", "callback"),
    ("Please reach me later, I'm occupied now", "callback"),
    ("Try again in the evening, I'm cooking", "callback"),
    ("I'd prefer a call tomorrow afternoon", "callback"),
    ("Please ring me back when I finish work", "callback"),
    # spam_invalid
    ("I'm not the account holder, stop calling this number", "spam_invalid"),
    ("There's no loan in my name, this is a hoax", "spam_invalid"),
    ("This line belongs to a different family", "spam_invalid"),
    ("You're a robot, I'm not talking to a recording", "spam_invalid"),
    ("I'm a student under sixteen, I can't borrow", "spam_invalid"),
    ("You got the wrong phone number, sorry", "spam_invalid"),
    ("This is a phishing attempt for my details", "spam_invalid"),
    ("Fake call, I know your type", "spam_invalid"),
    ("Your sales script is a con, goodbye", "spam_invalid"),
    ("You're dialing someone who has moved away", "spam_invalid"),
    # high_ticket
    ("We need a financing package of twenty eight lakh", "high_ticket"),
    ("Please lend us one crore for the expansion", "high_ticket"),
    ("I'm seeking a loan of fifty two lakh for my hotel", "high_ticket"),
    ("A facility worth eighteen lakh for our bakery", "high_ticket"),
    ("We intend to borrow sixty eight lakh for machinery", "high_ticket"),
    ("Can you fund a crore and a half for the project", "high_ticket"),
    ("A loan of forty two lakh for our hospital wing", "high_ticket"),
    ("Organise thirty lakh for our software startup", "high_ticket"),
    ("We would like eleven lakh for renovations", "high_ticket"),
    ("Our firm needs a crore and ten lakh facility", "high_ticket"),
    # not_interested
    ("I'm already set with my finances, thanks", "not_interested"),
    ("No interest at all in borrowing money", "not_interested"),
    ("I would decline any loan offer you make", "not_interested"),
    ("Our family is not seeking credit at the moment", "not_interested"),
    ("Please skip me, I have no loan requirements", "not_interested"),
    ("Nothing you offer interests us, goodbye", "not_interested"),
    ("I've decided not to take on any debt", "not_interested"),
    ("Not something I want, please move on", "not_interested"),
    ("Please exclude me from your marketing list", "not_interested"),
    ("Loans aren't for me, thank you", "not_interested"),
    # neutral
    ("Just a second while I look", "neutral"),
    ("Alright", "neutral"),
    ("Hi there", "neutral"),
    ("Is that right", "neutral"),
    ("Okay then", "neutral"),
    ("I can see your message", "neutral"),
    ("Mhm, I'm listening", "neutral"),
    ("Good to know", "neutral"),
    ("Uh huh", "neutral"),
    ("Hold on while I grab my glasses", "neutral"),
]


def build_records() -> list[dict[str, Any]]:
    return [
        {"id": f"test5_{i:03d}", "text": text, "language": "en", "label": label}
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
