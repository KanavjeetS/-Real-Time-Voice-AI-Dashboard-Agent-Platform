"""Measure the refitted calibration once on test6 (pre-registered), against the prior calibration.

Three variants are scored on the same items: the raw model (temperature 1), the prior
calibration (temperature 0.336, fitted on dev out-of-fold), and the refit (temperature in the
artifact, fitted on dev out-of-fold plus test4 and test5). Labels are the same in all three.

Pre-registered decision rule, fixed before this run:
  adopt the refit if ECE(refit) - ECE(prior) <= 0.02 on test6 (a non-inferiority margin).
  Otherwise the artifact reverts to the prior temperature. The result is recorded either way.
"""

from __future__ import annotations

import copy
import hashlib
import json
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "backend"))

from evals.run_intent_eval import macro_f1  # noqa: E402
from evals.run_test5 import brier, ece, log_loss, paired_ece_ci, reliability  # noqa: E402

from app.conversation.escalation import EscalationPolicy  # noqa: E402
from app.services.intent_model import IntentModel  # noqa: E402

MODEL_FILE = ROOT / "backend" / "app" / "services" / "data" / "intent_logreg.json"
TEST = ROOT / "evals" / "data" / "intent_test6_en.jsonl"
RESULTS = ROOT / "evals" / "results"
NON_INFERIORITY_MARGIN = 0.02


def _gate_summary(proba: np.ndarray, y: np.ndarray, classes: list[str]) -> dict[str, Any]:
    conf = proba.max(axis=1)
    pred = proba.argmax(axis=1)
    gate = conf >= EscalationPolicy.HIGH_CONFIDENCE
    high = np.array([classes[p] == "high_ticket" for p in pred])
    high_gate = high & gate
    return {
        "items_at_or_above_gate": int(gate.sum()),
        "precision_at_gate": round(float((pred[gate] == y[gate]).mean()), 4)
        if gate.any()
        else None,
        "high_ticket_predicted": int(high.sum()),
        "high_ticket_predicted_at_gate": int(high_gate.sum()),
        "high_ticket_precision_at_gate": round(
            float((y[high_gate] == classes.index("high_ticket")).mean()), 4
        )
        if high_gate.any()
        else None,
    }


def main() -> None:
    payload = json.loads(MODEL_FILE.read_text(encoding="utf-8"))
    refit_t = float(payload["calibration"]["temperature"])
    prior_t = float(payload["calibration"]["previous_temperature"])
    refit = IntentModel(payload)
    prior_payload = copy.deepcopy(payload)
    prior_payload["calibration"]["temperature"] = prior_t
    prior = IntentModel(prior_payload)
    raw_payload = copy.deepcopy(payload)
    raw_payload["calibration"]["temperature"] = 1.0
    raw = IntentModel(raw_payload)

    records = [
        json.loads(line) for line in TEST.read_text(encoding="utf-8").splitlines() if line.strip()
    ]
    texts = [r["text"] for r in records]
    classes = refit.classes
    index = {c: i for i, c in enumerate(classes)}
    y = np.array([index[r["label"]] for r in records])
    p_refit = np.array([refit.predict_proba(t) for t in texts])
    p_prior = np.array([prior.predict_proba(t) for t in texts])
    p_raw = np.array([raw.predict_proba(t) for t in texts])
    assert (p_refit.argmax(axis=1) == p_prior.argmax(axis=1)).all(), "labels changed"
    assert (p_refit.argmax(axis=1) == p_raw.argmax(axis=1)).all(), "labels changed"

    ece_refit, ece_prior = ece(p_refit, y), ece(p_prior, y)
    difference = round(ece_refit - ece_prior, 4)
    adopt = difference <= NON_INFERIORITY_MARGIN
    out = {
        "split": "test6",
        "split_note": (
            "pre-registered 2026-11-30; refit uses dev out-of-fold, test4 and test5; touched once"
        ),
        "eval_date": datetime.now(UTC).isoformat(),
        "test_sha256": hashlib.sha256(TEST.read_bytes()).hexdigest(),
        "model_sha256": hashlib.sha256(MODEL_FILE.read_bytes()).hexdigest(),
        "temperatures": {"raw": 1.0, "prior": prior_t, "refit": refit_t},
        "n": len(records),
        "labels_unchanged": True,
        "macro_f1": round(
            macro_f1(
                [r["label"] for r in records], [classes[i] for i in p_refit.argmax(axis=1)], classes
            ),
            4,
        ),
        "ece": {
            "raw": round(ece(p_raw, y), 4),
            "prior": round(ece_prior, 4),
            "refit": round(ece_refit, 4),
        },
        "ece_paired_refit_minus_prior": paired_ece_ci(p_prior, p_refit, y),
        "log_loss": {
            "raw": round(log_loss(p_raw, y), 4),
            "prior": round(log_loss(p_prior, y), 4),
            "refit": round(log_loss(p_refit, y), 4),
        },
        "brier": {
            "raw": round(brier(p_raw, y), 4),
            "prior": round(brier(p_prior, y), 4),
            "refit": round(brier(p_refit, y), 4),
        },
        "escalation_gate": {
            "prior": _gate_summary(p_prior, y, classes),
            "refit": _gate_summary(p_refit, y, classes),
        },
        "reliability_refit": reliability(p_refit, y),
        "decision_rule": f"adopt refit if ECE(refit) - ECE(prior) <= {NON_INFERIORITY_MARGIN}",
        "decision": "adopt refit" if adopt else "revert to prior temperature",
    }
    latest = RESULTS / "intent_eval_test6_latest.json"
    stamp = datetime.now(UTC).strftime("%Y%m%d_%H%M%S")
    for path in (latest, RESULTS / f"intent_eval_test6_{stamp}.json"):
        path.write_text(json.dumps(out, indent=2, ensure_ascii=False), encoding="utf-8")
    print(
        json.dumps(
            {
                k: out[k]
                for k in (
                    "temperatures",
                    "macro_f1",
                    "ece",
                    "ece_paired_refit_minus_prior",
                    "escalation_gate",
                    "decision",
                )
            },
            indent=2,
            ensure_ascii=False,
        )
    )
    print(f"Saved: {latest}")


if __name__ == "__main__":
    main()
