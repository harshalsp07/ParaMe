"""Unit and contract tests for Avatars API, Modal spawn kwargs, and job webhook persistence."""

from __future__ import annotations

import hashlib
import hmac
import json
import sys
import types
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


def _generate_rsa_keypair(kid: str = "av-kid-1"):
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    public_jwk = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(private_key.public_key()))
    public_jwk["kid"] = kid
    public_jwk["use"] = "sig"
    public_jwk["alg"] = "RS256"
    return private_key, public_jwk


TEST_ISSUER = "https://clerk.avatars.example.test"
TEST_JWKS_URL = f"{TEST_ISSUER}/.well-known/jwks.json"
PRIVATE_KEY, PUBLIC_JWK = _generate_rsa_keypair("av-kid-1")
WEBHOOK_SECRET = "test-avatars-webhook-secret"
PUBLIC_DOMAIN = "https://cdn.parame.example.test"


def _sign_clerk_jwt(sub: str = "user_owner_1") -> str:
    payload = {
        "sub": sub,
        "email": f"{sub}@example.com",
        "iss": TEST_ISSUER,
        "exp": datetime.now(timezone.utc) + timedelta(minutes=15),
    }
    return jwt.encode(payload, PRIVATE_KEY, algorithm="RS256", headers={"kid": "av-kid-1"})


def _sign_webhook(body: bytes, secret: str = WEBHOOK_SECRET) -> str:
    return hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()


def _parse_json_maybe(value: Any, default: Any) -> Any:
    if value is None:
        return default
    if isinstance(value, str):
        return json.loads(value)
    return value


class _FakeResult:
    def __init__(self, rows: list[Any]):
        self._rows = rows

    def fetchall(self) -> list[Any]:
        return list(self._rows)

    def fetchone(self) -> Any:
        return self._rows[0] if self._rows else None

    def scalar(self) -> Any:
        if not self._rows:
            return None
        row = self._rows[0]
        if isinstance(row, SimpleNamespace):
            vals = list(vars(row).values())
            return vals[0] if vals else None
        return row


