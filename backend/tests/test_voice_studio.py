"""Unit and contract tests for Voice Studio API and Modal voice training pipeline."""

from __future__ import annotations

import ast
import hashlib
import hmac
import json
import math
import random
import re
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

HEX40_RE = re.compile(r"^[0-9a-f]{40}$")


def _generate_rsa_keypair(kid: str = "vs-kid-1"):
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    public_jwk = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(private_key.public_key()))
    public_jwk["kid"] = kid
    public_jwk["use"] = "sig"
    public_jwk["alg"] = "RS256"
    return private_key, public_jwk


TEST_ISSUER = "https://clerk.voice-studio.example.test"
TEST_JWKS_URL = f"{TEST_ISSUER}/.well-known/jwks.json"
PRIVATE_KEY, PUBLIC_JWK = _generate_rsa_keypair("vs-kid-1")


def _sign_clerk_jwt(sub: str = "user_owner_1") -> str:
    payload = {
        "sub": sub,
        "email": f"{sub}@example.com",
        "iss": TEST_ISSUER,
        "exp": datetime.now(timezone.utc) + timedelta(minutes=15),
    }
    return jwt.encode(payload, PRIVATE_KEY, algorithm="RS256", headers={"kid": "vs-kid-1"})


class _FakeResult:
    def __init__(self, rows: list[Any]):
        self._rows = rows

    def fetchall(self) -> list[Any]:
        return list(self._rows)

    def fetchone(self) -> Any:
        return self._rows[0] if self._rows else None


class _FakeDB:
    """Minimal in-memory AsyncSession double for Voice Studio tests."""

    def __init__(
        self,
        *,
        personas: list[dict[str, Any]] | None = None,
        voice_takes: list[dict[str, Any]] | None = None,
        voice_models: list[dict[str, Any]] | None = None,
        usage_ledger: list[dict[str, Any]] | None = None,
    ) -> None:
        self.personas = list(personas or [])
        self.voice_takes = list(voice_takes or [])
        self.voice_models = list(voice_models or [])
        self.usage_ledger = list(usage_ledger or [])
        self.committed = False
        self.rolled_back = False

    async def execute(self, stmt: Any, params: dict[str, Any] | None = None) -> _FakeResult:
        sql = str(stmt)
        p = params or {}

        if "FROM personas" in sql and "WHERE handle = :handle" in sql:
            matches = [
                SimpleNamespace(**row)
                for row in self.personas
                if row["handle"] == p["handle"]
            ]
            return _FakeResult(matches[:1])

        if "INSERT INTO voice_takes" in sql:
            row = {
                "id": p["id"],
                "persona_id": p["persona_id"],
                "prompt_id": p["prompt_id"],
                "kind": p["kind"],
                "r2_key": p["r2_key"],
                "duration_s": p["duration_s"],
                "rms_db": p["rms_db"],
                "peak_db": p["peak_db"],
                "noise_floor_db": p["noise_floor_db"],
                "accepted": p["accepted"],
                "created_at": datetime.now(timezone.utc),
            }
            self.voice_takes.append(row)
            return _FakeResult([SimpleNamespace(**row)])

        if "FROM voice_takes" in sql and "WHERE persona_id = :persona_id" in sql:
            rows = [
                SimpleNamespace(**row)
                for row in self.voice_takes
                if row["persona_id"] == p["persona_id"] and row.get("accepted", True)
            ]
            return _FakeResult(rows)

        if "SELECT COALESCE(MAX(version), 0) AS max_version" in sql:
            versions = [
                int(m["version"])
                for m in self.voice_models
                if m["persona_id"] == p["persona_id"]
            ]
            return _FakeResult([SimpleNamespace(max_version=max(versions) if versions else 0)])

        if "FROM usage_ledger" in sql:
            total = sum(
                float(r["est_cost_cents"])
                for r in self.usage_ledger
                if r["provider"] == p["provider"] and r["month"] == p["month"]
            )
            return _FakeResult([SimpleNamespace(total_cents=total)])

        if "FROM voice_models vm" in sql and "WHERE vm.id = :model_id" in sql:
            matches = []
            for m in self.voice_models:
                if m["id"] == p["model_id"]:
                    persona = next(
                        (per for per in self.personas if per["id"] == m["persona_id"]),
                        None,
                    )
                    if persona is not None:
                        matches.append(
                            SimpleNamespace(
                                id=m["id"],
                                persona_id=m["persona_id"],
                                tier=m["tier"],
                                version=m["version"],
                                status=m.get("status"),
                                handle=persona["handle"],
                                clerk_user_id=persona["clerk_user_id"],
                            )
                        )
            return _FakeResult(matches[:1])

        if "FROM voice_models" in sql and "WHERE persona_id = :persona_id" in sql:
            rows = [
                SimpleNamespace(**m)
                for m in self.voice_models
                if m["persona_id"] == p["persona_id"]
            ]
            rows.sort(key=lambda r: (r.version, r.tier), reverse=True)
            return _FakeResult(rows)

        if "UPDATE personas" in sql and "SET active_voice_version = :version" in sql:
            for row in self.personas:
                if row["id"] == p["persona_id"]:
                    row["active_voice_version"] = p["version"]
                    return _FakeResult(
                        [
                            SimpleNamespace(
                                id=row["id"],
                                handle=row["handle"],
                                active_voice_version=row["active_voice_version"],
                            )
                        ]
                    )
            return _FakeResult([])

        raise AssertionError(f"Unexpected SQL in fake DB: {sql}")

    async def commit(self) -> None:
        self.committed = True

    async def rollback(self) -> None:
        self.rolled_back = True


class _FakeStorage:
    def __init__(
        self,
        *,
        missing_keys: set[str] | None = None,
        head_fail_with: Exception | None = None,
    ) -> None:
        self.private_bucket = "parame-private"
        self.public_bucket = "parame-public"
        self.missing_keys = set(missing_keys or set())
        self.head_fail_with = head_fail_with
        self.presigned_puts: list[tuple[str, str, str, int]] = []
        self.presigned_gets: list[tuple[str, str, int]] = []
        self.head_checks: list[tuple[str, str]] = []

    def head_object(self, bucket: str, key: str) -> dict[str, Any] | None:
        self.head_checks.append((bucket, key))
        if self.head_fail_with is not None:
            raise self.head_fail_with
        if key in self.missing_keys:
            return None
        return {"ContentLength": 4096, "ContentType": "audio/wav"}

    def presign_put(self, bucket: str, key: str, content_type: str, expires_s: int = 900) -> str:
        self.presigned_puts.append((bucket, key, content_type, expires_s))
        return f"https://r2.example.test/put/{bucket}/{key}?sig=fake"

    def presign_get(self, bucket: str, key: str, expires_s: int = 900) -> str:
        self.presigned_gets.append((bucket, key, expires_s))
        return f"https://r2.example.test/get/{bucket}/{key}?sig=fake"


class _FakeJobManager:
    def __init__(self, *, fail_with: Exception | None = None) -> None:
        self.spawned: list[dict[str, Any]] = []
        self._fail_with = fail_with

    async def spawn(
        self,
        db: Any,
        persona_id: Any,
        job_type: str,
        payload: dict[str, Any] | None,
        modal_fn_ref: str | None,
    ) -> str:
        if self._fail_with is not None:
            raise self._fail_with
        job_id = str(uuid.uuid4())
        self.spawned.append(
            {
                "job_id": job_id,
                "persona_id": persona_id,
                "job_type": job_type,
                "payload": payload,
                "modal_fn_ref": modal_fn_ref,
            }
        )
        return job_id


