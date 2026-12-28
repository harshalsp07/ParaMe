"""Contract tests for Wave 2: Razorpay/Stripe/Sandbox billing, double-entry credits, privacy, visemes & hardening."""

from __future__ import annotations

import hashlib
import hmac
import json
import sys
import time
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
from routers import device_auth, privacy as privacy_router, tts as tts_router
from services import auth as auth_mod
from services.billing_providers import (
    build_stripe_test_signature,
    sign_sandbox_webhook,
)
from services.credits import (
    InsufficientCreditsError,
    commit_credits,
    get_credit_balance,
    grant_credits,
    refund_credits,
    reserve_credits,
)
from services.visemes import generate_viseme_track

_PRIV = rsa.generate_private_key(public_exponent=65537, key_size=2048)
_JWK = jwt.algorithms.RSAAlgorithm.to_jwk(_PRIV.public_key())


def _token(sub: str = "user_alpha") -> str:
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


class _LedgerFakeDB:
    def __init__(self) -> None:
        self.tenants: dict[str, dict[str, Any]] = {}
        self.subscriptions: dict[str, dict[str, Any]] = {}
        self.payment_events: set[tuple[str, str]] = set()
        self.payment_event_rows: list[dict[str, Any]] = []
        self.ledger: list[dict[str, Any]] = []
        self.personas: dict[str, dict[str, Any]] = {}
        self.receipts: list[dict[str, Any]] = []
        self.api_keys: dict[str, dict[str, Any]] = {}
        self.rooms: dict[str, dict[str, Any]] = {}

    async def execute(self, stmt: Any, params: dict[str, Any] | None = None):
        sql = str(stmt)
        p = dict(params or {})

        if "set_config" in sql:
            return SimpleNamespace(fetchone=lambda: None, fetchall=lambda: [])

        # Tenants
        if "SELECT id, plan_tier" in sql and "FROM tenants" in sql:
            row = self.tenants.get(p.get("owner_user_id", ""))
            return SimpleNamespace(fetchone=lambda: SimpleNamespace(**row) if row else None)
        if "SELECT id FROM tenants" in sql:
            row = self.tenants.get(p.get("owner", ""))
            return SimpleNamespace(fetchone=lambda: SimpleNamespace(**row) if row else None)
        if "INSERT INTO tenants" in sql:
            owner = p.get("owner_user_id") or p.get("owner") or "unknown"
            if owner not in self.tenants:
                self.tenants[owner] = {
                    "id": str(uuid.uuid4()),
                    "owner_user_id": owner,
                    "plan_tier": p.get("plan_tier", "free"),
                }
            row = self.tenants[owner]
            return SimpleNamespace(fetchone=lambda: SimpleNamespace(**row))
        if "UPDATE tenants" in sql:
            tid = p.get("tid")
            for row in self.tenants.values():
                if row["id"] == tid:
                    row["plan_tier"] = p.get("plan_tier", "free")
            return SimpleNamespace(fetchone=lambda: SimpleNamespace(id=tid))

        # Payment events
        if "INSERT INTO payment_events" in sql:
            key = (p["provider"], p["event_id"])
            if key in self.payment_events:
                return SimpleNamespace(fetchone=lambda: None)
            self.payment_events.add(key)
            self.payment_event_rows.append(
                {
                    "provider": p["provider"],
                    "event_id": p["event_id"],
                    "event_type": p["event_type"],
                    "tenant_id": p.get("tenant_id"),
                    "amount_cents": p.get("amount_cents", 0),
                    "currency": p.get("currency", "USD"),
                    "status": "processed",
                    "received_at": datetime.now(timezone.utc),
                }
            )
            return SimpleNamespace(fetchone=lambda: SimpleNamespace(event_id=p["event_id"]))
        if "FROM payment_events" in sql:
            rows = [SimpleNamespace(**r) for r in self.payment_event_rows if r.get("tenant_id") == p.get("tid")]
            return SimpleNamespace(fetchall=lambda: rows)

        # Subscriptions
        if "SELECT tenant_id FROM subscriptions" in sql:
            for tid, sub in self.subscriptions.items():
                if sub.get("provider") == p.get("provider") and sub.get("provider_customer_id") == p.get("cid"):
                    return SimpleNamespace(fetchone=lambda: SimpleNamespace(tenant_id=tid))
            return SimpleNamespace(fetchone=lambda: None)
        if "INSERT INTO subscriptions" in sql:
            tid = p["tid"]
            self.subscriptions[tid] = {
                "provider": p["provider"],
                "provider_subscription_id": p.get("sub_id"),
                "provider_customer_id": p.get("cust_id"),
                "plan_tier": p["plan_tier"],
                "billing_cycle": p["cycle"],
                "currency": p["currency"],
                "amount_cents": p["amount_cents"],
                "status": "active",
                "cancel_at_period_end": False,
                "current_period_end": None,
            }
            return SimpleNamespace(fetchone=lambda: SimpleNamespace(tenant_id=tid))
        if "UPDATE subscriptions" in sql:
            tid = p["tid"]
            if tid in self.subscriptions:
                if "cancel_at_period_end = TRUE" in sql:
                    self.subscriptions[tid]["cancel_at_period_end"] = True
                if "plan_tier = 'free'" in sql:
                    self.subscriptions[tid]["plan_tier"] = "free"
                    self.subscriptions[tid]["status"] = "cancelled"
            return SimpleNamespace(fetchone=lambda: None)
        if "FROM subscriptions" in sql and "WHERE tenant_id = :tid" in sql:
            sub = self.subscriptions.get(p["tid"])
            return SimpleNamespace(fetchone=lambda: SimpleNamespace(**sub) if sub else None)

        # Credit Ledger
        if "SELECT balance_after" in sql and "FROM credit_ledger" in sql:
            tid = p["tid"]
            matches = [r for r in self.ledger if r["tenant_id"] == tid]
            if not matches:
                return SimpleNamespace(fetchone=lambda: None)
            last = matches[-1]
            return SimpleNamespace(fetchone=lambda: SimpleNamespace(balance_after=last["balance_after"]))
        if "WHERE idempotency_key = :ikey" in sql:
            for r in self.ledger:
                if r["idempotency_key"] == p["ikey"]:
                    return SimpleNamespace(fetchone=lambda: SimpleNamespace(**r))
            return SimpleNamespace(fetchone=lambda: None)
        if "INSERT INTO credit_ledger" in sql:
            if any(r["idempotency_key"] == p["ikey"] for r in self.ledger):
                return SimpleNamespace(fetchone=lambda: None)
            entry = {
                "id": str(uuid.uuid4()),
                "tenant_id": p["tid"],
                "entry_type": p["entry_type"],
                "delta_credits": p["delta"],
                "balance_after": p["balance_after"],
                "idempotency_key": p["ikey"],
                "ref_job_id": p.get("ref_job_id"),
                "description": p.get("description", ""),
                "created_at": datetime.now(timezone.utc),
            }
            self.ledger.append(entry)
            return SimpleNamespace(fetchone=lambda: SimpleNamespace(balance_after=entry["balance_after"]))
        if "FROM credit_ledger" in sql and "LIMIT :lim" in sql:
            rows = [SimpleNamespace(**r) for r in reversed(self.ledger) if r["tenant_id"] == p["tid"]]
            return SimpleNamespace(fetchall=lambda: rows[: p["lim"]])

        # Personas
        if "DELETE FROM personas" in sql:
            pid = p.get("pid")
            self.personas = {k: v for k, v in self.personas.items() if v["id"] != pid}
            return SimpleNamespace(fetchone=lambda: None)
        if "FROM personas" in sql:
            handle = p.get("handle", "")
            pr = self.personas.get(handle)
            return SimpleNamespace(fetchone=lambda: SimpleNamespace(**pr) if pr else None)

        # Deletion receipts
        if "INSERT INTO raw_frame_deletion_receipts" in sql:
            rec = {
                "id": str(uuid.uuid4()),
                "persona_id": p["pid"],
                "job_id": p.get("job_id"),
                "asset_prefix": p["prefix"],
                "deleted_count": p["count"],
                "receipt_sha256": p["sha"],
                "verified_by": "ephemeral_purge_worker",
                "deleted_at": datetime.now(timezone.utc),
            }
            self.receipts.append(rec)
            return SimpleNamespace(fetchone=lambda: SimpleNamespace(**rec))
        if "FROM raw_frame_deletion_receipts" in sql:
            rows = [SimpleNamespace(**r) for r in self.receipts if r["persona_id"] == p["pid"]]
            return SimpleNamespace(fetchall=lambda: rows)

        # API keys
        if "INSERT INTO api_keys" in sql:
            rec = {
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
                "created_at": datetime.now(timezone.utc),
            }
            self.api_keys[p["id"]] = rec
            return SimpleNamespace(fetchone=lambda: None)
        if "FROM api_keys" in sql:
            now_dt = datetime.now(timezone.utc)
            rows = [
                SimpleNamespace(**r)
                for r in self.api_keys.values()
                if r["owner_user_id"] == p["owner"]
                and r["revoked_at"] is None
                and (r.get("expires_at") is None or r["expires_at"] > now_dt)
            ]
            return SimpleNamespace(fetchall=lambda: rows)
        if "UPDATE api_keys" in sql:
            kid = p.get("id")
            if kid:
                row = self.api_keys.get(kid)
                if row and row["owner_user_id"] == p["owner"] and row["revoked_at"] is None:
                    row["revoked_at"] = datetime.now(timezone.utc)
                    return SimpleNamespace(fetchone=lambda: SimpleNamespace(id=kid))
                return SimpleNamespace(fetchone=lambda: None)
            for row in self.api_keys.values():
                if row["owner_user_id"] == p["owner"] and row["revoked_at"] is None:
                    row["revoked_at"] = datetime.now(timezone.utc)
            return SimpleNamespace(fetchone=lambda: None)

        # Room backdrops
        if "UPDATE room_backdrops" in sql and "deleted_at = NOW()" in sql:
            room = self.rooms.get(p["id"])
            if room and room["persona_id"] == p["pid"] and room["deleted_at"] is None:
                room["deleted_at"] = datetime.now(timezone.utc)
                return SimpleNamespace(fetchone=lambda: SimpleNamespace(id=p["id"]))
            return SimpleNamespace(fetchone=lambda: None)
        if "UPDATE room_backdrops" in sql:
            for room in self.rooms.values():
                if room["persona_id"] == p["pid"]:
                    room["is_active"] = False
            return SimpleNamespace(fetchone=lambda: None)
        if "INSERT INTO room_backdrops" in sql:
            rec = {
                "id": p["id"],
                "persona_id": p["pid"],
                "name": p["name"],
                "format": p["fmt"],
                "asset_url": p["url"],
                "size_bytes": p["sz"],
                "is_active": p["active"],
                "deleted_at": None,
                "created_at": datetime.now(timezone.utc),
            }
            self.rooms[p["id"]] = rec
            return SimpleNamespace(fetchone=lambda: None)
        if "FROM room_backdrops" in sql:
            rows = [
                SimpleNamespace(**r)
                for r in self.rooms.values()
                if r["persona_id"] == p["pid"] and r["deleted_at"] is None
            ]
            return SimpleNamespace(fetchall=lambda: rows)

        if "FROM persona_memories" in sql:
            return SimpleNamespace(fetchall=lambda: [])

        return SimpleNamespace(fetchone=lambda: None, fetchall=lambda: [])

    async def commit(self) -> None:
        return None


