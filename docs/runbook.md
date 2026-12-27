# Operational Runbook (synthetic-only candidate) — `bilingual-voice-agent`

Incident response and operational verification guide for the Bilingual Voice Agent platform (API default host port `18081`, Dashboard `13000`).

---

## 1. Quick Health & Infrastructure Checks

```bash
# Liveness & readiness
curl -sf http://localhost:18081/healthz
curl -i  http://localhost:18081/readyz
curl -sf http://localhost:18081/health | python -m json.tool

# Container status & logs (Docker Compose)
docker compose ps
docker compose logs --tail=100 api worker

# PostgreSQL & Alembic schema check
docker compose exec postgres pg_isready -U vahanai -d vahanai
docker compose exec api alembic current

# Redis connectivity check
docker compose exec redis redis-cli -a "${REDIS_PASSWORD:-vahanai-local-redis-pass}" ping
```

**Existing or unversioned database:** Stop dials and quiesce all workers. Take an encrypted backup including DNC and review decisions; verify restoration into an isolated database. Inspect both the actual schema and `alembic current`; rehearse `alembic upgrade head` on the restored copy before any real rollout. Migration 0002 preserves known review holds; 0003 creates/adopts the exact contact-permission, attempt and signed-closure schema. Neither grants permission to preexisting contacts. Older decisions may have a missing source turn: leave that unknown, do not release them automatically. If the initial schema or revision history is incomplete or mismatched, stop and obtain a reviewed data-preserving migration; do not stamp a guessed revision, delete volumes or discard the registry. Application rollback must preserve all migrated ledgers and keep dialing disabled. Before any database restore remove the verifier key on every worker; rotate it before resuming separately approved synthetic tests and reconcile against the external authoritative evidence. Restoring an old snapshot under the same key could resurrect a spent grant; it is not safe.

---

## 2. Incident: Calls Failing

### Symptoms
- `POST /api/v1/calls/initiate` returns `403`, `409`, `429`, `500`, or `503`.
- `/readyz` returns `503` (`not_ready`).
- Twilio Media Streams WebSocket (`WS /api/v1/ws/twilio`) closes immediately with `1008` or produces silent turns.

### Triage Checklist
1. **Check `/readyz` and circuit breakers:**
   ```bash
   curl -s http://localhost:18081/readyz
   ```
   - `database_ok: false`: Verify `postgres` container health (`pg_isready`) and `DATABASE_URL` credentials.
   - `llm_circuit_breaker: "OPEN"` or `stt_circuit_breaker: "OPEN"`: External Groq API or STT timed out `>=5` consecutive times (`failure_threshold=5`). See **Section 5 (Circuit Breaker Recovery)**.
2. **Inspect HTTP status code on `/calls/initiate`:**
   - `401` / `403`: Missing/expired JWT or insufficient RBAC role (`operator` or `admin` required). Re-authenticate via `POST /api/v1/auth/login`.
   - `403` (IST Calling Hours): `ENFORCE_CALLING_HOURS=true` outside `CALLING_HOURS_START_IST..END_IST` (`09:00–21:00 IST`).
   - `409`: Permanent DNC, open review, unmatched/expired/revoked/consumed permission, or active/unreconciled contact. Inspect masked status and the grant audit. A review release or callback never grants permission.
   - `429`: Per-user or global `TokenBucketRateLimiter` tripped. Check `Retry-After` header and `vahanai_rate_limit_dropped_total`.
   - `503`: Live provider deliberately disabled, or verifier / database / shared quota unavailable. Do not add carrier credentials. Use offline simulation; verify `contact_permission_ready` separately from general liveness.
3. **Check WebSocket & Twilio Signature failures (`403` / WS close `1008`):**
   - For local synthetic protocol, verify the signed webhook origin matches the exact configured URL and use no public carrier tunnel. `X-Twilio-Signature` is computed over the full URL.
   - Confirm `WS /api/v1/ws/twilio` receives a fresh `start.customParameters.streamToken` (`STREAM_TOKEN_TTL_SECONDS=300`) signed with the same `SECRET_KEY` across all replicas.
4. **Verify offline smoke path (isolates external provider issues from platform issues):**
   ```bash
   python scripts/demo.py --base-url http://localhost:18081 --calls 5
   ```

---

## 3. Incident: Latency High

### Target SLOs
- **p95 STT → First-TTS Turn Latency:** `<= 1500 ms`
- **Barge-in Stop Latency (`clear` event):** `<= 300 ms`

