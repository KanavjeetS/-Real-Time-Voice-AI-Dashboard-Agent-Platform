# Deploy Bilingual Voice Agent (Split Cloud: Vercel + Railway/Render)

Vercel serverless functions do not support persistent Twilio Media Streams WebSockets or background Redis workers, so the stack splits across two hosts:

| Component | Host | Why |
|---|---|---|
| **Dashboard** (Next.js) | **Vercel** | Static/SSR UI and global CDN |
| **Voice API** (FastAPI + Twilio WS) | **Railway** or **Render** | Long-lived WebSockets, Python 3.12, `ffmpeg` + Edge TTS |
| **Database** | Managed PostgreSQL (e.g. Supabase / Neon) | `alembic upgrade head` compatible |
| **Redis** | Managed Redis (e.g. Upstash / Redis Cloud) | Job queue + conversation memory |

---

## 1. Deploy Voice API (Railway — Recommended)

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
   | `LLM_PROVIDER` | `groq` (with `GROQ_API_KEY`) or `offline` |
   | `STT_PROVIDER` | `deepgram` / `groq` or `offline` |
   | `TTS_PROVIDER` | `edge` (default in `Dockerfile` with `ffmpeg`) or `offline` |
   | `TWILIO_ACCOUNT_SID` / `TWILIO_AUTH_TOKEN` / `TWILIO_PHONE_NUMBER` | Live Twilio credentials |
   | `TWILIO_WEBHOOK_BASE_URL` | `https://<railway-domain>.up.railway.app` (no trailing slash) |
   | `TWILIO_VALIDATE_SIGNATURE` | `true` |

3. Generate the public Railway domain and set `TWILIO_WEBHOOK_BASE_URL` to match it exactly.

---

## 2. Deploy Dashboard (Vercel)

1. Import the repository in Vercel and set **Root Directory** to `frontend`.
2. Configure build-time environment variables:

   ```env
   NEXT_PUBLIC_API_URL=https://<your-railway-api>.up.railway.app
   NEXT_PUBLIC_WS_URL=wss://<your-railway-api>.up.railway.app
   ```

3. Deploy and verify `https://<project>.vercel.app`.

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
| **Twilio Webhooks** | `ngrok http 18081` | `ngrok http 18081` | Railway public URL |