def _make_persona(
    *,
    handle: str = "harshal",
    clerk_user_id: str = "user_owner_1",
    active_voice_version: int = 0,
) -> dict[str, Any]:
    return {
        "id": uuid.uuid4(),
        "clerk_user_id": clerk_user_id,
        "handle": handle,
        "display_name": handle.capitalize(),
        "bio": "",
        "system_prompt": "",
        "avatar_glb_url": "https://example.test/a.glb",
        "avatar_provider": "rpm",
        "voice_provider": "edge",
        "voice_config": {},
        "traits": {},
        "social_links": {},
        "is_public": True,
        "active_avatar_id": None,
        "active_voice_version": active_voice_version,
        "consent_verified_at": None,
        "consent_embedding_key": None,
    }


def _configure_clerk_jwks(monkeypatch):
    from services import auth

    auth.clear_jwks_cache()
    monkeypatch.setenv("CLERK_JWKS_URL", TEST_JWKS_URL)
    monkeypatch.setenv("CLERK_ISSUER", TEST_ISSUER)

    async def _fake_get_jwks(_url: str) -> dict[str, Any]:
        return {"keys": [PUBLIC_JWK]}

    monkeypatch.setattr(auth, "_get_jwks", _fake_get_jwks)


def _build_test_app(
    db: _FakeDB,
    storage: _FakeStorage | None = None,
    manager: _FakeJobManager | None = None,
) -> FastAPI:
    from db.session import get_db
    from routers import voice_studio

    app = FastAPI()
    app.include_router(voice_studio.router)

    async def _override_db():
        yield db

    app.dependency_overrides[get_db] = _override_db
    app.dependency_overrides[voice_studio.get_storage] = lambda: storage or _FakeStorage()
    app.dependency_overrides[voice_studio.get_job_manager] = lambda: manager or _FakeJobManager()
    return app


def _make_take(persona_id: uuid.UUID, handle: str, kind: str, prompt_id: str, duration_s: float) -> dict[str, Any]:
    return {
        "id": uuid.uuid4(),
        "persona_id": persona_id,
        "prompt_id": prompt_id,
        "kind": kind,
        "r2_key": f"voice/{handle}/takes/{kind}/{prompt_id}.wav",
        "duration_s": duration_s,
        "rms_db": -18.0,
        "peak_db": -3.0,
        "noise_floor_db": -55.0,
        "accepted": True,
    }


@pytest.mark.asyncio
async def test_confirm_take_rejects_clipped_audio_422(monkeypatch):
    _configure_clerk_jwks(monkeypatch)
    persona = _make_persona()
    db = _FakeDB(personas=[persona])
    app = _build_test_app(db)
    headers = {"Authorization": f"Bearer {_sign_clerk_jwt('user_owner_1')}"}

    base = {
        "handle": "harshal",
        "prompt_id": "speech_001",
        "kind": "speech",
        "r2_key": "voice/harshal/takes/speech/speech_001.wav",
        "duration_s": 5.0,
        "rms_db": -18.0,
        "peak_db": -3.0,
        "noise_floor_db": -55.0,
    }

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        # Clipped audio (peak_db > -0.5)
        for bad_peak in (-0.49, 0.0, 1.2):
            resp = await client.post("/api/voice/takes/confirm", headers=headers, json={**base, "peak_db": bad_peak})
            assert resp.status_code == 422, f"Expected 422 for peak_db={bad_peak}, got {resp.status_code}"

        # Too short (duration_s < 1.5)
        for bad_dur in (0.0, 0.8, 1.49):
            resp = await client.post("/api/voice/takes/confirm", headers=headers, json={**base, "duration_s": bad_dur})
            assert resp.status_code == 422, f"Expected 422 for duration_s={bad_dur}, got {resp.status_code}"

        # Non-finite / boolean values rejected
        for bad_body in (
            {**base, "peak_db": True},
            {**base, "duration_s": False},
            {**base, "rms_db": "NaN"},
            {**base, "noise_floor_db": "Infinity"},
        ):
            resp = await client.post("/api/voice/takes/confirm", headers=headers, json=bad_body)
            assert resp.status_code == 422

        # Cross-persona r2_key, traversal r2_key, and invalid kind ('sing' != 'singing')
        for bad_body in (
            {**base, "r2_key": "voice/other/takes/speech/speech_001.wav"},
            {**base, "r2_key": "voice/harshal/takes/speech/../consent/c1.wav"},
            {**base, "r2_key": "voice/harshal/takes/speech/different.wav"},
            {**base, "kind": "sing", "r2_key": "voice/harshal/takes/sing/speech_001.wav"},
        ):
            resp = await client.post("/api/voice/takes/confirm", headers=headers, json=bad_body)
            assert resp.status_code == 422

        assert db.voice_takes == []

        # Exact boundary values (-0.5 dB and 1.5 s) are accepted and stored
        ok_resp = await client.post(
            "/api/voice/takes/confirm",
            headers=headers,
            json={**base, "duration_s": 1.5, "peak_db": -0.5},
        )
        assert ok_resp.status_code == 200
        data = ok_resp.json()
        assert data["r2_key"] == base["r2_key"]
        assert data["accepted"] is True
        assert len(db.voice_takes) == 1
        assert db.committed is True