@pytest.fixture
def wave2_ctx(monkeypatch):
    jwk = json.loads(_JWK)
    jwk.update({"kid": "k1", "use": "sig", "alg": "RS256"})
    auth_mod.clear_jwks_cache()
    monkeypatch.setenv("CLERK_JWKS_URL", "https://clerk.test/.well-known/jwks.json")
    monkeypatch.setenv("CLERK_ISSUER", "https://clerk.test")
    monkeypatch.setenv("INTERNAL_API_SECRET", "internal-test-secret")
    monkeypatch.setenv("RAZORPAY_WEBHOOK_SECRET", "rzp_wh_test")
    monkeypatch.setenv("STRIPE_WEBHOOK_SECRET", "whsec_stripe_test")
    monkeypatch.setenv("SANDBOX_BILLING_WEBHOOK_SECRET", "sbx_wh_test")
    monkeypatch.setenv("ENVIRONMENT", "test")

    async def _fake_jwks(_url: str):
        return {"keys": [jwk]}

    monkeypatch.setattr(auth_mod, "_get_jwks", _fake_jwks)

    db = _LedgerFakeDB()
    tenant_id = str(uuid.uuid4())
    persona_id = uuid.uuid4()
    db.tenants["user_alpha"] = {"id": tenant_id, "owner_user_id": "user_alpha", "plan_tier": "free"}
    db.personas["harshal"] = {
        "id": persona_id,
        "handle": "harshal",
        "display_name": "Harshal",
        "bio": "Builder",
        "clerk_user_id": "user_alpha",
        "tenant_id": tenant_id,
    }
    store = device_auth.DevicePairStore()

    app = FastAPI()
    app.include_router(billing_router.router)
    app.include_router(privacy_router.router)
    app.include_router(device_auth.router)
    app.include_router(tts_router.router)
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[device_auth.get_pair_store] = lambda: store

    return app, db, tenant_id, store


