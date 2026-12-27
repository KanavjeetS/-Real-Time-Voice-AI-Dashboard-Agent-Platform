# Security Policy & Controls

## Implemented Security Controls

1. **Authentication & Role-Based Access Control (RBAC)**
   - `POST /api/v1/auth/login` verifies PBKDF2-SHA256 password hashes (`120,000` iterations, 16-byte random salt, constant-time `hmac.compare_digest`) and issues short-lived HS256 JWT access tokens (`AUTH_TOKEN_TTL_SECONDS`, default `3600s`).
   - Service-to-service callers can authenticate via `X-API-Key` (`API_KEYS`, supporting scoped `role:key` entries verified in constant time).
   - Three RBAC roles are enforced across endpoints:
     - `viewer`: read-only access to `/calls`, `/calls/{id}/turns`, `/dashboard/stats`, `/analytics/*`, `/agents`, `/dnc`, `/callbacks`, and signed recordings.
     - `operator`: consume an approved one-shot permission for an offline dial stub; add immutable DNC, book callbacks and run synthetic batches. Live transfer is disabled.
     - `admin`: create, update, and deactivate agent profiles within the deployment organization; only named JWT admins approve/revoke independently signed permission or reconcile a verified closed session.
   - `SECRET_KEY` (>= 16 characters) is strictly required when `APP_ENV=production`. A deterministic non-production fallback is active only in local/simulator environments and logs a startup warning.

2. **Twilio Webhook Authentication, TwiML Escaping & WebSocket Tokens**
   - `POST /api/v1/ws/twilio/twiml`, `POST /api/v1/calls/status`, and `POST /api/v1/calls/recording-status` verify `X-Twilio-Signature` via `twilio.request_validator.RequestValidator` whenever `TWILIO_VALIDATE_SIGNATURE=true` (reconstructing reverse-proxy URLs from `X-Forwarded-Proto`/`X-Forwarded-Host` and `TWILIO_WEBHOOK_BASE_URL`).
   - TwiML generation validates `agentId` against `^[A-Za-z0-9\-_]{1,64}$`, escapes XML attribute values via `xml.sax.saxutils.escape`, and mints short-lived (`STREAM_TOKEN_TTL_SECONDS=300`) HMAC-SHA256 `start.customParameters.streamToken` credentials (never place them in URL/query/access logs) for `WS /api/v1/ws/twilio`.

3. **Rate Limiting, Request Size Bounds & CORS**
   - Production uses atomic server-clock Redis/Valkey admission (per-process limits are development-only) to enforce per-user (`RATE_LIMIT_USER_CAPACITY`) and global (`RATE_LIMIT_GLOBAL_CAPACITY`) budgets on `/api/v1/calls/initiate` and webhook routes, returning `HTTP 429` with `Retry-After` and tracking `vahanai_rate_limit_dropped_total`.
   - HTTP middleware assigns/normalizes `X-Request-ID`, rejects request bodies above `MAX_BODY_BYTES` (`65536` bytes -> `HTTP 413`), and enforces explicit `CORS_ALLOWED_ORIGINS` (wildcards are stripped/rejected when `allow_credentials=true`).

4. **PII Redaction & Input Sanitization**
   - Every structured log record passes through `redact_pii` and recursive `sanitize_dict` (including nested dicts, lists, and tuples) before serialization.
   - `redact_and_truncate` always redacts secrets (`gsk_`, `dg_`, `AC...`, `SK...`, `sk-`, `ghp_`, `AIza`, `AKIA`, bearer tokens including `+/=`), emails, SSNs, payment cards, and phone numbers **before** truncating strings.
   - `sanitize_input_text` rejects null bytes (`0x00`), ASCII control characters, `DEL` (`0x7f`), C1 controls (`0x80-0x9f`), and Unicode bidirectional override characters, using configured `Settings` length bounds.

5. **Signed Recording URLs & Telephony Compliance (DNC / Consent / Calling Hours)**
   - Raw Twilio `RecordingUrl` values are stored internally and never returned to API clients. `/api/v1/calls` and `/api/v1/dashboard/stats` issue short-lived HMAC-SHA256 signed URLs (`/api/v1/recordings/{call_id}?expires=...&sig=...`), verified by the proxy playback endpoint.
   - The new live outbound SDK path and live media/transfer are disabled entirely; recording is not offered. A greeting or an operator checkbox is not proof of per-call consent. Automatic recording must remain off until independently verifiable consent, revocation, and retention controls exist. Transcripts are distinct from recordings: use synthetic data only until review of disclosure, retention and erasure.
   - Permanent DNC blocks pre-dial and cannot be deleted via the application. Raw opt-out detection is imperfect (see measured adverse results); a separate durable one-shot affirmative permission is required even for offline REST dispatch. Unknown, expired, replayed, revoked, wrong-scope and unresolved contact states fail closed. The external HMAC verifier must be independently operated and key-controlled; the synthetic receipt fixture does not prove a human granted consent. [Protocol](docs/contact-permissions.md).
   - Indian calling-hour guard (`CALLING_HOURS_START_IST=9` to `CALLING_HOURS_END_IST=21`) blocks out-of-window dials (`HTTP 403`) when `ENFORCE_CALLING_HOURS=true`.

## Automated Security Checks

- `python scripts/secret_scan.py` — scans workspace and git-tracked files for leaked credentials or tracked `.env` files.
- `python -m pip_audit` — audits Python runtime dependencies for known CVEs.
- `cd frontend && npm audit --omit=dev` — audits production Node.js dependencies.

## Historical Git Disclosure

Historical upstream commits on `main` (`c1b5756..7e01346`) contained an example/test phone number (`+918076029575`) in documentation and scripts. On the upgrade branch (`feat/fde-upgrade-bilingual-voice-agent`), all active code, tests, fixtures, and documentation were updated to use reserved test numbers (`+15550100xxx`, `+910000000000`, and `+9190000xxxxx`). Rewriting upstream `main` git history is deferred unless explicitly approved by the repository owner.

## Reporting a Vulnerability

Please do **not** open a public GitHub issue for suspected security vulnerabilities. Report issues privately to the maintainer (`155483388+KanavjeetS@users.noreply.github.com`) with reproduction steps, affected endpoints/files, and impact assessment.
