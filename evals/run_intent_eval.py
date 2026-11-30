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

ROOT = Path(__file__).parent.parent
DATA_FILE = ROOT / "evals" / "data" / "intent_heldout_300.jsonl"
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


def load_dataset() -> list[dict]:
    if not DATA_FILE.exists():
        print(f"ERROR: Dataset not found at {DATA_FILE}. Run: py -3.12 evals/generate_dataset.py")
        sys.exit(1)
    records = []
    with open(DATA_FILE, encoding="utf-8") as f:
        for line in f:
            if line.strip():
                records.append(json.loads(line))
    return records


def dataset_sha256() -> str:
    return hashlib.sha256(DATA_FILE.read_bytes()).hexdigest()


# ── Evaluation ────────────────────────────────────────────────────────────────


def evaluate_baseline(
    name: str,
    fn: Callable[[str, str], str],
    records: list[dict],
) -> dict:
    gold = [r["label"] for r in records]
    pred = [fn(r["text"], r["language"]) for r in records]

    overall = macro_f1(gold, pred, INTENTS)
    ci_lo, ci_hi = bootstrap_ci(gold, pred, INTENTS)

    # Per-language breakdown
    lang_results: dict[str, dict] = {}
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


def blocked_result(name: str, reason: str) -> dict:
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


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--all", action="store_true", help="Include Groq-dependent baselines")
    parser.add_argument("--check", action="store_true", help="Fail if results are stale (CI mode)")
    args = parser.parse_args()

    records = load_dataset()
    sha = dataset_sha256()
    print(f"Dataset: {len(records)} utterances, SHA-256: {sha[:16]}…")

    sys.path.insert(0, str(ROOT))
    from evals.baselines.keyword_rules import classify as keyword_classify
    from evals.baselines.majority import classify as majority_classify

    results: list[dict] = []

    # B0: Majority class
    print("Running B0 (majority)…")
    results.append(evaluate_baseline("B0_majority", majority_classify, records))

    # B1: Keyword rules
    print("Running B1 (keyword rules)…")
    results.append(evaluate_baseline("B1_keyword_rules", keyword_classify, records))

    # SYS: the offline intent path the app itself runs (OfflineLLM._classify), same preprocessing
    from backend.app.services.providers_offline import OfflineLLM

    def system_offline(text: str, language: str) -> str:
        cleaned = re.sub(r"^\[Customer interrupted\]\s*", "", text).strip()
        intent, _conf = OfflineLLM._classify(cleaned.lower(), cleaned)
        return intent if intent in INTENTS else "neutral"

    sys_row = evaluate_baseline("SYS_offline_rules", system_offline, records)
    confs = sorted(
        {OfflineLLM._classify(r["text"].strip().lower(), r["text"].strip())[1] for r in records}
    )
    sys_row["confidence_values_emitted"] = confs
    results.append(sys_row)

    # B2 / S0 / A0: Groq-dependent (blocked unless --all and key present)
    import os

    groq_key = os.environ.get("GROQ_API_KEY", "")
    if args.all and groq_key:
        print("GROQ_API_KEY present: Groq baselines would run here (not implemented offline)")
    else:
        reason = "GROQ_API_KEY not set — awaiting credentials"
        results.append(blocked_result("B2_two_call", reason))
        results.append(blocked_result("S0_single_call", reason))
        results.append(blocked_result("A0_no_objection_ablation", reason))

    # Save
    out = {
        "spec_version": "bilingual-intent-v1",
        "eval_date": datetime.now(UTC).isoformat(),
        "dataset_sha256": sha,
        "n_total": len(records),
        "leakage_check": "not performed: this repo has no training split to compare against",
        "dataset_provenance": (
            "synthetic: template-generated by evals/generate_dataset.py, seed 20261129"
        ),
        "baselines": results,
    }

    latest = RESULTS_DIR / "intent_eval_latest.json"
    dated = RESULTS_DIR / f"intent_eval_{datetime.now(UTC).strftime('%Y%m%d_%H%M%S')}.json"

    with open(latest, "w", encoding="utf-8") as f:
        json.dump(out, f, indent=2, ensure_ascii=False)
    with open(dated, "w", encoding="utf-8") as f:
        json.dump(out, f, indent=2, ensure_ascii=False)

    # Print table
    print("\n" + "=" * 70)
    print("INTENT EVAL RESULTS (bilingual-intent-v1)")
    print("=" * 70)
    header = f"{'System':<35} {'Macro-F1':>10} {'95% CI':>18} {'Blocked':>8}"
    print(header)
    print("-" * 70)
    for r in results:
        if r["blocked"]:
            row = f"{r['name']:<35} {'BLOCKED':>10} {'—':>18} {'YES':>8}"
        else:
            ci = f"[{r['ci_95_lo']:.4f},{r['ci_95_hi']:.4f}]"
            row = f"{r['name']:<35} {r['macro_f1']:>10.4f} {ci:>18} {'No':>8}"
        print(row)
    print("=" * 70)
    print(f"\nResults saved to: {latest}")

    if args.check:
        # In CI mode, verify results exist and leakage check passed
        if not latest.exists():
            print("CI CHECK FAILED: results file missing")
            sys.exit(1)
        if not out.get("leakage_check_passed"):
            print("CI CHECK FAILED: leakage_check_passed is False")
            sys.exit(1)
        print("CI CHECK PASSED")


if __name__ == "__main__":
    main()
