"""Bookkeeping tests; no model or recording in CI."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from evals.human_speech import benchmark


def test_unicode_metric_preserves_devanagari_marks() -> None:
    assert benchmark.words("  हा\u0901। Hello, WORLD! ") == ["हाँ", "hello", "world"]
    assert benchmark.words("YES—no") == ["yes", "no"]


@pytest.mark.parametrize(
    ("ref", "hyp", "expect"),
    [
        ([], [], (0, 0, 0)),
        (["a"], [], (0, 1, 0)),
        ([], ["x", "y"], (0, 0, 2)),
        (["a", "b", "c"], ["a", "x", "c"], (1, 0, 0)),
        (["a", "b", "c"], ["b", "c", "d"], (0, 1, 1)),
    ],
)
def test_word_alignment(ref: list[str], hyp: list[str], expect: tuple[int, int, int]) -> None:
    assert benchmark.edits(ref, hyp) == expect


def test_frozen_selection_is_order_independent_and_label_blind() -> None:
    rows = [[str(i // 2), f"file{i}.wav", f"text{i}"] for i in range(50)]
    chosen = benchmark.selection(rows, "en_us")
    altered = [[d, n, "different"] for d, n, _ in reversed(rows)]
    assert [r[:2] for r in chosen] == [r[:2] for r in benchmark.selection(altered, "en_us")]
    assert len({r[0] for r in chosen}) == 16


def test_score_rejects_fabricated_freeze(tmp_path: Path) -> None:
    obs = tmp_path / "obs.json"
    obs.write_text(json.dumps({"freeze": {"blind.json": "x", "gold.json": "y"}}))
    with pytest.raises(ValueError, match="changed data"):
        benchmark.score(tmp_path, obs, tmp_path / "summary.json")
