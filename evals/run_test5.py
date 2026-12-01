"""Measure the calibration of the learned offline model once on test5 (pre-registered).

Temperature scaling does not change the argmax, so the labels, and macro-F1, are identical
before and after calibration. What changes is the confidence. The run compares the raw model
(temperature 1) with the calibrated model, on expected calibration error (ECE), log-loss,
Brier score, reliability bins, and the precision of the 0.75 escalation gate.
"""

from __future__ import annotations

import copy
import hashlib
import itertools
import json
import random
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "backend"))


from evals.run_intent_eval import macro_f1  # noqa: E402

from app.conversation.escalation import EscalationPolicy  # noqa: E402
from app.services.intent_model import IntentModel  # noqa: E402

MODEL_FILE = ROOT / "backend" / "app" / "services" / "data" / "intent_logreg.json"
TEST = ROOT / "evals" / "data" / "intent_test5_en.jsonl"
RESULTS = ROOT / "evals" / "results"
BINS = 10


def ece(proba: np.ndarray, y: np.ndarray) -> float:
    conf = proba.max(axis=1)
    correct = (proba.argmax(axis=1) == y).astype(float)
    edges = np.linspace(0.0, 1.0, BINS + 1)
    total = 0.0
    for lo, hi in itertools.pairwise(edges):
        in_bin = (conf > lo) & (conf <= hi) if lo > 0 else conf <= hi
        if in_bin.any():
            total += in_bin.mean() * abs(correct[in_bin].mean() - conf[in_bin].mean())
    return float(total)


def log_loss(proba: np.ndarray, y: np.ndarray) -> float:
    return float(-np.mean(np.log(proba[np.arange(len(y)), y] + 1e-12)))


def brier(proba: np.ndarray, y: np.ndarray) -> float:
    onehot = np.zeros_like(proba)
    onehot[np.arange(len(y)), y] = 1.0
    return float(np.mean(np.sum((proba - onehot) ** 2, axis=1)))


def reliability(proba: np.ndarray, y: np.ndarray) -> list[dict[str, Any]]:
    conf = proba.max(axis=1)
    correct = (proba.argmax(axis=1) == y).astype(float)
    edges = np.linspace(0.0, 1.0, BINS + 1)
    rows = []
    for lo, hi in itertools.pairwise(edges):
        in_bin = (conf > lo) & (conf <= hi) if lo > 0 else conf <= hi
        n = int(in_bin.sum())
        rows.append(
            {
                "bin": f"({lo:.1f}, {hi:.1f}]",
                "n": n,
                "mean_confidence": round(float(conf[in_bin].mean()), 4) if n else None,
                "accuracy": round(float(correct[in_bin].mean()), 4) if n else None,
            }
        )
    return rows


def paired_ece_ci(before: np.ndarray, after: np.ndarray, y: np.ndarray) -> dict[str, Any]:
    rng = random.Random(42)
    n = len(y)
    diffs = []
    for _ in range(2000):
        idx = np.array([rng.randrange(n) for _ in range(n)])
        diffs.append(ece(after[idx], y[idx]) - ece(before[idx], y[idx]))
    diffs.sort()
    return {
        "difference_after_minus_before": round(ece(after, y) - ece(before, y), 4),
        "ci_95_lo": round(diffs[50], 4),
        "ci_95_hi": round(diffs[1949], 4),
    }


def main() -> None:
    payload = json.loads(MODEL_FILE.read_text(encoding="utf-8"))
    calibrated = IntentModel(payload)
    raw_payload = copy.deepcopy(payload)
    raw_payload["calibration"]["temperature"] = 1.0
    raw = IntentModel(raw_payload)

    records = [
        json.loads(line) for line in TEST.read_text(encoding="utf-8").splitlines() if line.strip()
    ]
    texts = [r["text"] for r in records]
    classes = calibrated.classes
    index = {c: i for i, c in enumerate(classes)}
    y = np.array([index[r["label"]] for r in records])
    p_cal = np.array([calibrated.predict_proba(t) for t in texts])
    p_raw = np.array([raw.predict_proba(t) for t in texts])
    assert (p_cal.argmax(axis=1) == p_raw.argmax(axis=1)).all(), "calibration changed a label"

    gold = [r["label"] for r in records]
    pred = [classes[i] for i in p_cal.argmax(axis=1)]
    threshold = EscalationPolicy.HIGH_CONFIDENCE
    conf_cal = p_cal.max(axis=1)
    high_pred = np.array([p == "high_ticket" for p in pred])
    gate = conf_cal >= threshold
    high_gate = high_pred & gate
    out = {
        "split": "test5",
        "split_note": "pre-registered 2026-11-30; calibration fitted on dev only; touched once",
        "eval_date": datetime.now(UTC).isoformat(),
        "test_sha256": hashlib.sha256(TEST.read_bytes()).hexdigest(),
        "model_sha256": hashlib.sha256(MODEL_FILE.read_bytes()).hexdigest(),
        "temperature": payload["calibration"]["temperature"],
        "n": len(records),
        "labels_unchanged_by_calibration": True,
        "macro_f1": round(macro_f1(gold, pred, classes), 4),
        "ece": {"raw": round(ece(p_raw, y), 4), "calibrated": round(ece(p_cal, y), 4)},
        "ece_paired": paired_ece_ci(p_raw, p_cal, y),
        "log_loss": {
            "raw": round(log_loss(p_raw, y), 4),
            "calibrated": round(log_loss(p_cal, y), 4),
        },
        "brier": {"raw": round(brier(p_raw, y), 4), "calibrated": round(brier(p_cal, y), 4)},
        "escalation_gate": {
            "threshold": threshold,
            "items_at_or_above_gate": int(gate.sum()),
            "precision_at_gate": round(
                float((y[gate] == np.array([index[g] for g in gold])[gate]).mean()), 4
            )
            if gate.any()
            else None,
            "high_ticket_predicted": int(high_pred.sum()),
            "high_ticket_predicted_at_gate": int(high_gate.sum()),
            "high_ticket_precision_at_gate": round(
                float(np.mean([gold[i] == "high_ticket" for i in np.where(high_gate)[0]])), 4
            )
            if high_gate.any()
            else None,
        },
        "reliability_raw": reliability(p_raw, y),
        "reliability_calibrated": reliability(p_cal, y),
    }
    latest = RESULTS / "intent_eval_test5_latest.json"
    stamp = datetime.now(UTC).strftime("%Y%m%d_%H%M%S")
    for path in (latest, RESULTS / f"intent_eval_test5_{stamp}.json"):
        path.write_text(json.dumps(out, indent=2, ensure_ascii=False), encoding="utf-8")
    print(
        json.dumps(
            {
                k: out[k]
                for k in ("macro_f1", "ece", "ece_paired", "log_loss", "brier", "escalation_gate")
            },
            indent=2,
            ensure_ascii=False,
        )
    )
    print(f"Saved: {latest}")


if __name__ == "__main__":
    main()
