<div align="center">

[What has actually been verified: signed local protocol sessions, native quotas, durable one-shot consent gates and speech evidence](docs/voice-verification.md). **Research candidate: live telephone initiation, media and transfer are disabled.** The Nov 30 simulator tables below are historical development data, not a multilingual consent benchmark.

# AI Calling Agent

### Real-time voice AI protocol, CRM, and synthetic-call analytics

[![Next.js](https://img.shields.io/badge/Next.js-16-000?style=for-the-badge&logo=nextdotjs&logoColor=white)](https://nextjs.org/)
[![FastAPI](https://img.shields.io/badge/FastAPI-Python-009688?style=for-the-badge&logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com/)
[![Twilio](https://img.shields.io/badge/Twilio-Voice-F22F46?style=for-the-badge&logo=twilio&logoColor=white)](https://www.twilio.com/)
[![Groq](https://img.shields.io/badge/Groq-LLM%20%2B%20STT-f55036?style=for-the-badge)](https://groq.com/)
[![License: MIT](https://img.shields.io/badge/License-MIT-violet?style=for-the-badge)](LICENSE)

**[Existing deployed frontend (previous release, not this candidate)](https://calling-ai-agent-ten.vercel.app)** · **[Technical Architecture](docs/ARCHITECTURE.md)** · **[Documentation](docs/README.md)** · **[Deploy Guide](docs/VERCEL_DEPLOY.md)**


---

## Overview

**AI Calling Agent** is a bilingual voice-agent platform for **English and Hindi**. A Next.js dashboard demonstrates the signed Media Streams protocol; a FastAPI WebSocket connects transcription, dialogue, and speech synthesis in offline simulation. Actual caller consent and carrier performance have not been validated. An administrator must independently verify a one-shot contact permission even for the offline dial stub; no unknown or reused permission is accepted.

For an engineering review, start with the [voice pipeline](docs/ARCHITECTURE.md#6-real-time-voice-pipeline) and the [latency measurement guide](docs/LATENCY.md). The numbers in that guide are targets or illustrative examples, not verified production benchmarks.

| Capability | Detail |
|------------|--------|
| **Voice pipeline** | Signed Twilio-compatible local Media Streams → STT → LLM → TTS with barge-in |
| **Intelligence** | State machine, objections, intent scoring, escalation |
| **Engineering** | PostgreSQL/SQLite CRM, attributed permission audit, durable contact safeguards |
| **Scale** | Redis queue, background workers, Prometheus metrics |

---

## Technical architecture

The conceptual platform is a **four-layer voice AI system** (carrier and external-provider paths shown below are architectural intent, not enabled or validated in this candidate): real-time telephony (Twilio + WebSocket), agentic dialogue (state machine + memory), enterprise CRM (PostgreSQL), and async scale-out (Redis workers + Prometheus).

```mermaid
flowchart TB
    subgraph Presentation
        FE[Next.js Dashboard · Vercel]
    end
    subgraph Application
        API[FastAPI Voice API · Railway]
        WRK[Background Workers]
    end
    subgraph Intelligence
        STT[Groq Whisper]
        LLM[Groq Llama]
        TTS[Kokoro TTS]
    end
    subgraph Data
        PG[(PostgreSQL)]
        RD[(Redis)]
    end
    TW[Twilio PSTN]

    FE -->|REST| API
    API <-->|Media Stream WSS| TW
    API --> STT & LLM & TTS
    API --> PG & RD
    WRK --> RD & PG
    TW --> Customer((Customer))
```

| Layer | Responsibility | Docs |
|-------|----------------|------|
| **L1 — Voice** | 8 kHz audio, STT, TTS, barge-in | [Architecture §6](docs/ARCHITECTURE.md#6-real-time-voice-pipeline) |
| **L2 — Intelligence** | States, objections, intent, escalation | [Architecture §7](docs/ARCHITECTURE.md#7-conversation-intelligence) |
| **L3 — Enterprise** | CRM, analytics, Slack alerts | [Architecture §8–9](docs/ARCHITECTURE.md#8-data-architecture) |
| **L4 — Scale** | Job queue, metrics, tracing | [Architecture §10–11](docs/ARCHITECTURE.md#10-background-processing) |

**Full specification (diagrams, sequence flows, API catalog, ER model, security):**  
👉 **[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)**

---

## Quick start (local)

```bash
git clone https://github.com/KanavjeetS/-Real-Time-Voice-AI-Dashboard-Agent-Platform.git
cd ./-Real-Time-Voice-AI-Dashboard-Agent-Platform
cp .env.example .env
# Set distinct POSTGRES_PASSWORD and REDIS_PASSWORD values in .env.
# Keep all providers offline. Do not add real customer or carrier credentials.
docker compose config --quiet
docker compose up --build
```

| Service | URL |
|---------|-----|
| Dashboard | http://localhost:13000 |
| API | http://localhost:18081 |
| Health | http://localhost:18081/health |

## Verify local startup

From a second terminal, run `curl -fsS http://localhost:18081/health`. This checks API startup without placing a call; it does not validate speech quality, latency, or provider connectivity.

For end-to-end testing run the [offline simulator](docs/DEPLOYMENT.md). The REST dial stub additionally requires a verified one-shot receipt; see [contact permission protocol](docs/contact-permissions.md). Do not use real phone numbers, carrier credentials, recordings or customer data. Do not commit `.env`.

---

## Deployment architecture (private staging only; no production promotion)

| Component | Host |
|-----------|------|
| Dashboard | **Vercel** |
| Voice API | **Railway** or **Render** |
| Database | **Supabase** |
| Cache / queue | **Redis Cloud** |

Full walkthrough: **[docs/VERCEL_DEPLOY.md](docs/VERCEL_DEPLOY.md)**

---

## Environment

See [`.env.example`](.env.example). Use `TWILIO_MODE=offline` and offline STT, LLM, and TTS. The explicit REST dial stub is disabled without a separately configured `CONTACT_VERIFIER_KEY` and a fresh signed receipt; it can never reach a live carrier in this candidate. The signed synthetic transport simulator does not claim human consent. [Human read-speech results](evals/human_speech/README.md) show substantial recognition errors and an incomplete larger-model arm.

---

## Project structure

```
├── frontend/              # Next.js operator dashboard
├── backend/
│   ├── app/api/routes/    # REST + Twilio WebSocket
│   ├── app/conversation/  # Dialogue orchestration (Layer 2)
│   ├── app/services/      # STT, LLM, TTS, CRM
│   ├── app/workers/       # Async jobs (Layer 4)
│   └── app/observability/ # Latency + Prometheus
├── docs/
│   ├── ARCHITECTURE.md    # ★ Primary technical reference
│   ├── DEPLOYMENT.md
│   ├── LATENCY.md
│   └── VERCEL_DEPLOY.md
├── scripts/init_db.sql
├── Dockerfile
└── docker-compose.yml
```

---

## Evaluation results

The tables below are generated by `evals/render_readme.py` from the result files in `evals/results/`. CI runs the script with `--check`, so these numbers cannot drift from the saved evidence.

<!-- eval-tables:start -->
### Intent calibration, held-out test6 (80 items, evaluated 2026-11-30)

Split note: pre-registered 2026-11-30; refit uses dev out-of-fold, test4 and test5; touched once.

Macro F1: **0.6824**. Decision: **adopt refit**, under the rule "adopt refit if ECE(refit) - ECE(prior) <= 0.02".

| Metric | Raw | Prior calibration | Refit calibration |
| --- | ---: | ---: | ---: |
| Expected calibration error (ECE) | 0.4069 | 0.1163 | 0.1256 |
| Log loss | 1.4634 | 0.9892 | 0.9695 |
| Brier score | 0.6621 | 0.4659 | 0.4601 |

Paired ECE difference, refit minus prior: 0.0093 (95% CI -0.0581 to 0.0791).

| Escalation gate | Prior | Refit |
| --- | ---: | ---: |
| Items at or above gate | 25 | 34 |
| Precision at gate | 0.880 | 0.824 |
| High-ticket precision at gate | 1.000 | 0.875 |

### Offline call simulator, smoke run (10 calls per system, 1 seed, evaluated 2026-11-30)

Simulated caller audio over the real WebSocket pipeline. Not a measurement of live PSTN calls. The sample is 10 calls per system, so the rates are indicative only.

| System | Calls | Errors | Task completion | Slot accuracy | State compliance | DNC compliance | p50 turn latency (ms) | p95 turn latency (ms) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `B0_no_state_guidance` | 10 | 0 | 0.0% | 0.0% | 60.0% | 90.0% | 125 | 250 |
| `B1_keyword_bot` | 10 | 0 | 20.0% | 0.0% | 90.0% | 90.0% | 171 | 343 |
| `A0_no_barge_in_ablation` | 10 | 0 | 60.0% | 100.0% | 60.0% | 90.0% | 452 | 702 |
| `S0_fde_upgraded` | 10 | 0 | 80.0% | 100.0% | 60.0% | 90.0% | 327 | 453 |

Live checks not run because credentials are required: live_deepgram_streaming_wer, live_groq_llm_whisper, live_twilio_pstn.
<!-- eval-tables:end -->

---

## License

MIT — see [LICENSE](LICENSE).