class _FakeDB:
    """In-memory AsyncSession double supporting personas, avatars, songs, voice_models, jobs, usage_ledger."""

    def __init__(
        self,
        *,
        personas: list[dict[str, Any]] | None = None,
        avatars: list[dict[str, Any]] | None = None,
        songs: list[dict[str, Any]] | None = None,
        voice_models: list[dict[str, Any]] | None = None,
        jobs: list[dict[str, Any]] | None = None,
        usage_ledger: list[dict[str, Any]] | None = None,
    ) -> None:
        self.personas = list(personas or [])
        self.avatars = list(avatars or [])
        self.songs = list(songs or [])
        self.voice_models = list(voice_models or [])
        self.jobs = list(jobs or [])
        self.usage_ledger = list(usage_ledger or [])
        self.commits = 0
        self.rollbacks = 0
        self.executed: list[tuple[str, dict[str, Any]]] = []

    def _find_persona(self, persona_id: Any) -> dict[str, Any] | None:
        for p in self.personas:
            if p["id"] == persona_id:
                return p
        return None

    async def execute(self, stmt: Any, params: dict[str, Any] | None = None) -> _FakeResult:
        sql = str(stmt)
        p = dict(params or {})
        self.executed.append((sql, p))

        # --- personas ---
        if "FROM personas" in sql and "FOR UPDATE" in sql:
            matches = [
                SimpleNamespace(id=row["id"])
                for row in self.personas
                if row["id"] == p["persona_id"]
            ]
            return _FakeResult(matches[:1])

        if "FROM personas" in sql and "WHERE handle = :handle" in sql:
            matches = [
                SimpleNamespace(**row)
                for row in self.personas
                if row["handle"] == p["handle"]
            ]
            return _FakeResult(matches[:1])

        if "UPDATE personas" in sql and "active_avatar_id" in sql:
            for row in self.personas:
                if row["id"] == p["persona_id"]:
                    row["active_avatar_id"] = p["avatar_id"]
                    return _FakeResult([SimpleNamespace(**row)])
            return _FakeResult([])

        if "UPDATE personas" in sql and "consent_verified_at" in sql:
            for row in self.personas:
                if row["id"] == p["persona_id"]:
                    row["consent_verified_at"] = datetime.now(timezone.utc)
                    row["consent_embedding_key"] = p["consent_embedding_key"]
                    return _FakeResult([SimpleNamespace(**row)])
            return _FakeResult([])

        # --- avatars ---
        if "FROM avatars a" in sql and "JOIN personas p" in sql and "WHERE a.id = :avatar_id" in sql:
            for av in self.avatars:
                if av["id"] == p["avatar_id"]:
                    owner = self._find_persona(av["persona_id"])
                    if owner is None:
                        return _FakeResult([])
                    joined = {
                        "id": av["id"],
                        "persona_id": av["persona_id"],
                        "status": av["status"],
                        "version": av["version"],
                        "kind": av["kind"],
                        "clerk_user_id": owner.get("clerk_user_id"),
                        "handle": owner.get("handle"),
                    }
                    return _FakeResult([SimpleNamespace(**joined)])
            return _FakeResult([])

        if "SELECT COALESCE(MAX(version), 0) AS max_version" in sql and "FROM avatars" in sql:
            versions = [
                int(row["version"])
                for row in self.avatars
                if row["persona_id"] == p["persona_id"]
            ]
            return _FakeResult([SimpleNamespace(max_version=max(versions) if versions else 0)])

        if "SELECT COUNT(*) AS versions_count" in sql and "FROM avatars" in sql:
            cnt = sum(1 for row in self.avatars if row["persona_id"] == p["persona_id"])
            return _FakeResult([SimpleNamespace(versions_count=cnt)])

        if "INSERT INTO avatars" in sql:
            row = {
                "id": p["id"],
                "persona_id": p["persona_id"],
                "kind": p.get("kind", "splat"),
                "r2_key": p["r2_key"],
                "iris_key": p.get("iris_key"),
                "preview_key": p.get("preview_key"),
                "version": p["version"],
                "status": p.get("status", "queued"),
                "metrics": _parse_json_maybe(p.get("metrics"), {}),
                "created_at": datetime.now(timezone.utc),
            }
            self.avatars.append(row)
            return _FakeResult([SimpleNamespace(**row)])

        if "FROM avatars" in sql and "ORDER BY version DESC" in sql:
            matches = [
                SimpleNamespace(**row)
                for row in sorted(
                    (r for r in self.avatars if r["persona_id"] == p["persona_id"]),
                    key=lambda r: int(r["version"]),
                    reverse=True,
                )
            ]
            return _FakeResult(matches)

        if "FROM avatars" in sql and "WHERE id = :avatar_id" in sql:
            matches = [
                SimpleNamespace(**row)
                for row in self.avatars
                if row["id"] == p["avatar_id"]
                and ("persona_id" not in p or row["persona_id"] == p["persona_id"])
            ]
            return _FakeResult(matches[:1])

        if "UPDATE avatars" in sql:
            for row in self.avatars:
                if row["id"] != p["avatar_id"]:
                    continue
                if "persona_id" in p and row["persona_id"] != p["persona_id"]:
                    continue
                if "status IN ('queued', 'building')" in sql:
                    if row["status"] not in ("queued", "building"):
                        return _FakeResult([])
                    row["status"] = "building"
                    return _FakeResult([SimpleNamespace(**row)])
                if "status NOT IN ('ready', 'failed')" in sql:
                    if row["status"] in ("ready", "failed"):
                        return _FakeResult([])
                    row["status"] = "failed"
                    return _FakeResult([SimpleNamespace(**row)])
                if "SET status = 'failed'" in sql:
                    row["status"] = "failed"
                    return _FakeResult([SimpleNamespace(**row)])
                if "SET status = 'ready'" in sql:
                    row["status"] = "ready"
                    row["kind"] = p["kind"]
                    if p.get("r2_key") is not None:
                        row["r2_key"] = p["r2_key"]
                    row["iris_key"] = p.get("iris_key")
                    row["preview_key"] = p.get("preview_key")
                    row["metrics"] = _parse_json_maybe(p.get("metrics"), {})
                    return _FakeResult([SimpleNamespace(**row)])
            return _FakeResult([])

        # --- songs ---
        if "UPDATE songs" in sql:
            for row in self.songs:
                if row["id"] != p["song_id"]:
                    continue
                if "persona_id" in p and row["persona_id"] != p["persona_id"]:
                    continue
                if "SET status = :stage" in sql:
                    if row["status"] in ("ready", "failed"):
                        return _FakeResult([])
                    row["status"] = p["stage"]
                    return _FakeResult([SimpleNamespace(**row)])
                if "SET status = 'failed'" in sql:
                    if "status NOT IN ('ready', 'failed')" in sql and row["status"] in ("ready", "failed"):
                        return _FakeResult([])
                    row["status"] = "failed"
                    return _FakeResult([SimpleNamespace(**row)])
                if "SET status = 'ready'" in sql:
                    row["status"] = "ready"
                    row["mix_key"] = p.get("mix_key")
                    row["vocals_key"] = p.get("vocals_key")
                    row["expressions_key"] = p.get("expressions_key")
                    row["lyric_timings"] = _parse_json_maybe(p.get("lyric_timings"), [])
                    if p.get("duration_s") is not None:
                        row["duration_s"] = p["duration_s"]
                    if not row.get("provider"):
                        row["provider"] = "modal_acestep"
                    return _FakeResult([SimpleNamespace(**row)])
            return _FakeResult([])

        # --- voice_models ---
        if "INSERT INTO voice_models" in sql:
            row = {
                "id": p["id"],
                "persona_id": p["persona_id"],
                "tier": p["tier"],
                "provider": p["provider"],
                "version": p["version"],
                "r2_key": p["r2_key"],
                "transcript": p.get("transcript"),
                "ref_id": p.get("ref_id"),
                "status": p.get("status"),
                "metrics": _parse_json_maybe(p.get("metrics"), {}),
                "created_at": datetime.now(timezone.utc),
            }
            self.voice_models.append(row)
            return _FakeResult([SimpleNamespace(**row)])

        # --- usage_ledger ---
        if "FROM usage_ledger" in sql:
            total = sum(
                float(row.get("est_cost_cents") or 0.0)
                for row in self.usage_ledger
                if row.get("provider") == p.get("provider")
            )
            return _FakeResult([SimpleNamespace(total_cents=total)])

        if "INSERT INTO usage_ledger" in sql:
            row = dict(p)
            self.usage_ledger.append(row)
            return _FakeResult([SimpleNamespace(**row)])

        # --- jobs ---
        if "INSERT INTO jobs" in sql:
            now = datetime.now(timezone.utc)
            row = {
                "id": p["id"],
                "persona_id": p["persona_id"],
                "type": p["type"],
                "status": p["status"],
                "progress": float(p["progress"]),
                "stage": p["stage"],
                "payload": _parse_json_maybe(p.get("payload"), {}),
                "result": None,
                "error": None,
                "modal_call_id": None,
                "created_at": now,
                "updated_at": now,
            }
            self.jobs.append(row)
            return _FakeResult([SimpleNamespace(**row)])

        if "FROM jobs j" in sql and "WHERE j.id = :job_id" in sql:
            for job in self.jobs:
                if job["id"] == p["job_id"]:
                    owner = self._find_persona(job["persona_id"])
                    merged = dict(job)
                    merged["clerk_user_id"] = owner.get("clerk_user_id") if owner else None
                    return _FakeResult([SimpleNamespace(**merged)])
            return _FakeResult([])

        if "UPDATE jobs" in sql and "SET modal_call_id" in sql:
            for job in self.jobs:
                if job["id"] == p["job_id"]:
                    job["modal_call_id"] = p["modal_call_id"]
                    job["updated_at"] = datetime.now(timezone.utc)
                    return _FakeResult([SimpleNamespace(**job)])
            return _FakeResult([])

        if "UPDATE jobs" in sql and "SET status = 'running'" in sql:
            for job in self.jobs:
                if job["id"] == p["job_id"] and job["status"] not in ("completed", "failed"):
                    job["status"] = "running"
                    job["stage"] = p["stage"]
                    job["progress"] = float(p["progress"])
                    if "partial" in p:
                        existing_res = dict(job.get("result") or {})
                        existing_res.update(_parse_json_maybe(p["partial"], {}))
                        job["result"] = existing_res
                    job["updated_at"] = datetime.now(timezone.utc)
                    return _FakeResult([SimpleNamespace(**job)])
            return _FakeResult([])

        if "UPDATE jobs" in sql and "SET status = 'completed'" in sql:
            for job in self.jobs:
                if job["id"] == p["job_id"] and job["status"] not in ("completed", "failed"):
                    job["status"] = "completed"
                    job["progress"] = 1.0
                    job["stage"] = "completed"
                    job["result"] = _parse_json_maybe(p.get("result"), {})
                    job["error"] = None
                    job["updated_at"] = datetime.now(timezone.utc)
                    return _FakeResult([SimpleNamespace(**job)])
            return _FakeResult([])

        if "UPDATE jobs" in sql and "SET status = 'failed'" in sql:
            for job in self.jobs:
                if job["id"] == p["job_id"] and job["status"] not in ("completed", "failed"):
                    job["status"] = "failed"
                    job["stage"] = "failed"
                    job["error"] = p["error"]
                    job["updated_at"] = datetime.now(timezone.utc)
                    return _FakeResult([SimpleNamespace(**job)])
            return _FakeResult([])

        if "FROM jobs" in sql and "type = 'build_face'" in sql:
            rows = [
                SimpleNamespace(**job)
                for job in sorted(
                    (
                        j
                        for j in self.jobs
                        if j["persona_id"] == p["persona_id"] and j["type"] == "build_face"
                    ),
                    key=lambda r: r.get("created_at") or datetime.min.replace(tzinfo=timezone.utc),
                    reverse=True,
                )
            ]
            return _FakeResult(rows)

        raise AssertionError(f"Unexpected SQL in test fake: {sql} params={p}")

    async def commit(self) -> None:
        self.commits += 1

    async def rollback(self) -> None:
        self.rollbacks += 1


