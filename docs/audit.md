# Technical Audit — `bilingual-voice-agent`

**Date:** 2026-11-29  
**Branch:** `feat/fde-upgrade-bilingual-voice-agent`  
**Source:** `KanavjeetS/-Real-Time-Voice-AI-Dashboard-Agent-Platform`  
**Auditor:** FDE-Standard Phase 1  

---

## 1. Repository Overview

| Field | Value |
|---|---|
| Purpose | Outbound bilingual (English/Hindi) AI voice agent for loan follow-up — real-time Twilio WebSocket, Groq LLM, Deepgram streaming STT, Edge/Kokoro TTS |
| Stack | Python 3.12 / FastAPI + asyncio (backend); Next.js 14 / TypeScript / Tailwind / Recharts (frontend) |
| DB | PostgreSQL + pgvector via SQLAlchemy async + Alembic; Redis for conversation memory |
| Repo size | 4.5 MB |
| Commits | 8 (all on `main` / `feat/fde-upgrade-bilingual-voice-agent`) |
| CI | `.github/workflows/deploy-frontend.yml` only (Vercel deploy) — no backend CI |
| Tests | None |
| License | Present (LICENSE file) |

---

## 2. Architecture Inventory

```
backend/
  app/
    api/routes/           # FastAPI routers: agents, analytics, calls, dashboard, debug, health, ws_twilio
    conversation/         # orchestrator.py, states.py, memory.py, objections.py, escalation.py
    core/                 # config.py (pydantic-settings), logging.py (structlog)
    db/                   # session.py (AsyncSessionLocal), redis_client.py
    models/               # call.py (SQLAlchemy ORM: Call, CallTurn, Agent, Lead)
    observability/        # latency.py (TurnLatency, LatencyAggregator), tracing.py
    services/             # crm.py, defaults.py, llm.py, stt.py, stt_streaming.py, tts.py
    utils/                # audio.py, language.py, phone.py, voice.py
    workers/              # queue.py (Redis job queue), tasks.py (post-call summary, lead score)
  main.py
  run_worker.py

frontend/src/
  app/
    page.tsx              # 1,235-line monolith dashboard (1,184 non-empty lines)
    layout.tsx
    globals.css
  components/
    dashboard/            # SplashScreen.tsx, StatCard.tsx, TabButton.tsx
    VoiceOrb.tsx
  lib/utils.ts
```

**Call Flow:**  
`Twilio → POST /ws/twilio/twiml → WebSocket /ws/twilio → VAD → (Deepgram streaming | Groq Whisper batch) STT → ConversationOrchestrator → Groq LLM → Edge/Kokoro TTS → mulaw → Twilio`

---

## 3. Bugs & Critical Gaps Found

### 3.1 Hardcoded intent confidence (CRITICAL)
**File:** `backend/app/services/llm.py:319`  
**Bug:** `generate_turn_combined()` always returns `"intent_confidence": 0.75` regardless of model output — no actual confidence parsing from LLM response in LOW_LATENCY_MODE.  
**Impact:** State transitions, lead scoring, and escalation thresholds (e.g., `confidence >= 0.75` for `high_ticket`) are always trivially met. Confidence metric is meaningless.

### 3.2 State transition guard is dead code (HIGH)
**File:** `backend/app/conversation/orchestrator.py:100-103`  
```python
if can_transition(DialogueState(memory.dialogue_state), new_state):
    memory.dialogue_state = new_state.value
else:
    memory.dialogue_state = new_state.value  # ← identical branch!
```
**Bug:** Both branches execute the same assignment. `can_transition()` is called but never enforced. State always updates regardless of validity.

### 3.3 Duplicate Slack enqueue + duplicate end-call close (HIGH)
**File:** `backend/app/api/routes/ws_twilio.py:285-317`  
**Bug:** Lines 285-296 and 302-313 are exact duplicates (Slack enqueue), and lines 298-300 and 315-317 are exact duplicates (websocket close). Both pairs execute unconditionally.

### 3.4 Phone number PII in git history (MEDIUM)
**Found:** `+918076029575` (and `8076029575`, `9076029575`) appear in commits `c1b5756..7e01346` as docstring/placeholder examples in `backend/app/utils/phone.py` and `frontend/src/app/page.tsx`. Replaced locally with reserved synthetic numbers (`+919000000000`, `+15550100123`); remote history purge requires explicit user approval before remote action.

### 3.5 Phone number and transcript logged in plaintext (HIGH)
**File:** `backend/app/api/routes/ws_twilio.py:130`  
```python
log.info("call.started", call_sid=call_sid, phone=session.phone_number, ...)
```
**File:** `ws_twilio.py:226-230`  
```python
log.info("turn.user_speech", ..., transcript=transcript[:100], ...)
```
Phone numbers and transcript snippets logged unredacted. Structlog JSONRenderer in production sends these to whatever log sink is configured.