@pytest.mark.asyncio
async def test_train_requires_consent_and_min_speech_duration(monkeypatch):
    from services.jobs import JobDispatchError

    _configure_clerk_jwks(monkeypatch)
    monkeypatch.setenv("MODAL_BUDGET_CENTS", "2500")
    persona = _make_persona()
    headers = {"Authorization": f"Bearer {_sign_clerk_jwt('user_owner_1')}"}

    # 1. No takes at all -> 422
    db_empty = _FakeDB(personas=[persona])
    mgr_empty = _FakeJobManager()
    async with AsyncClient(
        transport=ASGITransport(app=_build_test_app(db_empty, manager=mgr_empty)),
        base_url="http://test",
    ) as client:
        r = await client.post("/api/voice/train", headers=headers, json={"handle": "harshal"})
        assert r.status_code == 422
        assert mgr_empty.spawned == []

    # 2. Enough speech (320s) but missing consent take -> 422
    db_no_consent = _FakeDB(
        personas=[persona],
        voice_takes=[
            _make_take(persona["id"], "harshal", "speech", f"speech_{i:03d}", 160.0)
            for i in range(1, 3)
        ],
    )
    async with AsyncClient(
        transport=ASGITransport(app=_build_test_app(db_no_consent)),
        base_url="http://test",
    ) as client:
        r = await client.post("/api/voice/train", headers=headers, json={"handle": "harshal"})
        assert r.status_code == 422
        assert "consent" in r.text.lower()

    # 3. Consent present but speech < 300s (299s) -> 422
    db_short = _FakeDB(
        personas=[persona],
        voice_takes=[
            _make_take(persona["id"], "harshal", "consent", "consent_1", 10.0),
            _make_take(persona["id"], "harshal", "speech", "speech_001", 299.0),
        ],
    )
    async with AsyncClient(
        transport=ASGITransport(app=_build_test_app(db_short)),
        base_url="http://test",
    ) as client:
        r = await client.post("/api/voice/train", headers=headers, json={"handle": "harshal"})
        assert r.status_code == 422
        assert "300" in r.text or "5 min" in r.text.lower()

    # 4. Consent + 300s speech (no singing) -> spawns train_voice with rvc_eligible=False
    db_ok = _FakeDB(
        personas=[persona],
        voice_takes=[
            _make_take(persona["id"], "harshal", "consent", "consent_1", 10.0),
            _make_take(persona["id"], "harshal", "speech", "speech_001", 150.0),
            _make_take(persona["id"], "harshal", "speech", "speech_002", 150.0),
        ],
    )
    mgr_ok = _FakeJobManager()
    async with AsyncClient(
        transport=ASGITransport(app=_build_test_app(db_ok, manager=mgr_ok)),
        base_url="http://test",
    ) as client:
        r = await client.post("/api/voice/train", headers=headers, json={"handle": "harshal"})
        assert r.status_code == 200
        body = r.json()
        assert body["job_id"] == mgr_ok.spawned[0]["job_id"]
        assert body["rvc_eligible"] is False
        assert mgr_ok.spawned[0]["job_type"] == "train_voice"
        assert mgr_ok.spawned[0]["payload"]["version"] == 1
        assert mgr_ok.spawned[0]["payload"]["speech_duration_s"] == 300.0

    # 5. Consent + 300s speech + 180s singing -> rvc_eligible=True
    db_sing = _FakeDB(
        personas=[persona],
        voice_takes=[
            _make_take(persona["id"], "harshal", "consent", "consent_1", 10.0),
            _make_take(persona["id"], "harshal", "speech", "speech_001", 300.0),
            _make_take(persona["id"], "harshal", "singing", "singing_001", 180.0),
        ],
        voice_models=[{"id": uuid.uuid4(), "persona_id": persona["id"], "tier": "t2_piper", "version": 2, "status": "ready", "r2_key": "k"}],
    )
    mgr_sing = _FakeJobManager()
    async with AsyncClient(
        transport=ASGITransport(app=_build_test_app(db_sing, manager=mgr_sing)),
        base_url="http://test",
    ) as client:
        r = await client.post("/api/voice/train", headers=headers, json={"handle": "harshal"})
        assert r.status_code == 200
        assert r.json()["rvc_eligible"] is True
        assert mgr_sing.spawned[0]["payload"]["version"] == 3

    # 6. Budget exhausted -> 402 and no spawn
    monkeypatch.setenv("MODAL_BUDGET_CENTS", "100")
    mgr_blocked = _FakeJobManager()
    async with AsyncClient(
        transport=ASGITransport(app=_build_test_app(db_ok, manager=mgr_blocked)),
        base_url="http://test",
    ) as client:
        r = await client.post("/api/voice/train", headers=headers, json={"handle": "harshal"})
        assert r.status_code == 402
        assert mgr_blocked.spawned == []

    # 7. JobDispatchError -> 503 with redacted detail
    monkeypatch.setenv("MODAL_BUDGET_CENTS", "2500")
    mgr_fail = _FakeJobManager(fail_with=JobDispatchError("secret internal modal token leak"))
    async with AsyncClient(
        transport=ASGITransport(app=_build_test_app(db_ok, manager=mgr_fail)),
        base_url="http://test",
    ) as client:
        r = await client.post("/api/voice/train", headers=headers, json={"handle": "harshal"})
        assert r.status_code == 503
        assert "secret internal modal token leak" not in r.text


@pytest.mark.asyncio
async def test_train_requires_owner_jwt(monkeypatch):
    _configure_clerk_jwks(monkeypatch)
    persona = _make_persona(clerk_user_id="user_owner_1")
    model_id = uuid.uuid4()
    db = _FakeDB(
        personas=[persona],
        voice_takes=[
            _make_take(persona["id"], "harshal", "consent", "consent_1", 10.0),
            _make_take(persona["id"], "harshal", "speech", "s1", 320.0),
        ],
        voice_models=[
            {
                "id": model_id,
                "persona_id": persona["id"],
                "tier": "t2_piper",
                "provider": "modal_piper",
                "version": 1,
                "r2_key": "voice/harshal/piper/v1/model.onnx",
                "ref_id": None,
                "status": "ready",
                "metrics": {},
                "created_at": datetime.now(timezone.utc),
            }
        ],
    )
    app = _build_test_app(db)
    attacker_headers = {"Authorization": f"Bearer {_sign_clerk_jwt('user_attacker')}"}

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        # Unauthenticated (401) on all routes
        assert (await client.get("/api/voice/script")).status_code == 401
        assert (
            await client.post(
                "/api/voice/takes/presign",
                json={"handle": "harshal", "prompt_id": "s1", "kind": "speech"},
            )
        ).status_code == 401
        assert (
            await client.post(
                "/api/voice/takes/confirm",
                json={
                    "handle": "harshal",
                    "prompt_id": "s1",
                    "kind": "speech",
                    "r2_key": "voice/harshal/takes/speech/s1.wav",
                    "duration_s": 5.0,
                    "rms_db": -18.0,
                    "peak_db": -3.0,
                    "noise_floor_db": -55.0,
                },
            )
        ).status_code == 401
        assert (await client.post("/api/voice/train", json={"handle": "harshal"})).status_code == 401
        assert (await client.get("/api/voice/models/harshal")).status_code == 401
        assert (await client.post(f"/api/voice/activate/{model_id}")).status_code == 401

        # Authenticated non-owner (403) on owner-scoped routes
        assert (
            await client.post(
                "/api/voice/takes/presign",
                headers=attacker_headers,
                json={"handle": "harshal", "prompt_id": "s1", "kind": "speech"},
            )
        ).status_code == 403
        assert (
            await client.post(
                "/api/voice/takes/confirm",
                headers=attacker_headers,
                json={
                    "handle": "harshal",
                    "prompt_id": "s1",
                    "kind": "speech",
                    "r2_key": "voice/harshal/takes/speech/s1.wav",
                    "duration_s": 5.0,
                    "rms_db": -18.0,
                    "peak_db": -3.0,
                    "noise_floor_db": -55.0,
                },
            )
        ).status_code == 403
        assert (
            await client.post(
                "/api/voice/train",
                headers=attacker_headers,
                json={"handle": "harshal"},
            )
        ).status_code == 403
        assert (
            await client.get("/api/voice/models/harshal", headers=attacker_headers)
        ).status_code == 403
        assert (
            await client.post(f"/api/voice/activate/{model_id}", headers=attacker_headers)
        ).status_code == 403


@pytest.mark.asyncio
async def test_activate_voice_updates_active_version(monkeypatch):
    _configure_clerk_jwks(monkeypatch)
    persona = _make_persona(clerk_user_id="user_owner_1", active_voice_version=1)
    ready_model_id = uuid.uuid4()
    failed_model_id = uuid.uuid4()
    db = _FakeDB(
        personas=[persona],
        voice_models=[
            {
                "id": ready_model_id,
                "persona_id": persona["id"],
                "tier": "t2_piper",
                "provider": "modal_piper",
                "version": 3,
                "r2_key": "voice/harshal/piper/v3/model.onnx",
                "status": "ready",
            },
            {
                "id": failed_model_id,
                "persona_id": persona["id"],
                "tier": "t2_piper",
                "provider": "modal_piper",
                "version": 4,
                "r2_key": "voice/harshal/piper/v4/model.onnx",
                "status": "failed",
            },
        ],
    )
    app = _build_test_app(db)
    headers = {"Authorization": f"Bearer {_sign_clerk_jwt('user_owner_1')}"}

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        # Malformed UUID -> 422
        assert (await client.post("/api/voice/activate/not-a-uuid", headers=headers)).status_code == 422

        # Unknown model -> 404
        assert (await client.post(f"/api/voice/activate/{uuid.uuid4()}", headers=headers)).status_code == 404

        # Failed model cannot be activated -> 409
        assert (await client.post(f"/api/voice/activate/{failed_model_id}", headers=headers)).status_code == 409

        # Ready model updates personas.active_voice_version
        resp = await client.post(f"/api/voice/activate/{ready_model_id}", headers=headers)
        assert resp.status_code == 200
        assert resp.json() == {
            "status": "activated",
            "model_id": str(ready_model_id),
            "handle": "harshal",
            "active_voice_version": 3,
        }
        assert persona["active_voice_version"] == 3
        assert db.committed is True