class _FakeStorage:
    def __init__(self, objects: dict[str, dict[str, Any]] | None = None) -> None:
        self.public_bucket = "parame-public"
        self.private_bucket = "parame-private"
        self.objects = dict(objects or {})
        self.presigned_puts: list[tuple[str, str, str, int]] = []

    def presign_put(self, bucket: str, key: str, content_type: str, expires_s: int = 900) -> str:
        self.presigned_puts.append((bucket, key, content_type, expires_s))
        return f"https://r2.example.test/upload/{bucket}/{key}?exp={expires_s}"

    def head_object(self, bucket: str, key: str) -> dict[str, Any] | None:
        if bucket != "private":
            return None
        return self.objects.get(key)

    def put_bytes(self, bucket: str, key: str, data: bytes, content_type: str) -> str:
        self.objects[key] = {"ContentLength": len(data), "ContentType": content_type, "Body": data}
        return key

    def public_url(self, key: str) -> str:
        return f"{PUBLIC_DOMAIN}/{key}"


def _persona_row(
    *,
    handle: str = "alice",
    clerk_user_id: str = "user_owner_1",
    is_public: bool = True,
    active_avatar_id: uuid.UUID | None = None,
    avatar_glb_url: str | None = "https://models.example.test/alice.glb",
) -> dict[str, Any]:
    return {
        "id": uuid.uuid4(),
        "clerk_user_id": clerk_user_id,
        "handle": handle,
        "display_name": "Alice",
        "bio": "",
        "system_prompt": "",
        "avatar_glb_url": avatar_glb_url,
        "avatar_provider": "readyplayerme",
        "voice_provider": "kokoro",
        "voice_config": {},
        "traits": [],
        "social_links": {},
        "is_public": is_public,
        "active_avatar_id": active_avatar_id,
        "active_voice_version": 0,
        "consent_verified_at": None,
        "consent_embedding_key": None,
    }


@pytest.fixture
def clerk_auth_env(monkeypatch: pytest.MonkeyPatch):
    from services import auth

    auth.clear_jwks_cache()
    monkeypatch.setenv("CLERK_JWKS_URL", TEST_JWKS_URL)
    monkeypatch.setenv("CLERK_ISSUER", TEST_ISSUER)
    monkeypatch.setenv("MODAL_WEBHOOK_SECRET", WEBHOOK_SECRET)
    monkeypatch.setenv("MODAL_BUDGET_CENTS", "500")
    monkeypatch.setenv("MODAL_BUILD_FACE_FN", "parame-voice:build_face")
    monkeypatch.setenv("BACKEND_PUBLIC_URL", "https://api.parame.example.test")

    async def _fake_get_jwks(_url: str) -> dict[str, Any]:
        return {"keys": [PUBLIC_JWK]}

    monkeypatch.setattr(auth, "_get_jwks", _fake_get_jwks)
    yield
    auth.clear_jwks_cache()


def _build_app(db: _FakeDB, storage: _FakeStorage, manager: Any) -> FastAPI:
    from db.session import get_db
    from routers import avatars as avatars_router
    from routers import jobs as jobs_router

    app = FastAPI()
    app.include_router(avatars_router.router)
    app.include_router(jobs_router.router)
    app.include_router(jobs_router.internal_router)

    async def _override_db():
        yield db

    app.dependency_overrides[get_db] = _override_db
    app.dependency_overrides[avatars_router.get_storage] = lambda: storage
    app.dependency_overrides[avatars_router.get_job_manager] = lambda: manager
    app.dependency_overrides[jobs_router.get_job_manager] = lambda: manager
    return app


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "bad_content_type",
    ["application/pdf", "image/svg+xml", "image/gif", "audio/wav", "text/plain", ""],
)
async def test_upload_rejects_non_image_content_type(
    clerk_auth_env,
    bad_content_type: str,
):
    from services.jobs import JobManager

    persona = _persona_row()
    db = _FakeDB(personas=[persona])
    storage = _FakeStorage()
    app = _build_app(db, storage, JobManager())
    headers = {"Authorization": f"Bearer {_sign_clerk_jwt('user_owner_1')}"}

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        resp = await client.post(
            "/api/avatars/uploads",
            json={"handle": "alice", "content_type": bad_content_type},
            headers=headers,
        )
    assert resp.status_code == 422
    assert storage.presigned_puts == []


@pytest.mark.asyncio
async def test_upload_validates_content_length_and_returns_presigned_put(clerk_auth_env):
    from services.jobs import JobManager

    persona = _persona_row()
    db = _FakeDB(personas=[persona])
    storage = _FakeStorage()
    app = _build_app(db, storage, JobManager())
    headers = {"Authorization": f"Bearer {_sign_clerk_jwt('user_owner_1')}"}

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        oversized = await client.post(
            "/api/avatars/uploads",
            json={
                "handle": "alice",
                "content_type": "image/jpeg",
                "content_length": 10 * 1024 * 1024 + 1,
            },
            headers=headers,
        )
        assert oversized.status_code == 422

        zero_len = await client.post(
            "/api/avatars/uploads",
            json={"handle": "alice", "content_type": "image/png", "content_length": 0},
            headers=headers,
        )
        assert zero_len.status_code == 422

        ok = await client.post(
            "/api/avatars/uploads",
            json={"handle": "alice", "content_type": "image/webp", "content_length": 2048},
            headers=headers,
        )

    assert ok.status_code == 200
    body = ok.json()
    assert body["photo_key"].startswith("avatars/alice/uploads/")
    assert body["photo_key"].endswith(".webp")
    assert body["upload_url"].startswith("https://r2.example.test/upload/private/")
    assert body["expires_s"] == 900
    assert body["max_bytes"] == 10 * 1024 * 1024
    assert len(storage.presigned_puts) == 1
    assert storage.presigned_puts[0][0] == "private"
    assert storage.presigned_puts[0][2] == "image/webp"


@pytest.mark.asyncio
async def test_build_and_publish_require_owner_jwt(clerk_auth_env):
    from services.jobs import JobManager

    persona = _persona_row(clerk_user_id="user_owner_1")
    avatar_id = uuid.uuid4()
    db = _FakeDB(
        personas=[persona],
        avatars=[
            {
                "id": avatar_id,
                "persona_id": persona["id"],
                "kind": "splat",
                "r2_key": "avatars/alice/v1/head.zip",
                "iris_key": None,
                "preview_key": "avatars/alice/v1/preview.webp",
                "version": 1,
                "status": "ready",
                "metrics": {},
            }
        ],
    )
    photo_key = "avatars/alice/uploads/face.jpg"
    storage = _FakeStorage({photo_key: {"ContentLength": 4096, "ContentType": "image/jpeg"}})

    async def _fake_spawn(fn_ref, job_id, payload):
        return "fc_test_1"

    app = _build_app(db, storage, JobManager(modal_spawn_fn=_fake_spawn))
    other_headers = {"Authorization": f"Bearer {_sign_clerk_jwt('user_intruder_2')}"}

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        assert (
            await client.post(
                "/api/avatars/uploads",
                json={"handle": "alice", "content_type": "image/jpeg"},
            )
        ).status_code == 401
        assert (
            await client.post(
                "/api/avatars/uploads",
                json={"handle": "alice", "content_type": "image/jpeg"},
                headers=other_headers,
            )
        ).status_code == 403

        assert (
            await client.post(
                "/api/avatars/build",
                json={"handle": "alice", "photo_key": photo_key},
            )
        ).status_code == 401
        assert (
            await client.post(
                "/api/avatars/build",
                json={"handle": "alice", "photo_key": photo_key},
                headers=other_headers,
            )
        ).status_code == 403

        assert (await client.post(f"/api/avatars/{avatar_id}/publish")).status_code == 401
        assert (
            await client.post(f"/api/avatars/{avatar_id}/publish", headers=other_headers)
        ).status_code == 403

    assert db.jobs == []
    assert persona["active_avatar_id"] is None


