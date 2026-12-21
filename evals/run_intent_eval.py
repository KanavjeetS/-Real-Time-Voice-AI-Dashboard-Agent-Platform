"""
Intent evaluation runner.

Usage:
    py -3.12 evals/run_intent_eval.py          # run all offline baselines
    py -3.12 evals/run_intent_eval.py --all    # include Groq baselines (needs GROQ_API_KEY)

Outputs: evals/results/intent_eval_latest.json
"""

from __future__ import annotations

import argparse
import hashlib
import json
import random
import re
import sys
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).parent.parent
DATA_FILE = ROOT / "evals" / "data" / "intent_heldout_300.jsonl"
DEV_FILE = ROOT / "evals" / "data" / "intent_dev_template_split.jsonl"
TEST_FILE = ROOT / "evals" / "data" / "intent_test_template_split.jsonl"
SPLITS = {"heldout": DATA_FILE, "dev": DEV_FILE, "test": TEST_FILE}
SPLIT_NOTES = {
    "heldout": "retired for tuning; diagnostic only; overlaps dev and test by design",
    "dev": "tuning only",
    "test": "touched once per reported result",
}
RESULTS_DIR = ROOT / "evals" / "results"
RESULTS_DIR.mkdir(parents=True, exist_ok=True)

INTENTS = [
    "interested",
    "confused",
    "angry",
    "spam_invalid",
    "high_ticket",
    "callback",
    "not_interested",
    "neutral",
]

# ── Metrics ──────────────────────────────────────────────────────────────────


def macro_f1(gold: list[str], pred: list[str], labels: list[str]) -> float:
    f1s = []
    for label in labels:
        tp = sum(1 for g, p in zip(gold, pred, strict=True) if g == label and p == label)
        fp = sum(1 for g, p in zip(gold, pred, strict=True) if g != label and p == label)
        fn = sum(1 for g, p in zip(gold, pred, strict=True) if g == label and p != label)
        prec = tp / (tp + fp) if (tp + fp) > 0 else 0.0
        rec = tp / (tp + fn) if (tp + fn) > 0 else 0.0
        f1 = 2 * prec * rec / (prec + rec) if (prec + rec) > 0 else 0.0
        f1s.append(f1)
    return sum(f1s) / len(f1s)


def bootstrap_ci(
    gold: list[str], pred: list[str], labels: list[str], n: int = 1000, seed: int = 42
) -> tuple[float, float]:
    rng = random.Random(seed)
    n_samples = len(gold)
    scores: list[float] = []
    for _ in range(n):
        indices = [rng.randint(0, n_samples - 1) for _ in range(n_samples)]
        g_boot = [gold[i] for i in indices]
        p_boot = [pred[i] for i in indices]
        scores.append(macro_f1(g_boot, p_boot, labels))
    scores.sort()
    lo = scores[int(0.025 * n)]
    hi = scores[int(0.975 * n)]
    return round(lo, 4), round(hi, 4)


# ── Dataset ───────────────────────────────────────────────────────────────────


def load_dataset(path: Path = DATA_FILE) -> list[dict[str, Any]]:
    if not path.exists():
        print(f"ERROR: Dataset not found at {path}. Run: py -3.12 evals/generate_dataset.py")
        sys.exit(1)
    records = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            if line.strip():
                records.append(json.loads(line))
    return records


def dataset_sha256(path: Path = DATA_FILE) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


# ── Evaluation ────────────────────────────────────────────────────────────────


def evaluate_baseline(
    name: str,
    fn: Callable[[str, str], str],
    records: list[dict[str, Any]],
) -> dict[str, Any]:
    gold = [r["label"] for r in records]
    pred = [fn(r["text"], r["language"]) for r in records]

    overall = macro_f1(gold, pred, INTENTS)
    ci_lo, ci_hi = bootstrap_ci(gold, pred, INTENTS)

    # Per-language breakdown
    lang_results: dict[str, dict[str, Any]] = {}
    for lang in ("en", "hi", "hinglish"):
        subset = [
            (r["label"], fn(r["text"], r["language"])) for r in records if r["language"] == lang
        ]
        if subset:
            g2, p2 = zip(*subset, strict=True)
            lang_results[lang] = {
                "n": len(subset),
                "macro_f1": round(macro_f1(list(g2), list(p2), INTENTS), 4),
            }

    return {
        "name": name,
        "n": len(records),
        "macro_f1": round(overall, 4),
        "ci_95_lo": ci_lo,
        "ci_95_hi": ci_hi,
        "per_language": lang_results,
        "blocked": False,
    }


def blocked_result(name: str, reason: str) -> dict[str, Any]:
    return {
        "name": name,
        "n": 0,
        "macro_f1": None,
        "ci_95_lo": None,
        "ci_95_hi": None,
        "per_language": {},
        "blocked": True,
        "blocked_reason": reason,
    }


# ── Main ─────────────────────────────────────────────────────────────────────


