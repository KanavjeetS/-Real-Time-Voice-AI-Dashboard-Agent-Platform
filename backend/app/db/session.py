"""AI Calling Agent — Async Database Session (PostgreSQL + SQLite)."""

from __future__ import annotations

from collections.abc import AsyncGenerator
from typing import Any, cast

import structlog
from sqlalchemy import Table, inspect
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import DeclarativeBase

from app.core.config import settings
from app.core.errors import DB_ERRORS

log = structlog.get_logger()


def _prepare_database_url(url: str) -> tuple[str, dict[str, Any], bool]:
    """Normalize URL for asyncpg/aiosqlite and extract driver connect_args."""
    connect_args: dict[str, Any] = {}
    cleaned = url.strip()
    if "sslmode=require" in cleaned:
        cleaned = cleaned.replace("?sslmode=require", "").replace("&sslmode=require", "")
        connect_args["ssl"] = True
    if cleaned.startswith("postgresql://"):
        cleaned = cleaned.replace("postgresql://", "postgresql+asyncpg://", 1)
    elif cleaned.startswith("sqlite:///"):
        cleaned = cleaned.replace("sqlite:///", "sqlite+aiosqlite:///", 1)
    is_sqlite = cleaned.startswith("sqlite")
    if is_sqlite:
        connect_args["check_same_thread"] = False
        connect_args["timeout"] = 30.0
    return cleaned, connect_args, is_sqlite


class Base(DeclarativeBase):
    """Declarative SQLAlchemy base."""


engine: AsyncEngine | None = None
AsyncSessionLocal: async_sessionmaker[AsyncSession] | None = None


def _tables_to_create(sync_conn: Connection) -> list[Table]:
    """Create missing CRM/compliance tables; preserve pre-owned Supabase leads table."""
    from app.models.call import (
        Agent,
        Call,
        CallbackBooking,
        CallTurn,
        ContactPermission,
        ContactReview,
        ContactSessionClosure,
        ContactState,
        DNCEntry,
        Lead,
    )

    insp = inspect(sync_conn)
    pending: list[Table] = []

    for model in (
        Agent,
        Call,
        CallTurn,
        DNCEntry,
        ContactReview,
        ContactState,
        ContactPermission,
        ContactSessionClosure,
        CallbackBooking,
    ):
        if not insp.has_table(model.__tablename__):
            pending.append(cast(Table, model.__table__))

    if not insp.has_table("leads"):
        pending.append(cast(Table, Lead.__table__))
    else:
        log.info(
            "db.leads_table_exists",
            note="Skipping leads DDL (often shared schema)",
        )

    return pending


async def init_db(database_url: str | None = None) -> None:
    """Initialize async DB engine and create missing tables."""
    global engine, AsyncSessionLocal

    if engine is not None:
        await close_db()

    target_url = database_url if database_url is not None else settings.DATABASE_URL
    if not target_url.strip() or (database_url is None and not settings.db_configured):
        log.warning("db.disabled", reason="DATABASE_URL not set or USE_DATABASE=false")
        return

    db_url, connect_args, is_sqlite = _prepare_database_url(target_url)
    engine_kwargs: dict[str, Any] = {
        "connect_args": connect_args,
        "echo": settings.APP_ENV == "development" and False,
    }
    if not is_sqlite:
        engine_kwargs.update(
            {
                "pool_size": 10,
                "max_overflow": 20,
                "pool_timeout": 30,
                "pool_recycle": 1800,
            }
        )

    engine = create_async_engine(db_url, **engine_kwargs)
    AsyncSessionLocal = async_sessionmaker(
        engine,
        class_=AsyncSession,
        expire_on_commit=False,
        autocommit=False,
        autoflush=False,
    )

    try:
        async with engine.begin() as conn:

            def _setup(sync_conn: Connection) -> None:
                tables = _tables_to_create(sync_conn)
                if tables:
                    Base.metadata.create_all(sync_conn, tables=tables)
                    log.info("db.tables_created", tables=[t.name for t in tables])
                else:
                    log.info("db.tables_up_to_date")

            await conn.run_sync(_setup)
        log.info("db.initialized", dialect="sqlite" if is_sqlite else "postgres")
    except DB_ERRORS as exc:
        log.warning(
            "db.create_tables_skipped",
            error=str(exc),
            hint="Use Docker Postgres, SQLite, or run alembic upgrade head",
        )


async def close_db() -> None:
    """Dispose active DB engine and reset session factory."""
    global engine, AsyncSessionLocal
    if engine is not None:
        await engine.dispose()
        engine = None
        AsyncSessionLocal = None
        log.info("db.closed")


async def get_db() -> AsyncGenerator[AsyncSession, None]:
    """FastAPI dependency yielding an async DB session."""
    if AsyncSessionLocal is None:
        raise RuntimeError("Database not initialized. Set USE_DATABASE=true and DATABASE_URL.")
    async with AsyncSessionLocal() as session:
        try:
            yield session
            await session.commit()
        except BaseException:
            # Roll back on any failure (including cancellation), then re-raise unchanged.
            await session.rollback()
            raise
        finally:
            await session.close()
