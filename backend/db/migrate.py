"""Idempotent SQL migration runner for Neon Serverless Postgres.

Usage:
    python -m db.migrate
"""

import asyncio
import os
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import asyncpg

MIGRATIONS_DIR = Path(__file__).resolve().parent / "migrations"

SCHEMA_MIGRATIONS_DDL = """
CREATE TABLE IF NOT EXISTS schema_migrations (
    version TEXT PRIMARY KEY,
    applied_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
"""


def discover_migrations(migrations_dir: Path = MIGRATIONS_DIR) -> list[str]:
    """Return sorted SQL migration filenames in migrations_dir."""
    if not migrations_dir.exists():
        return []
    return sorted(
        entry.name
        for entry in migrations_dir.iterdir()
        if entry.is_file() and entry.suffix == ".sql"
    )


def to_asyncpg_dsn(url: str) -> str:
    """Convert postgres://, postgresql://, or postgresql+asyncpg:// URL to asyncpg DSN.

    Raw asyncpg DSNs parse libpq-style `sslmode=...` (whereas SQLAlchemy's asyncpg
    dialect maps query params to `asyncpg.connect(ssl=...)`). Any unknown params
    like `ssl` or `channel_binding` in a raw asyncpg DSN are sent as Postgres
    `server_settings` and fail on connect, so normalize them cleanly.
    """
    dsn = url
    if dsn.startswith("postgresql+asyncpg://"):
        dsn = "postgresql://" + dsn[len("postgresql+asyncpg://") :]
    elif dsn.startswith("postgres://"):
        dsn = "postgresql://" + dsn[len("postgres://") :]

    parts = urlsplit(dsn)
    if not parts.query:
        return dsn

    params = parse_qsl(parts.query, keep_blank_values=True)
    has_sslmode = any(k == "sslmode" for k, _ in params)
    rewritten: list[tuple[str, str]] = []
    changed = False

    for key, value in params:
        if key == "ssl":
            changed = True
            if not has_sslmode:
                rewritten.append(("sslmode", value))
                has_sslmode = True
            continue
        if key in ("channel_binding", "prepared_statement_cache_size"):
            changed = True
            continue
        rewritten.append((key, value))

    if not changed:
        return dsn

    return urlunsplit(parts._replace(query=urlencode(rewritten)))


async def apply_migrations(
    conn: Any,
    migrations_dir: Path = MIGRATIONS_DIR,
) -> list[str]:
    """Apply pending SQL migrations, each wrapped in its own transaction."""
    await conn.execute(SCHEMA_MIGRATIONS_DDL)
    rows = await conn.fetch("SELECT version FROM schema_migrations")
    applied_versions = {row["version"] for row in rows}

    newly_applied: list[str] = []
    for filename in discover_migrations(migrations_dir):
        if filename in applied_versions:
            continue
        sql = (migrations_dir / filename).read_text(encoding="utf-8")
        # Uses raw asyncpg simple query protocol so multi-statement scripts and
        # DO $$ ... END $$; blocks execute intact inside a single transaction.
        async with conn.transaction():
            await conn.execute(sql)
            await conn.execute(
                "INSERT INTO schema_migrations (version) VALUES ($1)",
                filename,
            )
        newly_applied.append(filename)

    return newly_applied


async def run_migrations(
    database_url: str | None = None,
    migrations_dir: Path = MIGRATIONS_DIR,
) -> list[str]:
    """Connect to DATABASE_URL (PgBouncer-safe) and apply pending migrations."""
    url = database_url or os.environ.get("DATABASE_URL")
    if not url:
        raise RuntimeError(
            "DATABASE_URL environment variable is required to run migrations"
        )

    dsn = to_asyncpg_dsn(url)
    conn = await asyncpg.connect(dsn, statement_cache_size=0)
    try:
        return await apply_migrations(conn, migrations_dir=migrations_dir)
    finally:
        await conn.close()


def main() -> None:
    applied = asyncio.run(run_migrations())
    if applied:
        print(f"Applied {len(applied)} migration(s): {', '.join(applied)}")
    else:
        print("Applied 0 migrations (schema is up to date).")


if __name__ == "__main__":
    main()
