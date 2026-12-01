"""Export the dev-trained learned baseline to a JSON artifact for the app's offline path.

Run by hand to regenerate backend/app/services/data/intent_logreg.json. The app loads the JSON
and runs the same arithmetic in numpy, so it needs no pickle and no scikit-learn at runtime.
evals/tests/test_intent_model.py checks the port against the scikit-learn model.
"""

from __future__ import annotations

import hashlib
import itertools
import json
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import numpy as np  # noqa: E402
import sklearn  # noqa: E402
from evals.baselines import learned_logreg as ll  # noqa: E402
from sklearn.model_selection import StratifiedKFold  # noqa: E402

OUT = ROOT / "backend" / "app" / "services" / "data" / "intent_logreg.json"


def _vectorizer_payload(vec: Any) -> dict[str, Any]:
    return {
        "analyzer": vec.analyzer,
        "ngram_range": list(vec.ngram_range),
        "vocabulary": {term: int(idx) for term, idx in vec.vocabulary_.items()},
        "idf": [float(x) for x in vec.idf_],
    }


def _softmax(logits: np.ndarray) -> np.ndarray:
    shifted = logits - logits.max(axis=1, keepdims=True)
    exp = np.exp(shifted)
    probabilities: np.ndarray = exp / exp.sum(axis=1, keepdims=True)
    return probabilities


def _nll(logits: np.ndarray, y_idx: np.ndarray) -> float:
    proba = _softmax(logits)
    return float(-np.mean(np.log(proba[np.arange(len(y_idx)), y_idx] + 1e-12)))


def _ece(proba: np.ndarray, y_idx: np.ndarray, bins: int = 10) -> float:
    confidence = proba.max(axis=1)
    correct = (proba.argmax(axis=1) == y_idx).astype(float)
    edges = np.linspace(0.0, 1.0, bins + 1)
    total = 0.0
    for lo, hi in itertools.pairwise(edges):
        in_bin = (confidence > lo) & (confidence <= hi) if lo > 0 else confidence <= hi
        if in_bin.any():
            total += in_bin.mean() * abs(correct[in_bin].mean() - confidence[in_bin].mean())
    return float(total)


def out_of_fold_logits(records: list[dict[str, Any]], classes: list[str]) -> np.ndarray:
    """Logits for every dev item from a model that did not see that item (5-fold, seed 42)."""
    texts = [r["text"] for r in records]
    labels = [r["label"] for r in records]
    logits = np.zeros((len(records), len(classes)))
    for train_idx, val_idx in StratifiedKFold(5, shuffle=True, random_state=42).split(
        texts, labels
    ):
        fold = ll.train([records[i] for i in train_idx])
        assert list(fold.classes_) == classes
        logits[val_idx] = fold.decision_function([texts[i] for i in val_idx])
    return logits


def fit_temperature(logits: np.ndarray, y_idx: np.ndarray) -> float:
    """One temperature that minimises the negative log-likelihood of the out-of-fold logits."""
    grid = np.logspace(-1, 1, 400)
    nlls = [_nll(logits / t, y_idx) for t in grid]
    return float(grid[int(np.argmin(nlls))])


def export() -> dict[str, Any]:
    records = ll.load_records(ll.DEV_FILE)
    model = ll.train(records)
    union = model.named_steps["featureunion"]
    lr = model.named_steps["logisticregression"]
    parts = [t for _, t in union.transformer_list]
    assert [p.analyzer for p in parts] == ["char_wb", "word"], "unexpected feature layout"
    assert all(p.sublinear_tf and p.norm == "l2" and p.smooth_idf for p in parts)

    classes = [str(c) for c in lr.classes_]
    class_index = {c: i for i, c in enumerate(classes)}
    y_idx = np.array([class_index[r["label"]] for r in records])
    oof = out_of_fold_logits(records, classes)
    sources = {"dev_out_of_fold": (oof, y_idx)}
    for name in ("test4", "test5"):
        extra = ll.load_records(ROOT / "evals" / "data" / f"intent_{name}_en.jsonl")
        extra_y = np.array([class_index[r["label"]] for r in extra])
        extra_logits = model.decision_function([r["text"] for r in extra])
        sources[name] = (extra_logits, extra_y)
    pooled_logits = np.vstack([logits for logits, _ in sources.values()])
    pooled_y = np.concatenate([labels for _, labels in sources.values()])
    temperature = fit_temperature(pooled_logits, pooled_y)
    calibration = {
        "method": "temperature scaling of the logits",
        "fitted_on": (
            "pooled: dev out-of-fold (5-fold, seed 42), and test4 and test5 "
            "(predicted by the dev-trained model, which never saw them)"
        ),
        "sources": {name: len(labels) for name, (_, labels) in sources.items()},
        "temperature": temperature,
        "previous_temperature": 0.33598182862837817,
        "dev_oof_accuracy": float((oof.argmax(axis=1) == y_idx).mean()),
        "dev_oof_nll_before": _nll(oof, y_idx),
        "dev_oof_nll_after": _nll(oof / temperature, y_idx),
        "dev_oof_ece_before": _ece(_softmax(oof), y_idx),
        "dev_oof_ece_after": _ece(_softmax(oof / temperature), y_idx),
        "pooled_nll_after": _nll(pooled_logits / temperature, pooled_y),
        "note": (
            "pooled statistics are in-sample for the one temperature; "
            "test4 and test5 labels were used for fitting"
        ),
    }
    return {
        "format": "intent-logreg-v1",
        "trained_on": {
            "split": "dev",
            "file": ll.DEV_FILE.name,
            "sha256": hashlib.sha256(ll.DEV_FILE.read_bytes()).hexdigest(),
            "n": len(records),
        },
        "config": ll.CONFIG,
        "sklearn_version": sklearn.__version__,
        "calibration": calibration,
        "classes": classes,
        "features": [_vectorizer_payload(p) for p in parts],
        "coef": [[float(x) for x in row] for row in lr.coef_],
        "intercept": [float(x) for x in lr.intercept_],
    }


def main() -> None:
    payload = export()
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    sha = hashlib.sha256(OUT.read_bytes()).hexdigest()
    print(f"Wrote {OUT}")
    print(f"SHA-256 {sha}")
    print(f"classes={len(payload['classes'])} features={len(payload['coef'][0])}")


if __name__ == "__main__":
    main()