@pytest.mark.asyncio
async def test_build_rejects_cross_persona_photo_key_and_traversal(clerk_auth_env):
    from services.jobs import JobManager

    persona = _persona_row(handle="alice")
    db = _FakeDB(personas=[persona])
    storage = _FakeStorage()
    app = _build_app(db, storage, JobManager())
    headers = {"Authorization": f"Bearer {_sign_clerk_jwt('user_owner_1')}"}

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        for bad_key in (
            "avatars/bob/uploads/stolen.jpg",
            "avatars/alice/../bob/uploads/stolen.jpg",
            "/avatars/alice/uploads/a.jpg",
            "voice/alice/takes/consent/consent_001.wav",
        ):
            resp = await client.post(
                "/api/avatars/build",
                json={"handle": "alice", "photo_key": bad_key},
                headers=headers,
            )
            assert resp.status_code == 422, f"Expected 422 for {bad_key!r}, got {resp.status_code}"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "obj_meta",
    [
        None,
        {"ContentLength": 10 * 1024 * 1024 + 1, "ContentType": "image/jpeg"},
        {"ContentLength": 0, "ContentType": "image/jpeg"},
        {"ContentType": "image/jpeg"},
        {"ContentLength": 2048, "ContentType": "application/octet-stream"},
    ],
)
async def test_build_rejects_invalid_head_object(clerk_auth_env, obj_meta):
    from services.jobs import JobManager

    persona = _persona_row(handle="alice")
    photo_key = "avatars/alice/uploads/photo.jpg"
    objects = {} if obj_meta is None else {photo_key: obj_meta}
    db = _FakeDB(personas=[persona])
    storage = _FakeStorage(objects)
    app = _build_app(db, storage, JobManager())
    headers = {"Authorization": f"Bearer {_sign_clerk_jwt('user_owner_1')}"}

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        resp = await client.post(
            "/api/avatars/build",
            json={"handle": "alice", "photo_key": photo_key},
            headers=headers,
        )
    assert resp.status_code == 422
    assert db.avatars == []
    assert db.jobs == []


@pytest.mark.asyncio
async def test_build_checks_budget_spawns_job_and_handles_dispatch_error(clerk_auth_env):
    from services.jobs import JobDispatchError, JobManager

    persona = _persona_row(handle="alice")
    photo_key = "avatars/alice/uploads/photo.png"
    storage = _FakeStorage({photo_key: {"ContentLength": 512000, "ContentType": "image/png"}})
    headers = {"Authorization": f"Bearer {_sign_clerk_jwt('user_owner_1')}"}

    # 1. Budget exhausted -> 402
    db_exhausted = _FakeDB(
        personas=[persona],
        usage_ledger=[{"provider": "modal", "est_cost_cents": 495.0}],
    )
    app_exhausted = _build_app(db_exhausted, storage, JobManager())
    async with AsyncClient(transport=ASGITransport(app=app_exhausted), base_url="http://test") as client:
        resp = await client.post(
            "/api/avatars/build",
            json={"handle": "alice", "photo_key": photo_key},
            headers=headers,
        )
    assert resp.status_code == 402
    assert db_exhausted.avatars == []

    # 2. Happy path -> version = max + 1, job spawned with avatar_id metadata
    spawn_calls: list[tuple[str | None, str, dict[str, Any]]] = []

    async def _fake_spawn(fn_ref, job_id, payload):
        spawn_calls.append((fn_ref, job_id, payload))
        return "fc_build_123"

    db_ok = _FakeDB(
        personas=[persona],
        avatars=[
            {
                "id": uuid.uuid4(),
                "persona_id": persona["id"],
                "kind": "splat",
                "r2_key": "avatars/alice/v1/head.zip",
                "iris_key": None,
                "preview_key": "avatars/alice/v1/preview.webp",
                "version": 1,
                "status": "ready",
                "metrics": {},
            }
        ],
    )
    app_ok = _build_app(db_ok, storage, JobManager(modal_spawn_fn=_fake_spawn))
    async with AsyncClient(transport=ASGITransport(app=app_ok), base_url="http://test") as client:
        resp = await client.post(
            "/api/avatars/build",
            json={"handle": "alice", "photo_key": photo_key},
            headers=headers,
        )
    assert resp.status_code == 200
    body = resp.json()
    assert body["version"] == 2
    assert uuid.UUID(body["job_id"])
    assert uuid.UUID(body["avatar_id"])
    new_avatar = next(a for a in db_ok.avatars if str(a["id"]) == body["avatar_id"])
    assert new_avatar["status"] == "queued"
    assert new_avatar["kind"] == "splat"
    assert new_avatar["r2_key"] == "avatars/alice/v2/head.zip"
    assert len(spawn_calls) == 1
    assert spawn_calls[0][0] == "parame-voice:build_face"
    assert spawn_calls[0][2]["avatar_id"] == body["avatar_id"]
    assert spawn_calls[0][2]["handle"] == "alice"
    assert spawn_calls[0][2]["photo_key"] == photo_key
    assert spawn_calls[0][2]["version"] == 2
    assert spawn_calls[0][2]["webhook_base_url"] == "https://api.parame.example.test"

    # 3. Dispatch failure -> 503 and avatar marked failed
    async def _failing_spawn(fn_ref, job_id, payload):
        raise JobDispatchError("boom")

    db_fail = _FakeDB(personas=[persona])
    app_fail = _build_app(db_fail, storage, JobManager(modal_spawn_fn=_failing_spawn))
    async with AsyncClient(transport=ASGITransport(app=app_fail), base_url="http://test") as client:
        resp = await client.post(
            "/api/avatars/build",
            json={"handle": "alice", "photo_key": photo_key},
            headers=headers,
        )
    assert resp.status_code == 503
    assert len(db_fail.avatars) == 1
    assert db_fail.avatars[0]["status"] == "failed"


