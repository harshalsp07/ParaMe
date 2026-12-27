"""Wave 8 tests: checkout Idempotency-Key deduplication, W3C traceparent propagation,
security audit event emission without secret leakage, and /ready R2 status."""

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
from routers import privacy as privacy_router
from services import auth as auth_mod
from services.redis_cache import UpstashRedisCache
from services.telemetry import current_request_id, make_traceparent

_PRIV = rsa.generate_private_key(public_exponent=65537, key_size=2048)
_JWK = jwt.algorithms.RSAAlgorithm.to_jwk(_PRIV.public_key())


def _token(sub: str = "w8_user") -> str:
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


@pytest.mark.asyncio
async def test_checkout_idempotency_key_deduplicates_and_isolates_users(monkeypatch):
    _setup_jwks(monkeypatch)
    monkeypatch.setenv("DODO_PAYMENTS_API_KEY", "dodo_test_key")
    monkeypatch.setenv("DODO_PRO_PRODUCT_ID", "pdt_test_123")
    monkeypatch.setattr(billing_router, "shared_redis", UpstashRedisCache(rest_url="", rest_token=""))

    calls = 0

    async def _fake_checkout(**kwargs):
        nonlocal calls
        calls += 1
        return {"checkout_url": f"https://checkout.dodopayments.com/session/{calls}"}

    monkeypatch.setattr(billing_router, "create_checkout_session", _fake_checkout)

    app = FastAPI()
    app.include_router(billing_router.router)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        # Invalid key format rejected cleanly
        bad = await client.post(
            "/api/billing/checkout",
            json={"provider": "dodo", "plan_id": "creator_pro"},
            headers={"Authorization": f"Bearer {_token('alice')}", "Idempotency-Key": "short"},
        )
        assert bad.status_code == 422

        # Repeated key for same user returns cached session without double-creating
        r1 = await client.post(
            "/api/billing/checkout",
            json={"provider": "dodo", "plan_id": "creator_pro"},
            headers={"Authorization": f"Bearer {_token('alice')}", "Idempotency-Key": "idem_valid_0001"},
        )
        r2 = await client.post(
            "/api/billing/checkout",
            json={"provider": "dodo", "plan_id": "creator_pro"},
            headers={"Authorization": f"Bearer {_token('alice')}", "Idempotency-Key": "idem_valid_0001"},
        )
        assert r1.status_code == 200 and r2.status_code == 200
        assert r1.json() == r2.json()
        assert calls == 1

        # Different user with same Idempotency-Key gets a separate checkout session
        r_bob = await client.post(
            "/api/billing/checkout",
            json={"provider": "dodo", "plan_id": "creator_pro"},
            headers={"Authorization": f"Bearer {_token('bob')}", "Idempotency-Key": "idem_valid_0001"},
        )
        assert r_bob.status_code == 200
        assert r_bob.json()["checkout_url"] != r1.json()["checkout_url"]
        assert calls == 2


def test_make_traceparent_propagates_w3c_format_and_request_id():
    tok = current_request_id.set("req_abc_999")
    try:
        tp, req_id = make_traceparent()
    finally:
        current_request_id.reset(tok)
    assert req_id == "req_abc_999"
    parts = tp.split("-")
    assert len(parts) == 4
    assert parts[0] == "00" and len(parts[1]) == 32 and len(parts[2]) == 16 and parts[3] == "01"


@pytest.mark.asyncio
async def test_api_key_audit_log_never_emits_raw_secret(monkeypatch):
    _setup_jwks(monkeypatch)
    audit_events: list[dict[str, Any]] = []
    monkeypatch.setattr(privacy_router.telemetry, "emit_log", lambda ev: audit_events.append(ev) or True)

    class _AuditDB:
        async def execute(self, stmt: Any, params: dict[str, Any] | None = None):
            sql = str(stmt)
            if "FROM tenants" in sql:
                return SimpleNamespace(fetchone=lambda: SimpleNamespace(id=str(uuid.uuid4()), plan_tier="free"))
            if "FROM api_keys" in sql and "revoked_at IS NULL" in sql:
                return SimpleNamespace(fetchall=lambda: [])
            if "UPDATE api_keys" in sql:
                return SimpleNamespace(fetchone=lambda: SimpleNamespace(id=(params or {}).get("id")))
            return SimpleNamespace(fetchone=lambda: None, fetchall=lambda: [])

        async def commit(self):
            return None

    app = FastAPI()
    app.include_router(privacy_router.router)
    app.dependency_overrides[get_db] = lambda: _AuditDB()

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        res = await client.post(
            "/api/privacy/api-keys",
            json={"label": "CI Bot", "scopes": ["read:twin"]},
            headers={"Authorization": f"Bearer {_token()}"},
        )
        assert res.status_code == 201
        raw_secret = res.json()["api_key"]
        key_id = res.json()["id"]
        assert any(e.get("action") == "api_key.created" for e in audit_events)
        assert all(raw_secret not in json.dumps(e) for e in audit_events)

        rev = await client.delete(f"/api/privacy/api-keys/{key_id}", headers={"Authorization": f"Bearer {_token()}"})
        assert rev.status_code == 200
        assert any(e.get("action") == "api_key.revoked" for e in audit_events)
