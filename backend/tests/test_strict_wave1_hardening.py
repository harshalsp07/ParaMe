"""Strict Wave 1 hardening tests: credit locking & reservation across voice/songs/avatars,
jobs settlement, Dodo unified ledger mirroring, SSRF/path-traversal guards, scoped deletion,
and pairing ticket hygiene."""

from __future__ import annotations

import json
import sys
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

REPO_ROOT = Path(__file__).resolve().parents[2]
BACKEND_DIR = REPO_ROOT / "backend"
for entry in (str(REPO_ROOT), str(BACKEND_DIR)):
    if entry not in sys.path:
        sys.path.insert(0, entry)

from db.session import get_db
from routers import billing as billing_router
from routers import device_auth, jobs as jobs_router, privacy as privacy_router
from routers import songs as songs_router
from routers import voice_studio as voice_router
from services import auth as auth_mod
from services.credits import (
    InsufficientCreditsError,
    get_credit_balance,
    grant_credits,
    reserve_credits,
    reserve_for_tenant_job,
)
from services.jobs import JobDispatchError

_PRIV = rsa.generate_private_key(public_exponent=65537, key_size=2048)
_JWK = jwt.algorithms.RSAAlgorithm.to_jwk(_PRIV.public_key())


def _token(sub: str = "owner_strict") -> str:
    return jwt.encode(
        {
            "sub": sub,
            "email": f"{sub}@example.com",
            "iss": "https://clerk.test",
            "exp": datetime.now(timezone.utc) + timedelta(minutes=15),
        },
        _PRIV,
        algorithm="RS256",
        headers={"kid": "k1"},
    )


def _setup_jwks(monkeypatch) -> None:
    jwk = json.loads(_JWK)
    jwk.update({"kid": "k1", "use": "sig", "alg": "RS256"})
    auth_mod.clear_jwks_cache()
    monkeypatch.setenv("CLERK_JWKS_URL", "https://clerk.test/.well-known/jwks.json")
    monkeypatch.setenv("CLERK_ISSUER", "https://clerk.test")

    async def _fake_jwks(_u: str):
        return {"keys": [jwk]}

    monkeypatch.setattr(auth_mod, "_get_jwks", _fake_jwks)


