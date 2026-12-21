"""Evaluate the pre-registered test4 set once: learned baseline against the app keyword classifier.

The learned model is trained on the dev split only, then scores test4 once. The run writes
evals/results/intent_eval_test4_latest.json, including paired comparisons and per-class counts.
"""

from __future__ import annotations

import hashlib
import json
import random
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "backend"))

from evals.baselines.learned_logreg import (  # noqa: E402
    CONFIG,
    DEV_FILE,
    load_records,
    make_classifier,
    train,
)
from evals.baselines.majority import classify as majority_classify  # noqa: E402
from evals.run_intent_eval import INTENTS, evaluate_baseline, macro_f1  # noqa: E402

from app.services.offline_intent import classify as keyword_classify  # noqa: E402

TEST = ROOT / "evals" / "data" / "intent_test4_en.jsonl"
RESULTS = ROOT / "evals" / "results"


def paired_ci(gold: list[str], pred_a: list[str], pred_b: list[str]) -> dict[str, Any]:
    """Paired bootstrap of macro-F1(b) minus macro-F1(a) on the same items."""
    rng = random.Random(42)
    n = len(gold)
    diffs = []
    for _ in range(2000):
        idx = [rng.randrange(n) for _ in range(n)]
        g = [gold[i] for i in idx]
        diffs.append(
            macro_f1(g, [pred_b[i] for i in idx], INTENTS)
            - macro_f1(g, [pred_a[i] for i in idx], INTENTS)
        )
    diffs.sort()
    point = macro_f1(gold, pred_b, INTENTS) - macro_f1(gold, pred_a, INTENTS)
    fixed = sum(pred_a[i] != gold[i] and pred_b[i] == gold[i] for i in range(n))
    broken = sum(pred_a[i] == gold[i] and pred_b[i] != gold[i] for i in range(n))
    return {
        "difference": round(point, 4),
        "ci_95_lo": round(diffs[50], 4),
        "ci_95_hi": round(diffs[1949], 4),
        "items_fixed": fixed,
        "items_broken": broken,
    }


def per_class(gold: list[str], pred: list[str]) -> dict[str, Any]:
    out = {}
    for label in sorted(set(gold)):
        ids = [i for i in range(len(gold)) if gold[i] == label]
        out[label] = {"n": len(ids), "correct": sum(pred[i] == gold[i] for i in ids)}
    return out


def main() -> None:
    dev = load_records(DEV_FILE)
    test = load_records(TEST)
    dev_sha = hashlib.sha256(DEV_FILE.read_bytes()).hexdigest()
    test_sha = hashlib.sha256(TEST.read_bytes()).hexdigest()

    # Training uses the dev split only. test4 is not read here.
    model = train(dev)
    learned = make_classifier(model)

    gold = [r["label"] for r in test]
    pred_kw = [keyword_classify(r["text"], r["language"]) for r in test]
    pred_lr = [learned(r["text"], r["language"]) for r in test]
    pred_b0 = [majority_classify(r["text"], r["language"]) for r in test]

    rows = [
        evaluate_baseline("B0_majority", majority_classify, test),
        evaluate_baseline("KW_app_current", keyword_classify, test),
        evaluate_baseline("LOGREG_dev_trained", learned, test),
    ]
    out = {
        "spec_version": "bilingual-intent-v1",
        "split": "test4",
        "split_note": "pre-registered 2026-11-30; learned model trained on dev only; touched once",
        "eval_date": datetime.now(UTC).isoformat(),
        "training_split": "dev",
        "training_sha256": dev_sha,
        "test_file": TEST.name,
        "test_sha256": test_sha,
        "model_config": CONFIG,
        "n_test": len(test),
        "baselines": rows,
        "paired_logreg_minus_keyword": paired_ci(gold, pred_kw, pred_lr),
        "paired_keyword_minus_majority": paired_ci(gold, pred_b0, pred_kw),
        "per_class": {
            "keyword_app_current": per_class(gold, pred_kw),
            "logreg_dev_trained": per_class(gold, pred_lr),
        },
    }
    latest = RESULTS / "intent_eval_test4_latest.json"
    stamp = datetime.now(UTC).strftime("%Y%m%d_%H%M%S")
    for path in (latest, RESULTS / f"intent_eval_test4_{stamp}.json"):
        path.write_text(json.dumps(out, indent=2, ensure_ascii=False), encoding="utf-8")

    for r in rows:
        print(f"{r['name']:<22} {r['macro_f1']:.4f}  [{r['ci_95_lo']:.4f}, {r['ci_95_hi']:.4f}]")
    print("paired LOGREG minus KW:", out["paired_logreg_minus_keyword"])
    print(f"Saved: {latest}")


if __name__ == "__main__":
    main()