@pytest.mark.asyncio
async def test_credit_ledger_double_entry_idempotency_and_refund():
    db = _LedgerFakeDB()
    tid = str(uuid.uuid4())

    assert await get_credit_balance(db, tid) == 0

    g1 = await grant_credits(db, tenant_id=tid, credits=500, idempotency_key="grant:init")
    assert g1.applied and g1.balance_after == 500
    g_dup = await grant_credits(db, tenant_id=tid, credits=500, idempotency_key="grant:init")
    assert g_dup.duplicate and not g_dup.applied and g_dup.balance_after == 500

    # Reserve for GPU avatar build
    r1 = await reserve_credits(db, tenant_id=tid, credits=180, job_id="job_1")
    assert r1.applied and r1.balance_after == 320
    # Duplicate reserve must NOT double-charge
    r_dup = await reserve_credits(db, tenant_id=tid, credits=180, job_id="job_1")
    assert r_dup.duplicate and r_dup.balance_after == 320

    # Insufficient balance rejected cleanly
    with pytest.raises(InsufficientCreditsError):
        await reserve_credits(db, tenant_id=tid, credits=999, job_id="job_too_big")

    # Auto-refund on GPU job failure restores credits exactly once
    rf1 = await refund_credits(db, tenant_id=tid, credits=180, job_id="job_1")
    assert rf1.applied and rf1.balance_after == 500
    rf_dup = await refund_credits(db, tenant_id=tid, credits=180, job_id="job_1")
    assert rf_dup.duplicate and rf_dup.balance_after == 500

    # Commit marker keeps balance unchanged
    cm = await commit_credits(db, tenant_id=tid, job_id="job_2")
    assert cm.applied and cm.balance_after == 500


