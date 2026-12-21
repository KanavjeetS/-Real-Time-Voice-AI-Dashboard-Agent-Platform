"""Learned baseline: TF-IDF (character and word n-grams) with logistic regression.

Trained on the dev split only. The configuration is fixed here before test4 is measured,
and it is not tuned on test4. The app does not use this model; it is an evaluation baseline.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import Pipeline, make_pipeline, make_union

ROOT = Path(__file__).resolve().parents[2]
DEV_FILE = ROOT / "evals" / "data" / "intent_dev_template_split.jsonl"

CONFIG = {
    "features": "tfidf char_wb(2,5) + tfidf word(1,2), sublinear_tf",
    "classifier": "logistic regression",
    "C": 1.0,
    "class_weight": "balanced",
    "max_iter": 2000,
    "random_state": 42,
    "training_split": "dev",
}


def build_pipeline() -> Pipeline:
    features = make_union(
        TfidfVectorizer(analyzer="char_wb", ngram_range=(2, 5), sublinear_tf=True),
        TfidfVectorizer(analyzer="word", ngram_range=(1, 2), sublinear_tf=True),
    )
    clf = LogisticRegression(
        C=CONFIG["C"],
        class_weight=CONFIG["class_weight"],
        max_iter=CONFIG["max_iter"],
        random_state=CONFIG["random_state"],
    )
    return make_pipeline(features, clf)


def load_records(path: Path) -> list[dict[str, Any]]:
    lines = path.read_text(encoding="utf-8").splitlines()
    return [json.loads(line) for line in lines if line.strip()]


def train(records: list[dict[str, Any]]) -> Pipeline:
    model = build_pipeline()
    model.fit([r["text"] for r in records], [r["label"] for r in records])
    return model


def make_classifier(model: Pipeline) -> Callable[[str, str], str]:
    """Return a classify(text, language) function, as used by the other baselines."""

    def classify(text: str, language: str) -> str:
        return str(model.predict([text])[0])

    return classify
