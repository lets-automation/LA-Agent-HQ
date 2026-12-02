"""Async SQLAlchemy engine/session management."""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any

from sqlalchemy import event
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker, create_async_engine

from app.config import get_settings

_engine: AsyncEngine | None = None
_sessionmaker: async_sessionmaker[AsyncSession] | None = None


def _sqlite_like_postgres(engine: AsyncEngine) -> None:
    """SQLite (dev/tests) only enforces foreign keys (and ON DELETE CASCADE) when asked, per connection."""
    if engine.dialect.name == "sqlite":

        @event.listens_for(engine.sync_engine, "connect")
        def _fk_on(dbapi_conn: Any, _record: Any) -> None:
            cur = dbapi_conn.cursor()
            cur.execute("PRAGMA foreign_keys=ON")
            cur.close()


def _engine_options(url: str) -> dict[str, object]:
    """Explicit pool size, and on Postgres server-side timeouts so a stuck query or a forgotten open transaction
    can't hold rows or connections forever."""
    opts: dict[str, object] = {"pool_pre_ping": True}
    if url.startswith("postgresql"):
        s = get_settings()
        opts |= {"pool_size": s.db_pool_size, "max_overflow": s.db_max_overflow, "pool_timeout": 10, "pool_recycle": 1800,
                 "connect_args": {"server_settings": {"statement_timeout": str(s.db_statement_timeout_ms),
                                                      "idle_in_transaction_session_timeout": "300000"}}}  # fmt: skip
    return opts


def get_engine() -> AsyncEngine:
    """Process-wide async engine (created on first use)."""
    global _engine, _sessionmaker
    if _engine is None:
        _engine = create_async_engine(get_settings().database_url, **_engine_options(get_settings().database_url))
        _sqlite_like_postgres(_engine)
        _sessionmaker = async_sessionmaker(_engine, expire_on_commit=False)
    return _engine


def set_engine(engine: AsyncEngine) -> None:
    """Swap the engine (tests)."""
    global _engine, _sessionmaker
    _sqlite_like_postgres(engine)
    _engine = engine
    _sessionmaker = async_sessionmaker(engine, expire_on_commit=False)


def sessionmaker() -> async_sessionmaker[AsyncSession]:
    get_engine()
    assert _sessionmaker is not None
    return _sessionmaker


async def get_db() -> AsyncIterator[AsyncSession]:
    """FastAPI dependency: one session per request."""
    async with sessionmaker()() as session:
        yield session
