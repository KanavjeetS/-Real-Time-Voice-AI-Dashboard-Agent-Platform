"""Evaluate the pre-registered test3 set once: before classifier (v2) vs the tuned classifier.

Run once per reported result. Writes evals/results/intent_eval_test3_latest.json.
The set is defined in evals/generate_test3.py and was frozen before the fix.
"""

from __future__ import annotations

import hashlib
import json
import sys
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "backend"))

from evals.baselines.majority import classify as majority_classify  # noqa: E402
from evals.baselines.offline_intent_v2 import classify as v2_classify  # noqa: E402
from evals.run_intent_eval import evaluate_baseline, load_dataset  # noqa: E402

from app.services.offline_intent import classify as fixed_classify  # noqa: E402

DATA = ROOT / "evals" / "data" / "intent_test3_en.jsonl"
RESULTS = ROOT / "evals" / "results"


def main() -> None:
    records = load_dataset(DATA)
    sha = hashlib.sha256(DATA.read_bytes()).hexdigest()
    print(f"test3: {len(records)} items, SHA-256 {sha[:16]}...")
    rows = [
        evaluate_baseline("B0_majority", majority_classify, records),
        evaluate_baseline("V2_keyword_before", v2_classify, records),
        evaluate_baseline("TUNED_keyword", fixed_classify, records),
    ]
    out = {
        "spec_version": "bilingual-intent-v1",
        "split": "test3",
        "split_note": "pre-registered 2026-11-30; angry, callback, confused, spam; touched once",
        "eval_date": datetime.now(UTC).isoformat(),
        "dataset_file": DATA.name,
        "dataset_sha256": sha,
        "n_total": len(records),
        "baselines": rows,
    }
    latest = RESULTS / "intent_eval_test3_latest.json"
    stamp = datetime.now(UTC).strftime("%Y%m%d_%H%M%S")
    for path in (latest, RESULTS / f"intent_eval_test3_{stamp}.json"):
        path.write_text(json.dumps(out, indent=2, ensure_ascii=False), encoding="utf-8")
    for r in rows:
        print(f"{r['name']:<22} {r['macro_f1']:.4f}  [{r['ci_95_lo']:.4f}, {r['ci_95_hi']:.4f}]")
    print(f"Saved: {latest}")


if __name__ == "__main__":
    main()