@pytest.mark.asyncio
async def test_voice_script_counts_and_uniqueness(monkeypatch):
    _configure_clerk_jwks(monkeypatch)
    app = _build_test_app(_FakeDB())
    headers = {"Authorization": f"Bearer {_sign_clerk_jwt('user_owner_1')}"}

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        resp = await client.get("/api/voice/script", headers=headers)
        assert resp.status_code == 200
        body = resp.json()

        assert body["counts"] == {"interview": 12, "speech": 240, "singing": 12, "consent": 1}
        interview = body["interview_prompts"]
        speech = body["speech_prompts"]
        singing = body["singing_prompts"]
        consent = body["consent_template"]

        assert len(interview) == 12
        assert len({p["id"] for p in interview}) == 12
        assert all(p["id"].startswith("interview_") and p["topic"] and p["coach_tip"] and p["target_seconds"] >= 20 for p in interview)
        assert len(speech) == 240
        assert len({p["id"] for p in speech}) == 240
        assert len({p["text"].strip().lower() for p in speech}) == 240
        assert len(singing) == 12
        assert len({p["id"] for p in singing}) == 12
        assert len({p["text"].strip().lower() for p in singing}) == 12
        assert isinstance(consent, str) and "{name}" in consent


@pytest.mark.asyncio
async def test_presign_and_list_models(monkeypatch):
    _configure_clerk_jwks(monkeypatch)
    persona = _make_persona(active_voice_version=2)
    storage = _FakeStorage()
    db = _FakeDB(
        personas=[persona],
        voice_models=[
            {
                "id": uuid.uuid4(),
                "persona_id": persona["id"],
                "tier": tier,
                "provider": provider,
                "version": 2,
                "r2_key": r2_key,
                "ref_id": None,
                "status": "ready",
                "metrics": {
                    "preview_a_key": f"voice/harshal/previews/v2/{tier}_a.wav",
                    "preview_b_key": f"voice/harshal/previews/v2/{tier}_b.wav",
                },
                "created_at": datetime.now(timezone.utc),
            }
            for tier, provider, r2_key in (
                ("t1_ref", "modal_s1mini", "voice/harshal/refs/ref_1.wav"),
                ("t2_piper", "modal_piper", "voice/harshal/piper/v2/model.onnx"),
                ("rvc", "modal_rvc", "voice/harshal/rvc/v2/model.pth"),
                ("seed_vc_ref", "modal_seed_vc", "voice/harshal/refs/sing_ref.wav"),
            )
        ],
    )
    app = _build_test_app(db, storage=storage)
    headers = {"Authorization": f"Bearer {_sign_clerk_jwt('user_owner_1')}"}

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        # Presign valid take
        r_ok = await client.post(
            "/api/voice/takes/presign",
            headers=headers,
            json={"handle": "Harshal", "prompt_id": "singing_001", "kind": "singing"},
        )
        assert r_ok.status_code == 200
        assert r_ok.json()["r2_key"] == "voice/harshal/takes/singing/singing_001.wav"
        assert r_ok.json()["bucket"] == "parame-private"
        assert storage.presigned_puts[-1] == (
            "private",
            "voice/harshal/takes/singing/singing_001.wav",
            "audio/wav",
            900,
        )

        # Reject invalid prompt_id, handle, and kind
        for bad in (
            {"handle": "harshal", "prompt_id": "../evil", "kind": "speech"},
            {"handle": "harshal", "prompt_id": "a/b", "kind": "speech"},
            {"handle": "../harshal", "prompt_id": "s1", "kind": "speech"},
            {"handle": "harshal", "prompt_id": "s1", "kind": "sing"},
        ):
            assert (
                await client.post("/api/voice/takes/presign", headers=headers, json=bad)
            ).status_code == 422

        # List models returns all 4 tiers with presigned A/B preview URLs
        r_models = await client.get("/api/voice/models/harshal", headers=headers)
        assert r_models.status_code == 200
        body = r_models.json()
        assert body["active_voice_version"] == 2
        assert {m["tier"] for m in body["models"]} == {"t1_ref", "t2_piper", "rvc", "seed_vc_ref"}
        for model in body["models"]:
            assert model["active"] is True
            assert model["preview_url"].startswith("https://r2.example.test/get/private/")
            assert model["preview_urls"]["a"].endswith(f"{model['tier']}_a.wav?sig=fake")
            assert model["preview_urls"]["b"].endswith(f"{model['tier']}_b.wav?sig=fake")


class _MemoryR2:
    def __init__(self, objects: dict[tuple[str, str], bytes] | None = None) -> None:
        self.private_bucket = "parame-private"
        self.public_bucket = "parame-public"
        self.store = dict(objects or {})

    def download_file(self, bucket: str, key: str, dest_path: Path) -> bool:
        data = self.store.get((bucket, key))
        if data is None:
            return False
        dest_path.parent.mkdir(parents=True, exist_ok=True)
        dest_path.write_bytes(data)
        return True

    def put_bytes(
        self,
        bucket: str,
        key: str,
        data: bytes,
        content_type: str = "application/octet-stream",
    ) -> str:
        self.store[(bucket, key)] = data
        return key


def test_train_voice_consent_mismatch_aborts(tmp_path):
    from gpu import train_voice

    handle = "harshal"
    objects = {
        ("parame-private", f"voice/{handle}/takes/consent/c1.wav"): b"RIFFconsent",
        **{
            ("parame-private", f"voice/{handle}/takes/speech/s{i}.wav"): f"RIFFspeech{i}".encode()
            for i in range(6)
        },
    }
    r2 = _MemoryR2(objects)
    webhooks: list[tuple[str, dict[str, Any]]] = []
    commands: list[list[str]] = []

    def _embedder(path: Path) -> list[float]:
        # Orthogonal vectors -> cosine similarity 0.0 (< 0.65)
        return [1.0, 0.0] if path.name == "consent.wav" else [0.0, 1.0]

    payload = {
        "handle": handle,
        "version": 1,
        "consent_take": {"prompt_id": "c1", "r2_key": f"voice/{handle}/takes/consent/c1.wav", "duration_s": 8.0},
        "speech_takes": [
            {
                "prompt_id": f"s{i}",
                "r2_key": f"voice/{handle}/takes/speech/s{i}.wav",
                "duration_s": 60.0,
                "rms_db": -18.0,
                "noise_floor_db": -55.0,
                "transcript": f"line {i}",
            }
            for i in range(6)
        ],
        "singing_takes": [],
        "webhook_base_url": "https://api.example.test",
    }

    with pytest.raises(train_voice.ConsentMismatchError, match="consent_mismatch"):
        train_voice.run_train_voice_pipeline(
            job_id="job-consent-fail",
            payload=payload,
            r2=r2,
            embedder=_embedder,
            runner=lambda cmd, cwd=None: commands.append(list(cmd)),
            webhook_fn=lambda url, body: webhooks.append((url, body)),
            workdir=tmp_path / "work",
            weights_dir=tmp_path / "weights",
            rng=random.Random(7),
        )

    assert commands == []
    assert any(
        url.endswith("/internal/jobs/job-consent-fail/complete")
        and body["status"] == "failed"
        and body["error"] == "consent_mismatch"
        for url, body in webhooks
    )
    assert not any("/refs/" in key for _b, key in r2.store)