@pytest.mark.asyncio
async def test_get_avatars_returns_active_and_fallback_glb(clerk_auth_env):
    from services.jobs import JobManager

    v1_id = uuid.uuid4()
    persona = _persona_row(
        handle="alice",
        is_public=True,
        active_avatar_id=v1_id,
        avatar_glb_url="https://models.example.test/alice-fallback.glb",
    )
    db = _FakeDB(
        personas=[persona],
        avatars=[
            {
                "id": v1_id,
                "persona_id": persona["id"],
                "kind": "splat",
                "r2_key": "avatars/alice/v1/head.zip",
                "iris_key": None,
                "preview_key": "avatars/alice/v1/preview.webp",
                "version": 1,
                "status": "ready",
                "metrics": {},
            },
            {
                "id": uuid.uuid4(),
                "persona_id": persona["id"],
                "kind": "splat",
                "r2_key": "avatars/alice/v2/head.zip",
                "iris_key": "avatars/alice/v2/iris_occlusion.json",
                "preview_key": "avatars/alice/v2/preview.webp",
                "version": 2,
                "status": "building",
                "metrics": {},
            },
        ],
    )
    app = _build_app(db, _FakeStorage(), JobManager())

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        resp = await client.get("/api/avatars/alice")
    assert resp.status_code == 200
    assert resp.headers.get("cache-control") == "public, max-age=60, s-maxage=60, stale-while-revalidate=300"
    assert resp.json() == {
        "active": {
            "id": str(v1_id),
            "kind": "splat",
            "url": f"{PUBLIC_DOMAIN}/avatars/alice/v1/head.zip",
            "iris_url": None,
            "preview_url": f"{PUBLIC_DOMAIN}/avatars/alice/v1/preview.webp",
            "version": 1,
            "look_name": None,
            "c2pa_sha256": None,
        },
        "active_room_backdrop": None,
        "fallback_glb_url": "https://models.example.test/alice-fallback.glb",
        "versions_count": 2,
    }


@pytest.mark.asyncio
async def test_get_avatars_private_or_unknown_returns_404_without_public_cache(clerk_auth_env):
    from services.jobs import JobManager

    private_persona = _persona_row(handle="secret", is_public=False)
    db = _FakeDB(personas=[private_persona])
    app = _build_app(db, _FakeStorage(), JobManager())

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        r_private = await client.get("/api/avatars/secret")
        r_missing = await client.get("/api/avatars/does-not-exist")

    for r in (r_private, r_missing):
        assert r.status_code == 404
        assert "public" not in (r.headers.get("cache-control") or "").lower()


@pytest.mark.asyncio
async def test_publish_allows_rollback_to_older_ready_version(clerk_auth_env):
    from services.jobs import JobManager

    v1_id = uuid.uuid4()
    v2_id = uuid.uuid4()
    persona = _persona_row(handle="alice")
    db = _FakeDB(
        personas=[persona],
        avatars=[
            {
                "id": v1_id,
                "persona_id": persona["id"],
                "kind": "splat",
                "r2_key": "avatars/alice/v1/head.zip",
                "iris_key": "avatars/alice/v1/iris_occlusion.json",
                "preview_key": "avatars/alice/v1/preview.webp",
                "version": 1,
                "status": "ready",
                "metrics": {},
            },
            {
                "id": v2_id,
                "persona_id": persona["id"],
                "kind": "splat",
                "r2_key": "avatars/alice/v2/head.zip",
                "iris_key": None,
                "preview_key": "avatars/alice/v2/preview.webp",
                "version": 2,
                "status": "ready",
                "metrics": {},
            },
        ],
    )
    app = _build_app(db, _FakeStorage(), JobManager())
    headers = {"Authorization": f"Bearer {_sign_clerk_jwt('user_owner_1')}"}

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        pub_v2 = await client.post(f"/api/avatars/{v2_id}/publish", headers=headers)
        assert pub_v2.status_code == 200
        assert persona["active_avatar_id"] == v2_id

        pub_v1 = await client.post(f"/api/avatars/{v1_id}/publish", headers=headers)
        assert pub_v1.status_code == 200
        assert persona["active_avatar_id"] == v1_id

        live = await client.get("/api/avatars/alice")
    assert live.status_code == 200
    assert live.json()["active"]["id"] == str(v1_id)
    assert live.json()["active"]["version"] == 1
    assert live.json()["active"]["iris_url"] == f"{PUBLIC_DOMAIN}/avatars/alice/v1/iris_occlusion.json"


@pytest.mark.asyncio
async def test_publish_rejects_missing_non_ready_and_malformed_uuid(clerk_auth_env):
    from services.jobs import JobManager

    queued_id = uuid.uuid4()
    persona = _persona_row(handle="alice")
    db = _FakeDB(
        personas=[persona],
        avatars=[
            {
                "id": queued_id,
                "persona_id": persona["id"],
                "kind": "splat",
                "r2_key": "avatars/alice/v1/head.zip",
                "iris_key": None,
                "preview_key": None,
                "version": 1,
                "status": "queued",
                "metrics": {},
            }
        ],
    )
    app = _build_app(db, _FakeStorage(), JobManager())
    headers = {"Authorization": f"Bearer {_sign_clerk_jwt('user_owner_1')}"}

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        assert (
            await client.post(f"/api/avatars/{uuid.uuid4()}/publish", headers=headers)
        ).status_code == 404
        assert (
            await client.post(f"/api/avatars/{queued_id}/publish", headers=headers)
        ).status_code == 409
        assert (
            await client.post("/api/avatars/not-a-uuid/publish", headers=headers)
        ).status_code == 422


@pytest.mark.asyncio
async def test_modal_spawn_kwargs_unpacking(monkeypatch: pytest.MonkeyPatch):
    from services.jobs import _build_modal_spawn_kwargs, _default_modal_spawn

    captured: list[tuple[str, str, dict[str, Any]]] = []

    class _FakeSpawn:
        async def aio(self, **kwargs):
            captured.append((self._app, self._fn, kwargs))
            return SimpleNamespace(object_id="fc_mock_1")

    class _FakeFunction:
        @staticmethod
        def from_name(app_name: str, fn_name: str):
            spawn = _FakeSpawn()
            spawn._app = app_name
            spawn._fn = fn_name
            return SimpleNamespace(spawn=spawn)

    fake_modal = types.SimpleNamespace(Function=_FakeFunction)
    monkeypatch.setitem(sys.modules, "modal", fake_modal)

    build_face_payload = {
        "avatar_id": "av-meta-should-not-leak",
        "handle": "alice",
        "photo_key": "avatars/alice/uploads/p.jpg",
        "version": 3,
        "webhook_base_url": "https://api.example.test",
    }
    assert _build_modal_spawn_kwargs("build_face", "job-1", build_face_payload) == {
        "job_id": "job-1",
        "handle": "alice",
        "photo_key": "avatars/alice/uploads/p.jpg",
        "version": 3,
        "webhook_base_url": "https://api.example.test",
    }
    await _default_modal_spawn("parame-voice:build_face", "job-1", build_face_payload)
    assert "avatar_id" not in captured[-1][2]
    assert captured[-1][2]["handle"] == "alice"

    sing_payload = {
        "song_id": "song-1",
        "handle": "alice",
        "lyrics": "[Verse]\nHello",
        "style_tags": "indie, warm",
        "duration_s": 45,
        "rvc_key": "voice/alice/rvc/v1/model.pth",
        "seed_vc_ref_key": None,
        "target_median_f0_hz": 220.0,
        "extra_meta": "ignore-me",
    }
    await _default_modal_spawn("parame-voice:sing", "job-2", sing_payload)
    assert captured[-1][2] == {
        "job_id": "job-2",
        "song_id": "song-1",
        "handle": "alice",
        "lyrics": "[Verse]\nHello",
        "style_tags": "indie, warm",
        "duration_s": 45,
        "rvc_key": "voice/alice/rvc/v1/model.pth",
        "seed_vc_ref_key": None,
        "target_median_f0_hz": 220.0,
    }

    tv_payload = {"handle": "alice", "version": 1, "speech_takes": []}
    await _default_modal_spawn("parame-voice:train_voice", "job-3", tv_payload)
    assert captured[-1][2] == {"job_id": "job-3", "payload": tv_payload}

    other_payload = {"foo": "bar"}
    await _default_modal_spawn("parame-voice:unknown_fn", "job-4", other_payload)
    assert captured[-1][2] == {"job_id": "job-4", "payload": other_payload}