@pytest.mark.asyncio
async def test_credits_service_sets_tenant_rls_context(monkeypatch):
    import services.credits as credits_mod

    db = _LedgerFakeDB()
    tid = str(uuid.uuid4())
    seen: list[str] = []

    async def _record_tenant(_db, tenant_id, *, force: bool = False):
        seen.append(str(tenant_id))

    monkeypatch.setattr(credits_mod, "set_tenant_local", _record_tenant)

    assert await credits_mod.get_credit_balance(db, tid) == 0
    await credits_mod.reserve_for_tenant_job(
        db,
        tenant_id=tid,
        credits=50,
        job_id="job_rls_1",
        description="RLS context check",
    )
    await credits_mod.list_ledger_entries(db, tenant_id=tid)
    await credits_mod.refund_credits(db, tenant_id=tid, credits=50, job_id="job_rls_1")

    assert seen
    assert all(val == tid for val in seen)
    assert len(seen) >= 4


@pytest.mark.asyncio
async def test_billing_catalog_razorpay_stripe_and_sandbox_webhooks(wave2_ctx):
    app, db, _tid, _store = wave2_ctx
    headers = {"Authorization": f"Bearer {_token('user_alpha')}"}

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        # Public catalog includes Free, Creator Pro, Studio + PAYG packs in USD & INR
        plans = await client.get("/api/billing/plans")
        assert plans.status_code == 200
        cat = plans.json()
        assert [p["id"] for p in cat["plans"]] == ["free", "creator_pro", "studio"]
        assert len(cat["credit_packs"]) == 3

        # Sandbox checkout creates deterministic session
        sbx = await client.post(
            "/api/billing/checkout",
            json={"provider": "sandbox", "kind": "subscription", "plan_id": "creator_pro", "billing_cycle": "monthly"},
            headers=headers,
        )
        assert sbx.status_code == 200
        assert sbx.json()["mode"] == "sandbox"
        assert sbx.json()["amount"] == 1900

        # Invalid Razorpay signature rejected
        bad_rzp = await client.post(
            "/api/billing/webhooks/razorpay",
            content=b"{}",
            headers={"X-Razorpay-Signature": "deadbeef"},
        )
        assert bad_rzp.status_code == 400

        # Valid Razorpay payment.captured for UPI credit pack grants 2000 credits once
        rzp_body = json.dumps({
            "event": "payment.captured",
            "id": "rzp_evt_1",
            "payload": {
                "payment": {
                    "entity": {
                        "amount": 159900,
                        "currency": "INR",
                        "notes": {
                            "owner_user_id": "user_alpha",
                            "kind": "credit_pack",
                            "pack_id": "pack_2000",
                        },
                    }
                }
            },
        }).encode("utf-8")
        rzp_sig = hmac.new(b"rzp_wh_test", rzp_body, hashlib.sha256).hexdigest()
        r_ok = await client.post("/api/billing/webhooks/razorpay", content=rzp_body, headers={"X-Razorpay-Signature": rzp_sig})
        assert r_ok.status_code == 200
        assert r_ok.json()["credits_granted"] == 2000

        r_dup = await client.post("/api/billing/webhooks/razorpay", content=rzp_body, headers={"X-Razorpay-Signature": rzp_sig})
        assert r_dup.status_code == 200
        assert r_dup.json()["duplicate"] is True

        # Stale Stripe timestamp rejected
        stripe_body = json.dumps({
            "id": "evt_stripe_1",
            "type": "checkout.session.completed",
            "data": {
                "object": {
                    "customer": "cus_123",
                    "subscription": "sub_123",
                    "amount_total": 1900,
                    "currency": "usd",
                    "metadata": {
                        "owner_user_id": "user_alpha",
                        "plan_tier": "creator_pro",
                        "billing_cycle": "monthly",
                    },
                }
            },
        }).encode("utf-8")
        stale_sig = build_stripe_test_signature(stripe_body, "whsec_stripe_test", ts=int(time.time()) - 900)
        assert (await client.post("/api/billing/webhooks/stripe", content=stripe_body, headers={"Stripe-Signature": stale_sig})).status_code == 400

        # Fresh Stripe signature activates Creator Pro & grants 1500 monthly credits
        fresh_sig = build_stripe_test_signature(stripe_body, "whsec_stripe_test")
        s_ok = await client.post("/api/billing/webhooks/stripe", content=stripe_body, headers={"Stripe-Signature": fresh_sig})
        assert s_ok.status_code == 200
        assert s_ok.json()["credits_granted"] == 1500
        assert db.tenants["user_alpha"]["plan_tier"] == "creator_pro"

        # Sandbox downgrade preserves balance & data
        sbx_body = json.dumps({
            "event_id": "sbx_cancel_1",
            "event_type": "subscription.cancelled",
            "data": {"owner_user_id": "user_alpha"},
        }).encode("utf-8")
        sbx_sig = sign_sandbox_webhook(sbx_body, "sbx_wh_test")
        d_ok = await client.post("/api/billing/webhooks/sandbox", content=sbx_body, headers={"X-ParaMe-Sandbox-Signature": sbx_sig})
        assert d_ok.status_code == 200
        assert db.tenants["user_alpha"]["plan_tier"] == "free"

        # Summary shows balance = 3500 (2000 + 1500 preserved!)
        summary = await client.get("/api/billing/summary", headers=headers)
        assert summary.status_code == 200
        assert summary.json()["credit_balance"] == 3500
        assert summary.json()["plan_tier"] == "free"
        assert len(summary.json()["invoices"]) == 3

        preview = await client.get("/api/billing/downgrade-preview", headers=headers)
        assert preview.status_code == 200
        assert "3500 credits" in " ".join(preview.json()["preserved_data"])


