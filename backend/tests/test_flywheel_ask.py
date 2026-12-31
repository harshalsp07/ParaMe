"""Tests for Verified 'Ask the Real Me' flywheel endpoint, SSE event, and Phase A guards."""

from __future__ import annotations

import json
import sys
import uuid
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from db.session import get_db
from routers import assets3d as assets3d_router
from routers import chat as chat_router
from routers import flywheel as flywheel_router
from routers import personas as personas_router
from routers import privacy as privacy_router
from services.auth import ClerkUser, require_clerk_user
from services.brain import DoneEvent, FlywheelOfferEvent, MetaEvent, TokenEvent
from services.jobs import JobDispatchError, _build_modal_spawn_kwargs
from services.redis_cache import UpstashRedisCache


class _FlywheelAskDB:
    def __init__(self, *, is_public: bool = True, exists: bool = True) -> None:
        self.persona_id = uuid.uuid4()
        self.tenant_id = uuid.uuid4()
        self.exists = exists
        self.is_public = is_public
        self.questions: dict[str, dict[str, Any]] = {}
        self.set_config_calls: list[str] = []
        self.committed = 0

    def get_bind(self):
        return object()

    async def execute(self, stmt: Any, params: dict[str, Any] | None = None):
        sql = str(stmt)
        p = dict(params or {})
        if "set_config('app.current_tenant_id'" in sql:
            self.set_config_calls.append(p["tid"])
            return SimpleNamespace(fetchone=lambda: None, fetchall=lambda: [])
        if "FROM personas" in sql:
            if not self.exists or ("is_public = true" in sql and not self.is_public):
                return SimpleNamespace(fetchone=lambda: None)
            return SimpleNamespace(
                fetchone=lambda: SimpleNamespace(
                    id=self.persona_id,
                    tenant_id=self.tenant_id,
                    display_name="Harshal",
                    is_public=self.is_public,
                )
            )
        if "FROM unanswered_questions" in sql:
            norm = p["q"].strip().lower()
            for q in self.questions.values():
                if q["persona_id"] == p["pid"] and q["status"] == "open" and q["question"].strip().lower() == norm:
                    return SimpleNamespace(fetchone=lambda row=q: SimpleNamespace(id=row["id"]))
            return SimpleNamespace(fetchone=lambda: None)
        if "INSERT INTO unanswered_questions" in sql:
            norm = p["q"].strip().lower()
            for q in self.questions.values():
                if q["persona_id"] == p["pid"] and q["status"] == "open" and q["question"].strip().lower() == norm:
                    return SimpleNamespace(fetchone=lambda: None)
            qid = uuid.uuid4()
            self.questions[str(qid)] = {
                "id": qid,
                "persona_id": p["pid"],
                "tenant_id": p["tid"],
                "question": p["q"],
                "status": "open",
            }
            return SimpleNamespace(fetchone=lambda: SimpleNamespace(id=qid))
        return SimpleNamespace(fetchone=lambda: None, fetchall=lambda: [])

    async def commit(self) -> None:
        self.committed += 1


def _build_flywheel_app(db: _FlywheelAskDB) -> FastAPI:
    app = FastAPI()
    app.include_router(flywheel_router.router)
    app.dependency_overrides[get_db] = lambda: db
    return app


