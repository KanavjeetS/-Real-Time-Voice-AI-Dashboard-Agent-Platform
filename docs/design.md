# Design Document — `bilingual-voice-agent`

**Version:** 2.1 (review of 2026-11-30)  
**Date:** 2026-11-29  
**Branch:** `feat/fde-upgrade-bilingual-voice-agent`

---

## 1. Users & Context

- **Primary users:** Outbound loan sales operators (`operator`), platform administrators (`admin`), and QA/compliance supervisors (`viewer`) at an Indian NBFC / lending organization.
- **Task:** Dial qualified leads in English, Hindi, or Hinglish over Twilio Media Streams (`G.711 μ-law 8 kHz`), classify caller intent with a confidence score (calibration not yet measured; see section 6), confirm loan amounts (`"Did you say 5 lakh?"`), handle objections, book callbacks into CRM, enforce DNC opt-outs, and warm-transfer hot/escalated leads to human specialists — with full offline simulation (`< 5 min`, zero paid API keys).

---

## 2. Goals & Production Bar

| ID | Goal | Success Metric / Verification |
|---|---|---|
| G1 | Accurate bilingual intent classification | Macro-F1 ≥ +10pp over keyword baseline on locked 300-utterance set (`intent_heldout_300.jsonl`) |
| G2 | Low perceived turn latency | Sentence-level TTS streaming + single combined LLM call; p95 STT→first-TTS ≤ 1500ms |
| G3 | Responsive barge-in | Task + chunk-loop cancellation with 150ms speech debounce; agent audio stops ≤ 300ms |
| G4 | Bilingual parity | Hindi vs English Macro-F1 gap ≤ 5pp; Devanagari/Latin script-first detection |
| G5 | Task completion & slot accuracy | ≥ 85% scripted scenario completion; explicit loan-amount confirmation & callback booking |
| G6 | Security & TRAI/DPDP controls | Per-user RBAC, Twilio HMAC + WS stream tokens, rate limits, PII redaction, DNC, signed recordings |
| G7 | Offline reproducible demo & telemetry | `docker compose up` (`18081`/`13000`) & `python -m simulator.run --calls 50` in < 5 min; per-turn OTel/Prometheus spans |

---

## 3. Non-Goals

- GPU-accelerated local LLM inference (CPU-only environment; Groq API for live LLM, deterministic offline engine for CI/demo).
- Inbound IVR multi-queue call routing.
- Legal certification for RBI DPDP / TRAI UCC (technical controls provided; legal sign-off required before production campaigns).

---

## 3a. Alternatives Considered