def test_train_voice_full_pipeline_stages_refs_rvc_and_volume_commit(tmp_path):
    from gpu import train_voice

    handle = "harshal"
    objects: dict[tuple[str, str], bytes] = {
        ("parame-private", f"voice/{handle}/takes/consent/c1.wav"): b"RIFFconsent",
    }
    speech_takes = []
    for i in range(6):
        key = f"voice/{handle}/takes/speech/s{i}.wav"
        objects[("parame-private", key)] = f"RIFFspeech{i}".encode()
        speech_takes.append(
            {
                "prompt_id": f"s{i}",
                "r2_key": key,
                "duration_s": 12.0 if i in (1, 3, 5) else 50.0,
                "rms_db": -16.0 if i in (1, 3, 5) else -22.0,
                "noise_floor_db": -60.0 if i in (1, 3, 5) else -45.0,
                "pitch_variance": 0.1 if i in (1, 3, 5) else 0.9,
                "transcript": f"transcript {i}",
            }
        )
    singing_takes = [
        {
            "prompt_id": "sing_noisy",
            "r2_key": f"voice/{handle}/takes/singing/sing_noisy.wav",
            "duration_s": 100.0,
            "rms_db": -20.0,
            "noise_floor_db": -35.0,
        },
        {
            "prompt_id": "sing_clean",
            "r2_key": f"voice/{handle}/takes/singing/sing_clean.wav",
            "duration_s": 20.0,
            "rms_db": -16.0,
            "noise_floor_db": -62.0,
        },
        {
            "prompt_id": "sing_mid",
            "r2_key": f"voice/{handle}/takes/singing/sing_mid.wav",
            "duration_s": 80.0,
            "rms_db": -18.0,
            "noise_floor_db": -48.0,
        },
    ]
    for st in singing_takes:
        objects[("parame-private", st["r2_key"])] = f"RIFF{st['prompt_id']}".encode()

    r2 = _MemoryR2(objects)
    webhooks: list[tuple[str, dict[str, Any]]] = []
    commands: list[list[str]] = []
    commits: list[str] = []

    def _fake_runner(cmd: list[str], cwd: Path | None = None) -> None:
        commands.append(list(cmd))
        joined = " ".join(cmd)
        # Create expected outputs for ffmpeg, piper export, and applio train/index
        if cmd[0] == "ffmpeg":
            Path(cmd[-1]).parent.mkdir(parents=True, exist_ok=True)
            Path(cmd[-1]).write_bytes(b"RIFF22050")
        elif "piper_tts.train" in joined and "fit" in cmd:
            ckpt_idx = cmd.index("--trainer.default_root_dir") + 1
            ckpt = Path(cmd[ckpt_idx]) / "last.ckpt"
            ckpt.parent.mkdir(parents=True, exist_ok=True)
            ckpt.write_bytes(b"piper-ckpt")
        elif "export_onnx" in joined:
            out_idx = cmd.index("--output-file") + 1
            out = Path(cmd[out_idx])
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_bytes(b"onnx-bytes")
            out.with_suffix(".onnx.json").write_text(json.dumps({"audio": {"sample_rate": 22050}}))
        elif "core.py" in joined and "train" in cmd:
            model_dir = Path(cmd[cmd.index("--output_dir") + 1])
            model_dir.mkdir(parents=True, exist_ok=True)
            (model_dir / "model.pth").write_bytes(b"rvc-pth")
        elif "core.py" in joined and "index" in cmd:
            idx_dir = Path(cmd[cmd.index("--output_dir") + 1])
            idx_dir.mkdir(parents=True, exist_ok=True)
            (idx_dir / "added.index").write_bytes(b"rvc-index")

    def _fake_base_downloader(dest: Path) -> bool:
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(b"base-en-ckpt")
        return True

    payload = {
        "handle": handle,
        "version": 2,
        "consent_take": {"prompt_id": "c1", "r2_key": f"voice/{handle}/takes/consent/c1.wav", "duration_s": 8.0},
        "speech_takes": speech_takes,
        "singing_takes": singing_takes,
        "webhook_base_url": "https://api.example.test",
    }

    fake_volume = SimpleNamespace(commit=lambda: commits.append("committed"))
    result = train_voice.run_train_voice_pipeline(
        job_id="job-ok",
        payload=payload,
        r2=r2,
        embedder=lambda _p: [0.8, 0.6],
        runner=_fake_runner,
        webhook_fn=lambda url, body: webhooks.append((url, body)),
        base_checkpoint_downloader=_fake_base_downloader,
        volume=fake_volume,
        workdir=tmp_path / "work",
        weights_dir=tmp_path / "weights",
        rng=random.Random(3),
    )

    progress_stages = [
        body["stage"]
        for url, body in webhooks
        if url.endswith("/internal/jobs/job-ok/progress")
    ]
    assert progress_stages == [
        "consent_check",
        "picking_refs",
        "training_piper",
        "training_rvc",
        "uploading",
        "done",
    ]
    complete_hooks = [
        body for url, body in webhooks if url.endswith("/internal/jobs/job-ok/complete")
    ]
    assert len(complete_hooks) == 1
    assert complete_hooks[0]["status"] == "completed"
    assert isinstance(complete_hooks[0]["est_cost_cents"], float)
    assert math.isfinite(complete_hooks[0]["est_cost_cents"]) and complete_hooks[0]["est_cost_cents"] >= 0.0

    # Top 3 speech refs chosen (s1, s3, s5) + cleanest singing ref (sing_clean)
    assert r2.store[("parame-private", f"voice/{handle}/refs/ref_1.txt")] in (
        b"transcript 1",
        b"transcript 3",
        b"transcript 5",
    )
    assert r2.store[("parame-private", f"voice/{handle}/refs/sing_ref.wav")] == b"RIFFsing_clean"
    assert r2.store[("parame-private", f"voice/{handle}/piper/v2/model.onnx")] == b"onnx-bytes"
    assert ("parame-private", f"voice/{handle}/piper/v2/model.onnx.json") in r2.store
    assert r2.store[("parame-private", f"voice/{handle}/rvc/v2/model.pth")] == b"rvc-pth"
    assert r2.store[("parame-private", f"voice/{handle}/rvc/v2/added.index")] == b"rvc-index"
    assert result["rvc_trained"] is True
    assert commits == ["committed"]

    # Applio CLI steps invoked in order
    applio_steps = [c[2] for c in commands if len(c) > 2 and "core.py" in c[1]]
    assert applio_steps == ["preprocess", "extract", "train", "index"]