@pytest.mark.asyncio
async def test_webhook_persistence_build_face_sing_and_train_voice(clerk_auth_env):
    from services.jobs import JobManager

    persona = _persona_row(handle="alice")
    avatar_id = uuid.uuid4()
    avatar_fail_id = uuid.uuid4()
    song_id = uuid.uuid4()
    song_fail_id = uuid.uuid4()
    face_job_id = uuid.uuid4()
    face_fail_job_id = uuid.uuid4()
    sing_job_id = uuid.uuid4()
    sing_fail_job_id = uuid.uuid4()
    voice_job_id = uuid.uuid4()
    voice_bad_tier_job_id = uuid.uuid4()

    db = _FakeDB(
        personas=[persona],
        avatars=[
            {
                "id": avatar_id,
                "persona_id": persona["id"],
                "kind": "splat",
                "r2_key": "avatars/alice/v1/head.zip",
                "iris_key": None,
                "preview_key": None,
                "version": 1,
                "status": "queued",
                "metrics": {},
            },
            {
                "id": avatar_fail_id,
                "persona_id": persona["id"],
                "kind": "splat",
                "r2_key": "avatars/alice/v2/head.zip",
                "iris_key": None,
                "preview_key": None,
                "version": 2,
                "status": "building",
                "metrics": {},
            },
        ],
        songs=[
            {
                "id": song_id,
                "persona_id": persona["id"],
                "provider": "modal_acestep",
                "status": "queued",
                "mix_key": None,
                "vocals_key": None,
                "expressions_key": None,
                "lyric_timings": [],
                "duration_s": 45.0,
            },
            {
                "id": song_fail_id,
                "persona_id": persona["id"],
                "provider": "modal_acestep",
                "status": "composing",
                "mix_key": None,
                "vocals_key": None,
                "expressions_key": None,
                "lyric_timings": [],
                "duration_s": 30.0,
            },
        ],
        jobs=[
            {
                "id": face_job_id,
                "persona_id": persona["id"],
                "type": "build_face",
                "status": "queued",
                "progress": 0.0,
                "stage": "queued",
                "payload": {"avatar_id": str(avatar_id), "handle": "alice", "version": 1},
            },
            {
                "id": face_fail_job_id,
                "persona_id": persona["id"],
                "type": "build_face",
                "status": "running",
                "progress": 0.3,
                "stage": "running_lam",
                "payload": {"avatar_id": str(avatar_fail_id), "handle": "alice", "version": 2},
            },
            {
                "id": sing_job_id,
                "persona_id": persona["id"],
                "type": "sing",
                "status": "queued",
                "progress": 0.0,
                "stage": "queued",
                "payload": {"song_id": str(song_id), "handle": "alice"},
            },
            {
                "id": sing_fail_job_id,
                "persona_id": persona["id"],
                "type": "sing",
                "status": "running",
                "progress": 0.2,
                "stage": "composing",
                "payload": {"song_id": str(song_fail_id), "handle": "alice"},
            },
            {
                "id": voice_job_id,
                "persona_id": persona["id"],
                "type": "train_voice",
                "status": "running",
                "progress": 0.7,
                "stage": "training_rvc",
                "payload": {"handle": "alice", "version": 1},
            },
            {
                "id": voice_bad_tier_job_id,
                "persona_id": persona["id"],
                "type": "train_voice",
                "status": "running",
                "progress": 0.8,
                "stage": "uploading",
                "payload": {"handle": "alice", "version": 2},
            },
        ],
    )
    app = _build_app(db, _FakeStorage(), JobManager())

    async def _post_signed(client: AsyncClient, path: str, body: dict[str, Any]):
        raw = json.dumps(body).encode("utf-8")
        return await client.post(
            path,
            content=raw,
            headers={
                "Content-Type": "application/json",
                "X-ParaMe-Signature": _sign_webhook(raw),
            },
        )

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        # build_face progress -> building
        r = await _post_signed(
            client,
            f"/internal/jobs/{face_job_id}/progress",
            {"stage": "running_lam", "progress": 0.5},
        )
        assert r.status_code == 200
        assert db.avatars[0]["status"] == "building"

        # build_face complete -> ready (does NOT auto-publish active_avatar_id)
        face_complete_body = {
            "status": "completed",
            "provider": "modal",
            "units": 42.0,
            "est_cost_cents": 0.93,
            "result": {
                "kind": "splat",
                "r2_key": "avatars/alice/v1/head.zip",
                "iris_key": "avatars/alice/v1/iris_occlusion.json",
                "preview_key": "avatars/alice/v1/preview.webp",
                "n_splats": 18000,
                "bytes": 4200000,
            },
        }
        r = await _post_signed(client, f"/internal/jobs/{face_job_id}/complete", face_complete_body)
        assert r.status_code == 200
        assert r.json()["duplicate"] is False
        assert db.avatars[0]["status"] == "ready"
        assert db.avatars[0]["iris_key"] == "avatars/alice/v1/iris_occlusion.json"
        assert db.avatars[0]["preview_key"] == "avatars/alice/v1/preview.webp"
        assert db.avatars[0]["metrics"]["n_splats"] == 18000
        assert persona["active_avatar_id"] is None

        # duplicate build_face complete ignored
        dup_body = dict(face_complete_body, result=dict(face_complete_body["result"], iris_key=None))
        r_dup = await _post_signed(client, f"/internal/jobs/{face_job_id}/complete", dup_body)
        assert r_dup.status_code == 200
        assert r_dup.json()["duplicate"] is True
        assert db.avatars[0]["iris_key"] == "avatars/alice/v1/iris_occlusion.json"

        # build_face failed -> failed
        r_ff = await _post_signed(
            client,
            f"/internal/jobs/{face_fail_job_id}/complete",
            {"status": "failed", "error": "oom"},
        )
        assert r_ff.status_code == 200
        assert db.avatars[1]["status"] == "failed"

        # sing progress transitions allowed stages and skips aligning/uploading/done
        for st in ("composing", "separating", "converting", "mixing", "animating"):
            rs = await _post_signed(
                client,
                f"/internal/jobs/{sing_job_id}/progress",
                {"stage": st, "progress": 0.4},
            )
            assert rs.status_code == 200
            assert db.songs[0]["status"] == st

        for non_song_stage in ("aligning", "uploading", "done"):
            rs = await _post_signed(
                client,
                f"/internal/jobs/{sing_job_id}/progress",
                {"stage": non_song_stage, "progress": 0.9},
            )
            assert rs.status_code == 200
            assert db.songs[0]["status"] == "animating"

        # sing complete -> ready, keeps provider='modal_acestep'
        timings = [{"line": "Hello", "start": 0.2, "end": 1.4}]
        sing_complete_body = {
            "status": "completed",
            "provider": "modal",
            "result": {
                "mix_key": f"songs/alice/{song_id}/mix.opus",
                "vocals_key": f"songs/alice/{song_id}/vocals.opus",
                "expressions_key": f"songs/alice/{song_id}/expressions.json",
                "lyric_timings": timings,
                "duration_s": 44,
            },
        }
        r = await _post_signed(client, f"/internal/jobs/{sing_job_id}/complete", sing_complete_body)
        assert r.status_code == 200
        assert db.songs[0]["status"] == "ready"
        assert db.songs[0]["mix_key"] == f"songs/alice/{song_id}/mix.opus"
        assert db.songs[0]["vocals_key"] == f"songs/alice/{song_id}/vocals.opus"
        assert db.songs[0]["expressions_key"] == f"songs/alice/{song_id}/expressions.json"
        assert db.songs[0]["lyric_timings"] == timings
        assert db.songs[0]["duration_s"] == 44.0
        assert db.songs[0]["provider"] == "modal_acestep"

        # sing duplicate ignored
        r_sdup = await _post_signed(
            client,
            f"/internal/jobs/{sing_job_id}/complete",
            {"status": "failed", "error": "late"},
        )
        assert r_sdup.status_code == 200
        assert r_sdup.json()["duplicate"] is True
        assert db.songs[0]["status"] == "ready"

        # sing failed -> failed
        r_sf = await _post_signed(
            client,
            f"/internal/jobs/{sing_fail_job_id}/complete",
            {"status": "failed", "error": "gpu error"},
        )
        assert r_sf.status_code == 200
        assert db.songs[1]["status"] == "failed"

        # train_voice complete -> inserts voice_models + sets consent_verified_at & key
        tv_body = {
            "status": "completed",
            "provider": "modal",
            "result": {
                "handle": "alice",
                "version": 1,
                "consent_cosine": 0.81,
                "consent_embedding_key": "voice/alice/consent/v1/embedding.json",
                "voice_models": [
                    {
                        "tier": "t1_ref",
                        "provider": "modal_s1mini",
                        "version": 1,
                        "r2_key": "voice/alice/s1mini/ref_0.wav",
                        "status": "ready",
                    },
                    {
                        "tier": "t2_piper",
                        "provider": "modal_piper",
                        "version": 1,
                        "r2_key": "voice/alice/piper/v1/model.onnx",
                        "status": "ready",
                    },
                    {
                        "tier": "rvc",
                        "provider": "modal_rvc",
                        "version": 1,
                        "r2_key": "voice/alice/rvc/v1/model.pth",
                        "status": "ready",
                        "metrics": {"median_f0_hz": 215.5},
                    },
                ],
            },
        }
        r = await _post_signed(client, f"/internal/jobs/{voice_job_id}/complete", tv_body)
        assert r.status_code == 200
        assert len(db.voice_models) == 3
        assert {vm["tier"] for vm in db.voice_models} == {"t1_ref", "t2_piper", "rvc"}
        rvc_row = next(vm for vm in db.voice_models if vm["tier"] == "rvc")
        assert rvc_row["metrics"] == {"median_f0_hz": 215.5}
        assert persona["consent_verified_at"] is not None
        assert persona["consent_embedding_key"] == "voice/alice/consent/v1/embedding.json"

        # duplicate train_voice complete ignored (no extra rows)
        r_vdup = await _post_signed(client, f"/internal/jobs/{voice_job_id}/complete", tv_body)
        assert r_vdup.status_code == 200
        assert r_vdup.json()["duplicate"] is True
        assert len(db.voice_models) == 3

        # invalid tier rejected with 422 and rolled back
        bad_tier_body = {
            "status": "completed",
            "provider": "modal",
            "result": {
                "version": 2,
                "voice_models": [
                    {
                        "tier": "bogus_tier",
                        "provider": "modal_x",
                        "version": 2,
                        "r2_key": "voice/alice/bogus.bin",
                    }
                ],
            },
        }
        r_bad = await _post_signed(
            client,
            f"/internal/jobs/{voice_bad_tier_job_id}/complete",
            bad_tier_body,
        )
        assert r_bad.status_code == 422
        assert len(db.voice_models) == 3
        assert db.rollbacks >= 1