### Triage & Mitigation
1. **Inspect stage breakdown (`GET /api/v1/analytics/latency` or `/metrics`):**
   - High `avg_stt_ms`: Check if `DeepgramStreamingSession` fell back to batch STT (`stt.stream_stalled_fallback` in logs) or if `STT_PROVIDER=faster-whisper` is running on CPU without `STARTUP_WARM_MODELS=true`.
   - High `avg_llm_ms`: Verify `LOW_LATENCY_MODE=true` (single combined LLM call) and `LLM_MAX_RESPONSE_TOKENS=60`. Check Groq API latency or switch temporarily to `LLM_PROVIDER=offline` during degraded demos.
   - High `avg_tts_ms`: Check Microsoft Edge TTS network egress and `ffmpeg` availability (`which ffmpeg`). If Edge TTS is blocked/throttled, set `TTS_PROVIDER=offline` (or `kokoro` with `local-models` extra).
2. **Check concurrency saturation:**
   - `_inference_semaphore` limits active concurrent turn inferences to `MAX_CONCURRENT_CALLS` (default `10`). If concurrent calls exceed `MAX_CONCURRENT_CALLS`, raise `MAX_CONCURRENT_CALLS` or scale API instances behind sticky WebSocket load balancing.
3. **Check Redis / DB bottlenecks:**
   - Slow `CRMService.save_turn` runs as a background task, but `CRMService.get_agent` caches profiles in-memory and `MemoryStore` falls back if Redis is slow. Verify Redis `PING` latency.

---

## 4. Deepgram Stall Watchdog & Barge-In Debugging

### Deepgram 8s Stall Watchdog (`backend/app/services/stt_streaming.py`)
- When `ENABLE_STREAMING_STT=true` and `DEEPGRAM_API_KEY` is set, `CallSession` opens a `DeepgramStreamingSession` (`nova-2`, `8000 Hz`, `linear16`).
- While audio frames flow (`_awaiting_response=True`), a background `_watchdog()` checks every `<= 0.5s`. If no Deepgram response arrives within `DEEPGRAM_STALL_TIMEOUT_S` (default `8.0s`), it logs `stt.stream_stalled_fallback`, closes the stalled WebSocket, and sets `stalled=True`.
- `ws_twilio.py` checks `session.stt_stream.is_healthy` on every `media` frame; once stalled, buffered VAD automatically routes completed speech buffers to batch `STTService.transcribe()` (Groq Whisper or `OfflineSTT`) with **zero duplicate turn dispatch**.

### Barge-In Debugging (`backend/app/api/routes/ws_twilio.py`)
- On incoming audio frames with `compute_rms(pcm_audio) > VAD_ENERGY_THRESHOLD` (default `200`):
  - Sustained speech is tracked via `voiced_speech_ms` and `speech_onset_time`.
  - Once sustained speech reaches `BARGE_IN_DEBOUNCE_MS` (default `150 ms`) while `tts_playing` or `active_turn_task` is running, `_trigger_barge_in()` fires:
    1. Sets `tts_cancel_event` and `tts_playing = False`.
    2. Cancels `active_turn_task`.
    3. Emits `{"event": "clear", "streamSid": ...}` to Twilio to flush buffered outbound audio.
    4. Records `vahanai_barge_in_stop_seconds` and logs `turn.barge_in_triggered`.
- **If barge-in fails to trigger:** Lower `VAD_ENERGY_THRESHOLD` (e.g., `150` for quiet PSTN lines) or verify `BARGE_IN_DEBOUNCE_MS` is not set too high.
- **If false barge-ins occur on background noise:** Increase `VAD_ENERGY_THRESHOLD` (e.g., `300`) or `BARGE_IN_DEBOUNCE_MS` (`200`).

---

## 5. Circuit Breaker State Recovery

Breakers defined in `backend/app/core/reliability.py`:
- `llm_circuit_breaker` (`groq_llm`): `failure_threshold=5`, `recovery_timeout_sec=15.0`, `half_open_max_calls=2`
- `stt_circuit_breaker` (`stt`): `failure_threshold=5`, `recovery_timeout_sec=15.0`, `half_open_max_calls=2`

**Lifecycle:** `CLOSED` -> (`5` consecutive timeouts/errors; caller cancellations such as barge-in are not counted) -> `OPEN` (`CircuitOpenError`, `/readyz` returns `503`) -> (after `15.0s`) -> `HALF_OPEN` (up to `2` probe calls) -> `CLOSED` on success.