class _StrictFakeDB:
    def __init__(self, *, plan_tier: str = "free", initial_credits: int | None = None) -> None:
        self.tenant_id = str(uuid.uuid4())
        self.persona_id = uuid.uuid4()
        self.second_persona_id = uuid.uuid4()
        self.tenants: dict[str, dict[str, Any]] = {
            "owner_strict": {
                "id": self.tenant_id,
                "owner_user_id": "owner_strict",
                "plan_tier": plan_tier,
                "dodo_customer_id": None,
            }
        }
        self.personas: dict[str, dict[str, Any]] = {
            "alpha": {
                "id": self.persona_id,
                "tenant_id": self.tenant_id,
                "clerk_user_id": "owner_strict",
                "handle": "alpha",
                "display_name": "Alpha",
                "bio": "Bio",
                "active_voice_version": 1,
                "is_public": True,
            },
        }
        self.sql_log: list[str] = []
        self.ledger: list[dict[str, Any]] = []
        self.voice_takes: list[dict[str, Any]] = []
        self.voice_models: list[dict[str, Any]] = []
        self.songs: list[dict[str, Any]] = []
        self.payment_events: list[dict[str, Any]] = []
        self.billing_webhook_events: set[str] = set()
        self.subscriptions: dict[str, dict[str, Any]] = {}
        self.paired_devices: list[dict[str, Any]] = []
        self.api_keys: list[dict[str, Any]] = []
        self.tickets: list[dict[str, Any]] = []
        self.rooms: list[dict[str, Any]] = []
        self.rolled_back = False

        if initial_credits is not None:
            self.ledger.append(
                {
                    "id": str(uuid.uuid4()),
                    "tenant_id": self.tenant_id,
                    "entry_type": "grant",
                    "delta_credits": initial_credits,
                    "balance_after": initial_credits,
                    "idempotency_key": "seed:initial",
                    "ref_job_id": None,
                    "description": "Seed",
                    "created_at": datetime.now(timezone.utc),
                }
            )

    def _balance(self, tid: str) -> int:
        rows = [r for r in self.ledger if r["tenant_id"] == tid]
        return int(rows[-1]["balance_after"]) if rows else 0

    async def execute(self, stmt: Any, params: dict[str, Any] | None = None):
        sql = str(stmt)
        p = dict(params or {})
        self.sql_log.append(sql)

        if "set_config" in sql:
            return SimpleNamespace(fetchone=lambda: None, fetchall=lambda: [])

        # Tenant row lock
        if "FROM tenants" in sql and "FOR UPDATE" in sql:
            tid = str(p.get("tid", ""))
            row = next((t for t in self.tenants.values() if t["id"] == tid), None)
            return SimpleNamespace(fetchone=lambda: SimpleNamespace(**row) if row else None)

        if "INSERT INTO tenants" in sql and "dodo_customer_id" in sql:
            owner = p["owner_user_id"]
            existing = self.tenants.get(owner)
            if existing is None:
                existing = {
                    "id": str(uuid.uuid4()),
                    "owner_user_id": owner,
                    "plan_tier": p["plan_tier"],
                    "dodo_customer_id": p.get("customer_id"),
                }
                self.tenants[owner] = existing
            else:
                existing["plan_tier"] = p["plan_tier"]
                if p.get("customer_id"):
                    existing["dodo_customer_id"] = p["customer_id"]
            return SimpleNamespace(fetchone=lambda: SimpleNamespace(**existing))

        if "FROM tenants" in sql and "owner_user_id" in sql:
            owner = p.get("owner_user_id") or p.get("owner") or ""
            row = self.tenants.get(owner)
            return SimpleNamespace(fetchone=lambda: SimpleNamespace(**row) if row else None)

        # Credit ledger
        if "SELECT balance_after" in sql and "FROM credit_ledger" in sql:
            rows = [r for r in self.ledger if r["tenant_id"] == str(p["tid"])]
            return SimpleNamespace(
                fetchone=lambda: SimpleNamespace(balance_after=rows[-1]["balance_after"]) if rows else None
            )
        if "FROM credit_ledger" in sql and "WHERE idempotency_key = :ikey" in sql:
            row = next((r for r in self.ledger if r["idempotency_key"] == p["ikey"]), None)
            return SimpleNamespace(fetchone=lambda: SimpleNamespace(**row) if row else None)
        if "INSERT INTO credit_ledger" in sql:
            if any(r["idempotency_key"] == p["ikey"] for r in self.ledger):
                return SimpleNamespace(fetchone=lambda: None)
            entry = {
                "id": str(uuid.uuid4()),
                "tenant_id": str(p["tid"]),
                "entry_type": p["entry_type"],
                "delta_credits": int(p["delta"]),
                "balance_after": int(p["balance_after"]),
                "idempotency_key": p["ikey"],
                "ref_job_id": p.get("ref_job_id"),
                "description": p.get("description", ""),
                "created_at": datetime.now(timezone.utc),
            }
            self.ledger.append(entry)
            return SimpleNamespace(fetchone=lambda: SimpleNamespace(balance_after=entry["balance_after"]))

        # Personas
        if "FROM personas" in sql and "WHERE handle = :handle" in sql:
            row = self.personas.get(p["handle"])
            return SimpleNamespace(fetchone=lambda: SimpleNamespace(**row) if row else None)
        if "SELECT id FROM personas WHERE clerk_user_id = :owner" in sql:
            rows = [SimpleNamespace(id=v["id"]) for v in self.personas.values() if v["clerk_user_id"] == p["owner"]]
            return SimpleNamespace(fetchall=lambda: rows)
        if "DELETE FROM personas WHERE id = :pid" in sql:
            for k in list(self.personas):
                if self.personas[k]["id"] == p["pid"]:
                    del self.personas[k]
            return SimpleNamespace(fetchone=lambda: None)

        # Voice takes / models
        if "FROM voice_takes" in sql:
            rows = [SimpleNamespace(**t) for t in self.voice_takes if t["persona_id"] == p["persona_id"]]
            return SimpleNamespace(fetchall=lambda: rows)
        if "MAX(version)" in sql and "FROM voice_models" in sql:
            return SimpleNamespace(fetchone=lambda: SimpleNamespace(max_version=0))

        # Songs
        if "FROM songs" in sql and "prompt_hash = :prompt_hash" in sql:
            return SimpleNamespace(fetchone=lambda: None)
        if "FROM voice_models" in sql:
            return SimpleNamespace(fetchall=lambda: [])
        if "INSERT INTO songs" in sql:
            row = {
                "id": p["id"],
                "persona_id": p["persona_id"],
                "prompt": json.loads(p["prompt"]),
                "title": p["title"],
                "lyrics": p["lyrics"],
                "lyric_timings": [],
                "mix_key": None,
                "vocals_key": None,
                "expressions_key": None,
                "cover_key": None,
                "duration_s": p["duration_s"],
                "provider": p["provider"],
                "status": p["status"],
                "plays": 0,
                "created_at": datetime.now(timezone.utc),
            }
            self.songs.append(row)
            return SimpleNamespace(fetchone=lambda: SimpleNamespace(**row))
        if "UPDATE songs" in sql and "SET mix_key = :mix_key" in sql:
            target = next((s for s in self.songs if s["id"] == p["song_id"]), None)
            if target is not None:
                target["mix_key"] = p["mix_key"]
                target["status"] = "ready"
            return SimpleNamespace(fetchone=lambda: SimpleNamespace(**target) if target else None)
        if "UPDATE songs" in sql and "SET status = 'failed'" in sql:
            target = next((s for s in self.songs if s["id"] == p["song_id"]), None)
            if target is not None:
                target["status"] = "failed"
            return SimpleNamespace(fetchone=lambda: None)

        # Billing webhooks & subscriptions
        if "INSERT INTO billing_webhook_events" in sql:
            eid = p["event_id"]
            if eid in self.billing_webhook_events:
                return SimpleNamespace(fetchone=lambda: None)
            self.billing_webhook_events.add(eid)
            return SimpleNamespace(fetchone=lambda: SimpleNamespace(event_id=eid))
        if "INSERT INTO payment_events" in sql:
            self.payment_events.append(p)
            return SimpleNamespace(fetchone=lambda: SimpleNamespace(event_id=p["event_id"]))
        if "INSERT INTO subscriptions" in sql:
            self.subscriptions[str(p["tid"])] = p
            return SimpleNamespace(fetchone=lambda: None)
        if "UPDATE subscriptions" in sql:
            if str(p["tid"]) in self.subscriptions:
                self.subscriptions[str(p["tid"])]["status"] = "cancelled"
                self.subscriptions[str(p["tid"])]["plan_tier"] = "free"
            return SimpleNamespace(fetchone=lambda: None)

        # Device pairing tickets & revocations
        if "UPDATE device_pair_tickets" in sql:
            for t in self.tickets:
                if t["owner_user_id"] == p["owner_user_id"] and t["used_at"] is None:
                    t["used_at"] = datetime.now(timezone.utc)
            return SimpleNamespace(fetchone=lambda: None)
        if "INSERT INTO device_pair_tickets" in sql:
            self.tickets.append({**p, "used_at": None})
            return SimpleNamespace(fetchone=lambda: None)
        if "UPDATE paired_devices" in sql and "persona_handle = :handle" in sql:
            for d in self.paired_devices:
                if d["owner_user_id"] == p["owner"] and d["persona_handle"] == p["handle"]:
                    d["revoked_at"] = datetime.now(timezone.utc)
            return SimpleNamespace(fetchone=lambda: None)
        if "UPDATE api_keys" in sql and "revoked_at = NOW()" in sql:
            for k in self.api_keys:
                if k["owner_user_id"] == p["owner"]:
                    k["revoked_at"] = datetime.now(timezone.utc)
            return SimpleNamespace(fetchone=lambda: None)

        return SimpleNamespace(fetchone=lambda: None, fetchall=lambda: [])

    async def commit(self):
        return None

    async def rollback(self):
        self.rolled_back = True
        return None