def test_train_voice_skips_rvc_when_singing_under_3_min(tmp_path):
    from gpu import train_voice

    handle = "harshal"
    objects = {
        ("parame-private", f"voice/{handle}/takes/consent/c1.wav"): b"RIFFconsent",
        ("parame-private", f"voice/{handle}/takes/speech/s1.wav"): b"RIFFspeech1",
        ("parame-private", f"voice/{handle}/takes/singing/sing_1.wav"): b"RIFFsing1",
    }
    r2 = _MemoryR2(objects)
    commands: list[list[str]] = []

    def _fake_runner(cmd: list[str], cwd: Path | None = None) -> None:
        commands.append(list(cmd))
        joined = " ".join(cmd)
        if cmd[0] == "ffmpeg":
            Path(cmd[-1]).parent.mkdir(parents=True, exist_ok=True)
            Path(cmd[-1]).write_bytes(b"RIFF22050")
        elif "piper_tts.train" in joined and "fit" in cmd:
            ckpt = Path(cmd[cmd.index("--trainer.default_root_dir") + 1]) / "last.ckpt"
            ckpt.parent.mkdir(parents=True, exist_ok=True)
            ckpt.write_bytes(b"ckpt")
        elif "export_onnx" in joined:
            out = Path(cmd[cmd.index("--output-file") + 1])
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_bytes(b"onnx")
            out.with_suffix(".onnx.json").write_text("{}")

    payload = {
        "handle": handle,
        "version": 1,
        "consent_take": {"prompt_id": "c1", "r2_key": f"voice/{handle}/takes/consent/c1.wav", "duration_s": 8.0},
        "speech_takes": [
            {
                "prompt_id": "s1",
                "r2_key": f"voice/{handle}/takes/speech/s1.wav",
                "duration_s": 320.0,
                "rms_db": -18.0,
                "noise_floor_db": -55.0,
                "transcript": "hello",
            }
        ],
        "singing_takes": [
            {
                "prompt_id": "sing_1",
                "r2_key": f"voice/{handle}/takes/singing/sing_1.wav",
                "duration_s": 179.0,
                "rms_db": -18.0,
                "noise_floor_db": -55.0,
            }
        ],
        "webhook_base_url": "https://api.example.test",
    }

    result = train_voice.run_train_voice_pipeline(
        job_id="job-no-rvc",
        payload=payload,
        r2=r2,
        embedder=lambda _p: [1.0, 0.0],
        runner=_fake_runner,
        webhook_fn=lambda _u, _b: None,
        base_checkpoint_downloader=lambda dest: (dest.parent.mkdir(parents=True, exist_ok=True) or dest.write_bytes(b"b") or True),
        workdir=tmp_path / "work",
        weights_dir=tmp_path / "weights",
    )

    assert result["rvc_trained"] is False
    assert not any("core.py" in " ".join(c) for c in commands)
    assert not any("/rvc/" in key for _b, key in r2.store)


def test_train_voice_rejects_cross_persona_r2_key(tmp_path):
    from gpu import train_voice

    payload = {
        "handle": "harshal",
        "version": 1,
        "consent_take": {"prompt_id": "c1", "r2_key": "voice/victim/takes/consent/c1.wav", "duration_s": 8.0},
        "speech_takes": [
            {
                "prompt_id": "speech_001",
                "r2_key": "voice/harshal/takes/speech/speech_001.wav",
                "duration_s": 320.0,
                "transcript": "Morning sunlight spilled across the wooden kitchen table.",
            }
        ],
        "singing_takes": [],
    }
    with pytest.raises(ValueError, match="voice/harshal/takes/"):
        train_voice.run_train_voice_pipeline(
            job_id="job-idor",
            payload=payload,
            r2=_MemoryR2(),
            embedder=lambda _p: [1.0],
            runner=lambda _c, cwd=None: None,
            webhook_fn=lambda _u, _b: None,
            workdir=tmp_path / "work",
            weights_dir=tmp_path / "weights",
        )


def test_train_voice_pinned_shas_and_main_mount():
    from gpu import train_voice

    assert HEX40_RE.match(train_voice.PIPER_COMMIT_SHA)
    assert HEX40_RE.match(train_voice.APPLIO_COMMIT_SHA)
    assert HEX40_RE.match(train_voice.SPEECHBRAIN_COMMIT_SHA)
    assert train_voice.TRAIN_VOICE_RESOURCE_CONFIG == {"gpu": ["L4", "A10G"], "timeout": 5400}

    # Verify backend/main.py imports voice_studio and mounts voice_studio.router via AST
    source = (BACKEND_DIR / "main.py").read_text(encoding="utf-8")
    tree = ast.parse(source)
    imported_voice_studio = any(
        isinstance(node, ast.ImportFrom)
        and node.module == "routers"
        and any(alias.name == "voice_studio" for alias in node.names)
        for node in ast.walk(tree)
    )
    included_router = any(
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "include_router"
        and node.args
        and isinstance(node.args[0], ast.Attribute)
        and isinstance(node.args[0].value, ast.Name)
        and node.args[0].value.id == "voice_studio"
        and node.args[0].attr == "router"
        for node in ast.walk(tree)
    )
    assert imported_voice_studio, "backend/main.py must import voice_studio from routers"
    assert included_router, "backend/main.py must call app.include_router(voice_studio.router)"


@pytest.mark.asyncio
async def test_train_payload_bridges_canonical_transcripts_to_pipeline(monkeypatch, tmp_path):
    from gpu import train_voice
    from routers import voice_studio

    _configure_clerk_jwks(monkeypatch)
    monkeypatch.setenv("MODAL_BUDGET_CENTS", "2500")
    persona = _make_persona()
    headers = {"Authorization": f"Bearer {_sign_clerk_jwt('user_owner_1')}"}

    # Unknown speech prompt_id fails closed with 422
    db_bad_prompt = _FakeDB(
        personas=[persona],
        voice_takes=[
            _make_take(persona["id"], "harshal", "consent", "consent_1", 8.0),
            _make_take(persona["id"], "harshal", "speech", "speech_999", 320.0),
        ],
    )
    async with AsyncClient(
        transport=ASGITransport(app=_build_test_app(db_bad_prompt)),
        base_url="http://test",
    ) as client:
        r_bad = await client.post("/api/voice/train", headers=headers, json={"handle": "harshal"})
        assert r_bad.status_code == 422
        assert "speech_999" in r_bad.text

    # Valid catalog prompts (script + interview) flow end-to-end from /api/voice/train -> run_train_voice_pipeline
    db = _FakeDB(
        personas=[persona],
        voice_takes=[
            _make_take(persona["id"], "harshal", "consent", "consent_1", 8.0),
            _make_take(persona["id"], "harshal", "speech", "speech_001", 120.0),
            _make_take(persona["id"], "harshal", "speech", "speech_002", 120.0),
            _make_take(persona["id"], "harshal", "speech", "interview_002", 80.0),
        ],
    )
    mgr = _FakeJobManager()
    async with AsyncClient(
        transport=ASGITransport(app=_build_test_app(db, manager=mgr)),
        base_url="http://test",
    ) as client:
        resp = await client.post("/api/voice/train", headers=headers, json={"handle": "harshal"})
        assert resp.status_code == 200

    payload = mgr.spawned[0]["payload"]
    assert payload["consent_take"]["transcript"]
    assert payload["speech_takes"][0]["transcript"] == voice_studio.SPEECH_SENTENCES[0]
    assert payload["speech_takes"][1]["transcript"] == voice_studio.SPEECH_SENTENCES[1]
    assert payload["speech_takes"][2]["transcript"] == voice_studio.INTERVIEW_PROMPT_MAP["interview_002"]

    r2 = _MemoryR2(
        {
            ("parame-private", payload["consent_take"]["r2_key"]): b"RIFFconsent",
            ("parame-private", payload["speech_takes"][0]["r2_key"]): b"RIFFs1",
            ("parame-private", payload["speech_takes"][1]["r2_key"]): b"RIFFs2",
            ("parame-private", payload["speech_takes"][2]["r2_key"]): b"RIFFs3",
        }
    )

    def _runner(cmd: list[str], cwd: Path | None = None) -> None:
        joined = " ".join(cmd)
        if cmd[0] == "ffmpeg":
            Path(cmd[-1]).parent.mkdir(parents=True, exist_ok=True)
            Path(cmd[-1]).write_bytes(b"RIFF22050")
        elif "piper_tts.train" in joined and "fit" in cmd:
            ckpt = Path(cmd[cmd.index("--trainer.default_root_dir") + 1]) / "last.ckpt"
            ckpt.parent.mkdir(parents=True, exist_ok=True)
            ckpt.write_bytes(b"ckpt")
        elif "export_onnx" in joined:
            out = Path(cmd[cmd.index("--output-file") + 1])
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_bytes(b"onnx")
            out.with_suffix(".onnx.json").write_text("{}")

    workdir = tmp_path / "bridge"
    train_voice.run_train_voice_pipeline(
        job_id="job-bridge",
        payload=payload,
        r2=r2,
        embedder=lambda _p: [1.0, 0.0],
        runner=_runner,
        webhook_fn=lambda _u, _b: None,
        base_checkpoint_downloader=lambda dest: (
            dest.parent.mkdir(parents=True, exist_ok=True) or dest.write_bytes(b"base") or True
        ),
        workdir=workdir,
        weights_dir=tmp_path / "weights",
    )

    ref1_txt = r2.store[("parame-private", "voice/harshal/refs/ref_1.txt")].decode("utf-8")
    assert ref1_txt in {
        voice_studio.SPEECH_SENTENCES[0],
        voice_studio.SPEECH_SENTENCES[1],
        voice_studio.INTERVIEW_PROMPT_MAP["interview_002"],
    }
    meta_lines = (workdir / "piper_dataset" / "metadata.csv").read_text(encoding="utf-8").strip().splitlines()
    assert len(meta_lines) == 3
    assert meta_lines[0] == f"utt_0000.wav|{voice_studio.SPEECH_SENTENCES[0]}"
    assert meta_lines[1] == f"utt_0001.wav|{voice_studio.SPEECH_SENTENCES[1]}"
    assert meta_lines[2] == f"utt_0002.wav|{voice_studio.INTERVIEW_PROMPT_MAP['interview_002']}"

    # Direct pipeline call rejects empty speech transcript upfront
    with pytest.raises(ValueError, match="transcript"):
        train_voice.run_train_voice_pipeline(
            job_id="job-empty-txt",
            payload={
                "handle": "harshal",
                "version": 1,
                "consent_take": payload["consent_take"],
                "speech_takes": [{**payload["speech_takes"][0], "transcript": "   "}],
                "singing_takes": [],
            },
            r2=r2,
            embedder=lambda _p: [1.0, 0.0],
            runner=_runner,
            webhook_fn=lambda _u, _b: None,
            workdir=tmp_path / "empty_txt",
            weights_dir=tmp_path / "weights",
        )