### 3.6 No Twilio request signature validation (CRITICAL)
**File:** `backend/app/api/routes/calls.py` — No `X-Twilio-Signature` HMAC validation on `/ws/twilio/twiml`, `/calls/status`, `/calls/recording-status`. Any caller can POST fake Twilio events.

### 3.7 No auth, no rate limiting (CRITICAL)
- `/calls/initiate` accepts any request without authentication — anyone can trigger outbound calls.
- No per-user or global rate limit on call initiation (DDoS / billing abuse vector).
- No role-based access (admin vs agent vs viewer).
- `SECRET_KEY` defaults to `""` in config.

### 3.8 Recording URLs exposed as raw Twilio URLs (HIGH)
**File:** `backend/app/services/crm.py:354-375`  
Raw Twilio recording URLs stored and returned to dashboard without signing. URLs are permanent, unauthenticated, and exposed to anyone with dashboard access.

### 3.9 No DNC/consent check (HIGH)
No do-not-call list checked before dialling. No consent prompt at call start. Required for compliance with TRAI regulations on outbound calling in India.

### 3.10 No barge-in cancellation of in-flight LLM/TTS generation (MEDIUM)
**File:** `ws_twilio.py:159-162`  
When barge-in detected, `send_clear` cancels the Twilio audio buffer, but the `_process_utterance` coroutine is not cancelled — the LLM call continues consuming resources and may push a response after the new turn starts.

### 3.11 No Deepgram stream watchdog (MEDIUM)
If Deepgram streaming session stalls (no events for >8s), system silently waits with no fallback to batch STT.

### 3.12 No slot confirmation (MEDIUM)
`_extract_slots()` takes the first regex match for loan amount (`\d[\d,.]*\s*(lakh|crore|k)?`) and silently stores it. No "Did you say 5 lakh?" confirmation turn before proceeding.

### 3.13 `datetime.utcnow()` deprecated (LOW)
4 instances of `datetime.utcnow()` (ruff DTZ003). Should use `datetime.now(UTC)`.

### 3.14 No existing tests (CRITICAL — completeness)
Zero test files. No unit, integration, or E2E tests. No pytest configuration.

### 3.15 No backend CI (HIGH)
`.github/workflows/deploy-frontend.yml` only deploys the Vercel frontend. No backend lint, type-check, test, or security audit workflow.

### 3.16 Frontend: 1,235-line monolith (MEDIUM)
`frontend/src/app/page.tsx` is 1,235 lines containing all tabs (Dial, Call Log, Analytics, Agents, System), all data fetching, all chart logic. No typed OpenAPI client — all API calls use inline `fetch()` with untyped response shapes.

### 3.17 No `pyproject.toml` / `uv` lockfile (MEDIUM)
Backend uses bare `requirements-cpu.txt` with unpinned patches (e.g., `fastapi==0.115.6` is pinned but indirect deps are not). No `uv.lock` for reproducibility.

### 3.18 `LOW_LATENCY_MODE=True` Prompt Bypass & Post-Guard Escalation Override (CRITICAL)
**Files:** `backend/app/conversation/orchestrator.py:61-74,112-119`, `backend/app/services/llm.py:300`  
**Bugs:**
- When `LOW_LATENCY_MODE=True`, `generate_turn_combined()` executes *before* `memory.context_block()`, `state_guidance`, and `objection_prompt` are constructed, so the LLM never sees dialogue state, slots, or objection guidance.
- `EscalationPolicy.evaluate()` unconditionally assigns `memory.dialogue_state = escalation.new_state.value` after `can_transition()`, bypassing `TRANSITIONS` (e.g., jumping from `GREETING` to `ESCALATE`/`BOOK_CALLBACK`).
- `raw.strip()` fallback in `generate_turn_combined()` leaks `INTENT:/ACTION:/CONFIDENCE:` prefixes if `SAY:` is missing or malformed.

### 3.19 Deepgram Streaming Path Skips Slack/Hangup, Races VAD, and Lacks Barge-In Task/Loop Cancellation (HIGH)
**Files:** `backend/app/api/routes/ws_twilio.py:151-188,325-398,439-446`  
**Bugs:**
- `_process_streamed_transcript` omits `notify_slack` and `should_end_call` completely.
- Audio feeds both `stt_stream` and buffered VAD simultaneously; VAD silence triggers `stt_stream.finalize()` + `_process_utterance` while leaving finalized text in Deepgram's queue, causing duplicate turns.
- Barge-in sends Twilio `clear` without cancelling in-flight turn tasks (`active_turn_task`), `_generate_and_send_tts` sends all chunks without checking `session.tts_playing`, and VAD lacks a 150ms sustained-speech debounce.
- No sentence-level TTS streaming (`truncate_for_voice(text, max_words=12)` waits for full synthesis before chunk 0).