| Alternative | Decision | Reason | Source |
|---|---|---|---|
| Two sequential LLM calls (intent, then reply) | Rejected for the live path | Adds 400–700 ms per turn (the ADR's estimate, not re-measured here). Kept as eval baseline B2, which is not yet implemented | ADR-0001 |
| Hardcoded intent confidence (0.75) in low-latency mode | Rejected; fixed | The combined call parses CONFIDENCE (`backend/app/services/llm.py:376`); no hardcoded assignment remains | ADR-0001, grep |
| Bypassing memory and state guidance in low-latency mode | Rejected | Loses slot confirmation and state transitions | ADR-0001 |
| Keyword rules as the offline intent path | Adopted 2026-11-30 for the offline path | Test macro-F1 0.626 for the keyword classifier against 0.352 for the tuned rules (71 unseen synthetic templates) | `evals/results/intent_eval_test_latest.json` |

---

## 4. Architecture

```
Caller / Simulator (G.711 μ-law 8kHz WS)
   │  POST /api/v1/ws/twilio/twiml  (X-Twilio-Signature HMAC + XML-escaped Parameters + ?token=)
   ▼
Twilio / Offline Simulator ──► WS /api/v1/ws/twilio?token=<HMAC-SHA256>
   │
   ├──► Speech Guard & Barge-In Controller (RMS > threshold, 150ms debounce)
   │       ├─► Cancels active_turn_task + sets tts_cancel_event + sends {"event":"clear"}
   │
   ├──► Streaming STT (Deepgram nova-2 + 8s stall watchdog) ──► fallback ──► Batch STT (Groq/Offline)
   │
   ├──► ConversationOrchestrator (Redis MemoryStore + State Machine TRANSITIONS)
   │       ├─► Injects memory.context_block(), state_guidance, objection_prompt, slot confirmation
   │       ├─► Single combined LLM call (INTENT / ACTION / CONFIDENCE / SAY, leak-proof fallback)
   │       ├─► Loan-amount extraction & confirmation ("Did you say 5 lakh?")
   │       ├─► Tool handlers: book_callback -> CallbackBooking, DNC opt-out -> DNCEntry, warm transfer
   │
   └──► Sentence-Level Streaming TTS (Edge / Kokoro / Offline, splits on . ? ! ।) ──► 20ms mulaw chunks
```

### 4.1 Security, RBAC & Compliance Controls
- **Authentication & RBAC (`admin`, `operator`, `viewer`):** `POST /api/v1/auth/login` verifies PBKDF2-SHA256 passwords in constant time and issues HS256 JWTs signed with `SECRET_KEY`; `X-API-Key` is supported for service/CI callers. `SECRET_KEY` is mandatory (`>=16` chars) in `production`, with a startup-warned deterministic fallback only in non-production.
  - `viewer`: read calls, transcripts, dashboard stats, analytics, agents, DNC list, callbacks, signed recordings.
  - `operator`: initiate outbound calls, book callbacks, manage DNC entries, trigger warm transfer & simulator runs.
  - `admin`: create, update, and deactivate multi-tenant agent profiles (including per-tenant keys/numbers).
- **Twilio & WebSocket Hardening:** `POST /api/v1/ws/twilio/twiml`, `POST /api/v1/calls/status`, and `POST /api/v1/calls/recording-status` verify `X-Twilio-Signature` via `twilio.request_validator.RequestValidator` whenever `TWILIO_VALIDATE_SIGNATURE=true`. TwiML escapes `agentId` with `xml.sax.saxutils.escape` after UUID/slug validation and embeds a short-lived HMAC-SHA256 `?token=` for `WS /api/v1/ws/twilio`.
- **Rate Limits, Request Guard & CORS:** Thread-safe `TokenBucketRateLimiter` enforces both per-user and global outbound call budgets on `/api/v1/calls/initiate` and webhooks. HTTP middleware injects `X-Request-ID`, rejects oversized payloads (`413`) using `Settings.MAX_BODY_BYTES`, and enforces explicit `CORS_ALLOWED_ORIGINS` (no wildcard regex with credentials).
- **PII Redaction & Stage 1 Fixes:** A `structlog` processor applies `redact_pii` + recursive `sanitize_dict` (arbitrary nested lists/tuples) across every log event before serialization; `redact_pii(text)[:N]` redacts prior to truncation; `_SECRET_RE` covers `+/=` base64 tokens and `gsk_`/`AC`/`SK`/`dg_` prefixes; `sanitize_input_text` rejects `0x00`, `0x7f`, C1 controls (`0x80-0x9f`), and Unicode bidi overrides, using bounds from `Settings`.
- **Consent, Indian Calling Hours & DNC:** Call greetings state bilingual recording consent (`"This call may be recorded for quality purposes..."` / `"यह कॉल गुणवत्ता के लिए रिकॉर्ड की जा सकती है..."`). `CALLING_HOURS_START_IST`/`END_IST` (09:00–21:00 IST) guard outbound dialing when `ENFORCE_CALLING_HOURS=true`. `DNCEntry` blocks pre-dial initiation (`409`) and auto-enrolls opt-out callers (`"stop calling"` / `"कॉल मत करो"`).
- **Signed Recording URLs:** Raw Twilio `RecordingUrl` values are never exposed on `/calls` or `/dashboard/stats`; responses return HMAC-SHA256 signed `/api/v1/recordings/{call_id}?expires=...&sig=...` URLs verified by the proxy playback endpoint.

### 4.2 Voice Pipeline, Senior Features & Telemetry
- **Deepgram 8s Watchdog & Single-Path Routing:** When Deepgram is healthy, buffered VAD skips duplicate turn dispatch; if audio flows for `>8.0s` without Deepgram events, the watchdog closes the stalled stream and falls back transparently to batch STT.
- **Loan-Amount Confirmation, Callback Booking & Warm Transfer:** Loan extractor ignores times/durations (`"2 pm"`, `"10 minutes"`), stages `loan_amount_pending_confirm`, prompts `"Did you say 5 lakh?"`, confirms on affirmative turn, and persists to `Lead` and `Call`. Callback requests persist to `CallbackBooking`. On `ESCALATE`, `trigger_warm_transfer()` updates the Twilio call via `<Dial>` to `agent.escalation_number` / `WARM_TRANSFER_NUMBER` (or simulates in offline mode) and records `transfer_status`.
- **Transcript-Verified Summary & Multi-Tenant Agents:** `verify_summary_against_transcript()` checks numeric amounts and claims in post-call summaries against actual `CallTurn` transcripts (`summary_verified`, `ungrounded_claims`). `Agent` profiles support `tenant_id`, `phone_number`, `escalation_number`, `api_key_hash`, `greeting_en`, and `greeting_hi`.
- **Per-Turn Observability & Simulator:** Every turn emits OpenTelemetry spans (`voice.turn`, `voice.stt`, `voice.llm`, `voice.tts`, `voice.playback`) and Prometheus histograms (`stt_ms`, `llm_ms`, `tts_ms`, `playback_ms`, `barge_in_stop_ms`). `simulator/` runs multi-call E2E sessions over real `WS /api/v1/ws/twilio?token=...` using 8 kHz G.711 μ-law audio frames.
- **Data Layer & Host Ports:** Cross-dialect SQLAlchemy `Uuid` + Alembic migrations support both PostgreSQL (`asyncpg`) and SQLite (`aiosqlite`). Docker Compose maps `${VOICE_HOST_PORT:-18081}:8080` and `${FRONTEND_HOST_PORT:-13000}:3000` to avoid occupied host ports (`3000`, `8080`, `5432`, `6379`).

---

## 5. Architecture Decision Records (`docs/adr/`)
- `0001-single-combined-llm-call-and-confidence.md`
- `0002-sentence-level-tts-streaming-and-barge-in.md`
- `0003-rbac-auth-twilio-hmac-and-rate-limiting.md`
- `0004-signed-recording-urls-and-pii-redaction.md`
- `0005-offline-websocket-audio-simulator.md`
- `0006-warm-transfer-and-dnc-compliance.md`

---

## 6. Known Risks & Limitations
- Live Groq, Deepgram, and Twilio PSTN benchmarks remain `BLOCKED_AWAITING_CREDENTIALS` until live keys are supplied; offline deterministic adapters and the WebSocket audio simulator validate all orchestration, security, and streaming paths locally.
- Edge TTS requires outbound network and `ffmpeg` in live mode; local/CI tests use the offline 8 kHz μ-law synthesizer (`TTS_PROVIDER=offline`).
- In-memory token-bucket rate limiting resets on process restart; multi-replica production deployments should back buckets with Redis Lua scripts.
- **Offline intent path was the keyword classifier until the 2026-11-30 switch to a learned model.** The keyword classifier now serves as the evaluation baseline. Earlier measurements below still describe it. On a pre-registered English test set (79 items, synthetic), the two defects were fixed: a refusal of interest and a loan of 10 lakh or more. Paired macro-F1 gain +0.187 (95% CI +0.125 to +0.253), no regressions. On a second pre-registered set (test3, 80 items), dev-tuned phrases for angry, callback, confused and spam gave +0.017 macro-F1 (paired CI 0.000 to 0.054). Those four classes stayed at 1 to 3 of 10 correct: phrase lists do not generalise to new wording. Hinglish callers use the English lexicon, because the app passes only 'en' or 'hi'. Confidence is fixed per intent and not calibrated.
- **Confidence is not calibrated.** The offline path emits seven fixed values (0.72–0.92), one per rule. No calibration curve has been measured.
- **The held-out set is no longer a clean test set.** `intent_heldout_300.jsonl` is template-generated by the same author as the rules, and its per-class results have been inspected. Any tuning now needs a new dev split and a fresh test split.
- **ADR-0001 overstates B2.** It says the two-call baseline stays available for comparison. `evals/run_intent_eval.py` writes only a blocked placeholder for B2, S0 and A0 (lines 178–180), so no such number exists yet.
- **Learned baseline (evaluation only, not in the app).** A TF-IDF plus logistic regression model, trained on dev only, scored macro-F1 0.732 on the pre-registered test4 set (80 English items), against 0.274 for the app's keyword classifier. Paired gain +0.458 (95% CI +0.336 to +0.572). Caveats: synthetic data, same author; neutral falls from 10 of 10 to 4 of 10; Hindi and Hinglish untested. Shipping it would need real transcripts first.
- **Offline path is a learned model (decision 2026-11-30).** TF-IDF with logistic regression, trained on dev only, numpy-only at runtime. Its confidences were uncalibrated and mostly below the 0.75 escalation gate. Temperature calibration (fitted on dev out-of-fold, 2026-11-30) lowered test5 ECE from 0.507 to 0.191. At the gate, 25 of 25 test5 items were correct (8 of 8 high-ticket). The calibrated model is conservative (underconfident on test5), and the gate has only synthetic evidence. The model does not read amount magnitude ('9 lakh' is labelled high_ticket). Hindi and Hinglish are unmeasured on a clean set.
- **Calibration refit (2026-11-30).** Temperature 0.286, fitted on dev out-of-fold plus test4 and test5. Test6 ECE 0.126, against 0.116 for the prior calibration (paired +0.009, CI -0.058 to +0.079), so adopted under the pre-registered rule. Gate precision at 0.75 fell (0.82 against 0.88; high-ticket 0.875 against 1.00) on small counts. Test4 and test5 are no longer clean for calibration evaluation.