@pytest.mark.asyncio
async def test_flywheel_ask_validation_public_insert_dedupe_and_turnstile(monkeypatch):
    db = _FlywheelAskDB()
    redis = UpstashRedisCache(rest_url="", rest_token="")
    seen_actions: list[str | None] = []

    async def _allow_turnstile(token, *, remote_ip=None, expected_action=None):
        seen_actions.append(expected_action)
        return True

    monkeypatch.setattr(flywheel_router, "shared_redis", redis)
    monkeypatch.setattr(flywheel_router, "verify_turnstile_token", _allow_turnstile)

    app = _build_flywheel_app(db)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        # Validation errors
        assert (await client.post("/api/flywheel/ask", json={"persona_handle": "harshal", "question": "hi"})).status_code == 422
        assert (await client.post("/api/flywheel/ask", json={"persona_handle": "harshal", "question": "   "})).status_code == 422
        assert (await client.post("/api/flywheel/ask", json={"persona_handle": "harshal", "question": "x" * 501})).status_code == 422

        # First insert -> 201 queued + set_tenant_local
        r1 = await client.post(
            "/api/flywheel/ask",
            json={
                "persona_handle": "Harshal",
                "question": "  What is your favorite coffee shop?  ",
                "turnstile_token": "tok-1",
            },
        )
        assert r1.status_code == 201
        b1 = r1.json()
        assert b1["status"] == "queued"
        assert b1["display_name"] == "Harshal"
        assert b1["question_id"]
        assert seen_actions[-1] == "flywheel_ask"
        assert str(db.tenant_id) in db.set_config_calls

        # Case/whitespace dedupe -> 200 already_queued
        r2 = await client.post(
            "/api/flywheel/ask",
            json={
                "persona_handle": "harshal",
                "question": "what is your favorite coffee shop?",
            },
        )
        assert r2.status_code == 200
        assert r2.json()["status"] == "already_queued"
        assert r2.json()["question_id"] == b1["question_id"]
        assert len(db.questions) == 1

    # Private persona -> 404
    priv_app = _build_flywheel_app(_FlywheelAskDB(is_public=False))
    async with AsyncClient(transport=ASGITransport(app=priv_app), base_url="http://test") as client:
        r_priv = await client.post(
            "/api/flywheel/ask",
            json={"persona_handle": "harshal", "question": "Secret question?"},
        )
        assert r_priv.status_code == 404

    # Turnstile rejected -> 403
    async def _reject_turnstile(token, *, remote_ip=None, expected_action=None):
        assert expected_action == "flywheel_ask"
        return False

    monkeypatch.setattr(flywheel_router, "verify_turnstile_token", _reject_turnstile)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        r_bot = await client.post(
            "/api/flywheel/ask",
            json={"persona_handle": "harshal", "question": "Are you real?", "turnstile_token": "bad"},
        )
        assert r_bot.status_code == 403


@pytest.mark.asyncio
async def test_flywheel_ask_rate_limit(monkeypatch):
    db = _FlywheelAskDB()
    redis = UpstashRedisCache(rest_url="", rest_token="")
    monkeypatch.setattr(flywheel_router, "shared_redis", redis)

    async def _ok_turnstile(*args, **kwargs):
        return True

    monkeypatch.setattr(flywheel_router, "verify_turnstile_token", _ok_turnstile)
    app = _build_flywheel_app(db)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        for i in range(flywheel_router.FLYWHEEL_ASK_RATE_LIMIT):
            res = await client.post(
                "/api/flywheel/ask",
                json={"persona_handle": "harshal", "question": f"Unique question number {i}?", "visitor_id": "v_rl_test"},
            )
            assert res.status_code == 201
        blocked = await client.post(
            "/api/flywheel/ask",
            json={"persona_handle": "harshal", "question": "One too many questions?", "visitor_id": "v_rl_test"},
        )
        assert blocked.status_code == 429


@pytest.mark.asyncio
async def test_chat_stream_emits_flywheel_offer_sse(monkeypatch):
    pid = uuid.uuid4()
    tid = uuid.uuid4()

    class _ChatDB:
        async def execute(self, stmt: Any, params: dict[str, Any] | None = None):
            sql = str(stmt)
            if "FROM personas" in sql:
                return SimpleNamespace(
                    fetchone=lambda: SimpleNamespace(
                        id=pid,
                        tenant_id=tid,
                        handle="harshal",
                        display_name="Harshal",
                        bio="",
                        system_prompt="",
                        traits={},
                        is_public=True,
                        active_voice_version=0,
                    )
                )
            return SimpleNamespace(fetchone=lambda: None, fetchall=lambda: [])

        async def commit(self):
            return None

        async def rollback(self):
            return None

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

    class _FakeBrain:
        async def retrieve_memories(self, *args, **kwargs):
            return [], 1.0

        async def respond(self, *args, **kwargs):
            yield MetaEvent(trace_id="t1", resolved_mode="natural", rag_ms=1.0, provider="groq")
            yield FlywheelOfferEvent(
                question_draft="What is your favorite book?",
                prompt="I haven't talked about that yet — want me to ask the real Harshal?",
            )
            yield TokenEvent(t="I'm not sure about that one.")
            yield DoneEvent(session_id="s1", provider="groq", timings_ms={})

    async def _ok_turnstile(*args, **kwargs):
        return True

    async def _noop_async(*args, **kwargs):
        return {}

    monkeypatch.setattr(chat_router, "verify_turnstile_token", _ok_turnstile)
    monkeypatch.setattr(chat_router, "load_identity_context_block", _noop_async)
    monkeypatch.setattr(chat_router, "load_session_state", lambda *a, **kw: _noop_async())
    monkeypatch.setattr(chat_router, "upsert_session_turn_count", lambda *a, **kw: _noop_async())
    monkeypatch.setattr(chat_router, "schedule_compaction_task", lambda **kw: None)
    monkeypatch.setattr(chat_router, "shared_redis", UpstashRedisCache(rest_url="", rest_token=""))

    app = FastAPI()
    app.include_router(chat_router.router)
    app.dependency_overrides[get_db] = lambda: _ChatDB()
    app.dependency_overrides[chat_router.get_brain] = lambda: _FakeBrain()
    app.dependency_overrides[chat_router.get_session_factory] = lambda: _ChatDB

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        res = await client.post(
            "/api/twin/chat/stream",
            json={"persona_handle": "harshal", "message": "What is your favorite book?"},
        )
    assert res.status_code == 200
    assert "event: flywheel_offer" in res.text
    for block in res.text.split("\n\n"):
        if block.startswith("event: flywheel_offer"):
            data_line = next(line for line in block.splitlines() if line.startswith("data: "))
            payload = json.loads(data_line[len("data: "):])
            assert payload["question_draft"] == "What is your favorite book?"
            assert "real Harshal" in payload["prompt"]
            break
    else:
        pytest.fail("flywheel_offer SSE block not found")


