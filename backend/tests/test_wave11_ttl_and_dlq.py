"""Wave 11 tests: API-key expiration TTL (migration 0012) & durable side-effect dead-letter queue."""

from __future__ import annotations

import json
import sys
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from db.session import get_db
from routers import privacy as privacy_router
from services.auth import ClerkUser, require_clerk_user
from services.dead_letter import record_dead_letter


def _user() -> ClerkUser:
    return ClerkUser(sub="user_w11_owner", email="w11@example.com")


class _Wave11FakeDB:
    def __init__(self) -> None:
        self.tenant_id = str(uuid.uuid4())
        self.persona_id = str(uuid.uuid4())
        self.api_keys: dict[str, dict[str, Any]] = {}
        self.dead_letters: dict[str, dict[str, Any]] = {}
        self.committed = 0
        self.rolled_back = 0

    async def execute(self, stmt: Any, params: dict[str, Any] | None = None):
        sql = str(stmt)
        p = params or {}
        now = datetime.now(timezone.utc)
        if "FROM tenants" in sql:
            return SimpleNamespace(
                fetchone=lambda: SimpleNamespace(id=self.tenant_id, plan_tier="pro")
            )
        if "FROM personas" in sql and "WHERE handle" in sql:
            return SimpleNamespace(
                fetchone=lambda: SimpleNamespace(
                    id=self.persona_id,
                    handle=p.get("handle", "harshal"),
                    clerk_user_id="user_w11_owner",
                    tenant_id=self.tenant_id,
                    display_name="Harshal",
                    bio="",
                )
            )
        if "FROM personas" in sql and "clerk_user_id" in sql:
            return SimpleNamespace(fetchall=lambda: [])
        if "INSERT INTO api_keys" in sql:
            self.api_keys[p["id"]] = {
                "id": p["id"],
                "tenant_id": p["tid"],
                "owner_user_id": p["owner"],
                "label": p["label"],
                "key_prefix": p["prefix"],
                "key_hash": p["khash"],
                "scopes": json.loads(p["scopes"]),
                "last_used_at": None,
                "expires_at": p.get("expires_at"),
                "revoked_at": None,
                "created_at": now,
            }
            return SimpleNamespace(fetchone=lambda: None)
        if "FROM api_keys" in sql:
            rows = [
                SimpleNamespace(**k)
                for k in self.api_keys.values()
                if k["owner_user_id"] == p["owner"]
                and k["revoked_at"] is None
                and (k.get("expires_at") is None or k["expires_at"] > now)
            ]
            return SimpleNamespace(fetchall=lambda: rows)
        if "SELECT storage_key FROM room_backdrops" in sql:
            return SimpleNamespace(
                fetchall=lambda: [SimpleNamespace(storage_key="scenes/harshal/room.spz")]
            )
        if "SELECT storage_key FROM audio_clips" in sql:
            return SimpleNamespace(fetchall=lambda: [])
        if "INSERT INTO side_effect_dead_letters" in sql:
            self.dead_letters[p["id"]] = {
                "id": p["id"],
                "tenant_id": p["tid"],
                "kind": p["kind"],
                "ref_id": p["ref_id"],
                "payload": json.loads(p["payload"]),
                "attempts": p["attempts"],
                "last_error": p["last_error"],
                "status": "pending",
                "created_at": now,
                "resolved_at": None,
            }
            return SimpleNamespace(fetchone=lambda: None)
        if "FROM side_effect_dead_letters" in sql:
            rows = [
                SimpleNamespace(**d)
                for d in self.dead_letters.values()
                if d["status"] == p.get("status", "pending")
            ]
            return SimpleNamespace(fetchall=lambda: rows)
        if "UPDATE side_effect_dead_letters" in sql:
            row = self.dead_letters.get(p["id"])
            if row and row["status"] == "pending":
                row["status"] = "resolved"
                row["resolved_at"] = now
                return SimpleNamespace(fetchone=lambda: SimpleNamespace(id=p["id"]))
            return SimpleNamespace(fetchone=lambda: None)
        return SimpleNamespace(fetchone=lambda: None, fetchall=lambda: [])

    async def commit(self) -> None:
        self.committed += 1

    async def rollback(self) -> None:
        self.rolled_back += 1


def _build_app(db: _Wave11FakeDB) -> FastAPI:
    app = FastAPI()
    app.include_router(privacy_router.router)
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[require_clerk_user] = _user
    return app


def test_migration_0012_enforces_expiry_and_rls():
    mig_sql = (
        BACKEND_DIR / "db" / "migrations" / "0012_api_key_expiry_and_dead_letters.sql"
    ).read_text(encoding="utf-8")
    assert "ADD COLUMN IF NOT EXISTS expires_at TIMESTAMPTZ" in mig_sql
    assert "ak.expires_at IS NULL OR ak.expires_at > NOW()" in mig_sql
    assert "CREATE TABLE IF NOT EXISTS side_effect_dead_letters" in mig_sql
    assert "ALTER TABLE side_effect_dead_letters ENABLE ROW LEVEL SECURITY" in mig_sql
    assert "CHECK (kind IN ('credit_refund', 'r2_delete'))" in mig_sql


