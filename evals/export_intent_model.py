"""Export the dev-trained learned baseline to a JSON artifact for the app's offline path.

Run by hand to regenerate backend/app/services/data/intent_logreg.json. The app loads the JSON
and runs the same arithmetic in numpy, so it needs no pickle and no scikit-learn at runtime.
evals/tests/test_intent_model.py checks the port against the scikit-learn model.
"""

from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "evals" / "baselines"))

import learned_logreg as ll  # noqa: E402
import sklearn  # noqa: E402

OUT = ROOT / "backend" / "app" / "services" / "data" / "intent_logreg.json"


def _vectorizer_payload(vec) -> dict:
    return {
        "analyzer": vec.analyzer,
        "ngram_range": list(vec.ngram_range),
        "vocabulary": {term: int(idx) for term, idx in vec.vocabulary_.items()},
        "idf": [float(x) for x in vec.idf_],
    }


def export() -> dict:
    records = ll.load_records(ll.DEV_FILE)
    model = ll.train(records)
    union = model.named_steps["featureunion"]
    lr = model.named_steps["logisticregression"]
    parts = [t for _, t in union.transformer_list]
    assert [p.analyzer for p in parts] == ["char_wb", "word"], "unexpected feature layout"
    assert all(p.sublinear_tf and p.norm == "l2" and p.smooth_idf for p in parts)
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
        "classes": [str(c) for c in lr.classes_],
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
