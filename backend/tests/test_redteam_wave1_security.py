"""Adversarial Red-Team suite for Wave 1 (18-Pillar Protocol):
- API key privilege escalation & scope enforcement (P0)
- Malformed UUID injection -> 422 instead of Postgres 500 (P0/P1)
- /metrics bearer protection & spoofed forwarding header handling (P1)
- Unhandled exception handler scrubbing + X-Request-ID propagation (P1)
- Device pair-exchange brute-force lockout & malformed codes (P1)
"""

from __future__ import annotations

import hashlib
import io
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

import main as backend_main
from db.session import get_db
from routers import avatars, device_auth, privacy
from services import auth as auth_mod

_PRIV = rsa.generate_private_key(public_exponent=65537, key_size=2048)
_JWK = jwt.algorithms.RSAAlgorithm.to_jwk(_PRIV.public_key())


def _token(sub: str = "rt_owner") -> str:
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


class _RedTeamDB:
    def __init__(self) -> None:
        self.tenant_id = str(uuid.uuid4())
        self.persona_id = uuid.uuid4()
        self.avatar_id = uuid.uuid4()
        self.device_id = str(uuid.uuid4())
        self.api_keys: dict[str, dict[str, Any]] = {}
        self.personas = {
            "alpha": {
                "id": self.persona_id,
                "tenant_id": self.tenant_id,
                "clerk_user_id": "rt_owner",
                "handle": "alpha",
                "display_name": "Alpha",
                "avatar_glb_url": "/models/default-avatar.glb",
                "active_avatar_id": self.avatar_id,
                "is_public": True,
            }
        }
        self.avatars = {
            str(self.avatar_id): {
                "id": self.avatar_id,
                "persona_id": self.persona_id,
                "kind": "splat",
                "r2_key": "avatars/alpha/v1/head.zip",
                "iris_key": None,
                "preview_key": None,
                "version": 1,
                "status": "ready",
                "metrics": {},
            }
        }

    def add_key(self, raw_key: str, scopes: list[str], owner: str = "rt_owner") -> None:
        h = hashlib.sha256(raw_key.encode("utf-8")).hexdigest()
        self.api_keys[h] = {
            "id": str(uuid.uuid4()),
            "owner_user_id": owner,
            "scopes": scopes,
            "last_used_at": None,
            "revoked_at": None,
        }

    async def execute(self, stmt: Any, params: dict[str, Any] | None = None):
        sql = str(stmt)
        p = dict(params or {})
        if "resolve_active_api_key(" in sql:
            row = self.api_keys.get(p["khash"])
            if row is None or row["revoked_at"] is not None:
                return SimpleNamespace(fetchone=lambda: None)
            return SimpleNamespace(fetchone=lambda: SimpleNamespace(tenant_id="t_rt", **row))
        if "UPDATE api_keys SET last_used_at" in sql:
            return SimpleNamespace(fetchone=lambda: None)
        if "FROM personas" in sql and "WHERE handle = :handle" in sql:
            row = self.personas.get(p["handle"])
            return SimpleNamespace(fetchone=lambda: SimpleNamespace(**row) if row else None)
        if "FROM avatars a" in sql or ("FROM avatars" in sql and "JOIN personas" in sql):
            row = self.avatars.get(str(p.get("avatar_id", "")))
            if row is None:
                return SimpleNamespace(fetchone=lambda: None)
            return SimpleNamespace(
                fetchone=lambda: SimpleNamespace(
                    **row,
                    handle="alpha",
                    clerk_user_id="rt_owner",
                )
            )
        if "UPDATE avatars" in sql:
            return SimpleNamespace(fetchone=lambda: SimpleNamespace(id=self.avatar_id))
        if "FROM avatars" in sql and "WHERE persona_id = :persona_id" in sql:
            return SimpleNamespace(fetchall=lambda: [])
        return SimpleNamespace(fetchone=lambda: None, fetchall=lambda: [])

    async def commit(self):
        return None


@pytest.mark.asyncio
async def test_api_key_scope_escalation_blocked_across_routes(monkeypatch):
    _setup_jwks(monkeypatch)
    db = _RedTeamDB()
    read_key = "pmk_read_only_test_key_0001"
    av_key = "pmk_avatars_write_test_0002"
    rm_key = "pmk_rooms_write_test_00003"
    db.add_key(read_key, ["read:twin"])
    db.add_key(av_key, ["avatars:write"])
    db.add_key(rm_key, ["rooms:write"])

    class _FakeStorage:
        def put_bytes(self, *args, **kwargs):
            return None

        def public_url(self, key: str):
            return f"https://cdn.test/{key}"

    app = FastAPI()
    app.include_router(avatars.router)
    app.include_router(device_auth.router)
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[avatars.get_storage] = lambda: _FakeStorage()

    spz_bytes = b"\x1f\x8b\x08\x00" + b"\x00" * 32

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        # read:twin CANNOT mutate looks, upload rooms, or revoke paired devices
        assert (
            await client.patch(
                f"/api/avatars/{db.avatar_id}/look",
                json={"look_name": "Hijack"},
                headers={"Authorization": f"Bearer {read_key}"},
            )
        ).status_code == 403
        assert (
            await client.post(
                "/api/avatars/scenes/upload",
                data={"handle": "alpha"},
                files={"file": ("room.spz", io.BytesIO(spz_bytes), "application/octet-stream")},
                headers={"Authorization": f"Bearer {read_key}"},
            )
        ).status_code == 403
        assert (
            await client.delete(
                f"/api/device/{db.device_id}",
                headers={"Authorization": f"Bearer {read_key}"},
            )
        ).status_code == 403

        # avatars:write CAN update looks, CANNOT upload rooms or revoke devices
        assert (
            await client.patch(
                f"/api/avatars/{db.avatar_id}/look",
                json={"look_name": "Valid Look"},
                headers={"Authorization": f"Bearer {av_key}"},
            )
        ).status_code == 200
        assert (
            await client.post(
                "/api/avatars/scenes/upload",
                data={"handle": "alpha"},
                files={"file": ("room.spz", io.BytesIO(spz_bytes), "application/octet-stream")},
                headers={"Authorization": f"Bearer {av_key}"},
            )
        ).status_code == 403
        assert (
            await client.delete(
                f"/api/device/{db.device_id}",
                headers={"Authorization": f"Bearer {av_key}"},
            )
        ).status_code == 403

        # rooms:write CAN upload rooms, CANNOT update looks
        assert (
            await client.post(
                "/api/avatars/scenes/upload",
                data={"handle": "alpha"},
                files={"file": ("room.spz", io.BytesIO(spz_bytes), "application/octet-stream")},
                headers={"Authorization": f"Bearer {rm_key}"},
            )
        ).status_code == 200
        assert (
            await client.patch(
                f"/api/avatars/{db.avatar_id}/look",
                json={"look_name": "Cross-Scope"},
                headers={"Authorization": f"Bearer {rm_key}"},
            )
        ).status_code == 403