@pytest.mark.asyncio
async def test_train_deduplicates_duplicate_voice_takes_and_refs(monkeypatch):
    from gpu import train_voice

    _configure_clerk_jwks(monkeypatch)
    monkeypatch.setenv("MODAL_BUDGET_CENTS", "2500")
    persona = _make_persona()
    headers = {"Authorization": f"Bearer {_sign_clerk_jwt('user_owner_1')}"}

    # Re-confirming speech_001 (200s earlier, 160s latest) must count 160s, NOT 360s
    db_dupes = _FakeDB(
        personas=[persona],
        voice_takes=[
            _make_take(persona["id"], "harshal", "consent", "consent_1", 10.0),
            _make_take(persona["id"], "harshal", "speech", "speech_001", 200.0),
            _make_take(persona["id"], "harshal", "speech", "speech_001", 160.0),
        ],
    )
    mgr = _FakeJobManager()
    async with AsyncClient(
        transport=ASGITransport(app=_build_test_app(db_dupes, manager=mgr)),
        base_url="http://test",
    ) as client:
        r = await client.post("/api/voice/train", headers=headers, json={"handle": "harshal"})
        assert r.status_code == 422
        assert "160.0s" in r.text
        assert mgr.spawned == []

    # rank_speech_takes must never duplicate the same clip into ref_1..ref_3
    ranked = train_voice.rank_speech_takes(
        [
            {"prompt_id": "speech_001", "r2_key": "voice/h/takes/speech/speech_001.wav", "duration_s": 12.0, "rms_db": -16.0, "noise_floor_db": -60.0},
            {"prompt_id": "speech_001", "r2_key": "voice/h/takes/speech/speech_001.wav", "duration_s": 12.0, "rms_db": -16.0, "noise_floor_db": -60.0},
            {"prompt_id": "speech_002", "r2_key": "voice/h/takes/speech/speech_001.wav", "duration_s": 12.0, "rms_db": -16.0, "noise_floor_db": -60.0},
            {"prompt_id": "speech_003", "r2_key": "voice/h/takes/speech/speech_003.wav", "duration_s": 12.0, "rms_db": -18.0, "noise_floor_db": -55.0},
        ],
        limit=3,
    )
    assert [t["prompt_id"] for t in ranked] == ["speech_001", "speech_003"]


def test_train_voice_trims_sing_ref_over_20s(tmp_path):
    from gpu import train_voice

    handle = "harshal"
    objects = {
        ("parame-private", f"voice/{handle}/takes/consent/c1.wav"): b"RIFFconsent",
        ("parame-private", f"voice/{handle}/takes/speech/speech_001.wav"): b"RIFFspeech",
        ("parame-private", f"voice/{handle}/takes/singing/singing_001.wav"): b"RIFFsing_full_45s",
    }
    r2 = _MemoryR2(objects)
    commands: list[list[str]] = []

    def _runner(cmd: list[str], cwd: Path | None = None) -> None:
        commands.append(list(cmd))
        joined = " ".join(cmd)
        if cmd[0] == "ffmpeg":
            out_path = Path(cmd[-1])
            out_path.parent.mkdir(parents=True, exist_ok=True)
            out_path.write_bytes(b"RIFFsing_trimmed_20s" if "-t" in cmd else b"RIFF22050")
        elif "piper_tts.train" in joined and "fit" in cmd:
            ckpt = Path(cmd[cmd.index("--trainer.default_root_dir") + 1]) / "last.ckpt"
            ckpt.parent.mkdir(parents=True, exist_ok=True)
            ckpt.write_bytes(b"ckpt")
        elif "export_onnx" in joined:
            out = Path(cmd[cmd.index("--output-file") + 1])
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_bytes(b"onnx")
            out.with_suffix(".onnx.json").write_text("{}")

    payload = {
        "handle": handle,
        "version": 1,
        "consent_take": {"prompt_id": "c1", "r2_key": f"voice/{handle}/takes/consent/c1.wav", "duration_s": 8.0},
        "speech_takes": [
            {
                "prompt_id": "speech_001",
                "r2_key": f"voice/{handle}/takes/speech/speech_001.wav",
                "duration_s": 320.0,
                "transcript": "Morning sunlight spilled across the wooden kitchen table.",
            }
        ],
        "singing_takes": [
            {
                "prompt_id": "singing_001",
                "r2_key": f"voice/{handle}/takes/singing/singing_001.wav",
                "duration_s": 45.0,
                "rms_db": -16.0,
                "noise_floor_db": -60.0,
            }
        ],
    }

    train_voice.run_train_voice_pipeline(
        job_id="job-trim-sing",
        payload=payload,
        r2=r2,
        embedder=lambda _p: [1.0, 0.0],
        runner=_runner,
        webhook_fn=lambda _u, _b: None,
        base_checkpoint_downloader=lambda dest: (
            dest.parent.mkdir(parents=True, exist_ok=True) or dest.write_bytes(b"base") or True
        ),
        workdir=tmp_path / "trim",
        weights_dir=tmp_path / "weights",
    )

    trim_cmds = [c for c in commands if c[0] == "ffmpeg" and "-t" in c and c[c.index("-t") + 1] == "20"]
    assert len(trim_cmds) == 1
    assert r2.store[("parame-private", f"voice/{handle}/refs/sing_ref.wav")] == b"RIFFsing_trimmed_20s"