### 3.20 CRM Slot Persistence, ORM/SQL Drift & Missing Multi-Tenant / Summary Verification Features (HIGH)
**Files:** `backend/app/services/crm.py`, `backend/app/models/call.py`, `scripts/init_db.sql`  
**Bugs:**
- Regex loan-amount extraction matches times/durations (`"2 pm"`, `"10 minutes"`) without confirmation, and `CRMService` never persists `loan_amount` or `callback_time` to `Lead` or `Call`.
- `calls.lead_id` is `String(64)` in ORM vs `UUID` in `init_db.sql`; `postgresql.UUID` prevents SQLite local fallback; no Alembic migrations despite `alembic` in requirements.
- Missing callback calendar booking table/tool, Twilio warm-transfer escalation path, transcript-verified post-call summary grounding check, and multi-tenant agent profile fields (`tenant_id`, `phone_number`, `escalation_number`, `api_key_hash`).

---

## 4. Ruff Baseline (130 errors)

| Rule | Count | Auto-fix? | Description |
|---|---|---|---|
| BLE001 | 39 | No | Blind `except Exception` |
| I001 | 34 | Yes | Unsorted imports |
| UP045 | 24 | Yes | Use `X \| None` over `Optional[X]` |
| F401 | 10 | Yes | Unused imports |
| DTZ003 | 4 | No | `datetime.utcnow()` deprecated |
| G201 | 4 | No | `log.error(..., exc_info=True)` preferred |
| SIM102 | 3 | No | Collapsible if-in-if |
| S110 | 3 | No | `try-except-pass` swallows errors silently |
| RUF012 | 2 | No | Mutable class-level defaults |
| UP041 | 2 | Yes | `TimeoutError` alias |
| UP035 | 2 | No | Deprecated import |
| S112 | 1 | No | `try-except-continue` |
| UP006 | 1 | Yes | Non-PEP 585 annotation |
| FURB167 | 1 | Yes | Regex flag alias |

**73 auto-fixable with `ruff --fix`; 57 require manual review.**

---

## 5. TypeScript Baseline

`npx tsc --noEmit` — **0 errors** ✅  
`npm audit` — **audit issues present** (exact counts depend on package-lock.json version; run `npm audit` to see current state).  
No ESLint config present — only Next.js default lint rules.

---

## 6. Missing Infrastructure

| Item | Status |
|---|---|
| `pyproject.toml` with `[tool.ruff]`, `[tool.mypy]`, `[tool.pytest]` | ❌ Missing |
| `uv.lock` | ❌ Missing |
| `evals/` directory | ❌ Missing |
| `.github/workflows/ci.yml` (backend) | ❌ Missing |
| `docs/design.md` | ❌ Missing |
| `docs/adr/` | ❌ Missing |
| `docs/runbook.md` | ❌ Missing |
| `SECURITY.md` | ❌ Missing |
| `simulator/` (offline call simulator) | ❌ Missing |
| `tests/` | ❌ Missing |
| Alembic migrations | ❌ Missing (`alembic` in requirements, no `alembic/` dir) |

---

## 7. Architecture Strengths

- **Well-structured module layout**: clean separation of `conversation/`, `services/`, `api/`, `observability/`
- **Real integrations**: Twilio Media Streams, Deepgram streaming STT, Groq LLM with retry, Edge/Kokoro TTS — not stubs
- **State machine defined**: `states.py` has correct transition table (even though it's not enforced)
- **Structured logging**: structlog configured for JSON in prod, console in dev
- **Redis-backed memory**: per-call conversation state externalized — horizontally scalable
- **VAD + barge-in skeleton**: energy-based VAD with `send_clear` already wired
- **Worker queue**: Redis-backed async job queue for post-call work (summary, lead score sync)
- **OTel tracing stub**: `tracing.py` exists for `bind_call_context`

---

## 8. Security Summary

| Issue | Severity | Actionable |
|---|---|---|
| No Twilio signature validation | CRITICAL | Add HMAC middleware before Phase 4 |
| No auth on `/calls/initiate` | CRITICAL | Add API-key / JWT auth |
| Phone numbers + transcripts in logs | HIGH | Add redaction processor to structlog pipeline |
| Raw recording URLs in DB/dashboard | HIGH | Sign URLs with HMAC-SHA256, 1-hour TTL |
| No rate limiting | HIGH | In-memory token bucket (or Redis) |
| No DNC/consent | HIGH | Blocklist file checked before dial |
| `SECRET_KEY=""` default | HIGH | Require non-empty via validator |
| Phone in git history | MEDIUM | Local sanitize; remote purge requires user approval |

---

## 9. Phase 1 Conclusion

The codebase has **strong real integration bones** but is **not production-safe** due to missing auth, unvalidated Twilio webhooks, PII leaking into logs, hardcoded confidence, broken state machine enforcement, duplicate code blocks, and zero tests. The 7-10 day FDE upgrade is well-scoped and achievable.

**Next:** Phase 2 — lock `evals/SPEC.md` and build the held-out 300-utterance intent dataset before any code changes.
