# ADR-0001: Single Combined LLM Call with Calibrated Confidence & Context Injection

**Status:** Accepted  
**Date:** 2026-11-29  

## Context
Voice turn latency must stay under 1.5s p95 from STT completion to first TTS audio chunk. Running separate sequential LLM calls for intent classification and response generation adds 400–700ms per turn, while the initial combined-call implementation hardcoded `intent_confidence = 0.75` and bypassed `ConversationMemory`, `DialogueState` guidance, and `ObjectionFlow` prompts in `LOW_LATENCY_MODE=True`.

## Decision
1. Use a single combined LLM turn (`generate_turn_combined()`) returning four structured lines: `INTENT`, `ACTION`, `CONFIDENCE` (`0.0–1.0`), and `SAY`.
2. Build `ConversationMemory`, objection detection, state-machine guidance (`can_transition()`), and loan-amount slot confirmation prompts **before** invoking `generate_turn_combined()`, and inject them into its compact system prompt.
3. Enforce `can_transition()` on both `_next_state()` and `EscalationPolicy.evaluate()`, and strip `INTENT:`/`ACTION:`/`CONFIDENCE:` metadata in fallback parsing so internal labels never leak into TTS audio.

## Consequences
- Preserves the 400–700ms latency saving of single-call inference while restoring full statefulness and meaningful escalation thresholds.
- Keeps the two-call path (`B2`) available for evaluation comparisons (`evals/SPEC.md`).