@pytest.mark.asyncio
async def test_credits_acquire_for_update_lock_and_stop_empty_ledger_bypass():
    db = _StrictFakeDB(plan_tier="free", initial_credits=None)
    reserved = await reserve_for_tenant_job(
        db,
        tenant_id=db.tenant_id,
        credits=40,
        job_id="avatar_v1",
        description="Build LAM v1",
    )
    assert reserved == 40
    assert await get_credit_balance(db, db.tenant_id) == 60
    assert any("FOR UPDATE" in sql and "FROM tenants" in sql for sql in db.sql_log)

    # Spending 70 more out of 60 must raise InsufficientCreditsError.
    with pytest.raises(InsufficientCreditsError):
        await reserve_credits(db, tenant_id=db.tenant_id, credits=70, job_id="avatar_v2")
    assert await get_credit_balance(db, db.tenant_id) == 60

    # Granting more allows reserving cleanly.
    await grant_credits(db, tenant_id=db.tenant_id, credits=50, idempotency_key="grant:topup")
    await reserve_credits(db, tenant_id=db.tenant_id, credits=70, job_id="avatar_v2")
    assert await get_credit_balance(db, db.tenant_id) == 40


@pytest.mark.asyncio
async def test_voice_studio_reserves_credits_blocks_insufficient_and_refunds_on_dispatch_error(monkeypatch):
    _setup_jwks(monkeypatch)
    monkeypatch.setattr(voice_router.budget, "allow", lambda db, prov, cost: _async_val((True, 0.1)))

    def _seed_takes(db: _StrictFakeDB) -> None:
        now = datetime.now(timezone.utc)
        db.voice_takes.extend(
            [
                {
                    "id": uuid.uuid4(),
                    "persona_id": db.persona_id,
                    "prompt_id": "consent_1",
                    "kind": "consent",
                    "r2_key": "voice/alpha/c.wav",
                    "duration_s": 10.0,
                    "rms_db": -18.0,
                    "peak_db": -2.0,
                    "noise_floor_db": -60.0,
                    "accepted": True,
                    "created_at": now,
                },
                {
                    "id": uuid.uuid4(),
                    "persona_id": db.persona_id,
                    "prompt_id": "speech_001",
                    "kind": "speech",
                    "r2_key": "voice/alpha/s1.wav",
                    "duration_s": 320.0,
                    "rms_db": -18.0,
                    "peak_db": -2.0,
                    "noise_floor_db": -60.0,
                    "accepted": True,
                    "created_at": now,
                },
            ]
        )

    class _OkManager:
        def __init__(self):
            self.payloads: list[dict[str, Any]] = []

        async def spawn(self, db, persona_id, job_type, payload, fn_ref):
            self.payloads.append(payload)
            return str(uuid.uuid4())

    class _FailManager:
        async def spawn(self, db, persona_id, job_type, payload, fn_ref):
            raise JobDispatchError("modal down")

    # 1. Insufficient credits (100 starter < 150 HD voice training cost) -> 402
    db_low = _StrictFakeDB(plan_tier="free", initial_credits=None)
    _seed_takes(db_low)
    app_low = FastAPI()
    app_low.include_router(voice_router.router)
    app_low.dependency_overrides[get_db] = lambda: db_low
    app_low.dependency_overrides[voice_router.get_job_manager] = lambda: _OkManager()
    async with AsyncClient(transport=ASGITransport(app=app_low), base_url="http://test") as client:
        r_low = await client.post(
            "/api/voice/train",
            json={"handle": "alpha"},
            headers={"Authorization": f"Bearer {_token()}"},
        )
        assert r_low.status_code == 402

    # 2. Sufficient credits -> reserves 150, attaches credit_ref_id to job payload
    db_ok = _StrictFakeDB(plan_tier="creator_pro", initial_credits=200)
    _seed_takes(db_ok)
    ok_mgr = _OkManager()
    app_ok = FastAPI()
    app_ok.include_router(voice_router.router)
    app_ok.dependency_overrides[get_db] = lambda: db_ok
    app_ok.dependency_overrides[voice_router.get_job_manager] = lambda: ok_mgr
    async with AsyncClient(transport=ASGITransport(app=app_ok), base_url="http://test") as client:
        r_ok = await client.post(
            "/api/voice/train",
            json={"handle": "alpha"},
            headers={"Authorization": f"Bearer {_token()}"},
        )
        assert r_ok.status_code == 200
        body = r_ok.json()
        assert body["credit_cost"] == 150
        assert body["credits_reserved"] == 150
        assert await get_credit_balance(db_ok, db_ok.tenant_id) == 50
        assert ok_mgr.payloads[0]["reserved_credits"] == 150
        assert ok_mgr.payloads[0]["credit_ref_id"].startswith("voice_")

    # 3. Dispatch failure -> auto-refunds back to 200
    db_fail = _StrictFakeDB(plan_tier="creator_pro", initial_credits=200)
    _seed_takes(db_fail)
    app_fail = FastAPI()
    app_fail.include_router(voice_router.router)
    app_fail.dependency_overrides[get_db] = lambda: db_fail
    app_fail.dependency_overrides[voice_router.get_job_manager] = lambda: _FailManager()
    async with AsyncClient(transport=ASGITransport(app=app_fail), base_url="http://test") as client:
        r_fail = await client.post(
            "/api/voice/train",
            json={"handle": "alpha"},
            headers={"Authorization": f"Bearer {_token()}"},
        )
        assert r_fail.status_code == 503
        assert await get_credit_balance(db_fail, db_fail.tenant_id) == 200