def test_default_embedder_downmixes_stereo_and_resamples_to_16k(monkeypatch, tmp_path):
    import types
    from gpu import train_voice

    calls: dict[str, Any] = {}

    class _FakeTensor:
        def __init__(self, data: list[list[float]]) -> None:
            self._data = data

        @property
        def ndim(self) -> int:
            return 2

        @property
        def shape(self) -> tuple[int, int]:
            return (len(self._data), len(self._data[0]))

        def mean(self, dim: int = 0, keepdim: bool = False) -> "_FakeTensor":
            calls["downmixed"] = (dim, keepdim, self.shape)
            assert dim == 0 and keepdim is True
            cols = len(self._data[0])
            avg = [sum(row[c] for row in self._data) / len(self._data) for c in range(cols)]
            return _FakeTensor([avg])

        def squeeze(self) -> "_FakeEmb":
            return _FakeEmb(self._data[0])

    class _FakeEmb:
        def __init__(self, values: list[float]) -> None:
            self._values = values

        def tolist(self) -> list[float]:
            return list(self._values)

    fake_sb = types.ModuleType("speechbrain")
    fake_sb_inf = types.ModuleType("speechbrain.inference")
    fake_sb_spk = types.ModuleType("speechbrain.inference.speaker")

    class _FakeClassifier:
        @classmethod
        def from_hparams(cls, source: str, savedir: str) -> "_FakeClassifier":
            return cls()

        def encode_batch(self, sig: _FakeTensor) -> _FakeTensor:
            calls["encoded_shape"] = sig.shape
            assert sig.shape[0] == 1
            return _FakeTensor([[0.25, 0.5, 0.75]])

    fake_sb_spk.EncoderClassifier = _FakeClassifier  # type: ignore[attr-defined]

    fake_ta = types.ModuleType("torchaudio")
    fake_ta.load = lambda _path: (_FakeTensor([[0.2, 0.4, 0.6], [0.6, 0.8, 1.0]]), 48000)  # type: ignore[attr-defined]

    def _fake_resample(sig: _FakeTensor, orig_sr: int, new_sr: int) -> _FakeTensor:
        calls["resampled"] = (orig_sr, new_sr, sig.shape)
        return sig

    fake_ta.functional = SimpleNamespace(resample=_fake_resample)  # type: ignore[attr-defined]

    monkeypatch.setitem(sys.modules, "speechbrain", fake_sb)
    monkeypatch.setitem(sys.modules, "speechbrain.inference", fake_sb_inf)
    monkeypatch.setitem(sys.modules, "speechbrain.inference.speaker", fake_sb_spk)
    monkeypatch.setitem(sys.modules, "torchaudio", fake_ta)

    embedder = train_voice._make_default_embedder(tmp_path / "weights")
    vec = embedder(tmp_path / "stereo.wav")
    assert vec == [0.25, 0.5, 0.75]
    assert calls["downmixed"] == (0, True, (2, 3))
    assert calls["resampled"] == (48000, 16000, (1, 3))
    assert calls["encoded_shape"] == (1, 3)


@pytest.mark.asyncio
async def test_confirm_take_rejects_missing_r2_object_422(monkeypatch):
    _configure_clerk_jwks(monkeypatch)
    persona = _make_persona()
    headers = {"Authorization": f"Bearer {_sign_clerk_jwt('user_owner_1')}"}
    key = "voice/harshal/takes/speech/speech_001.wav"
    body = {
        "handle": "harshal",
        "prompt_id": "speech_001",
        "kind": "speech",
        "r2_key": key,
        "duration_s": 5.0,
        "rms_db": -18.0,
        "peak_db": -3.0,
        "noise_floor_db": -55.0,
    }

    db_missing = _FakeDB(personas=[persona])
    storage_missing = _FakeStorage(missing_keys={key})
    async with AsyncClient(
        transport=ASGITransport(app=_build_test_app(db_missing, storage=storage_missing)),
        base_url="http://test",
    ) as client:
        r = await client.post("/api/voice/takes/confirm", headers=headers, json=body)
        assert r.status_code == 422
        assert "not found" in r.text.lower()
        assert storage_missing.head_checks == [("private", key)]
        assert db_missing.voice_takes == []

    db_err = _FakeDB(personas=[persona])
    storage_err = _FakeStorage(head_fail_with=RuntimeError("R2 unconfigured"))
    async with AsyncClient(
        transport=ASGITransport(app=_build_test_app(db_err, storage=storage_err)),
        base_url="http://test",
    ) as client:
        r = await client.post("/api/voice/takes/confirm", headers=headers, json=body)
        assert r.status_code == 503
        assert db_err.voice_takes == []


def test_default_base_checkpoint_downloader_defaults_to_piper_dataset(monkeypatch, tmp_path):
    import types
    from gpu import train_voice

    monkeypatch.delenv("PIPER_BASE_CHECKPOINT_REPO", raising=False)
    monkeypatch.delenv("PIPER_BASE_CHECKPOINT_FILE", raising=False)
    monkeypatch.delenv("PIPER_BASE_CHECKPOINT_REPO_TYPE", raising=False)

    src_ckpt = tmp_path / "cached.ckpt"
    src_ckpt.write_bytes(b"ckpt-data")
    seen: dict[str, Any] = {}

    fake_hf = types.ModuleType("huggingface_hub")

    def _fake_download(**kwargs: Any) -> str:
        seen.update(kwargs)
        return str(src_ckpt)

    fake_hf.hf_hub_download = _fake_download  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "huggingface_hub", fake_hf)

    dest = tmp_path / "vol" / "piper" / "base_en" / "model.ckpt"
    assert train_voice._default_base_checkpoint_downloader(dest) is True
    assert dest.read_bytes() == b"ckpt-data"
    assert seen == {
        "repo_id": "rhasspy/piper-checkpoints",
        "filename": "en/en_US/lessac/medium/epoch=2164-step=1355540.ckpt",
        "repo_type": "dataset",
    }


def test_merge_whisper_segments_splits_overlong_segments_with_and_without_words():
    from gpu import train_voice

    words = []
    t = 0.0
    for i in range(40):
        txt = f"word{i}." if i in (9, 19, 29, 39) else f"word{i}"
        words.append({"start": t, "end": t + 0.7, "word": txt})
        t += 0.74
    long_text = " ".join(w["word"] for w in words)
    segs = train_voice._merge_whisper_segments(
        [{"start": 0.0, "end": t, "text": long_text}],
        words=words,
        min_s=1.5,
        max_s=12.0,
    )
    assert len(segs) >= 3
    for s, e, txt in segs:
        assert 1.5 <= (e - s) <= 14.0
        assert txt

    segs_no_words = train_voice._merge_whisper_segments(
        [{"start": 25.0, "end": 54.44, "text": long_text}],
        min_s=1.5,
        max_s=12.0,
    )
    assert len(segs_no_words) >= 3
    total_dur = sum(e - s for s, e, _ in segs_no_words)
    assert total_dur > 25.0


def test_default_groq_transcriber_encodes_httpx_multipart_properly(monkeypatch, tmp_path):
    import types
    from gpu import train_voice

    wav = tmp_path / "clip.wav"
    wav.write_bytes(b"RIFFtest")
    monkeypatch.setenv("GROQ_API_KEY", "test-key")
    seen: dict[str, Any] = {}

    fake_httpx = types.ModuleType("httpx")

    def _fake_post(url: str, **kwargs: Any) -> Any:
        seen["url"] = url
        seen["kwargs"] = kwargs
        return SimpleNamespace(status_code=200, json=lambda: {"text": "ok", "segments": [], "words": []})

    fake_httpx.post = _fake_post  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "httpx", fake_httpx)

    res = train_voice._default_groq_transcriber(wav)
    assert res == {"text": "ok", "segments": [], "words": []}
    assert "data" not in seen["kwargs"]
    field_names = [item[0] for item in seen["kwargs"]["files"]]
    assert field_names == [
        "file",
        "model",
        "response_format",
        "timestamp_granularities[]",
        "timestamp_granularities[]",
    ]
