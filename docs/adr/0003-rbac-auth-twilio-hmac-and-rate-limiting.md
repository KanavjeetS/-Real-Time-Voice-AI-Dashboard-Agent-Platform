# ADR-0003: Per-User RBAC, Twilio HMAC Validation & Token-Bucket Rate Limiting

**Status:** Accepted  
**Date:** 2026-11-29  

## Context
The initial API exposed `/api/v1/calls/initiate`, `/api/v1/agents`, `/api/v1/dashboard/stats`, `/api/v1/ws/twilio/twiml`, and `WS /api/v1/ws/twilio` without authentication, authorization, Twilio request validation, XML escaping, or rate limiting, and allowed `https://.*\.vercel\.app` CORS with credentials.

## Decision
1. Implement `POST /api/v1/auth/login` (PBKDF2-SHA256 constant-time verification issuing short-lived HS256 JWTs) and `GET /api/v1/auth/me`, plus `X-API-Key` support for service callers, enforcing `viewer`, `operator`, and `admin` RBAC roles across all REST endpoints.
2. Require non-empty `SECRET_KEY` (`>=16` chars) in `production` (with a startup-warned deterministic fallback in non-production).
3. Validate `X-Twilio-Signature` via `twilio.request_validator.RequestValidator` on `/ws/twilio/twiml`, `/calls/status`, and `/calls/recording-status`, escape `agentId` with `xml.sax.saxutils.escape`, and require short-lived HMAC-SHA256 `?token=` parameters on `WS /api/v1/ws/twilio`.
4. Enforce bounded `TokenBucketRateLimiter` per-user and global budgets on outbound calling and webhooks, `X-Request-ID` tracing, `MAX_BODY_BYTES` (`413`), and explicit `CORS_ALLOWED_ORIGINS` without wildcard credential regexes.

## Consequences
- Prevents unauthorized outbound dialing, TwiML XML injection, spoofed webhooks, and credential-sharing CORS exposure.
- In-memory token buckets reset on restart; horizontal multi-replica scaling will migrate buckets to Redis Lua scripts.
