"""Contract tests for QR device pairing and Phase 0 mobile avatar/scene upload routes."""

from __future__ import annotations

import struct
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

from routers import avatars, device_auth
from db.session import get_db
from services import auth as auth_mod

_PRIV = rsa.generate_private_key(public_exponent=65537, key_size=2048)
_JWK = jwt.algorithms.RSAAlgorithm.to_jwk(_PRIV.public_key())


def _token(sub: str = "owner_1") -> str:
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


class _DummyResult:
    def __init__(self, row: Any):
        self._row = row

    def fetchone(self) -> Any:
        return self._row


class _DummyDB:
    def __init__(self, persona: dict[str, Any]):
        self.persona = dict(persona)
        self.updated: list[dict[str, Any]] = []

    async def execute(self, stmt: Any, params: dict[str, Any] | None = None):
        sql = str(stmt)
        p = params or {}
        if "FROM personas" in sql and "WHERE handle = :handle" in sql:
            if p.get("handle") == self.persona["handle"]:
                return _DummyResult(SimpleNamespace(**self.persona))
            return _DummyResult(None)
        if "UPDATE personas" in sql:
            self.updated.append(p)
            return _DummyResult(SimpleNamespace(**self.persona))
        return _DummyResult(None)

    async def commit(self):
        return None


class _DummyStorage:
    def __init__(self):
        self.put_calls: list[tuple[str, str, int, str]] = []

    def presign_put(self, bucket: str, key: str, content_type: str, expires_s: int) -> str:
        return f"https://r2.test/{bucket}/{key}?exp={expires_s}&ct={content_type}"

    def put_bytes(self, bucket: str, key: str, data: bytes, content_type: str, cache_control: str = ""):
        self.put_calls.append((bucket, key, len(data), content_type))

    def public_url(self, key: str) -> str:
        return f"https://cdn.test/{key}"


def _make_minimal_glb() -> bytes:
    header = struct.pack("<III", 0x46546C67, 2, 20)
    return header + struct.pack("<II", 0, 0x4E4F534A)


@pytest.fixture
def client_ctx(monkeypatch):
    import json

    jwk = json.loads(_JWK)
    jwk.update({"kid": "k1", "use": "sig", "alg": "RS256"})
    auth_mod.clear_jwks_cache()
    monkeypatch.setenv("CLERK_JWKS_URL", "https://clerk.test/.well-known/jwks.json")
    monkeypatch.setenv("CLERK_ISSUER", "https://clerk.test")

    async def _fake_get_jwks(_url: str):
        return {"keys": [jwk]}

    monkeypatch.setattr(auth_mod, "_get_jwks", _fake_get_jwks)

    persona = {
        "id": uuid.uuid4(),
        "handle": "harshal",
        "clerk_user_id": "owner_1",
        "active_avatar_id": None,
        "avatar_glb_url": "/models/default-avatar.glb",
    }
    db = _DummyDB(persona)
    storage = _DummyStorage()
    store = device_auth.DevicePairStore()

    app = FastAPI()
    app.include_router(avatars.router)
    app.include_router(device_auth.router)
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[avatars.get_storage] = lambda: storage
    app.dependency_overrides[device_auth.get_pair_store] = lambda: store

    return app, db, storage, store


@pytest.mark.asyncio
async def test_device_pair_lifecycle_enforces_owner_and_single_use(client_ctx):
    app, _db, _storage, store = client_ctx
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        # Non-owner cannot pair someone else's handle
        bad = await client.post(
            "/api/device/pair/init",
            json={"handle": "harshal"},
            headers={"Authorization": f"Bearer {_token('intruder')}"},
        )
        assert bad.status_code == 403

        # Owner generates 6-digit code + QR payload
        init = await client.post(
            "/api/device/pair/init",
            json={"handle": "harshal"},
            headers={"Authorization": f"Bearer {_token('owner_1')}"},
        )
        assert init.status_code == 200
        body = init.json()
        code = body["code"]
        assert len(code) == 6 and code.isdigit()
        assert body["qr_payload"].startswith("parame://pair?handle=harshal&code=")

        # Exchange succeeds once
        ex = await client.post("/api/device/pair/exchange", json={"code": code, "device_name": "Pixel 9"})
        assert ex.status_code == 200
        ex_body = ex.json()
        assert ex_body["device_token"].startswith("pmc_")
        assert store.verify_token(ex_body["device_token"]) is not None

        # Replay fails
        replay = await client.post("/api/device/pair/exchange", json={"code": code})
        assert replay.status_code == 401

        # Wrong owner cannot revoke
        bad_rev = await client.delete(
            f"/api/device/{ex_body['device_id']}",
            headers={"Authorization": f"Bearer {_token('intruder')}"},
        )
        assert bad_rev.status_code == 404

        # Owner revokes and token immediately stops verifying
        rev = await client.delete(
            f"/api/device/{ex_body['device_id']}",
            headers={"Authorization": f"Bearer {_token('owner_1')}"},
        )
        assert rev.status_code == 200
        assert store.verify_token(ex_body["device_token"]) is None