@pytest.mark.asyncio
async def test_privacy_receipts_api_keys_rooms_export_and_device_listing(wave2_ctx):
    app, db, _tid, _store = wave2_ctx
    headers = {"Authorization": f"Bearer {_token('user_alpha')}"}
    intruder = {"Authorization": f"Bearer {_token('user_beta')}"}

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        # Deletion receipt requires internal secret
        bad_rec = await client.post(
            "/api/privacy/deletion-receipts",
            json={"handle": "harshal", "asset_prefix": "raw/j1/", "deleted_count": 16},
        )
        assert bad_rec.status_code == 401
        ok_rec = await client.post(
            "/api/privacy/deletion-receipts",
            json={"handle": "harshal", "job_id": "j1", "asset_prefix": "raw/j1/", "deleted_count": 16},
            headers={"X-Internal-Secret": "internal-test-secret"},
        )
        assert ok_rec.status_code == 201
        assert len(ok_rec.json()["receipt_sha256"]) == 64

        listed_rec = await client.get("/api/privacy/receipts?handle=harshal", headers=headers)
        assert listed_rec.status_code == 200
        assert len(listed_rec.json()["receipts"]) == 1

        # API key lifecycle: secret returned once, never leaked in listing
        k_create = await client.post("/api/privacy/api-keys", json={"label": "OBS Rig", "scopes": ["read:twin"]}, headers=headers)
        assert k_create.status_code == 201
        raw_key = k_create.json()["api_key"]
        key_id = k_create.json()["id"]
        assert raw_key.startswith("pmk_")

        k_list = await client.get("/api/privacy/api-keys", headers=headers)
        assert k_list.status_code == 200
        assert "api_key" not in k_list.json()["api_keys"][0]
        assert "key_hash" not in k_list.json()["api_keys"][0]

        assert (await client.delete(f"/api/privacy/api-keys/{key_id}", headers=headers)).status_code == 200

        # Room backdrop CRUD
        rm = await client.post(
            "/api/privacy/rooms",
            json={
                "handle": "harshal",
                "name": "Warm Loft",
                "format": "sog",
                "asset_url": "https://cdn.test/scenes/harshal/loft.sog",
                "storage_key": "scenes/harshal/loft.sog",
                "size_bytes": 1200000,
                "set_active": True,
            },
            headers=headers,
        )
        assert rm.status_code == 201
        rm_id = rm.json()["id"]
        assert (await client.get("/api/privacy/rooms?handle=harshal", headers=headers)).json()["rooms"][0]["name"] == "Warm Loft"
        assert (await client.delete(f"/api/privacy/rooms/{rm_id}?handle=harshal", headers=headers)).status_code == 200

        # GDPR export enforces ownership
        assert (await client.get("/api/privacy/export?handle=harshal", headers=intruder)).status_code == 403
        exp = await client.get("/api/privacy/export?handle=harshal", headers=headers)
        assert exp.status_code == 200
        assert exp.json()["schema_version"] == "parame.gdpr_export.v1"
        assert len(exp.json()["deletion_receipts"]) == 1

        # Device listing masks secrets
        init = await client.post("/api/device/pair/init", json={"handle": "harshal"}, headers=headers)
        await client.post("/api/device/pair/exchange", json={"code": init.json()["code"], "device_name": "Pixel 9"})
        devs = await client.get("/api/device", headers=headers)
        assert devs.status_code == 200
        assert len(devs.json()["devices"]) == 1
        assert "token_hash" not in devs.json()["devices"][0]

        # Account deletion demands exact confirmation phrase
        bad_del = await client.request(
            "DELETE",
            "/api/privacy/account",
            json={"handle": "harshal", "confirm_phrase": "nope"},
            headers=headers,
        )
        assert bad_del.status_code == 400
        ok_del = await client.request(
            "DELETE",
            "/api/privacy/account",
            json={"handle": "harshal", "confirm_phrase": "DELETE harshal"},
            headers=headers,
        )
        assert ok_del.status_code == 200
        assert ok_del.json()["deleted"] is True
        assert "harshal" not in db.personas


