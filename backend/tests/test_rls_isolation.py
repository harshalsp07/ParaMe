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


def test_migrations_0015_0018_0019_0020_public_read_and_strict_write_rls():
    m0015 = (BACKEND_DIR / "db" / "migrations" / "0015_twin_3d_assets_and_wardrobe.sql").read_text(encoding="utf-8")
    m0018 = (BACKEND_DIR / "db" / "migrations" / "0018_live_pulse_presence.sql").read_text(encoding="utf-8")
    m0019 = (BACKEND_DIR / "db" / "migrations" / "0019_public_postcard_stage_rls.sql").read_text(encoding="utf-8")
    m0020 = (BACKEND_DIR / "db" / "migrations" / "0020_public_assets_pulse_rls.sql").read_text(encoding="utf-8")

    for name, sql in (("0015", m0015), ("0018", m0018), ("0019", m0019), ("0020", m0020)):
        assert "tenant_id IS NULL OR" not in sql, f"{name} must not leak NULL tenant rows"
        assert "NULLIF(current_setting('app.current_tenant_id', true), '')::uuid" in sql
        assert "IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'parame_app')" in sql

    assert "ENABLE ROW LEVEL SECURITY" in m0015
    assert "ENABLE ROW LEVEL SECURITY" in m0018
    assert "postcards_select_policy" in m0019
    assert "multi_twin_sessions_select_policy" in m0019

    for policy in (
        "DROP POLICY IF EXISTS twin_3d_assets_tenant_policy ON twin_3d_assets;",
        "CREATE POLICY twin_3d_assets_select_policy ON twin_3d_assets",
        "CREATE POLICY twin_3d_assets_insert_policy ON twin_3d_assets",
        "CREATE POLICY twin_3d_assets_update_policy ON twin_3d_assets",
        "CREATE POLICY twin_3d_assets_delete_policy ON twin_3d_assets",
        "is_equipped = TRUE",
        "DROP POLICY IF EXISTS persona_live_pulse_tenant_policy ON persona_live_pulse;",
        "CREATE POLICY persona_live_pulse_select_policy ON persona_live_pulse",
        "CREATE POLICY persona_live_pulse_insert_policy ON persona_live_pulse",
        "CREATE POLICY persona_live_pulse_update_policy ON persona_live_pulse",
        "CREATE POLICY persona_live_pulse_delete_policy ON persona_live_pulse",
        "expires_at > NOW()",
        "p.is_public = TRUE",
    ):
        assert policy in m0020, f"0020 missing: {policy}"
