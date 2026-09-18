"""Tests for owner-scoped visitor analytics endpoint."""

from __future__ import annotations

import sys
import uuid
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from db.session import get_db
from routers import analytics as analytics_router
from services import auth as auth_svc
from services.auth import ClerkUser


class _FakeResult:
    def __init__(self, rows: list[Any]):
        self._rows = rows

    def fetchall(self):
        return list(self._rows)

    def fetchone(self):
        return self._rows[0] if self._rows else None


class _FakeDB:
    def __init__(self, persona: dict[str, Any]):
        self.persona = persona

    async def execute(self, stmt: Any, params: dict[str, Any] | None = None):
        norm = " ".join(str(stmt).lower().split())
        if "from personas" in norm and "where handle = :handle" in norm:
            if params and params.get("handle") == self.persona["handle"]:
                return _FakeResult([SimpleNamespace(**self.persona)])
            return _FakeResult([])
        if "sessions_total" in norm:
            return _FakeResult([SimpleNamespace(sessions_total=12, messages_total=54)])
        if "group by coalesce(channel" in norm:
            return _FakeResult([
                SimpleNamespace(channel="web", cnt=9),
                SimpleNamespace(channel="voice", cnt=3),
            ])
        if "date_trunc('day'" in norm:
            return _FakeResult([
                SimpleNamespace(day=date(2026, 12, 23), cnt=5),
                SimpleNamespace(day=date(2026, 12, 24), cnt=7),
            ])
        if "plays_total" in norm:
            return _FakeResult([SimpleNamespace(plays_total=8)])
        if "from unanswered_questions" in norm:
            return _FakeResult([SimpleNamespace(cnt=2)])
        raise AssertionError(f"Unexpected SQL: {stmt}")


@pytest.mark.asyncio
async def test_visitor_insights_scoped_to_owner():
    persona = {
        "id": uuid.uuid4(),
        "clerk_user_id": "owner_1",
        "handle": "harshalsp",
        "display_name": "Harshal",
        "bio": "",
        "system_prompt": "",
        "avatar_glb_url": None,
        "avatar_provider": None,
        "voice_provider": None,
        "voice_config": {},
        "traits": {},
        "social_links": {},
        "is_public": True,
        "active_avatar_id": None,
        "active_voice_version": 0,
        "consent_verified_at": None,
        "consent_embedding_key": None,
    }
    app = FastAPI()
    app.include_router(analytics_router.router)

    async def _override_db():
        yield _FakeDB(persona)

    app.dependency_overrides[get_db] = _override_db

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        assert (await client.get("/api/metrics/insights?handle=harshalsp")).status_code == 401

    app.dependency_overrides[auth_svc.require_clerk_user] = lambda: ClerkUser(sub="intruder_2")
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        assert (await client.get("/api/metrics/insights?handle=harshalsp")).status_code == 403

    app.dependency_overrides[auth_svc.require_clerk_user] = lambda: ClerkUser(sub="owner_1")
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        res = await client.get("/api/metrics/insights?handle=harshalsp&days=14")
    assert res.status_code == 200
    body = res.json()
    assert body["handle"] == "harshalsp"
    assert body["window_days"] == 14
    assert body["sessions_total"] == 12
    assert body["messages_total"] == 54
    assert body["song_plays_total"] == 8
    assert body["open_question_gaps"] == 2
    assert body["channels"] == [
        {"channel": "web", "count": 9},
        {"channel": "voice", "count": 3},
    ]
    assert len(body["daily_sessions"]) == 2
