# Deployment Guide

Operational guide for running **Bilingual Voice Agent** locally (zero-key synthetic protocol mode) and private staging only. Live carrier paths are hard-disabled; no production rollout is approved.

> **System design & ops:** See [design.md](./design.md), [ARCHITECTURE.md](./ARCHITECTURE.md), and [runbook.md](./runbook.md).

---

## 1. Zero-Key Quick Start (Docker Compose)

No `.env` file or paid API keys are required to run the full stack locally. Host ports avoid occupied defaults (`3000`, `8080`, `5432`, `6379`):

```bash
docker compose up -d --build
```

| Service | Host URL | Container Port | Notes |
|---|---|---|---|
| **Dashboard (Next.js)** | `http://localhost:13000` | `3000` | Override via `FRONTEND_HOST_PORT` |
| **Voice API (FastAPI + WS)** | `http://localhost:18081` | `8080` | Override via `VOICE_HOST_PORT` |
| **Health / Readiness** | `http://localhost:18081/readyz` | `8080` | Also `/health`, `/healthz` |
| **Prometheus Metrics** | `http://localhost:18081/metrics` | `8080` | Per-turn histograms & rate-limit drops |
| **API Docs (dev only)** | `http://localhost:18081/docs` | `8080` | Disabled when `APP_ENV=production` |

### Compose Services
- `postgres` (`pgvector/pgvector:pg16`) — internal network only, initialized with `scripts/init_db.sql` + Alembic migration head
- `redis` (`redis:7-alpine`) — internal network only, password-protected (`REDIS_PASSWORD`)
- `api` (Python 3.12-slim) — runs `alembic upgrade head` on startup, then `uvicorn main:app --port 8080`
- `worker` — Layer 4 background CRM summary, lead score sync, and Slack alert worker
- `frontend` (`node:20-alpine` standalone) — Next.js dashboard built with `NEXT_PUBLIC_API_URL` and `NEXT_PUBLIC_WS_URL` pointing to `VOICE_HOST_PORT` (`18081`)

### Scale Workers
```bash
docker compose up -d --scale worker=3
```

---

## 2. One-Command Local CLI Demo (No Docker Required)

```bash
python scripts/demo.py --calls 10
```

Runs an embedded FastAPI + SQLite instance with offline deterministic STT/LLM/TTS adapters, checks `/healthz` and `/readyz`, logs in with RBAC, runs 10 synthetic 8 kHz G.711 μ-law WebSocket calls (including Hindi and barge-in scenarios), and outputs summary latency and task-completion metrics.

---

## 3. Local Development (Without Docker)

```bash
# 1. Install Python deps
uv sync

# 2. Apply DB migrations (defaults to local SQLite ./voice_agent.db)
uv run alembic upgrade head

# 3. Start API on port 18081
uv run uvicorn main:app --app-dir backend --host 0.0.0.0 --port 18081

# 4. Optional worker (requires Redis)
uv run python scripts/run_worker.py

# 5. Start Next.js dashboard on port 13000
cd frontend
NEXT_PUBLIC_API_URL=http://localhost:18081 NEXT_PUBLIC_WS_URL=ws://localhost:18081 npm run dev -- -p 13000
```

---

## 4. Environment Variables & RBAC

| Variable | Default / Requirement | Purpose |
|---|---|---|
| `APP_ENV` | `development` (`production` in prod) | Enables strict `SECRET_KEY` check and disables `/docs` |
| `SECRET_KEY` | Required (`>=16` chars) in prod | Signs JWTs, WS stream tokens, and recording URLs |
| `AUTH_ENABLED` | `true` | Enforces RBAC (`viewer` / `operator` / `admin`) |
| `AUTH_DEMO_USERS_JSON` | Optional JSON user array | Seeds custom RBAC accounts (replaces dev demo accounts) |
| `API_KEYS` | Optional `role:key` CSV/JSON | Service API keys for `X-API-Key` callers |
| `CORS_ALLOWED_ORIGINS` | `http://localhost:13000,http://localhost:3000` | Explicit allowed origins (no wildcards in prod) |
| `VOICE_HOST_PORT` | `18081` | Docker Compose host port for FastAPI API |
| `FRONTEND_HOST_PORT` | `13000` | Docker Compose host port for Next.js frontend |
| `POSTGRES_PASSWORD` | `vahanai-local-dev-pass` (override!) | PostgreSQL password |
| `REDIS_PASSWORD` | `vahanai-local-redis-pass` (override!) | Redis password |
| `STT_PROVIDER` | `offline` | Synthetic media requires offline; pinned human-speech diagnostic runs separately |
| `LLM_PROVIDER` | `offline` | Synthetic media and summary workers reject external providers |
| `TTS_PROVIDER` | `offline` | Synthetic media requires offline |
| `TWILIO_MODE` | `offline` | Keep offline; live media, dial and transfer are disabled |
| `CONTACT_VERIFIER_KEY` | Empty | Independent externally managed HMAC verification key (>=32 bytes, no shared app/service credential); required for offline REST dial permission, never for synthetic protocol bench |
| `TWILIO_WEBHOOK_BASE_URL` | `http://localhost:18081` | Public HTTPS URL (no trailing slash) for Twilio HMAC validation |
| `GROQ_API_KEY` / `DEEPGRAM_API_KEY` | Empty | Not used by synthetic call paths; do not populate real credentials |

---

## 5. Offline validation only

Do not expose the local socket to a public carrier or configure real phone/provider credentials. Use the signed loopback simulator and [contact permission test protocol](contact-permissions.md) with synthetic, reserved example numbers.

---

## 6. Isolated staging safety checklist (not a production release)

- [ ] Set `APP_ENV=production` and `SECRET_KEY` (`>=32` random chars)
- [ ] Configure `AUTH_DEMO_USERS_JSON` or `API_KEYS` (dev demo credentials are disabled in production)
- [ ] Set strong `POSTGRES_PASSWORD` and `REDIS_PASSWORD`
- [ ] Set `CORS_ALLOWED_ORIGINS` to the exact production dashboard origin(s)
- [ ] Keep `TWILIO_VALIDATE_SIGNATURE=true` and `AUTH_ENABLED=true`
- [ ] Run `alembic upgrade head` during release rollout
- [ ] Scrape `/metrics` with Prometheus and configure alerts on `/readyz`
- [ ] Keep all providers offline and `STARTUP_WARM_MODELS=false`; do not upload real phone, transcript or credential data
- [ ] Confirm `live_telephony_enabled=false`; verify migrated permission store separately from general simulator readiness
- [ ] Retain consent and DNC history across backup/restore; [rotate verifier and reconcile](contact-permissions.md) before restarting offline permission tests