@pytest.mark.asyncio
@pytest.mark.parametrize("bad_id", ["not-a-uuid", "12345", "'; DROP TABLE api_keys;--"])
async def test_malformed_uuids_return_422_not_500(monkeypatch, bad_id):
    _setup_jwks(monkeypatch)
    db = _RedTeamDB()
    app = FastAPI()
    app.include_router(privacy.router)
    app.include_router(device_auth.router)
    app.dependency_overrides[get_db] = lambda: db
    headers = {"Authorization": f"Bearer {_token()}"}

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        assert (await client.delete(f"/api/privacy/api-keys/{bad_id}", headers=headers)).status_code == 422
        assert (await client.post(f"/api/privacy/rooms/{bad_id}/activate?handle=alpha", headers=headers)).status_code == 422
        assert (await client.delete(f"/api/privacy/rooms/{bad_id}?handle=alpha", headers=headers)).status_code == 422
        assert (await client.delete(f"/api/device/{bad_id}", headers=headers)).status_code == 422


@pytest.mark.asyncio
async def test_metrics_auth_token_proxy_ip_trust_and_safe_500_handler(monkeypatch):
    # 1. Proxy header trust gating
    req_spoof = SimpleNamespace(
        headers={"x-forwarded-for": "1.2.3.4", "cf-connecting-ip": "9.9.9.9"},
        client=SimpleNamespace(host="127.0.0.1"),
    )
    monkeypatch.delenv("TRUST_PROXY_HEADERS", raising=False)
    assert backend_main._extract_client_ip(req_spoof) == "127.0.0.1"
    monkeypatch.setenv("TRUST_PROXY_HEADERS", "1")
    assert backend_main._extract_client_ip(req_spoof) == "9.9.9.9"

    # 2. /metrics auth guard when METRICS_AUTH_TOKEN is configured
    monkeypatch.setenv("METRICS_AUTH_TOKEN", "prom_secret_42")
    async with AsyncClient(transport=ASGITransport(app=backend_main.app), base_url="http://test") as client:
        r_no_auth = await client.get("/metrics")
        assert r_no_auth.status_code == 401
        r_bad = await client.get("/metrics", headers={"Authorization": "Bearer wrong"})
        assert r_bad.status_code == 401
        r_ok = await client.get("/metrics", headers={"Authorization": "Bearer prom_secret_42"})
        assert r_ok.status_code == 200
        assert "http_requests_total" in r_ok.text

    # 3. Unhandled exception handler returns clean JSON + X-Request-ID (zero stack trace leak)
    req_exc = SimpleNamespace(
        state=SimpleNamespace(request_id="req_rt_123"),
        method="GET",
        url=SimpleNamespace(path="/boom"),
    )
    resp = await backend_main.unhandled_exception_handler(req_exc, RuntimeError("db password leaked!"))
    assert resp.status_code == 500
    assert resp.headers["X-Request-ID"] == "req_rt_123"
    body = json.loads(resp.body.decode("utf-8"))
    assert body == {"detail": "Internal server error.", "request_id": "req_rt_123"}
    assert "password" not in resp.body.decode("utf-8")


@pytest.mark.asyncio
async def test_device_pair_exchange_brute_force_lockout():
    store = device_auth.DevicePairStore()
    store.create_ticket("rt_owner", "alpha")
    app = FastAPI()
    app.include_router(device_auth.router)
    app.dependency_overrides[get_db] = lambda: _RedTeamDB()
    app.dependency_overrides[device_auth.get_pair_store] = lambda: store

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        # Malformed code rejected cleanly with 422
        assert (await client.post("/api/device/pair/exchange", json={"code": "12ab56"})).status_code == 422
        # 5 wrong 6-digit attempts trigger 429 lockout
        for i in range(5):
            r = await client.post("/api/device/pair/exchange", json={"code": f"{i:06d}"})
            assert r.status_code == 401
        r_locked = await client.post("/api/device/pair/exchange", json={"code": "999999"})
        assert r_locked.status_code == 429
