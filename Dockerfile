# ─────────────────────────────────────────────────────────────────
#  Bilingual Voice Agent — Multi-Stage Production Dockerfile
#  Python 3.12-slim + pinned uv.lock deps + non-root appuser
# ─────────────────────────────────────────────────────────────────

# ── Stage 1: builder ──────────────────────────────────────────────
FROM python:3.12-slim AS builder

WORKDIR /build

RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential \
    libsndfile1-dev \
    && rm -rf /var/lib/apt/lists/*

RUN pip install --no-cache-dir uv

COPY pyproject.toml uv.lock ./
RUN uv export --frozen --no-dev --no-emit-project -o requirements.lock && \
    pip install --prefix=/install --no-cache-dir -r requirements.lock

# ── Stage 2: production ───────────────────────────────────────────
FROM python:3.12-slim AS production

WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends \
    libsndfile1 \
    curl \
    ffmpeg \
    && rm -rf /var/lib/apt/lists/*

COPY --from=builder /install /usr/local

RUN useradd -m -u 1000 appuser && \
    chown -R appuser:appuser /app

COPY --chown=appuser:appuser pyproject.toml alembic.ini ./
COPY --chown=appuser:appuser alembic/ ./alembic/
COPY --chown=appuser:appuser backend/ ./backend/
COPY --chown=appuser:appuser simulator/ ./simulator/
COPY --chown=appuser:appuser evals/ ./evals/
COPY --chown=appuser:appuser scripts/ ./scripts/

ENV PYTHONPATH="/app:/app/backend" \
    PYTHONUNBUFFERED=1 \
    PYTHONUTF8=1

USER appuser

EXPOSE 8080

HEALTHCHECK --interval=15s --timeout=5s --start-period=30s --retries=5 \
    CMD sh -c 'curl -sf "http://localhost:${PORT:-8080}/health" || exit 1'

CMD ["sh", "-c", "alembic upgrade head && exec uvicorn main:app --app-dir /app/backend --host 0.0.0.0 --port ${PORT:-8080} --workers 1"]