@pytest.mark.asyncio
async def test_songs_credit_reservation_commit_and_refund(monkeypatch):
    monkeypatch.setenv("MUSIC_PROVIDER", "modal_acestep")
    monkeypatch.setattr(songs_router.budget, "allow", lambda db, prov, cost: _async_val((True, 0.1)))

    async def _fake_lyrics(mood, genre, topic, duration_s):
        return {"title": "Night Drive", "lyrics": "[Verse]\nLights pass by"}

    class _FakeStorage:
        def public_url(self, key: str):
            return f"https://cdn.test/{key}"

        def put_bytes(self, *args, **kwargs):
            return None

    class _FailManager:
        async def spawn(self, db, persona_id, job_type, payload, fn_ref):
            raise JobDispatchError("gpu offline")

    # 1. Insufficient credits (20 < 35) -> 402 & rollback
    db_low = _StrictFakeDB(plan_tier="creator_pro", initial_credits=20)
    app_low = FastAPI()
    app_low.include_router(songs_router.router)
    app_low.dependency_overrides[get_db] = lambda: db_low
    app_low.dependency_overrides[songs_router.get_lyrics_generator] = lambda: _fake_lyrics
    app_low.dependency_overrides[songs_router.get_storage] = lambda: _FakeStorage()
    app_low.dependency_overrides[songs_router.get_job_manager] = lambda: _FailManager()
    async with AsyncClient(transport=ASGITransport(app=app_low), base_url="http://test") as client:
        r_low = await client.post(
            "/api/songs",
            json={"persona_handle": "alpha", "mood": "chill", "genre": "lofi", "topic": "rain coding"},
        )
        assert r_low.status_code == 402
        assert db_low.rolled_back is True

    # 2. Modal dispatch error -> refunds 35 credits back to 100
    db_refund = _StrictFakeDB(plan_tier="creator_pro", initial_credits=100)
    app_refund = FastAPI()
    app_refund.include_router(songs_router.router)
    app_refund.dependency_overrides[get_db] = lambda: db_refund
    app_refund.dependency_overrides[songs_router.get_lyrics_generator] = lambda: _fake_lyrics
    app_refund.dependency_overrides[songs_router.get_storage] = lambda: _FakeStorage()
    app_refund.dependency_overrides[songs_router.get_job_manager] = lambda: _FailManager()
    async with AsyncClient(transport=ASGITransport(app=app_refund), base_url="http://test") as client:
        r_fail = await client.post(
            "/api/songs",
            json={"persona_handle": "alpha", "mood": "chill", "genre": "lofi", "topic": "rain coding"},
        )
        assert r_fail.status_code == 503
        assert await get_credit_balance(db_refund, db_refund.tenant_id) == 100

    # 3. Lyria success -> reserves 35 and commits cleanly (balance 65)
    monkeypatch.setenv("MUSIC_PROVIDER", "lyria_api")
    monkeypatch.setattr(songs_router, "is_lyria_enabled", lambda: True)
    monkeypatch.setattr(songs_router.budget, "record", lambda *a, **k: _async_val(None))

    async def _fake_lyria(prompt: str, duration_s: int):
        return SimpleNamespace(audio_bytes=b"ID3fake", mime_type="audio/mpeg")

    db_lyria = _StrictFakeDB(plan_tier="creator_pro", initial_credits=100)
    app_lyria = FastAPI()
    app_lyria.include_router(songs_router.router)
    app_lyria.dependency_overrides[get_db] = lambda: db_lyria
    app_lyria.dependency_overrides[songs_router.get_lyrics_generator] = lambda: _fake_lyrics
    app_lyria.dependency_overrides[songs_router.get_lyria_generator] = lambda: _fake_lyria
    app_lyria.dependency_overrides[songs_router.get_storage] = lambda: _FakeStorage()
    async with AsyncClient(transport=ASGITransport(app=app_lyria), base_url="http://test") as client:
        r_ok = await client.post(
            "/api/songs",
            json={"persona_handle": "alpha", "mood": "chill", "genre": "lofi", "topic": "rain coding"},
        )
        assert r_ok.status_code == 200
        assert await get_credit_balance(db_lyria, db_lyria.tenant_id) == 65
        assert any(e["entry_type"] == "commit" for e in db_lyria.ledger)


