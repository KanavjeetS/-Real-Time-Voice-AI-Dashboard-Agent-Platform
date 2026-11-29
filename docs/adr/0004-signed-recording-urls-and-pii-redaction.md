# ADR-0004: Signed Short-Lived Recording URLs & Universal PII Log Redaction

**Status:** Accepted  
**Date:** 2026-11-29  

## Context
Call logs and error handlers recorded raw phone numbers, transcripts, and unauthenticated permanent Twilio recording URLs (`RecordingUrl`), exposing caller PII and audio files to logs and dashboard clients.

## Decision
1. Install a `structlog` redaction processor (`redact_pii` + recursive `sanitize_dict` covering arbitrary nested dicts, lists, and tuples) so phone numbers, emails, cards, and credentials (`gsk_`, `AC`, `SK`, `dg_`, `Bearer ...+/=`) are masked before serialization; always redact prior to string truncation (`redact_pii(text)[:N]`).
2. Store raw `RecordingUrl` internally only, never return it in `/api/v1/calls` or `/api/v1/dashboard/stats`, and instead issue HMAC-SHA256 signed `/api/v1/recordings/{call_id}?expires=...&sig=...` URLs verified by a proxy streaming endpoint.
3. Reject `0x00`, `0x7f`, C1 controls (`0x80-0x9f`), and Unicode bidi overrides in `sanitize_input_text()`, using bounds dynamically sourced from `Settings`.

## Consequences
- Guarantees zero plaintext PII or credentials in structured logs and revocable, time-bounded recording access.
- Requires `SECRET_KEY` consistency across processes generating and verifying recording URLs.
