# ADR-0006: Warm-Transfer Escalation, Slot Confirmation & TRAI/DNC Compliance

**Status:** Accepted  
**Date:** 2026-11-29  

## Context
Outbound loan follow-up calls in India require Do-Not-Call (DNC) enforcement, calling-hour guards, recording consent disclosure, accurate loan-amount verification, structured callback booking, and human escalation for angry or high-ticket callers.

## Decision
1. Maintain a `DNCEntry` registry (`/api/v1/dnc`), enforce pre-dial rejection (`409 Conflict`) in `initiate_call()`, auto-enroll callers on opt-out utterances (`"stop calling"` / `"कॉल मत करो"`), enforce configurable IST calling hours (`09:00–21:00 IST`), and include bilingual recording consent in call greetings.
2. Stage extracted loan amounts (ignoring times/durations like `"2 pm"` or `"10 minutes"`) into `loan_amount_pending_confirm`, prompt `"Did you say 5 lakh?"`, and persist confirmed amounts + `CallbackBooking` slots to SQLAlchemy (`Postgres` / `SQLite` via `Uuid` + Alembic).
3. Support Twilio warm-transfer escalation (`POST /api/v1/calls/{call_id}/transfer` and automatic `ESCALATE` handling) to `agent.escalation_number` / `WARM_TRANSFER_NUMBER`, plus transcript-grounded post-call summary verification (`verify_summary_against_transcript()`).

## Consequences
- Provides auditable technical controls for Indian outbound calling compliance, prevents hallucinated loan amounts/summaries, and unifies ORM compatibility across PostgreSQL and SQLite.
