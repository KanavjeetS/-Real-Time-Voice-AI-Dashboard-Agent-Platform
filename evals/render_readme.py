"""Render the README evaluation tables from the saved result JSON files.

The tables are generated, not typed by hand. ``--check`` fails when the README block no longer
matches the saved results, so a README number can only change when the evidence changes.

Sources:
    evals/results/intent_eval_test6_latest.json   held-out intent calibration (test6)
    evals/results/simulator_smoke_latest.json      offline WebSocket simulator smoke run

Target: the block between the ``eval-tables`` markers in README.md.

Usage:
    uv run python evals/render_readme.py          # rewrite the README block
    uv run python evals/render_readme.py --check  # exit 1 if the README block is stale
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
README = ROOT / "README.md"
INTENT_RESULT = ROOT / "evals" / "results" / "intent_eval_test6_latest.json"
SIMULATOR_RESULT = ROOT / "evals" / "results" / "simulator_smoke_latest.json"
START_MARKER = "<!-- eval-tables:start -->"
END_MARKER = "<!-- eval-tables:end -->"


def _load(path: Path) -> dict[str, Any]:
    data: Any = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise SystemExit(f"{path} must contain a JSON object")
    return data


def _num(value: Any, digits: int = 4) -> str:
    if value is None:
        return "n/a"
    return f"{float(value):.{digits}f}"


def _pct(value: Any) -> str:
    if value is None:
        return "n/a"
    return f"{float(value) * 100:.1f}%"


def _intent_section(data: dict[str, Any]) -> list[str]:
    ece = data["ece"]
    log_loss = data["log_loss"]
    brier = data["brier"]
    paired = data["ece_paired_refit_minus_prior"]
    gate = data["escalation_gate"]
    prior_gate = gate["prior"]
    refit_gate = gate["refit"]
    return [
        f"### Intent calibration, held-out test6 ({data['n']} items, "
        f"evaluated {data['eval_date'][:10]})",
        "",
        f"Split note: {data['split_note']}.",
        "",
        f"Macro F1: **{_num(data['macro_f1'])}**. Decision: **{data['decision']}**, "
        f'under the rule "{data["decision_rule"]}".',
        "",
        "| Metric | Raw | Prior calibration | Refit calibration |",
        "| --- | ---: | ---: | ---: |",
        f"| Expected calibration error (ECE) | {_num(ece['raw'])} | {_num(ece['prior'])} "
        f"| {_num(ece['refit'])} |",
        f"| Log loss | {_num(log_loss['raw'])} | {_num(log_loss['prior'])} "
        f"| {_num(log_loss['refit'])} |",
        f"| Brier score | {_num(brier['raw'])} | {_num(brier['prior'])} | {_num(brier['refit'])} |",
        "",
        f"Paired ECE difference, refit minus prior: "
        f"{_num(paired['difference_after_minus_before'])} "
        f"(95% CI {_num(paired['ci_95_lo'])} to {_num(paired['ci_95_hi'])}).",
        "",
        "| Escalation gate | Prior | Refit |",
        "| --- | ---: | ---: |",
        f"| Items at or above gate | {prior_gate['items_at_or_above_gate']} "
        f"| {refit_gate['items_at_or_above_gate']} |",
        f"| Precision at gate | {_num(prior_gate['precision_at_gate'], 3)} "
        f"| {_num(refit_gate['precision_at_gate'], 3)} |",
        f"| High-ticket precision at gate "
        f"| {_num(prior_gate['high_ticket_precision_at_gate'], 3)} "
        f"| {_num(refit_gate['high_ticket_precision_at_gate'], 3)} |",
    ]


def _simulator_section(data: dict[str, Any]) -> list[str]:
    blocked = sorted(data["blocked_live_checks"])
    lines = [
        f"### Offline call simulator, smoke run ({data['calls_per_system']} calls per system, "
        f"{len(data['seeds'])} seed, evaluated {data['eval_date'][:10]})",
        "",
        "Simulated caller audio over the real WebSocket pipeline. Not a measurement of live PSTN "
        "calls. The sample is 10 calls per system, so the rates are indicative only.",
        "",
        "| System | Calls | Errors | Task completion | Slot accuracy | State compliance "
        "| DNC compliance | p50 turn latency (ms) | p95 turn latency (ms) |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for system in data["systems"]:
        lines.append(
            f"| `{system['system_id']}` | {system['total_calls']} | {system['errors_count']} "
            f"| {_pct(system['task_completion_rate'])} | {_pct(system['slot_accuracy'])} "
            f"| {_pct(system['state_compliance_rate'])} | {_pct(system['dnc_compliance_rate'])} "
            f"| {_num(system['p50_turn_latency_ms'], 0)} "
            f"| {_num(system['p95_turn_latency_ms'], 0)} |"
        )
    lines += [
        "",
        f"Live checks not run because credentials are required: {', '.join(blocked)}.",
    ]
    return lines


def render(intent: dict[str, Any], simulator: dict[str, Any]) -> str:
    """Return the Markdown block for the README, with a trailing newline."""
    sections = [_intent_section(intent), [""], _simulator_section(simulator)]
    return "\n".join(line for section in sections for line in section) + "\n"


def splice(readme: str, block: str) -> str:
    """Replace the text between the markers, keeping the markers and the file's line endings."""
    if readme.count(START_MARKER) != 1 or readme.count(END_MARKER) != 1:
        raise SystemExit(f"README.md must contain exactly one {START_MARKER} and one {END_MARKER}")
    start = readme.index(START_MARKER) + len(START_MARKER)
    end = readme.index(END_MARKER)
    if end < start:
        raise SystemExit("README.md eval-tables markers are out of order")
    eol = "\r\n" if "\r\n" in readme else "\n"
    return readme[:start] + eol + block.replace("\n", eol) + readme[end:]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Render README eval tables from saved results")
    parser.add_argument(
        "--check",
        action="store_true",
        help="exit 1 if the README block is stale instead of rewriting it",
    )
    args = parser.parse_args(argv)

    # newline="" keeps the README's own line endings, so the check compares like with like.
    with open(README, encoding="utf-8", newline="") as handle:
        readme = handle.read()
    updated = splice(readme, render(_load(INTENT_RESULT), _load(SIMULATOR_RESULT)))

    if args.check:
        if updated != readme:
            print(
                "README eval tables are stale. Run: uv run python evals/render_readme.py",
                file=sys.stderr,
            )
            return 1
        print("README eval tables match the saved results.")
        return 0

    if updated == readme:
        print("README eval tables already up to date.")
        return 0
    with open(README, "w", encoding="utf-8", newline="") as handle:
        handle.write(updated)
    print("README eval tables updated.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
