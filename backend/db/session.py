import os
from typing import AsyncGenerator
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import declarative_base

DEFAULT_DATABASE_URL = "postgresql+asyncpg://postgres:postgres@localhost:5432/postgres"
PGBOUNCER_CONNECT_ARGS = {
    "statement_cache_size": 0,
    "prepared_statement_cache_size": 0,
}
POOL_SIZE = 5
MAX_OVERFLOW = 3
POOL_RECYCLE = 180


def normalize_database_url(url: str) -> str:
    """Normalize libpq/Neon Postgres URLs for SQLAlchemy asyncpg."""
    normalized = url
    if normalized.startswith("postgresql://"):
        normalized = normalized.replace("postgresql://", "postgresql+asyncpg://", 1)
    elif normalized.startswith("postgres://"):
        normalized = normalized.replace("postgres://", "postgresql+asyncpg://", 1)

    if not normalized.startswith("postgresql+asyncpg://"):
        return normalized

    parts = urlsplit(normalized)
    if not parts.query:
        return normalized

    params = parse_qsl(parts.query, keep_blank_values=True)
    has_ssl = any(k == "ssl" for k, _ in params)
    rewritten: list[tuple[str, str]] = []
    changed = False

    for key, value in params:
        if key == "sslmode":
            changed = True
            if not has_ssl:
                rewritten.append(("ssl", value))
                has_ssl = True
            continue
        if key == "channel_binding":
            # asyncpg.connect() does not accept libpq's channel_binding keyword.
            changed = True
            continue
        rewritten.append((key, value))

    if not changed:
        return normalized

    return urlunsplit(parts._replace(query=urlencode(rewritten)))


def build_engine(url: str | None = None) -> AsyncEngine:
    """Create an AsyncEngine tuned for Neon Serverless Postgres PgBouncer pooling."""
    normalized = normalize_database_url(
        url if url is not None else os.environ.get("DATABASE_URL", DEFAULT_DATABASE_URL)
    )
    connect_args = (
        dict(PGBOUNCER_CONNECT_ARGS)
        if normalized.startswith("postgresql+asyncpg://")
        else {}
    )
    return create_async_engine(
        normalized,
        pool_size=POOL_SIZE,
        max_overflow=MAX_OVERFLOW,
        pool_recycle=POOL_RECYCLE,
        # Avoid paying an extra cross-region SELECT 1 RTT (~300ms+) on every checkout;
        # pool_recycle=180 retires idle connections before Neon's ~5m idle timeout.
        pool_pre_ping=False,
        connect_args=connect_args,
        echo=False,
    )


DATABASE_URL = normalize_database_url(
    os.environ.get("DATABASE_URL", DEFAULT_DATABASE_URL)
)

engine = build_engine(DATABASE_URL)

AsyncSessionLocal = async_sessionmaker(
    bind=engine,
    class_=AsyncSession,
    expire_on_commit=False,
)

Base = declarative_base()


async def get_db() -> AsyncGenerator[AsyncSession, None]:
    async with AsyncSessionLocal() as session:
        try:
            yield session
        finally:
            await session.close()