@pytest.mark.asyncio
async def test_dodo_webhook_mirrors_payment_events_subscriptions_and_credits(monkeypatch):
    monkeypatch.setenv("DODO_PAYMENTS_WEBHOOK_KEY", "whsec_test")
    db = _StrictFakeDB(plan_tier="free", initial_credits=0)
    event = {
        "event_id": "evt_dodo_strict_1",
        "type": "subscription.active",
        "data": {
            "customer_id": "cust_dodo_1",
            "subscription_id": "sub_dodo_1",
            "total_amount": 1900,
            "currency": "USD",
            "metadata": {"clerk_user_id": "owner_strict", "plan_tier": "creator_pro"},
        },
    }
    monkeypatch.setattr(billing_router, "unwrap_dodo_webhook", lambda raw, headers: event)
    app = FastAPI()
    app.include_router(billing_router.router)
    app.dependency_overrides[get_db] = lambda: db

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        res = await client.post("/api/billing/webhooks/dodo", content=b'{"ok":true}')
        assert res.status_code == 200
        assert res.json() == {"received": True, "duplicate": False, "plan_updated": True}
        assert len(db.payment_events) == 1
        assert db.payment_events[0]["amount_cents"] == 1900
        assert db.subscriptions[db.tenant_id]["plan_tier"] == "creator_pro"
        assert await get_credit_balance(db, db.tenant_id) == 1500


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "bad_url,bad_key",
    [
        ("http://169.254.169.254/latest/meta-data/", "scenes/alpha/a.spz"),
        ("http://localhost:8000/secret.spz", "scenes/alpha/a.spz"),
        ("http://10.0.0.5/internal.spz", "scenes/alpha/a.spz"),
        ("https://user:pass@cdn.example.com/room.spz", "scenes/alpha/a.spz"),
        ("https://cdn.example.com/room.spz", "scenes/other_user/a.spz"),
        ("https://cdn.example.com/room.spz", "scenes/alpha/../other/a.spz"),
        ("https://cdn.example.com/room.spz", "scenes/alpha/wrong.sog"),
    ],
)
async def test_privacy_room_backdrop_blocks_ssrf_and_path_traversal(monkeypatch, bad_url, bad_key):
    _setup_jwks(monkeypatch)
    db = _StrictFakeDB()
    app = FastAPI()
    app.include_router(privacy_router.router)
    app.dependency_overrides[get_db] = lambda: db

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        r = await client.post(
            "/api/privacy/rooms",
            json={
                "handle": "alpha",
                "name": "Evil Room",
                "format": "spz",
                "asset_url": bad_url,
                "storage_key": bad_key,
            },
            headers={"Authorization": f"Bearer {_token()}"},
        )
        assert r.status_code == 422