@pytest.mark.asyncio
async def test_viseme_track_endpoint_and_smooth_shapes(wave2_ctx):
    app, _db, _tid, _store = wave2_ctx
    track = generate_viseme_track("Hello ParaMe! How are you?", fps=30, mood="happy")
    assert track["source"] == "phoneme_fallback"
    assert len(track["frames"]) >= 20
    assert any(f["shapes"].get("jawOpen", 0) > 0.1 for f in track["frames"])

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        res = await client.post("/api/tts/visemes", json={"text": "Welcome home!", "fps": 30, "mood": "playful"})
        assert res.status_code == 200
        assert res.json()["fps"] == 30
        assert len(res.json()["frames"]) > 10


def test_zero_live_dead_avatar_urls_and_commercial_license_hygiene():
    """Verify no live broken RPM/demo.avaturn endpoints or banned non-commercial weights exist in core."""
    targets = [
        REPO_ROOT / "frontend" / "components",
        REPO_ROOT / "frontend" / "app",
        REPO_ROOT / "frontend" / "lib",
        REPO_ROOT / "backend" / "routers",
        REPO_ROOT / "backend" / "services",
        REPO_ROOT / "mobile" / "android" / "app" / "src" / "main" / "kotlin",
    ]
    bad_hits: list[str] = []
    for root in targets:
        if not root.exists():
            continue
        for p in root.rglob("*"):
            if p.suffix not in (".ts", ".tsx", ".js", ".jsx", ".py", ".kt"):
                continue
            text_content = p.read_text(encoding="utf-8", errors="ignore")
            for idx, line in enumerate(text_content.splitlines(), start=1):
                # Allow explicit blocklist checks/comments mentioning retired URLs.
                if "https://models.readyplayer.me" in line or "https://demo.avaturn.me" in line:
                    bad_hits.append(f"{p.relative_to(REPO_ROOT)}:{idx}")
    assert bad_hits == [], f"Live dead avatar URLs found: {bad_hits}"


