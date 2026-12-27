"""TDD tests for Migration 0013 + DLQ exponential backoff replay & retention pruning worker."""

from __future__ import annotations

import json
import sys
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))


def test_migration_0013_defines_backoff_claim_and_grants():
    mig_path = BACKEND_DIR / "db" / "migrations" / "0013_dead_letter_backoff_and_worker.sql"
    assert mig_path.is_file()
    sql = mig_path.read_text(encoding="utf-8")
    assert "ADD COLUMN IF NOT EXISTS next_attempt_at TIMESTAMPTZ" in sql
    assert "ADD COLUMN IF NOT EXISTS max_attempts INTEGER" in sql
    assert "CREATE INDEX IF NOT EXISTS idx_dead_letters_due" in sql
    assert "CREATE OR REPLACE FUNCTION claim_due_dead_letters" in sql
    assert "FOR UPDATE SKIP LOCKED" in sql
    assert "REVOKE ALL ON FUNCTION claim_due_dead_letters(INT) FROM PUBLIC" in sql
    assert "GRANT EXECUTE ON FUNCTION claim_due_dead_letters(INT) TO parame_app" in sql


def test_compute_backoff_seconds_caps_at_3600():
    from services.dead_letter import compute_backoff_seconds

    assert 30 <= compute_backoff_seconds(1, jitter_s=0) <= 60
    assert compute_backoff_seconds(2, jitter_s=0) == 120
    assert compute_backoff_seconds(7, jitter_s=0) == 3600
    assert compute_backoff_seconds(12, jitter_s=0) == 3600
    assert compute_backoff_seconds(3, jitter_s=17) == 257


class _FakeDLQDB:
    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self.rows = rows
        self.updates: list[dict[str, Any]] = []
        self.deleted_params: list[dict[str, Any]] = []
        self.committed = 0
        self.rolled_back = 0

    async def execute(self, stmt: Any, params: dict[str, Any] | None = None):
        sql = str(stmt)
        p = params or {}
        if "claim_due_dead_letters" in sql:
            return SimpleNamespace(fetchall=lambda: [SimpleNamespace(**r) for r in self.rows])
        if "UPDATE side_effect_dead_letters" in sql:
            self.updates.append({"sql": sql, "params": dict(p)})
            return SimpleNamespace(rowcount=1, fetchone=lambda: SimpleNamespace(id=p.get("id")))
        if "DELETE FROM side_effect_dead_letters" in sql:
            self.deleted_params.append(dict(p))
            return SimpleNamespace(rowcount=2)
        return SimpleNamespace(rowcount=0, fetchone=lambda: None, fetchall=lambda: [])

    async def commit(self) -> None:
        self.committed += 1

    async def rollback(self) -> None:
        self.rolled_back += 1


@pytest.mark.asyncio
async def test_replay_due_dead_letters_resolves_retries_and_abandons(monkeypatch):
    from services import dead_letter

    tid = str(uuid.uuid4())
    now = datetime.now(timezone.utc)
    rows = [
        {
            "id": str(uuid.uuid4()),
            "tenant_id": tid,
            "kind": "credit_refund",
            "ref_id": "job_ok",
            "payload": {"credits": 35, "reason": "dispatch failed"},
            "attempts": 3,
            "max_attempts": 8,
            "next_attempt_at": now - timedelta(seconds=1),
            "status": "pending",
        },
        {
            "id": str(uuid.uuid4()),
            "tenant_id": tid,
            "kind": "r2_delete",
            "ref_id": "harshal:scenes/harshal/a.spz",
            "payload": {"handle": "harshal", "storage_key": "scenes/harshal/a.spz"},
            "attempts": 3,
            "max_attempts": 8,
            "next_attempt_at": now - timedelta(seconds=1),
            "status": "pending",
        },
        {
            "id": str(uuid.uuid4()),
            "tenant_id": tid,
            "kind": "r2_delete",
            "ref_id": "harshal:scenes/harshal/b.spz",
            "payload": {"handle": "harshal", "storage_key": "scenes/harshal/b.spz"},
            "attempts": 7,
            "max_attempts": 8,
            "next_attempt_at": now - timedelta(seconds=1),
            "status": "pending",
        },
    ]
    db = _FakeDLQDB(rows)
    refunds: list[tuple[str, int, str]] = []
    deletes: list[str] = []

    async def fake_refund(session, *, tenant_id: str, credits: int, job_id: str, reason: str):
        refunds.append((tenant_id, credits, job_id))
        return SimpleNamespace(applied=True)

    async def fake_delete(storage_key: str) -> bool:
        deletes.append(storage_key)
        raise RuntimeError("still 503")

    audit_events: list[dict[str, Any]] = []
    monkeypatch.setattr(dead_letter, "refund_credits", fake_refund)
    monkeypatch.setattr(dead_letter, "_purge_r2_object", fake_delete)
    monkeypatch.setattr(dead_letter.telemetry, "emit_log", lambda ev: audit_events.append(ev))

    stats = await dead_letter.replay_due_dead_letters(db, limit=20)
    assert stats == {"claimed": 3, "resolved": 1, "retried": 1, "abandoned": 1}
    assert refunds == [(tid, 35, "job_ok")]
    assert deletes == ["scenes/harshal/a.spz", "scenes/harshal/b.spz"]

    statuses = [u["params"].get("status") or ("resolved" if "'resolved'" in u["sql"] else "unknown") for u in db.updates]
    assert "resolved" in statuses
    assert "pending" in statuses
    assert "abandoned" in statuses
    assert any(ev.get("event") == "dead_letter_abandoned" for ev in audit_events)


@pytest.mark.asyncio
async def test_prune_dead_letters_enforces_retention_windows():
    from services import dead_letter

    db = _FakeDLQDB([])
    deleted = await dead_letter.prune_dead_letters(db, resolved_days=30, abandoned_days=90)
    assert deleted == 4  # 2 resolved + 2 abandoned
    assert len(db.deleted_params) == 2
    assert db.deleted_params[0]["days"] == 30
    assert db.deleted_params[1]["days"] == 90
    assert db.committed == 1