@pytest.mark.asyncio
async def test_privacy_delete_account_scopes_devices_and_preserves_shared_api_keys(monkeypatch):
    _setup_jwks(monkeypatch)
    db = _StrictFakeDB()
    db.personas["beta"] = {
        "id": db.second_persona_id,
        "tenant_id": db.tenant_id,
        "clerk_user_id": "owner_strict",
        "handle": "beta",
        "display_name": "Beta",
    }
    db.paired_devices.extend(
        [
            {"owner_user_id": "owner_strict", "persona_handle": "alpha", "revoked_at": None},
            {"owner_user_id": "owner_strict", "persona_handle": "beta", "revoked_at": None},
        ]
    )
    db.api_keys.append({"owner_user_id": "owner_strict", "revoked_at": None})

    app = FastAPI()
    app.include_router(privacy_router.router)
    app.dependency_overrides[get_db] = lambda: db

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        r1 = await client.request(
            "DELETE",
            "/api/privacy/account",
            json={"handle": "alpha", "confirm_phrase": "DELETE alpha"},
            headers={"Authorization": f"Bearer {_token()}"},
        )
        assert r1.status_code == 200
        assert r1.json()["api_keys_revoked"] is False
        assert db.paired_devices[0]["revoked_at"] is not None
        assert db.paired_devices[1]["revoked_at"] is None
        assert db.api_keys[0]["revoked_at"] is None

        # Deleting the last remaining persona revokes owner API keys too.
        r2 = await client.request(
            "DELETE",
            "/api/privacy/account",
            json={"handle": "beta", "confirm_phrase": "DELETE beta"},
            headers={"Authorization": f"Bearer {_token()}"},
        )
        assert r2.status_code == 200
        assert r2.json()["api_keys_revoked"] is True
        assert db.paired_devices[1]["revoked_at"] is not None
        assert db.api_keys[0]["revoked_at"] is not None