@pytest.mark.asyncio
async def test_build_locks_persona_for_update_and_maps_integrity_error_to_409(clerk_auth_env):
    from sqlalchemy.exc import IntegrityError
    from services.jobs import JobManager

    persona = _persona_row(handle="alice")
    photo_key = "avatars/alice/uploads/photo.png"
    storage = _FakeStorage({photo_key: {"ContentLength": 4096, "ContentType": "image/png"}})
    headers = {"Authorization": f"Bearer {_sign_clerk_jwt('user_owner_1')}"}

    class _ConflictDB(_FakeDB):
        async def execute(self, stmt: Any, params: dict[str, Any] | None = None) -> _FakeResult:
            sql = str(stmt)
            if "INSERT INTO avatars" in sql:
                self.executed.append((sql, dict(params or {})))
                raise IntegrityError(sql, params or {}, Exception("duplicate key value"))
            return await super().execute(stmt, params)

    db = _ConflictDB(personas=[persona])
    spawn_called = False

    async def _fake_spawn(fn_ref, job_id, payload):
        nonlocal spawn_called
        spawn_called = True
        return "fc_should_not_run"

    app = _build_app(db, storage, JobManager(modal_spawn_fn=_fake_spawn))
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        resp = await client.post(
            "/api/avatars/build",
            json={"handle": "alice", "photo_key": photo_key},
            headers=headers,
        )

    assert resp.status_code == 409
    assert resp.json()["detail"] == "An avatar build is already starting for this persona; please retry."
    assert db.rollbacks == 1
    assert db.avatars == []
    assert db.jobs == []
    assert spawn_called is False

    lock_idx = next(
        i
        for i, (sql, params) in enumerate(db.executed)
        if "FROM personas" in sql and "FOR UPDATE" in sql and params.get("persona_id") == persona["id"]
    )
    max_idx = next(
        i
        for i, (sql, _params) in enumerate(db.executed)
        if "COALESCE(MAX(version), 0)" in sql and "FROM avatars" in sql
    )
    insert_idx = next(i for i, (sql, _params) in enumerate(db.executed) if "INSERT INTO avatars" in sql)
    assert lock_idx < max_idx < insert_idx


