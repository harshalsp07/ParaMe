"""TDD tests for WP-8 safe split RLS policies (zero NULL leak) and PgBouncer SET LOCAL helper."""

from __future__ import annotations

import sys
import uuid
from pathlib import Path
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
BACKEND_DIR = REPO_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from db.tenant import with_tenant_db


def test_migration_0007_has_no_null_leak_rls_and_backfills_before_not_null():
    sql = (BACKEND_DIR / "db" / "migrations" / "0007_multitenancy_consent_and_billing.sql").read_text(
        encoding="utf-8"
    )
    assert "tenant_id IS NULL OR" not in sql
    assert "visibility = 'public'" in sql
    assert "NULLIF(current_setting('app.current_tenant_id', true), '')::uuid" in sql
    assert "FOR SELECT" in sql
    assert "FOR INSERT" in sql or "FOR ALL" in sql
    # Backfill UPDATE appears before any SET NOT NULL.
    assert sql.index("UPDATE persona_memories") < sql.index("SET NOT NULL")


@pytest.mark.asyncio
async def test_with_tenant_db_executes_set_local_inside_transaction():
    executed: list[tuple[str, dict[str, Any]]] = []
    in_tx = False

    class _Tx:
        async def __aenter__(self):
            nonlocal in_tx
            in_tx = True
            return self

        async def __aexit__(self, exc_type, exc, tb):
            nonlocal in_tx
            in_tx = False
            return False

    class _FakeDb:
        def begin(self):
            return _Tx()

        async def execute(self, stmt, params=None):
            assert in_tx is True, "SET LOCAL must execute inside an explicit transaction"
            executed.append((str(stmt), dict(params or {})))

    tid = str(uuid.uuid4())
    async with with_tenant_db(_FakeDb(), tid):
        pass

    assert executed
    stmt_sql = executed[0][0].lower()
    assert "set_config('app.current_tenant_id'" in stmt_sql
    assert "true)" in stmt_sql
    assert executed[0][1]["tid"] == tid
