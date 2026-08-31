from __future__ import annotations

import json
import sys
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

REPO_ROOT = Path(__file__).resolve().parents[2]
BACKEND_DIR = REPO_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from db.session import get_db
from routers import chat, internal
from services import auth, brain


def _generate_rsa_keypair(kid: str = "dash-kid-1"):
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    public_jwk = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(private_key.public_key()))
    public_jwk["kid"] = kid
    public_jwk["use"] = "sig"
    public_jwk["alg"] = "RS256"
    return private_key, public_jwk


TEST_ISSUER = "https://clerk.dash.example.test"
TEST_JWKS_URL = f"{TEST_ISSUER}/.well-known/jwks.json"
PRIVATE_KEY, PUBLIC_JWK = _generate_rsa_keypair("dash-kid-1")


def _sign_jwt(sub: str) -> str:
    payload = {
        "sub": sub,
        "email": f"{sub}@example.com",
        "iss": TEST_ISSUER,
        "exp": datetime.now(timezone.utc) + timedelta(minutes=15),
    }
    return jwt.encode(payload, PRIVATE_KEY, algorithm="RS256", headers={"kid": "dash-kid-1"})


class _FakeResult:
    def __init__(self, rows: list[Any]):
        self._rows = rows

    def fetchone(self) -> Any:
        return self._rows[0] if self._rows else None

    def fetchall(self) -> list[Any]:
        return list(self._rows)


class _DashboardFakeDB:
    def __init__(self, personas: list[dict[str, Any]], spent_cents: float = 0.0):
        self.personas = personas
        self.spent_cents = spent_cents
        self.conversation_logs: list[dict[str, Any]] = []

    async def execute(self, statement: Any, params: dict[str, Any] | None = None) -> _FakeResult:
        sql = str(statement)
        bound = dict(params or {})

        if "FROM personas" in sql and "clerk_user_id =" in sql:
            sub = bound["sub"]
            for p in self.personas:
                if p.get("clerk_user_id") == sub:
                    return _FakeResult([SimpleNamespace(**p)])
            return _FakeResult([])

        if "FROM personas" in sql and "WHERE handle =" in sql:
            handle = bound["handle"]
            require_public = "is_public = true" in sql
            for p in self.personas:
                if p["handle"] == handle and (not require_public or p.get("is_public", True)):
                    return _FakeResult([SimpleNamespace(**p)])
            return _FakeResult([])

        if "FROM usage_ledger" in sql:
            return _FakeResult([SimpleNamespace(total_cents=self.spent_cents)])

        if "FROM conversation_logs" in sql:
            return _FakeResult([SimpleNamespace(cnt=7)])

        if "FROM songs" in sql:
            return _FakeResult([SimpleNamespace(cnt=4)])

        if "FROM persona_memories" in sql:
            return _FakeResult([SimpleNamespace(cnt=12)])

        if "INSERT INTO conversation_logs" in sql:
            self.conversation_logs.append(bound)
            return _FakeResult([SimpleNamespace(id=uuid.uuid4())])

        return _FakeResult([])

    async def commit(self) -> None:
        return None

    async def rollback(self) -> None:
        return None


class _RecordingBrain:
    def __init__(self):
        self.last_persona: Any = None

    async def respond(self, db, persona, history, message, channel, session_id):
        self.last_persona = persona
        yield brain.MoodEvent(mood="warm", intensity=0.8)
        yield brain.TokenEvent(t="Preview reply.")
        yield brain.DoneEvent(session_id=session_id, provider="gemini", timings_ms={"total_ms": 12.0})


