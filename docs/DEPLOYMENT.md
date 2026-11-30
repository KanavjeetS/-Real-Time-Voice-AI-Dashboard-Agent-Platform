# Deployment Guide

Operational guide for running **Bilingual Voice Agent** locally (zero-key offline mode) and in production.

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
- `postgres` (`pgvector/pgvector:pg16`) — internal network only, initialized with `scripts/init_db.sql` + Alembic `0001_initial_schema`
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
| `STT_PROVIDER` | `offline` (Compose) / `auto` | `offline`, `deepgram`, `groq`, `faster-whisper`, or `auto` |
| `LLM_PROVIDER` | `offline` (Compose) / `auto` | `offline`, `groq`, or `auto` |
| `TTS_PROVIDER` | `offline` (Compose) / `edge` | `offline`, `edge` (requires `ffmpeg` + internet), or `kokoro` |
| `TWILIO_MODE` | `offline` (Compose) / `auto` | `offline` or `live` |
| `TWILIO_WEBHOOK_BASE_URL` | `http://localhost:18081` | Public HTTPS URL (no trailing slash) for Twilio HMAC validation |
| `GROQ_API_KEY` / `DEEPGRAM_API_KEY` | Empty (optional) | Required only for live Groq LLM/STT or Deepgram streaming |

---

## 5. ngrok (Live Twilio Phone Testing)

```bash
ngrok http 18081
# Set TWILIO_WEBHOOK_BASE_URL=https://xxxx.ngrok-free.app (no trailing slash)
```

---

## 6. Production Checklist

- [ ] Set `APP_ENV=production` and `SECRET_KEY` (`>=32` random chars)
- [ ] Configure `AUTH_DEMO_USERS_JSON` or `API_KEYS` (dev demo credentials are disabled in production)
- [ ] Set strong `POSTGRES_PASSWORD` and `REDIS_PASSWORD`
- [ ] Set `CORS_ALLOWED_ORIGINS` to the exact production dashboard origin(s)
- [ ] Keep `TWILIO_VALIDATE_SIGNATURE=true` and `AUTH_ENABLED=true`
- [ ] Run `alembic upgrade head` during release rollout
- [ ] Scrape `/metrics` with Prometheus and configure alerts on `/readyz`
- [ ] Set `TTS_PROVIDER=edge` (or `kokoro` with `local-models` extra) and `STARTUP_WARM_MODELS=true`