@pytest.mark.asyncio
async def test_list_avatar_versions_owner_only_and_resolves_unpublished_urls(clerk_auth_env):
    from services.jobs import JobManager

    v1_id = uuid.uuid4()
    v2_id = uuid.uuid4()
    v3_id = uuid.uuid4()
    persona = _persona_row(
        handle="alice",
        clerk_user_id="user_owner_1",
        active_avatar_id=v1_id,
    )
    db = _FakeDB(
        personas=[persona],
        avatars=[
            {
                "id": v1_id,
                "persona_id": persona["id"],
                "kind": "splat",
                "r2_key": "avatars/alice/v1/head.zip",
                "iris_key": "avatars/alice/v1/iris_occlusion.json",
                "preview_key": "avatars/alice/v1/preview.webp",
                "version": 1,
                "status": "ready",
                "metrics": {"n_splats": 10000},
                "created_at": datetime(2026, 12, 19, 10, 0, tzinfo=timezone.utc),
            },
            {
                "id": v2_id,
                "persona_id": persona["id"],
                "kind": "splat",
                "r2_key": "avatars/alice/v2/head.zip",
                "iris_key": "avatars/alice/v2/iris_occlusion.json",
                "preview_key": "avatars/alice/v2/preview.webp",
                "version": 2,
                "status": "ready",
                "metrics": {"n_splats": 12000},
                "created_at": datetime(2026, 12, 20, 10, 0, tzinfo=timezone.utc),
            },
            {
                "id": v3_id,
                "persona_id": persona["id"],
                "kind": "splat",
                "r2_key": "avatars/alice/v3/head.zip",
                "iris_key": None,
                "preview_key": None,
                "version": 3,
                "status": "building",
                "metrics": {},
                "created_at": datetime(2026, 12, 20, 11, 0, tzinfo=timezone.utc),
            },
        ],
    )
    storage = _FakeStorage()
    app = _build_app(db, storage, JobManager())
    owner_headers = {"Authorization": f"Bearer {_sign_clerk_jwt('user_owner_1')}"}
    other_headers = {"Authorization": f"Bearer {_sign_clerk_jwt('user_intruder_2')}"}

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        assert (await client.get("/api/avatars/alice/versions")).status_code == 401
        assert (
            await client.get("/api/avatars/alice/versions", headers=other_headers)
        ).status_code == 403
        resp = await client.get("/api/avatars/alice/versions", headers=owner_headers)

    assert resp.status_code == 200
    body = resp.json()
    assert body["handle"] == "alice"
    assert body["active_avatar_id"] == str(v1_id)
    assert body["fallback_glb_url"] == persona["avatar_glb_url"]

    versions = body["versions"]
    assert [v["version"] for v in versions] == [3, 2, 1]

    # Building version does not expose unbuilt URLs
    assert versions[0]["id"] == str(v3_id)
    assert versions[0]["status"] == "building"
    assert versions[0]["url"] is None
    assert versions[0]["is_active"] is False

    # Unpublished ready v2 resolves URLs immediately for owner preview
    assert versions[1]["id"] == str(v2_id)
    assert versions[1]["status"] == "ready"
    assert versions[1]["is_active"] is False
    assert versions[1]["url"] == f"{PUBLIC_DOMAIN}/avatars/alice/v2/head.zip"
    assert versions[1]["iris_url"] == f"{PUBLIC_DOMAIN}/avatars/alice/v2/iris_occlusion.json"
    assert versions[1]["preview_url"] == f"{PUBLIC_DOMAIN}/avatars/alice/v2/preview.webp"

    # Active v1 marked active
    assert versions[2]["id"] == str(v1_id)
    assert versions[2]["is_active"] is True
    assert versions[2]["url"] == f"{PUBLIC_DOMAIN}/avatars/alice/v1/head.zip"


@pytest.mark.asyncio
async def test_direct_avatar_upload_validates_auth_magic_bytes_and_size(clerk_auth_env):
    from services.jobs import JobManager

    persona = _persona_row(handle="alice", clerk_user_id="user_owner_1")
    db = _FakeDB(personas=[persona])
    storage = _FakeStorage()
    app = _build_app(db, storage, JobManager())
    owner_headers = {"Authorization": f"Bearer {_sign_clerk_jwt('user_owner_1')}"}
    other_headers = {"Authorization": f"Bearer {_sign_clerk_jwt('user_intruder_2')}"}
    png_bytes = b"\x89PNG\r\n\x1a\n" + b"\x00\x00\x00\rIHDR" + b"\x01" * 128

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        assert (
            await client.post(
                "/api/avatars/uploads/direct",
                data={"handle": "alice"},
                files={"file": ("face.png", png_bytes, "image/png")},
            )
        ).status_code == 401
        assert (
            await client.post(
                "/api/avatars/uploads/direct",
                data={"handle": "alice"},
                files={"file": ("face.png", png_bytes, "image/png")},
                headers=other_headers,
            )
        ).status_code == 403
        # Reject invalid magic bytes even with image/png header
        bad_resp = await client.post(
            "/api/avatars/uploads/direct",
            data={"handle": "alice"},
            files={"file": ("fake.png", b"not-an-image-at-all", "image/png")},
            headers=owner_headers,
        )
        assert bad_resp.status_code == 422

        # Reject oversized payload (>10 MB)
        big_resp = await client.post(
            "/api/avatars/uploads/direct",
            data={"handle": "alice"},
            files={"file": ("big.png", png_bytes[:16] + b"\x00" * (10 * 1024 * 1024), "image/png")},
            headers=owner_headers,
        )
        assert big_resp.status_code == 422

        ok_resp = await client.post(
            "/api/avatars/uploads/direct",
            data={"handle": "alice"},
            files={"file": ("face.png", png_bytes, "image/png")},
            headers=owner_headers,
        )
        assert ok_resp.status_code == 200
        body = ok_resp.json()
        assert body["photo_key"].startswith("avatars/alice/uploads/")
        assert body["photo_key"].endswith(".png")
        assert body["bytes"] == len(png_bytes)
        assert body["photo_key"] in storage.objects


@pytest.mark.asyncio
async def test_versions_enriches_failed_job_with_allowlisted_error_hint(clerk_auth_env):
    from services.jobs import JobManager

    persona = _persona_row(handle="alice", clerk_user_id="user_owner_1")
    v1_id = uuid.uuid4()
    job_id = uuid.uuid4()
    db = _FakeDB(
        personas=[persona],
        avatars=[
            {
                "id": v1_id,
                "persona_id": persona["id"],
                "kind": "splat",
                "r2_key": "avatars/alice/v1/head.zip",
                "iris_key": None,
                "preview_key": None,
                "version": 1,
                "status": "failed",
                "metrics": {},
                "created_at": datetime(2026, 12, 24, 10, 0, tzinfo=timezone.utc),
            }
        ],
        jobs=[
            {
                "id": job_id,
                "persona_id": persona["id"],
                "type": "build_face",
                "status": "failed",
                "progress": 0.56,
                "stage": "failed",
                "error": "head_zip_over_budget",
                "payload": {"avatar_id": str(v1_id), "handle": "alice"},
                "created_at": datetime(2026, 12, 24, 10, 0, tzinfo=timezone.utc),
            }
        ],
    )
    app = _build_app(db, _FakeStorage(), JobManager())
    owner_headers = {"Authorization": f"Bearer {_sign_clerk_jwt('user_owner_1')}"}
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        resp = await client.get("/api/avatars/alice/versions", headers=owner_headers)
    assert resp.status_code == 200
    v1 = resp.json()["versions"][0]
    assert v1["job_id"] == str(job_id)
    assert v1["error_code"] == "head_zip_over_budget"
    assert v1["error_hint"] is not None