@pytest.mark.asyncio
async def test_device_pair_init_invalidates_prior_unused_tickets(monkeypatch):
    _setup_jwks(monkeypatch)
    db = _StrictFakeDB()
    app = FastAPI()
    app.include_router(device_auth.router)
    app.dependency_overrides[get_db] = lambda: db

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        await client.post("/api/device/pair/init", json={"handle": "alpha"}, headers={"Authorization": f"Bearer {_token()}"})
        await client.post("/api/device/pair/init", json={"handle": "alpha"}, headers={"Authorization": f"Bearer {_token()}"})
        unused = [t for t in db.tickets if t["used_at"] is None]
        assert len(unused) == 1


@pytest.mark.asyncio
async def test_jobs_complete_settles_credit_ref_id(monkeypatch):
    monkeypatch.setenv("MODAL_WEBHOOK_SECRET", "wh_strict")
    captured: list[dict[str, Any]] = []

    async def _fake_settle(db, *, tenant_id, job_id, status, reserved_credits):
        captured.append(
            {
                "tenant_id": tenant_id,
                "job_id": job_id,
                "status": status,
                "reserved_credits": reserved_credits,
            }
        )

    monkeypatch.setattr(jobs_router, "settle_job_credits", _fake_settle)

    jid = uuid.uuid4()
    pid = uuid.uuid4()
    tid = str(uuid.uuid4())
    job_row = {
        "id": jid,
        "persona_id": pid,
        "type": "train_voice",
        "status": "running",
        "payload": {
            "tenant_id": tid,
            "reserved_credits": 150,
            "credit_ref_id": f"voice_{pid}_v2",
        },
    }

    class _FakeMgr:
        async def get(self, db, job_id):
            return dict(job_row)

        async def fail(self, db, job_id, err, commit=True, publish=True):
            return {**job_row, "status": "failed"}

        def publish_terminal(self, job):
            return None

    import hashlib
    import hmac

    body = json.dumps({"status": "failed", "error": "oom"}).encode("utf-8")
    sig = hmac.new(b"wh_strict", body, hashlib.sha256).hexdigest()

    db = _StrictFakeDB()
    app = FastAPI()
    app.include_router(jobs_router.internal_router)
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[jobs_router.get_job_manager] = lambda: _FakeMgr()

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        res = await client.post(
            f"/internal/jobs/{jid}/complete",
            content=body,
            headers={"X-ParaMe-Signature": sig},
        )
        assert res.status_code == 200
        assert captured == [
            {
                "tenant_id": tid,
                "job_id": f"voice_{pid}_v2",
                "status": "failed",
                "reserved_credits": 150,
            }
        ]


async def _async_val(val):
    return val