def offline_runner(
    classify_fn: Callable[[str, str], tuple[str, float]],
) -> Callable[[str, str], str]:
    """Run an offline intent function the way the app does (same preprocessing)."""

    def run(text: str, language: str) -> str:
        cleaned = re.sub(r"^\[Customer interrupted\]\s*", "", text).strip()
        intent, _conf = classify_fn(cleaned.lower(), cleaned)
        return intent if intent in INTENTS else "neutral"

    return run


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--all", action="store_true", help="Include Groq-dependent baselines")
    parser.add_argument(
        "--split", choices=sorted(SPLITS), default="heldout", help="Which dataset to evaluate"
    )
    parser.add_argument("--check", action="store_true", help="Fail unless the leakage check passes")
    args = parser.parse_args()

    data_path = SPLITS[args.split]
    records = load_dataset(data_path)
    sha = dataset_sha256(data_path)
    print(f"Split: {args.split} ({len(records)} utterances), SHA-256: {sha[:16]}...")

    texts = {r["text"] for r in records}
    overlaps = {
        name: len(texts & {r["text"] for r in load_dataset(path)})
        for name, path in SPLITS.items()
        if name != args.split and path.exists()
    }
    if args.split == "test":
        leakage_passed = overlaps.get("dev") == 0 and overlaps.get("heldout") == 0
    elif args.split == "dev":
        leakage_passed = overlaps.get("test") == 0
    else:
        leakage_passed = False  # held-out is retired and overlaps dev and test by design

    sys.path.insert(0, str(ROOT))
    sys.path.insert(0, str(ROOT / "backend"))
    from evals.baselines.keyword_rules import classify as keyword_classify
    from evals.baselines.majority import classify as majority_classify
    from evals.baselines.sys_v0 import classify as sys_v0_classify

    from app.services.providers_offline import OfflineLLM

    results: list[dict[str, Any]] = []
    print("Running B0 (majority)...")
    results.append(evaluate_baseline("B0_majority", majority_classify, records))
    print("Running B1 (keyword rules)...")
    results.append(evaluate_baseline("B1_keyword_rules", keyword_classify, records))
    print("Running SYS_v0_frozen (rules before tuning)...")
    results.append(evaluate_baseline("SYS_v0_frozen", offline_runner(sys_v0_classify), records))
    print("Running SYS_live (the app's offline path, now the keyword classifier)...")

    def live_runner(text: str, language: str) -> str:
        cleaned = re.sub(r"^\[Customer interrupted\]\s*", "", text).strip()
        intent, _conf = OfflineLLM._classify(cleaned, language)
        return intent if intent in INTENTS else "neutral"

    live = evaluate_baseline("SYS_live", live_runner, records)
    live["confidence_values_emitted"] = sorted(
        {OfflineLLM._classify(r["text"].strip(), r["language"])[1] for r in records}
    )
    results.append(live)

    # B2 / S0 / A0: Groq-dependent. Not implemented: placeholders only.
    import os

    groq_key = os.environ.get("GROQ_API_KEY", "")
    if args.all and groq_key:
        print("GROQ_API_KEY present: Groq baselines would run here (not implemented offline)")
    else:
        reason = "GROQ_API_KEY not set; B2, S0 and A0 are not implemented in this script"
        results.append(blocked_result("B2_two_call", reason))
        results.append(blocked_result("S0_single_call", reason))
        results.append(blocked_result("A0_no_objection_ablation", reason))

    out = {
        "spec_version": "bilingual-intent-v1",
        "split": args.split,
        "split_note": SPLIT_NOTES[args.split],
        "eval_date": datetime.now(UTC).isoformat(),
        "dataset_file": data_path.name,
        "dataset_sha256": sha,
        "n_total": len(records),
        "overlap_with_other_splits": overlaps,
        "leakage_check_passed": leakage_passed,
        "dataset_provenance": "synthetic: template-generated; see template_split_manifest.json",
        "baselines": results,
    }

    stamp = datetime.now(UTC).strftime("%Y%m%d_%H%M%S")
    latest_name = (
        "intent_eval_latest.json"
        if args.split == "heldout"
        else f"intent_eval_{args.split}_latest.json"
    )
    latest = RESULTS_DIR / latest_name
    dated = RESULTS_DIR / f"intent_eval_{args.split}_{stamp}.json"
    for path in (latest, dated):
        with open(path, "w", encoding="utf-8") as f:
            json.dump(out, f, indent=2, ensure_ascii=False)

    print("\n" + "=" * 70)
    print(f"INTENT EVAL RESULTS ({args.split}, n={len(records)})")
    print("=" * 70)
    print(f"{'System':<35} {'Macro-F1':>10} {'95% CI':>18} {'Blocked':>8}")
    print("-" * 70)
    for r in results:
        if r["blocked"]:
            print(f"{r['name']:<35} {'BLOCKED':>10} {'-':>18} {'YES':>8}")
        else:
            ci = f"[{r['ci_95_lo']:.4f},{r['ci_95_hi']:.4f}]"
            print(f"{r['name']:<35} {r['macro_f1']:>10.4f} {ci:>18} {'No':>8}")
    print("=" * 70)
    print(f"Leakage check passed: {leakage_passed}  (overlaps: {overlaps})")
    print(f"\nResults saved to: {latest}")

    if args.check:
        if not leakage_passed:
            print("CI CHECK FAILED: leakage check did not pass for this split")
            sys.exit(1)
        print("CI CHECK PASSED")


if __name__ == "__main__":
    main()