@pytest.mark.asyncio
async def test_assets3d_returns_501_before_reserving_credits(monkeypatch):
    pid = uuid.uuid4()
    tid = uuid.uuid4()
    reserved_calls: list[Any] = []

    class _AssetDB:
        async def execute(self, stmt: Any, params: dict[str, Any] | None = None):
            if "FROM personas" in str(stmt):
                return SimpleNamespace(
                    fetchone=lambda: SimpleNamespace(
                        id=pid,
                        tenant_id=tid,
                        clerk_user_id="owner_1",
                        handle="harshal",
                    )
                )
            return SimpleNamespace(fetchone=lambda: None, fetchall=lambda: [])

        async def commit(self):
            return None

    async def _fail_if_reserved(*args, **kwargs):
        reserved_calls.append(kwargs)
        raise AssertionError("credits must never be reserved when worker disabled")

    monkeypatch.delenv("MODAL_DISPATCH_ENABLED", raising=False)
    monkeypatch.delenv("ASSETS3D_WORKER_READY", raising=False)
    monkeypatch.setattr(assets3d_router, "reserve_for_tenant_job", _fail_if_reserved)

    app = FastAPI()
    app.include_router(assets3d_router.router)
    app.dependency_overrides[get_db] = lambda: _AssetDB()
    app.dependency_overrides[require_clerk_user] = lambda: ClerkUser(sub="owner_1", email="o@test")

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        r_asset = await client.post(
            "/api/assets3d/generate",
            json={"handle": "harshal", "kind": "prop", "title": "Mug", "prompt": "Ceramic mug"},
        )
        r_room = await client.post(
            "/api/assets3d/rooms/generate",
            json={"handle": "harshal", "title": "Studio", "photo_key": "scenes/harshal/s.jpg"},
        )
    assert r_asset.status_code == 501
    assert r_room.status_code == 501
    assert reserved_calls == []


def test_stubbed_modal_fns_fail_fast_in_jobs_service():
    for fn_name in ("build_face_relight", "build_full_body", "generate_3d_asset", "generate_3d_room"):
        with pytest.raises(JobDispatchError, match="stubbed and disabled"):
            _build_modal_spawn_kwargs(fn_name, "job-1", {"handle": "harshal"})


def test_personas_exposes_allow_duet_collab():
    upd = personas_router.PersonaUpdate(allow_duet_collab=True)
    assert upd.allow_duet_collab is True
    with pytest.raises(ValueError, match="cannot be null"):
        personas_router.PersonaUpdate(allow_duet_collab=None)

    serialized = personas_router._serialize_public_persona(
        SimpleNamespace(
            id=uuid.uuid4(),
            handle="harshal",
            display_name="Harshal",
            bio="",
            system_prompt="",
            avatar_glb_url="/models/default-avatar.glb",
            avatar_provider="avaturn",
            voice_provider="edge_tts",
            voice_config={},
            traits={},
            social_links={},
            is_public=True,
            allow_duet_collab=True,
        )
    )
    assert serialized["allow_duet_collab"] is True