@pytest.fixture
def clerk_env(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("CLERK_JWKS_URL", TEST_JWKS_URL)
    monkeypatch.setenv("CLERK_ISSUER", TEST_ISSUER)
    monkeypatch.setenv("MODAL_BUDGET_CENTS", "2000")
    auth.clear_jwks_cache()

    async def _fake_get_jwks(jwks_url: str) -> dict[str, Any]:
        return {"keys": [PUBLIC_JWK]}

    monkeypatch.setattr(auth, "_get_jwks", _fake_get_jwks)
    yield
    auth.clear_jwks_cache()


def _make_app(db: _DashboardFakeDB, fake_brain: _RecordingBrain) -> FastAPI:
    app = FastAPI()
    app.include_router(internal.public_metrics_router)
    app.include_router(chat.router)

    async def _override_db():
        yield db

    app.dependency_overrides[get_db] = _override_db
    app.dependency_overrides[chat.get_brain] = lambda: fake_brain
    return app


@pytest.mark.asyncio
async def test_budget_metrics_requires_auth(clerk_env):
    db = _DashboardFakeDB(personas=[])
    app = _make_app(db, _RecordingBrain())
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        res = await client.get("/api/metrics/budget")
    assert res.status_code == 401


@pytest.mark.asyncio
async def test_budget_metrics_returns_owner_spend_and_counts(clerk_env):
    persona_id = uuid.uuid4()
    db = _DashboardFakeDB(
        personas=[
            {
                "id": persona_id,
                "clerk_user_id": "user_owner",
                "handle": "ada",
                "display_name": "Ada",
                "bio": "",
                "system_prompt": "Original",
                "avatar_glb_url": "https://example.com/a.glb",
                "avatar_provider": "lam",
                "voice_provider": "modal",
                "voice_config": {},
                "traits": {"humor": 0.4},
                "social_links": {},
                "is_public": True,
                "active_avatar_id": None,
                "active_voice_version": 1,
                "consent_verified_at": None,
                "consent_embedding_key": None,
            }
        ],
        spent_cents=1500.0,
    )
    app = _make_app(db, _RecordingBrain())
    token = _sign_jwt("user_owner")
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        res = await client.get("/api/metrics/budget", headers={"Authorization": f"Bearer {token}"})
    assert res.status_code == 200
    assert res.json() == {
        "provider": "modal",
        "scope": "deployment_shared",
        "spent_cents": 1500.0,
        "cap_cents": 2000.0,
        "pct": 75.0,
        "persona_handle": "ada",
        "counts": {"conversations": 7, "songs": 4, "memories": 12},
    }


@pytest.mark.asyncio
async def test_budget_metrics_admin_allowlist_restricts_global_spend(
    clerk_env, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setenv("ADMIN_CLERK_USER_IDS", "user_admin")
    db = _DashboardFakeDB(
        personas=[
            {
                "id": uuid.uuid4(),
                "clerk_user_id": "user_creator",
                "handle": "grace",
            },
            {
                "id": uuid.uuid4(),
                "clerk_user_id": "user_admin",
                "handle": "ada",
            },
        ],
        spent_cents=1250.0,
    )
    app = _make_app(db, _RecordingBrain())

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        r_creator = await client.get(
            "/api/metrics/budget",
            headers={"Authorization": f"Bearer {_sign_jwt('user_creator')}"},
        )
        assert r_creator.status_code == 200
        assert r_creator.json() == {
            "provider": "modal",
            "scope": "restricted",
            "spent_cents": None,
            "cap_cents": None,
            "pct": None,
            "persona_handle": "grace",
            "counts": {"conversations": 7, "songs": 4, "memories": 12},
        }

        r_admin = await client.get(
            "/api/metrics/budget",
            headers={"Authorization": f"Bearer {_sign_jwt('user_admin')}"},
        )
        assert r_admin.status_code == 200
        assert r_admin.json()["scope"] == "deployment_shared"
        assert r_admin.json()["spent_cents"] == 1250.0


@pytest.mark.asyncio
async def test_budget_metrics_non_owner_returns_zero_spend(clerk_env):
    db = _DashboardFakeDB(
        personas=[
            {
                "id": uuid.uuid4(),
                "clerk_user_id": "user_owner",
                "handle": "ada",
            }
        ],
        spent_cents=1800.0,
    )
    app = _make_app(db, _RecordingBrain())
    token = _sign_jwt("user_other")
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        res = await client.get("/api/metrics/budget", headers={"Authorization": f"Bearer {token}"})
    assert res.status_code == 200
    data = res.json()
    assert data["provider"] == "modal"
    assert data["spent_cents"] == 0.0
    assert data["persona_handle"] is None
    assert data["counts"] == {"conversations": 0, "songs": 0, "memories": 0}


@pytest.mark.asyncio
async def test_chat_draft_requires_owner_auth_and_applies_overrides(clerk_env):
    persona = {
        "id": uuid.uuid4(),
        "clerk_user_id": "user_owner",
        "handle": "ada",
        "display_name": "Ada",
        "bio": "",
        "system_prompt": "Saved prompt",
        "avatar_glb_url": "https://example.com/a.glb",
        "avatar_provider": "lam",
        "voice_provider": "modal",
        "voice_config": {},
        "traits": {"humor": 0.2, "formality": 0.8},
        "social_links": {},
        "is_public": True,
        "active_avatar_id": None,
        "active_voice_version": 1,
        "consent_verified_at": None,
        "consent_embedding_key": None,
    }
    db = _DashboardFakeDB(personas=[persona])
    rec_brain = _RecordingBrain()
    app = _make_app(db, rec_brain)

    payload = {
        "persona_handle": "ada",
        "message": "Tell me about yourself",
        "draft_personality": {"humor": 0.9, "verbosity": 0.3},
        "draft_system_prompt": "Be playful and crisp.",
    }

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        # Unauthenticated draft override -> 401
        r_unauth = await client.post("/api/twin/chat", json=payload)
        assert r_unauth.status_code == 401

        # Non-owner draft override -> 403
        other_token = _sign_jwt("user_intruder")
        r_other = await client.post(
            "/api/twin/chat",
            json=payload,
            headers={"Authorization": f"Bearer {other_token}"},
        )
        assert r_other.status_code == 403

        # Owner draft override -> 200 and applies overrides without logging
        owner_token = _sign_jwt("user_owner")
        r_ok = await client.post(
            "/api/twin/chat",
            json=payload,
            headers={"Authorization": f"Bearer {owner_token}"},
        )
        assert r_ok.status_code == 200
        assert r_ok.json()["reply"] == "Preview reply."
        assert rec_brain.last_persona.system_prompt == "Be playful and crisp."
        assert rec_brain.last_persona.traits == {
            "humor": 0.9,
            "formality": 0.8,
            "verbosity": 0.3,
        }
        assert db.conversation_logs == []

        # Public non-draft request still succeeds without auth and logs normally
        r_pub = await client.post(
            "/api/twin/chat",
            json={"persona_handle": "ada", "message": "Hello"},
        )
        assert r_pub.status_code == 200
        assert rec_brain.last_persona.system_prompt == "Saved prompt"
        assert len(db.conversation_logs) == 2


@pytest.mark.asyncio
async def test_chat_draft_validation_rejects_oversized_and_invalid_traits(clerk_env):
    from pydantic import ValidationError

    persona = {
        "id": uuid.uuid4(),
        "clerk_user_id": "user_owner",
        "handle": "ada",
        "display_name": "Ada",
        "bio": "",
        "system_prompt": "Saved prompt",
        "avatar_glb_url": "https://example.com/a.glb",
        "avatar_provider": "lam",
        "voice_provider": "modal",
        "voice_config": {},
        "traits": {},
        "social_links": {},
        "is_public": True,
        "active_avatar_id": None,
        "active_voice_version": 1,
        "consent_verified_at": None,
        "consent_embedding_key": None,
    }
    db = _DashboardFakeDB(personas=[persona])
    app = _make_app(db, _RecordingBrain())
    owner_token = _sign_jwt("user_owner")
    headers = {"Authorization": f"Bearer {owner_token}"}

    bad_payloads = [
        {
            "persona_handle": "ada",
            "message": "Hi",
            "draft_system_prompt": "x" * 4001,
        },
        {
            "persona_handle": "ada",
            "message": "Hi",
            "draft_personality": {"humor": 1.5},
        },
        {
            "persona_handle": "ada",
            "message": "Hi",
            "draft_personality": {"humor": -0.1},
        },
        {
            "persona_handle": "ada",
            "message": "Hi",
            "draft_personality": {"humor": "high"},
        },
        {
            "persona_handle": "ada",
            "message": "Hi",
            "draft_personality": {"humor": True},
        },
        {
            "persona_handle": "ada",
            "message": "Hi",
            "draft_personality": {"bad-key!": 0.5},
        },
        {
            "persona_handle": "ada",
            "message": "Hi",
            "draft_personality": {f"k{i}": 0.5 for i in range(17)},
        },
    ]

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        for body in bad_payloads:
            res = await client.post("/api/twin/chat", json=body, headers=headers)
            assert res.status_code == 422, f"Expected 422 for {body!r}, got {res.status_code}"

    # Direct Pydantic validation for non-finite floats (NaN/Inf cannot be serialized in strict JSON)
    for non_finite in (float("nan"), float("inf"), float("-inf")):
        with pytest.raises(ValidationError):
            chat.ChatRequest(
                persona_handle="ada",
                message="Hi",
                draft_personality={"humor": non_finite},
            )

    # Oversized arbitrary-precision int must raise ValidationError / HTTP 422, not OverflowError (500)
    with pytest.raises(ValidationError):
        chat.ChatRequest(
            persona_handle="ada",
            message="Hi",
            draft_personality={"humor": 10**400},
        )

    raw_overflow_json = (
        '{"persona_handle":"ada","message":"Hi","draft_personality":{"humor":'
        + ("1" + "0" * 400)
        + "}}"
    )
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        r_overflow = await client.post(
            "/api/twin/chat",
            content=raw_overflow_json,
            headers={**headers, "Content-Type": "application/json"},
        )
        assert r_overflow.status_code == 422


@pytest.mark.asyncio
async def test_budget_metrics_restricted_user_without_persona_hides_cap(
    clerk_env, monkeypatch: pytest.MonkeyPatch
):
    from services import budget

    assert budget.get_budget_cap_cents() == 2000.0
    monkeypatch.setenv("ADMIN_CLERK_USER_IDS", "user_admin")
    db = _DashboardFakeDB(personas=[], spent_cents=1250.0)
    app = _make_app(db, _RecordingBrain())

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        res = await client.get(
            "/api/metrics/budget",
            headers={"Authorization": f"Bearer {_sign_jwt('user_stranger')}"},
        )
    assert res.status_code == 200
    assert res.json() == {
        "provider": "modal",
        "scope": "none",
        "spent_cents": None,
        "cap_cents": None,
        "pct": None,
        "persona_handle": None,
        "counts": {"conversations": 0, "songs": 0, "memories": 0},
    }


@pytest.mark.asyncio
async def test_chat_stream_rejects_draft_overrides_with_400(clerk_env):
    persona = {
        "id": uuid.uuid4(),
        "clerk_user_id": "user_owner",
        "handle": "ada",
        "display_name": "Ada",
        "bio": "",
        "system_prompt": "Saved prompt",
        "traits": {},
        "is_public": True,
        "active_voice_version": 0,
    }
    db = _DashboardFakeDB(personas=[persona])
    app = _make_app(db, _RecordingBrain())

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        for extra in (
            {"draft_personality": {"humor": 0.9}},
            {"draft_system_prompt": "Temporary override"},
        ):
            res = await client.post(
                "/api/twin/chat/stream",
                json={"persona_handle": "ada", "message": "Hi", **extra},
            )
            assert res.status_code == 400
            assert res.json()["detail"] == "Draft overrides are only supported on POST /api/twin/chat."