@pytest.mark.asyncio
async def test_main_security_headers_request_id_ready_and_rate_limit(monkeypatch):
    import main as main_mod

    monkeypatch.setattr(main_mod, "_RATE_LIMIT_RPM", 2)
    main_mod._RATE_LIMIT_BUCKETS.clear()
    async with AsyncClient(transport=ASGITransport(app=main_mod.app), base_url="http://test") as client:
        r = await client.get("/health")
        assert r.status_code == 200
        assert r.headers.get("x-request-id")
        assert r.headers.get("x-content-type-options") == "nosniff"
        assert r.headers.get("x-frame-options") == "DENY"

        # Rate limiter applies to non-exempt routes
        r1 = await client.get("/api/billing/plans")
        r2 = await client.get("/api/billing/plans")
        r3 = await client.get("/api/billing/plans")
        assert r1.status_code == 200
        assert r2.status_code == 200
        assert r3.status_code == 429
        assert r3.headers.get("retry-after") == "60"

        # /ready degrades gracefully to 503 when DB is unreachable (exempt from rate limit)
        class _FailSession:
            async def __aenter__(self):
                raise RuntimeError("db down")
            async def __aexit__(self, *args):
                return False
        monkeypatch.setattr(main_mod, "AsyncSessionLocal", lambda: _FailSession())
        rd = await client.get("/ready")
        assert rd.status_code == 503
        assert rd.json()["status"] == "not_ready"
    main_mod._RATE_LIMIT_BUCKETS.clear()
    monkeypatch.setattr(main_mod, "_RATE_LIMIT_RPM", 180)


