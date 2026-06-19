"""Tests for LiveKit token endpoint: Cloud/selfhost URLs, RoomConfiguration dispatch, and public gating."""

from __future__ import annotations

import json
import sys
import uuid
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import jwt
import pytest
from fastapi import FastAPI

REPO_ROOT = Path(__file__).resolve().parents[2]
BACKEND_DIR = REPO_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))


class _FakeResult:
    def __init__(self, row: Any) -> None:
        self._row = row

    def fetchone(self) -> Any:
        return self._row


class _FakeDB:
    def __init__(self, personas: list[dict[str, Any]]) -> None:
        self.personas = personas
        self.executed: list[tuple[str, dict[str, Any]]] = []

    async def execute(self, statement: Any, params: dict[str, Any] | None = None) -> _FakeResult:
        sql = str(statement)
        bound = dict(params or {})
        self.executed.append((sql, bound))
        handle = bound.get("handle")
        require_public = "is_public = true" in sql
        for persona in self.personas:
            if persona["handle"] == handle and (not require_public or persona.get("is_public", True)):
                return _FakeResult(SimpleNamespace(**persona))
        return _FakeResult(None)


def _make_app(fake_db: _FakeDB) -> FastAPI:
    from db.session import get_db
    from routers.livekit_token import router

    app = FastAPI()
    app.include_router(router)

    async def _override_db():
        yield fake_db

    app.dependency_overrides[get_db] = _override_db
    return app


@pytest.mark.asyncio
async def test_livekit_token_returns_503_when_creds_or_cloud_url_missing(monkeypatch):
    monkeypatch.delenv("LIVEKIT_API_KEY", raising=False)
    monkeypatch.delenv("LIVEKIT_API_SECRET", raising=False)
    monkeypatch.delenv("LIVEKIT_URL", raising=False)
    monkeypatch.delenv("NEXT_PUBLIC_LIVEKIT_URL", raising=False)
    monkeypatch.setenv("LIVEKIT_MODE", "cloud")

    db = _FakeDB([])
    transport = httpx.ASGITransport(app=_make_app(db))
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        resp = await client.post("/api/livekit/token", json={"handle": "harshal"})
        assert resp.status_code == 503

        monkeypatch.setenv("LIVEKIT_API_KEY", "  devkey  ")
        monkeypatch.setenv("LIVEKIT_API_SECRET", "  " + "s" * 32 + "  ")
        resp2 = await client.post("/api/livekit/token", json={"handle": "harshal"})
        assert resp2.status_code == 503


@pytest.mark.asyncio
async def test_livekit_token_cloud_attaches_room_config_dispatch_and_strips_env(monkeypatch):
    secret = "k" * 36
    monkeypatch.setenv("LIVEKIT_MODE", " cloud ")
    monkeypatch.setenv("LIVEKIT_API_KEY", " api_key_1 ")
    monkeypatch.setenv("LIVEKIT_API_SECRET", f" {secret} ")
    monkeypatch.setenv("LIVEKIT_URL", " wss://example.livekit.cloud ")
    monkeypatch.setenv("LIVEKIT_AGENT_NAME", " parame-twin ")

    persona_id = uuid.uuid4()
    db = _FakeDB(
        [
            {
                "id": persona_id,
                "handle": "harshal",
                "display_name": "Harshal",
                "bio": "Builder",
                "avatar_glb_url": "https://cdn.example.com/a.glb",
                "system_prompt": "Be concise.",
                "is_public": True,
            }
        ]
    )
    transport = httpx.ASGITransport(app=_make_app(db))
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        resp = await client.post(
            "/api/livekit/token",
            json={"handle": "Harshal", "room_name": "room_test_1", "session_id": "sess-123"},
        )

    assert resp.status_code == 200
    body = resp.json()
    assert body["livekit_url"] == "wss://example.livekit.cloud"
    assert body["room_name"] == "room_test_1"
    assert body["session_id"] == "sess-123"
    assert body["livekit_mode"] == "cloud"

    claims = jwt.decode(body["token"], secret, algorithms=["HS256"])
    assert claims["iss"] == "api_key_1"
    assert claims["video"]["room"] == "room_test_1"
    agents = claims["roomConfig"]["agents"]
    assert len(agents) == 1
    assert agents[0]["agentName"] == "parame-twin"
    metadata = json.loads(agents[0]["metadata"])
    assert metadata["persona_handle"] == "harshal"
    assert metadata["persona_id"] == str(persona_id)
    assert metadata["session_id"] == "sess-123"


@pytest.mark.asyncio
async def test_livekit_token_selfhosted_uses_public_url_and_rejects_private_persona(monkeypatch):
    secret = "m" * 36
    monkeypatch.setenv("LIVEKIT_MODE", "selfhosted")
    monkeypatch.setenv("LIVEKIT_API_KEY", "lkkey")
    monkeypatch.setenv("LIVEKIT_API_SECRET", secret)
    monkeypatch.delenv("LIVEKIT_URL", raising=False)
    monkeypatch.setenv("NEXT_PUBLIC_LIVEKIT_URL", "wss://rtc.example.com")

    db = _FakeDB(
        [
            {
                "id": uuid.uuid4(),
                "handle": "private-twin",
                "display_name": "Private",
                "bio": "",
                "avatar_glb_url": "https://cdn.example.com/p.glb",
                "system_prompt": "",
                "is_public": False,
            },
            {
                "id": uuid.uuid4(),
                "handle": "public-twin",
                "display_name": "Public",
                "bio": "Hi",
                "avatar_glb_url": "https://cdn.example.com/pub.glb",
                "system_prompt": "",
                "is_public": True,
            },
        ]
    )
    transport = httpx.ASGITransport(app=_make_app(db))
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        priv = await client.post("/api/livekit/token", json={"handle": "private-twin"})
        assert priv.status_code == 404

        missing = await client.post("/api/livekit/token", json={"handle": "nobody"})
        assert missing.status_code == 404

        pub = await client.post("/api/livekit/token", json={"handle": "public-twin"})
        assert pub.status_code == 200
        assert pub.json()["livekit_url"] == "wss://rtc.example.com"
        assert pub.json()["livekit_mode"] == "selfhosted"
