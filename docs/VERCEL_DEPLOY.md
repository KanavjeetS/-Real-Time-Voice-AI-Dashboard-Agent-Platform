# Deployment architecture (private staging only: Vercel + Railway/Render)

**This candidate is not production-ready.** Live carrier initiation, transfer and media are hard-disabled, and the known consent/ASR evaluation gaps remain. These are architecture notes, not authorization to deploy or configure real provider credentials.

Vercel serverless functions do not support persistent Twilio Media Streams WebSockets or background Redis workers, so the stack splits across two hosts:

| Component | Host | Why |
|---|---|---|
| **Dashboard** (Next.js) | **Vercel** | Static/SSR UI and global CDN |
| **Voice API** (FastAPI + Twilio WS) | **Railway** or **Render** | Long-lived synthetic WebSockets and Python 3.12 |
| **Database** | Managed PostgreSQL (e.g. Supabase / Neon) | `alembic upgrade head` compatible |
| **Redis** | Managed Redis (e.g. Upstash / Redis Cloud) | Job queue + conversation memory |

---

## 1. Isolated private staging configuration (not executed)

1. Create a Railway project from the GitHub repository; Railway builds `Dockerfile` via `railway.toml` (`EXPOSE 8080`, healthcheck `/health`).
2. Configure environment variables (never commit `.env`):

   | Variable | Example / Requirement |
   |---|---|
   | `APP_ENV` | `production` |
   | `SECRET_KEY` | `>=32` character random secret |
   | `AUTH_ENABLED` | `true` |
   | `AUTH_DEMO_USERS_JSON` | `[{"username":"admin","password":"...","role":"admin"}]` |
   | `CORS_ALLOWED_ORIGINS` | `https://<your-app>.vercel.app` |
   | `DATABASE_URL` | `postgresql+asyncpg://<user>:<password>@<host>:5432/<db>` |
   | `REDIS_URL` | Managed Redis URL |
   | `USE_DATABASE` | `true` |
   | `LLM_PROVIDER` | `offline` |
   | `STT_PROVIDER` | `offline` |
   | `TTS_PROVIDER` | `offline` |
   | `TWILIO_MODE` | `offline`; no real carrier credentials |
   | `CONTACT_VERIFIER_KEY` | Independently controlled synthetic verifier only; absent means offline REST dial unavailable |
   | `TWILIO_WEBHOOK_BASE_URL` | `https://<railway-domain>.up.railway.app` (no trailing slash) |
   | `TWILIO_VALIDATE_SIGNATURE` | `true` |

3. Use only an isolated protected staging origin with synthetic data. Never expose a carrier webhook. The production-deploy shortcut is intentionally disabled.

---

## 2. Dashboard architecture (not a production deployment instruction)

1. Import the repository in Vercel and set **Root Directory** to `frontend`.
2. Configure build-time environment variables:

   ```env
   NEXT_PUBLIC_API_URL=https://<your-railway-api>.up.railway.app
   NEXT_PUBLIC_WS_URL=wss://<your-railway-api>.up.railway.app
   ```

3. If separately authorized, verify a protected non-production preview only; do not promote production.

---

## 3. Verify Deployment

- `curl -sf https://<api-host>/readyz` returns `200` (`status: ready`).
- Log into the Vercel dashboard using an account from `AUTH_DEMO_USERS_JSON`.
- Check the **Simulator & System** tab or run `python scripts/demo.py --base-url https://<api-host> --calls 5` (with `--username` / `--password`).

---

## 4. Local vs Production Ports

| Component | Local Docker Compose | Local Dev | Production |
|---|---|---|---|
| **Dashboard** | `http://localhost:13000` | `npm run dev -- -p 13000` | Vercel URL |
| **API + WS** | `http://localhost:18081` | `uvicorn main:app --app-dir backend --port 18081` | Railway URL |
| **Media protocol** | Signed local simulator | Signed local simulator | Live carrier disabled |