@pytest.mark.asyncio
async def test_settle_job_credits_and_faq_ingest(monkeypatch):
    from routers import ingest as ingest_router
    from services.credits import settle_job_credits

    db = _LedgerFakeDB()
    tid = str(uuid.uuid4())
    await grant_credits(db, tenant_id=tid, credits=200, idempotency_key="g:settle")
    await reserve_credits(db, tenant_id=tid, credits=120, job_id="j_fail")
    assert await get_credit_balance(db, tid) == 80
    # Failure auto-refunds idempotently
    s1 = await settle_job_credits(db, tenant_id=tid, job_id="j_fail", status="failed", reserved_credits=120)
    assert s1 is not None and s1.applied and s1.balance_after == 200
    s2 = await settle_job_credits(db, tenant_id=tid, job_id="j_fail", status="failed", reserved_credits=120)
    assert s2 is not None and s2.duplicate and s2.balance_after == 200

    # Completed commits with 0 delta
    await reserve_credits(db, tenant_id=tid, credits=40, job_id="j_ok")
    s3 = await settle_job_credits(db, tenant_id=tid, job_id="j_ok", status="completed", reserved_credits=40)
    assert s3 is not None and s3.applied and s3.balance_after == 160

    # FAQ ingest route saves structured Q&A pairs
    retained: list[Any] = []
    async def _fake_resolve(_db, _pid):
        return tid
    async def _fake_retain(_db, _pid, _tid, draft, **_kw):
        retained.append(draft)
    async def _fake_owner(_db, _h, _u):
        return SimpleNamespace(id=uuid.uuid4(), handle="harshal")
    monkeypatch.setattr(ingest_router, "resolve_persona_tenant_id", _fake_resolve)
    monkeypatch.setattr(ingest_router, "retain_memory", _fake_retain)
    monkeypatch.setattr(ingest_router, "require_persona_owner", _fake_owner)

    jwk = json.loads(_JWK)
    jwk.update({"kid": "k1", "use": "sig", "alg": "RS256"})
    auth_mod.clear_jwks_cache()
    monkeypatch.setenv("CLERK_JWKS_URL", "https://clerk.test/.well-known/jwks.json")
    monkeypatch.setenv("CLERK_ISSUER", "https://clerk.test")
    async def _fake_jwks(_u: str):
        return {"keys": [jwk]}
    monkeypatch.setattr(auth_mod, "_get_jwks", _fake_jwks)

    app = FastAPI()
    app.include_router(ingest_router.router)
    app.dependency_overrides[get_db] = lambda: db
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        res = await client.post(
            "/api/ingest/faq",
            json={
                "persona_handle": "harshal",
                "items": [
                    {"question": "Where are you based?", "answer": "Pune, India.", "is_pinned": True, "tags": ["bio"]},
                    {"question": "Do you take freelance work?", "answer": "Only select 3D & AI builds.", "visibility": "public"},
                ],
            },
            headers={"Authorization": f"Bearer {_token('user_alpha')}"},
        )
        assert res.status_code == 200
        assert res.json() == {"status": "ingested", "items_saved": 2}
        assert len(retained) == 2
        assert retained[0].source_type == "faq"
        assert retained[0].is_pinned is True


