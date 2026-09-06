"""PgBouncer-safe transaction-scoped tenant RLS context helper."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from sqlalchemy import text


def _has_real_bind(db: Any) -> bool:
    get_bind = getattr(db, "get_bind", None)
    if not callable(get_bind):
        return False
    try:
        return get_bind() is not None
    except Exception:
        return False


async def set_tenant_local(
    db: Any,
    tenant_id: str | uuid.UUID,
    *,
    force: bool = False,
) -> None:
    """Apply transaction-local app.current_tenant_id via set_config(..., true).

    Uses PostgreSQL's parameterized ``set_config`` (``is_local = true``) because
    ``SET LOCAL var = $1`` is rejected by asyncpg/PostgreSQL grammar.
    Skips mock sessions without a real SQLAlchemy bind unless ``force=True``.
    """
    if not force and not _has_real_bind(db):
        return
    parsed = str(uuid.UUID(str(tenant_id)))
    await db.execute(
        text("SELECT set_config('app.current_tenant_id', :tid, true)"),
        {"tid": parsed},
    )


@asynccontextmanager
async def with_tenant_db(db: Any, tenant_id: str | uuid.UUID) -> AsyncIterator[Any]:
    """Run queries inside an explicit transaction with transaction-local tenant RLS context."""
    async with db.begin():
        await set_tenant_local(db, tenant_id, force=True)
        yield db
