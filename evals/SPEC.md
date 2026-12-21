# Evaluation Specification — `bilingual-voice-agent`
**Version:** `bilingual-intent-v1` / `simulator-calls-v1`  
**Locked:** 2026-11-29 (do not modify dataset, splits, or metric definitions after this date)  
**Rule:** Held-out test sets are touched ONCE per reported result. No threshold tuning on test data.

---

## 1. Eval Suite A — Intent Classification (`bilingual-intent-v1`)

### 1.1 Goal
Measure how well the intent classifier correctly labels caller utterances across three language registers.

### 1.2 Dataset
- **Total:** 300 utterances (held-out test, never used for prompt tuning)
- **Split:** English 100 | Hindi 100 | Hinglish 100
- **File:** `evals/data/intent_heldout_300.jsonl`
- **Format:**
  ```json
  {"id": "en_001", "text": "...", "language": "en", "label": "interested"}
  ```
- **Labels (8):** `interested`, `confused`, `angry`, `spam_invalid`, `high_ticket`, `callback`, `not_interested`, `neutral`
- **Label distribution:** Approximately uniform across 8 intents within each language (12–13 per intent per language)
- **Construction:** Deterministic, seed-based synthetic generation (no paid model calls; see `evals/generate_dataset.py`). Human-reviewed for plausibility before locking.
- **Leakage control:** No utterance from this set appears in LLM system prompts or few-shot examples.

### 1.3 Metric
**Primary:** Macro-F1 (unweighted mean F1 across all 8 intent labels)  
**Secondary:** Per-language Macro-F1 gap (target: ≤5 points Hindi-to-English gap)  
**Confidence interval:** Bootstrap 95% CI over 1000 resamples (with replacement)

### 1.4 Baselines (all must run before system under test)

| ID | Name | Description | Implementation |
|---|---|---|---|
| B0 | Majority class | Always predicts the most frequent class | `evals/baselines/majority.py` |
| B1 | Keyword rules | Regex/keyword matching per intent (Hindi + English + Hinglish keywords) | `evals/baselines/keyword_rules.py` |
| B2 | 2-call classifier | Groq intent-only call (no response generation) — the original two-call path | `evals/baselines/two_call.py` |
| **S0** | **Single-call system** | Combined intent+response in one Groq call (system under test) | `evals/run_intent_eval.py` |
| A0 | Ablation: no objection guidance | System under test without objection injection in system prompt | `evals/run_intent_eval.py --ablation no_objection` |

> **Note:** B2 and S0 require `GROQ_API_KEY`. When key absent, these are recorded as BLOCKED with note "awaiting credentials". B0 and B1 always run.

### 1.5 Reporting Template (fill from `evals/results/intent_eval_latest.json`)

| System | En Macro-F1 | Hi Macro-F1 | Hi-En Macro-F1 | Overall Macro-F1 | 95% CI |
|---|---|---|---|---|---|
| B0 Majority | — | — | — | — | — |
| B1 Keyword rules | — | — | — | — | — |
| B2 2-call (BLOCKED) | — | — | — | — | — |
| S0 Single-call | — | — | — | — | — |
| A0 No-objection ablation | — | — | — | — | — |

---

## 2. Eval Suite B — Simulator Calls (`simulator-calls-v1`)

### 2.1 Goal
Measure task completion, escalation accuracy, interruption handling, and latency over scripted end-to-end calls — without requiring live Twilio credentials.

### 2.2 Dataset
- **Total:** 50 scripted call scenarios
- **File:** `evals/data/simulator_scripts.jsonl`
- **Format:**
  ```json
  {
    "id": "sim_001",
    "scenario": "happy_path_loan",
    "language": "en",
    "utterances": [
      {"speaker": "caller", "text": "Hello?", "expected_intent": "neutral"},
      {"speaker": "caller", "text": "I'm interested in a home loan", "expected_intent": "interested"},
      ...
    ],
    "success_criteria": {
      "task_completion": ["callback_booked"],
      "must_not_escalate": false
    }
  }
  ```
- **Scenario distribution:**
  - Happy path (callback booked): 10
  - Angry caller (escalation expected): 8
  - Hot lead (high_ticket intent): 5
  - Payment query / confusion: 7
  - Not interested (graceful close): 7
  - Hinglish mix: 8
  - Barge-in test (interruption during TTS): 5

### 2.3 Metrics

| Metric | Measurement Method | Target |
|---|---|---|
| Task completion rate | % scenarios where `success_criteria.task_completion` actions all triggered | ≥85% |
| Escalation recall | % angry-caller turns where `ESCALATE` or `DE_ESCALATE` state reached | ≥90% |
| Escalation precision | % escalation triggers that match angry/hot-lead scenarios | Reported |
| Barge-in stop time | ms from caller speech start to agent audio stop (`send_clear` timestamp) | ≤300ms |
| False barge-in rate | Interruptions per call that were false positives | Reported |
| p50 turn latency | Median ms from STT-complete to first TTS audio sent | Reported |
| p95 turn latency | 95th percentile ms from STT-complete to first TTS audio sent | Target ≤1500ms |
| Cost per simulated call | Groq API tokens × price per 1M tokens at eval date | Reported |

**Confidence interval:** 5 seeds × 50 calls = 250 runs; bootstrap 95% CI over task-completion and latency.

### 2.4 Baselines

| ID | Name | Description |
|---|---|---|
| B0 | Previous prompt (no state/objection guidance) | Ablation: system prompt without state machine injection |
| B1 | Keyword-rule bot | Rule-based response selection (no LLM) |
| **S0** | **FDE-upgraded system** | Full system with state enforcement, slot extraction, barge-in |

---

## 3. Blocking Conditions

The following evals are **BLOCKED** until credentials/hardware are provided:

| Eval | Blocker | What to report |
|---|---|---|
| B2 2-call classifier | `GROQ_API_KEY` required | "BLOCKED — awaiting Groq credentials" |
| S0 / A0 single-call intent | `GROQ_API_KEY` required | "BLOCKED — awaiting Groq credentials" |
| Simulator calls (Groq path) | `GROQ_API_KEY` required | "BLOCKED — awaiting Groq credentials" |
| Live Twilio call metrics | `TWILIO_ACCOUNT_SID` + live call required | "BLOCKED — awaiting Twilio credentials" |
| Deepgram WER | `DEEPGRAM_API_KEY` + audio recordings required | "BLOCKED — awaiting Deepgram credentials and audio corpus" |

Offline evals (B0 Majority, B1 Keyword rules, barge-in timing, state machine unit tests) run without any API keys.

---

## 4. Result Storage & README Regeneration

```
evals/results/
  intent_eval_latest.json    ← overwritten on each run
  intent_eval_YYYYMMDD.json  ← timestamped archive
  simulator_latest.json
  simulator_YYYYMMDD.json
```

Run `python evals/render_readme.py` to regenerate the results table in `README.md` from JSON files.  
CI check: `python evals/render_readme.py --check` fails if README table is out of date.

---

## 5. Anti-Cheating Rules

1. `intent_heldout_300.jsonl` is generated once and committed. Its SHA-256 hash is recorded in `evals/results/intent_eval_latest.json` under `"dataset_sha256"`.
2. No prompt may reference specific utterances from the held-out set.
3. Confidence thresholds are set before running any test-set evaluation.
4. Any result where the system was retrained or fine-tuned on test data must be invalidated and re-run.
5. Forensic Auditor will verify SHA-256 and check for data leakage before GATE PASS.