@pytest.mark.asyncio
async def test_bundle_glb_and_scene_upload_contracts(client_ctx):
    app, db, storage, _store = client_ctx
    headers = {"Authorization": f"Bearer {_token('owner_1')}"}
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        # Presigned capture bundle
        bundle = await client.post(
            "/api/avatars/uploads/bundle",
            json={"handle": "harshal", "content_length": 12_000_000},
            headers=headers,
        )
        assert bundle.status_code == 200
        assert bundle.json()["bundle_key"].startswith("avatars/harshal/bundles/")

        # Reject invalid GLB header
        bad_glb = await client.post(
            "/api/avatars/upload-glb",
            data={"handle": "harshal"},
            files={"file": ("bad.glb", b"not-a-glb-file-at-all!", "model/gltf-binary")},
            headers=headers,
        )
        assert bad_glb.status_code == 422

        # Accept valid GLB v2
        ok_glb = await client.post(
            "/api/avatars/upload-glb",
            data={"handle": "harshal"},
            files={"file": ("me.glb", _make_minimal_glb(), "model/gltf-binary")},
            headers=headers,
        )
        assert ok_glb.status_code == 200
        assert ok_glb.json()["avatar_provider"] == "parame_local"
        assert len(db.updated) == 1

        # Reject unsupported scene extension
        bad_scene = await client.post(
            "/api/avatars/scenes/upload",
            data={"handle": "harshal"},
            files={"file": ("room.ply", b"ply\n", "application/octet-stream")},
            headers=headers,
        )
        assert bad_scene.status_code == 422

        # Accept .sog and .spz
        ok_scene = await client.post(
            "/api/avatars/scenes/upload",
            data={"handle": "harshal"},
            files={"file": ("studio.sog", b"PK\x03\x04fake-sog", "application/octet-stream")},
            headers=headers,
        )
        assert ok_scene.status_code == 200
        assert ok_scene.json()["format"] == "sog"
        assert any(call[1].endswith(".sog") for call in storage.put_calls)


def test_build_request_validates_bundle_key_for_multiview_modes():
    with pytest.raises(ValueError, match="requires bundle_key"):
        avatars.AvatarBuildRequest(
            handle="harshal",
            photo_key="avatars/harshal/uploads/front.jpg",
            mode="hravatar_relight",
        )
    req = avatars.AvatarBuildRequest(
        handle="harshal",
        photo_key="avatars/harshal/uploads/front.jpg",
        mode="full_body_lhm",
        look_name="Studio Full Body",
    )
    assert req.mode == "full_body_lhm"
    assert req.look_name == "Studio Full Body"


@pytest.mark.asyncio
async def test_paired_device_token_uploads_glb_and_revocation_blocks_it(client_ctx):
    app, db, _storage, _store = client_ctx
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        init = await client.post(
            "/api/device/pair/init",
            json={"handle": "harshal", "api_url": "https://api.test"},
            headers={"Authorization": f"Bearer {_token('owner_1')}"},
        )
        assert init.status_code == 200
        code = init.json()["code"]
        assert "api=https%3A%2F%2Fapi.test" in init.json()["qr_payload"]

        ex = await client.post("/api/device/pair/exchange", json={"code": code, "device_name": "Edge 70"})
        assert ex.status_code == 200
        dev_token = ex.json()["device_token"]
        dev_id = ex.json()["device_id"]

        # Real upload-glb succeeds using the paired pmc_ device token!
        ok_up = await client.post(
            "/api/avatars/upload-glb",
            data={"handle": "harshal"},
            files={"file": ("edge.glb", _make_minimal_glb(), "model/gltf-binary")},
            headers={"Authorization": f"Bearer {dev_token}"},
        )
        assert ok_up.status_code == 200
        assert ok_up.json()["avatar_provider"] == "parame_local"
        assert len(db.updated) == 1

        # Revoking immediately turns subsequent upload-glb into 401
        rev = await client.delete(
            f"/api/device/{dev_id}",
            headers={"Authorization": f"Bearer {_token('owner_1')}"},
        )
        assert rev.status_code == 200
        blocked = await client.post(
            "/api/avatars/upload-glb",
            data={"handle": "harshal"},
            files={"file": ("edge.glb", _make_minimal_glb(), "model/gltf-binary")},
            headers={"Authorization": f"Bearer {dev_token}"},
        )
        assert blocked.status_code == 401


@pytest.mark.asyncio
async def test_paired_device_can_self_revoke_on_unpair(client_ctx):
    app, _db, _storage, store = client_ctx
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        init = await client.post(
            "/api/device/pair/init",
            json={"handle": "harshal"},
            headers={"Authorization": f"Bearer {_token('owner_1')}"},
        )
        assert init.status_code == 200
        ex = await client.post("/api/device/pair/exchange", json={"code": init.json()["code"]})
        assert ex.status_code == 200
        dev_token = ex.json()["device_token"]
        dev_id = ex.json()["device_id"]

        self_rev = await client.delete(
            f"/api/device/{dev_id}",
            headers={"Authorization": f"Bearer {dev_token}"},
        )
        assert self_rev.status_code == 200
        assert self_rev.json()["revoked"] is True
        assert store.verify_token(dev_token) is None


@pytest.mark.asyncio
async def test_device_pair_rate_limit_and_api_url_validation(client_ctx):
    app, _db, _storage, _store = client_ctx
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        bad_url = await client.post(
            "/api/device/pair/init",
            json={"handle": "harshal", "api_url": "javascript:alert(1)"},
            headers={"Authorization": f"Bearer {_token('owner_1')}"},
        )
        assert bad_url.status_code == 422

        for _ in range(5):
            r = await client.post("/api/device/pair/exchange", json={"code": "000000"})
            assert r.status_code == 401

        blocked = await client.post("/api/device/pair/exchange", json={"code": "000000"})
        assert blocked.status_code == 429


@pytest.mark.asyncio
async def test_avatar_build_rejects_retired_modes_with_422_and_zero_501(client_ctx):
    app, _db, _storage, _store = client_ctx
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        for retired in ("flashavatar_mv", "da3_fast"):
            res = await client.post(
                "/api/avatars/build",
                json={
                    "handle": "harshal",
                    "photo_key": "avatars/harshal/uploads/front.jpg",
                    "mode": retired,
                    "bundle_key": "avatars/harshal/bundles/cap.zip",
                },
                headers={"Authorization": f"Bearer {_token('owner_1')}"},
            )
            assert res.status_code == 422
