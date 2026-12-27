# Documentation

Technical documentation for **Bilingual Voice Agent**. Current candidate: synthetic-only call paths; live carrier disabled. Read [contact permissions](contact-permissions.md) and [verification limits](voice-verification.md) first.

## Architecture, Operations & Deployment

| Document | Description |
|---|---|
| **[design.md](./design.md)** | 1–2 page FDE design doc — goals, alternatives, security/RBAC, voice pipeline, risks |
| **[ARCHITECTURE.md](./ARCHITECTURE.md)** | Technical architecture — context diagrams, 4-layer model, call lifecycle, data model |
| **[runbook.md](./runbook.md)** | Incident response runbook — "Calls Failing", "Latency High", Deepgram watchdog, barge-in, circuit breakers, PromQL |
| **[DEPLOYMENT.md](./DEPLOYMENT.md)** | Zero-key Docker Compose (`18081`/`13000`), CLI demo, Alembic migrations, RBAC env vars |
| **[VERCEL_DEPLOY.md](./VERCEL_DEPLOY.md)** | Split deployment — Vercel dashboard + Railway/Render WebSocket API |
| **[LATENCY.md](./LATENCY.md)** | Performance SLOs, metrics, and optimization strategies |
| **[audit.md](./audit.md)** | Phase 1 technical audit findings and security/reliability remediations |
| **[adr/](./adr/)** | Architecture Decision Records (`0001`–`0006`) |

## Quick Links

- Repository root: [../README.md](../README.md)
- Security policy: [../SECURITY.md](../SECURITY.md)
- Database DDL: [../scripts/init_db.sql](../scripts/init_db.sql)
- Alembic migrations: [../alembic/](../alembic/)
- Environment template: [../.env.example](../.env.example)
- OpenAPI contract: [./openapi.json](./openapi.json)