**Operator Action:**
1. Inspect `/readyz` -> `checks.llm_circuit_breaker` and `checks.stt_circuit_breaker`.
2. Verify upstream provider health (`GROQ_API_KEY` validity, rate limits, network egress).
3. Wait `15s` for automatic `HALF_OPEN` recovery, or fail over to deterministic offline providers (`LLM_PROVIDER=offline`, `STT_PROVIDER=offline`) and restart the API container.

---

## 6. Prometheus `/metrics` & OpenTelemetry Queries

Prometheus metrics are exposed unauthenticated at `GET /metrics`:

| Metric | Type | Purpose |
|---|---|---|
| `vahanai_turn_total_latency_seconds` | Histogram | End-to-end turn latency (STT+LLM+TTS+playback) |
| `vahanai_stt_latency_seconds` | Histogram | STT transcription latency |
| `vahanai_llm_latency_seconds` | Histogram | LLM orchestration latency |
| `vahanai_tts_latency_seconds` | Histogram | TTS synthesis latency |
| `vahanai_playback_latency_seconds` | Histogram | WebSocket audio chunk streaming latency |
| `vahanai_barge_in_stop_seconds` | Histogram | Barge-in onset to Twilio `clear` latency |
| `vahanai_rate_limit_dropped_total{scope}` | Counter | Requests rejected by rate limiter (`user_call`, `global_call`, `webhook`) |
| `vahanai_dependency_failures_total{dependency,operation}` | Counter | Failed calls to `crm`, `dnc`, `redis`, `llm`, `stt`, `tts`, `deepgram`, `slack`, `twilio` |

### Useful PromQL Queries

```promql
# p95 End-to-End Turn Latency (seconds)
histogram_quantile(0.95, sum(rate(vahanai_turn_total_latency_seconds_bucket[5m])) by (le))

# p95 Barge-In Stop Latency (ms)
histogram_quantile(0.95, sum(rate(vahanai_barge_in_stop_seconds_bucket[5m])) by (le)) * 1000

# p95 LLM Orchestration Latency (seconds)
histogram_quantile(0.95, sum(rate(vahanai_llm_latency_seconds_bucket[5m])) by (le))

# Rate-Limit Drops per Second by Scope
sum(rate(vahanai_rate_limit_dropped_total[5m])) by (scope)
```

---

## 7. Dependency Outages: What Each Failure Does

Every external call catches only that dependency's exception family (`backend/app/core/errors.py`),
logs `*.operation_failed` with `operation` and `error_type`, and increments
`vahanai_dependency_failures_total`. Behaviour is pinned by `tests/integration/test_failure_paths.py`.

| Dependency down | REST API | Live call | Worker |
|---|---|---|---|
| CRM database | Reads/writes answer `503 {"error": "dependency_unavailable"}` with `Retry-After: 30`; `/dashboard/stats` shows an explicit empty state with `_warning` | Call continues with the default agent; turn/finalize writes are skipped and counted | Job is logged as `worker.job_failed_dependency` and dropped |
| DNC registry (same DB) | `POST /calls/initiate` answers `503` and **does not dial** (fails closed); `POST /dnc` answers `503` if the opt-out was not saved | Caller opt-out is kept in process memory and the DB failure is counted | n/a |
| Redis | `enqueue` returns no job id; nothing raised | Conversation memory falls back to process memory | Loop backs off 1 s -> 30 s and keeps polling |
| Slack | n/a | n/a | `send_slack_alert` returns `False`; a non-2xx is counted |
| Twilio REST | Dial: `400` for Twilio API errors, `502` when unreachable; transfer: `502` | Transfer reports `transfer_status=failed` | n/a |

```promql
# Failures per dependency and operation over the last 5 minutes
sum(increase(vahanai_dependency_failures_total[5m])) by (dependency, operation)
```

Remaining `except Exception` blocks are deliberate fault-isolation boundaries (call, turn, greeting,
worker job, untyped TTS/local-STT engines, eval harness). Each carries `# noqa: BLE001` with the
reason; ruff's `BLE` rule rejects any new blind `except`.

### OpenTelemetry Tracing
- Default configuration (`OTEL_ENABLED=true`, `OTEL_EXPORTER=memory`) captures `voice.turn` and `voice.barge_in` spans in memory for tests and local verification.
- For OTLP collector export in production, install the `otlp` extra and set:
  ```env
  OTEL_ENABLED=true
  OTEL_EXPORTER=otlp
  OTEL_OTLP_ENDPOINT=http://otel-collector:4318/v1/traces
  ```
