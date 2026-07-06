"""Async SQLAlchemy plumbing.

`create_all` is used (not Alembic) — this is a demo/edge system, schema is
small and stable. The engine is created lazily; tests can swap
``DATABASE_URL`` to a SQLite/Postgres test instance.
"""
from __future__ import annotations

from collections.abc import AsyncIterator
from functools import lru_cache

from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import DeclarativeBase

from .config import settings


class Base(DeclarativeBase):
    """Declarative base for all ORM models."""


# The async engine binds a DB driver (asyncpg) the moment it's created. Build
# it lazily so importing this package — e.g. to unit-test the engine loop or
# the pure agents — doesn't require the driver or a live database. Nothing
# touches the DB until something actually opens a session.
@lru_cache(maxsize=1)
def get_engine() -> AsyncEngine:
    return create_async_engine(
        settings.database_url,
        echo=False,
        pool_pre_ping=True,
        pool_size=5,
        max_overflow=5,
    )


@lru_cache(maxsize=1)
def _sessionmaker() -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(
        get_engine(), expire_on_commit=False, class_=AsyncSession
    )


def SessionLocal() -> AsyncSession:
    """Open a new async session. Call-compatible with the previous
    ``async_sessionmaker`` binding: ``async with SessionLocal() as session``."""
    return _sessionmaker()()


async def get_session() -> AsyncIterator[AsyncSession]:
    """FastAPI dependency yielding a scoped async session."""
    async with SessionLocal() as session:
        yield session


async def init_db() -> None:
    """Create tables. Safe to call on every startup (CREATE IF NOT EXISTS)."""
    # Import so models register on Base.metadata before create.
    from . import models  # noqa: F401

    async with get_engine().begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