@pytest.mark.asyncio
async def test_api_key_expires_in_days_validation_and_filtering():
    db = _Wave11FakeDB()
    # Seed an already-expired key that must NOT appear in active list or quota count.
    expired_id = str(uuid.uuid4())
    db.api_keys[expired_id] = {
        "id": expired_id,
        "tenant_id": db.tenant_id,
        "owner_user_id": "user_w11_owner",
        "label": "Old Expired Key",
        "key_prefix": "pmk_expired",
        "key_hash": "a" * 64,
        "scopes": ["read:twin"],
        "last_used_at": None,
        "expires_at": datetime.now(timezone.utc) - timedelta(minutes=5),
        "revoked_at": None,
        "created_at": datetime.now(timezone.utc) - timedelta(days=31),
    }

    async with AsyncClient(transport=ASGITransport(app=_build_app(db)), base_url="http://test") as client:
        for bad_days in (0, -1, 366):
            bad = await client.post(
                "/api/privacy/api-keys",
                json={"label": "Bad TTL", "scopes": ["read:twin"], "expires_in_days": bad_days},
            )
            assert bad.status_code == 422

        created = await client.post(
            "/api/privacy/api-keys",
            json={"label": "30d Key", "scopes": ["read:twin"], "expires_in_days": 30},
        )
        assert created.status_code == 201
        body = created.json()
        assert body["expires_at"] is not None
        parsed_exp = datetime.fromisoformat(body["expires_at"])
        delta_days = (parsed_exp - datetime.now(timezone.utc)).total_seconds() / 86400
        assert 29.8 <= delta_days <= 30.1

        listed = await client.get("/api/privacy/api-keys")
        assert listed.status_code == 200
        ids = [k["id"] for k in listed.json()["api_keys"]]
        assert body["id"] in ids
        assert expired_id not in ids


@pytest.mark.asyncio
async def test_dead_letter_r2_failure_and_internal_operator_endpoints(monkeypatch):
    db = _Wave11FakeDB()
    monkeypatch.setenv("INTERNAL_API_SECRET", "super-internal-secret-w11")
    monkeypatch.setenv("R2_ENDPOINT", "https://r2.example.com")
    monkeypatch.setenv("R2_ACCESS_KEY_ID", "test-ak")
    monkeypatch.setenv("R2_SECRET_ACCESS_KEY", "test-sk")

    class _AlwaysFailStorage:
        def delete_object(self, bucket: str, key: str) -> bool:
            raise RuntimeError("R2 503 transient outage")

    monkeypatch.setattr(privacy_router, "R2Storage", _AlwaysFailStorage)

    async with AsyncClient(transport=ASGITransport(app=_build_app(db)), base_url="http://test") as client:
        # Unauthenticated / wrong secret operator access is rejected.
        assert (await client.get("/api/privacy/dead-letters")).status_code == 401
        assert (
            await client.get(
                "/api/privacy/dead-letters",
                headers={"X-Internal-Secret": "wrong"},
            )
        ).status_code == 401
        assert (
            await client.post(
                "/api/privacy/dead-letters/not-a-uuid/resolve",
                headers={"X-Internal-Secret": "super-internal-secret-w11"},
            )
        ).status_code == 422

        del_res = await client.request(
            "DELETE",
            "/api/privacy/account",
            json={"handle": "harshal", "confirm_phrase": "DELETE harshal"},
        )
        assert del_res.status_code == 200
        assert del_res.json()["r2_objects_deleted"] == 0
        assert del_res.json()["r2_objects_failed"] == 1

        dl_res = await client.get(
            "/api/privacy/dead-letters",
            headers={"X-Internal-Secret": "super-internal-secret-w11"},
        )
        assert dl_res.status_code == 200
        rows = dl_res.json()["dead_letters"]
        assert len(rows) == 1
        assert rows[0]["kind"] == "r2_delete"
        assert rows[0]["payload"]["storage_key"] == "scenes/harshal/room.spz"
        assert "test-sk" not in json.dumps(rows[0])

        resolve_res = await client.post(
            f"/api/privacy/dead-letters/{rows[0]['id']}/resolve",
            headers={"X-Internal-Secret": "super-internal-secret-w11"},
        )
        assert resolve_res.status_code == 200
        assert resolve_res.json()["status"] == "resolved"

        # Already resolved cannot be double-resolved.
        dup_res = await client.post(
            f"/api/privacy/dead-letters/{rows[0]['id']}/resolve",
            headers={"X-Internal-Secret": "super-internal-secret-w11"},
        )
        assert dup_res.status_code == 404


@pytest.mark.asyncio
async def test_record_dead_letter_swallows_db_outage_safely():
    class _BrokenDB:
        def __init__(self) -> None:
            self.rolled_back = 0

        async def execute(self, *args, **kwargs):
            raise RuntimeError("database unreachable")

        async def commit(self):
            raise RuntimeError("database unreachable")

        async def rollback(self):
            self.rolled_back += 1

    broken = _BrokenDB()
    res = await record_dead_letter(
        broken,
        kind="credit_refund",
        ref_id="ref_123",
        payload={"credits": 35},
        last_error=RuntimeError("boom\nwith newline"),
        tenant_id=str(uuid.uuid4()),
    )
    assert res is None
    assert broken.rolled_back == 1