@pytest.mark.asyncio
async def test_privacy_delete_collects_all_r2_asset_tables(monkeypatch):
    pid = uuid.uuid4()
    tid = uuid.uuid4()
    deleted_keys: list[str] = []

    class _FakeDeleteDB:
        async def execute(self, stmt: Any, params: dict[str, Any] | None = None):
            sql = str(stmt)
            if "FROM personas" in sql and "handle = :handle" in sql:
                return SimpleNamespace(
                    fetchone=lambda: SimpleNamespace(
                        id=pid, tenant_id=tid, clerk_user_id="owner_1", handle="harshal"
                    )
                )
            if "FROM room_backdrops" in sql:
                return SimpleNamespace(fetchall=lambda: [SimpleNamespace(storage_key="scenes/h/r.spz")])
            if "FROM audio_clips" in sql:
                return SimpleNamespace(fetchall=lambda: [SimpleNamespace(storage_key="audio/h/c.wav")])
            if "FROM avatars" in sql:
                return SimpleNamespace(fetchall=lambda: [SimpleNamespace(r2_key="avatars/h/head.zip", iris_key="avatars/h/iris.json", preview_key="avatars/h/p.png")])
            if "FROM voice_models" in sql:
                return SimpleNamespace(fetchall=lambda: [SimpleNamespace(r2_key="voices/h/m.onnx")])
            if "FROM voice_takes" in sql:
                return SimpleNamespace(fetchall=lambda: [SimpleNamespace(r2_key="takes/h/t.wav")])
            if "FROM songs" in sql:
                return SimpleNamespace(fetchall=lambda: [SimpleNamespace(mix_key="songs/h/mix.mp3", vocals_key=None, expressions_key="songs/h/exp.json", cover_key="songs/h/c.png")])
            if "FROM twin_3d_assets" in sql:
                return SimpleNamespace(fetchall=lambda: [SimpleNamespace(glb_r2_key="assets3d/h/a.glb", spz_r2_key=None, preview_png_key="assets3d/h/a.png")])
            if "FROM postcards" in sql:
                return SimpleNamespace(fetchall=lambda: [SimpleNamespace(audio_r2_key="postcards/h/a.mp3", arkit_track_r2_key="postcards/h/ark.json", room_spz_r2_key=None)])
            if "FROM persona_memories" in sql:
                return SimpleNamespace(fetchall=lambda: [SimpleNamespace(media_r2_key="mem/h/m.webp")])
            return SimpleNamespace(fetchone=lambda: None, fetchall=lambda: [])

        async def commit(self):
            return None

    class _FakeStorage:
        def delete_object(self, bucket: str, key: str) -> bool:
            if bucket == "public":
                deleted_keys.append(key)
                return True
            return False

    monkeypatch.setenv("R2_ENDPOINT", "https://r2.test")
    monkeypatch.setenv("R2_ACCESS_KEY_ID", "ak")
    monkeypatch.setenv("R2_SECRET_ACCESS_KEY", "sk")
    monkeypatch.setattr(privacy_router, "R2Storage", _FakeStorage)

    app = FastAPI()
    app.include_router(privacy_router.router)
    app.dependency_overrides[get_db] = lambda: _FakeDeleteDB()
    app.dependency_overrides[require_clerk_user] = lambda: ClerkUser(sub="owner_1", email="o@test")

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        res = await client.request(
            "DELETE",
            "/api/privacy/account",
            json={"handle": "harshal", "confirm_phrase": "DELETE harshal"},
        )
    assert res.status_code == 200
    assert res.json()["r2_objects_deleted"] == 15
    assert set(deleted_keys) == {
        "scenes/h/r.spz",
        "audio/h/c.wav",
        "avatars/h/head.zip",
        "avatars/h/iris.json",
        "avatars/h/p.png",
        "voices/h/m.onnx",
        "takes/h/t.wav",
        "songs/h/mix.mp3",
        "songs/h/exp.json",
        "songs/h/c.png",
        "assets3d/h/a.glb",
        "assets3d/h/a.png",
        "postcards/h/a.mp3",
        "postcards/h/ark.json",
        "mem/h/m.webp",
    }
