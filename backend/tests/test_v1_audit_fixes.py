"""Targeted regression tests for v1 backend production audit fixes."""

from __future__ import annotations

import json
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))


@pytest.mark.asyncio
async def test_personas_create_upserts_tenant_id_before_insert():
    from db.session import get_db
    from routers import personas as personas_router
    from services.auth import ClerkUser, require_clerk_user

    tid = uuid.uuid4()
    pid = uuid.uuid4()
    executed: list[tuple[str, dict[str, Any]]] = []

    class _FakeDB:
        async def execute(self, stmt, params=None):
            s = str(stmt)
            p = dict(params or {})
            executed.append((s, p))
            if "INSERT INTO tenants" in s:
                return SimpleNamespace(fetchone=lambda: SimpleNamespace(id=tid))
            if "INSERT INTO personas" in s:
                return SimpleNamespace(fetchone=lambda: SimpleNamespace(id=pid))
            return SimpleNamespace(fetchone=lambda: None)

        async def commit(self):
            return None

        async def rollback(self):
            return None

    app = FastAPI()
    app.include_router(personas_router.router)
    app.dependency_overrides[get_db] = lambda: _FakeDB()
    app.dependency_overrides[require_clerk_user] = lambda: ClerkUser(sub="user_new", email="n@test")

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        res = await client.post("/api/personas", json={"handle": "newtwin", "display_name": "New Twin"})

    assert res.status_code == 201
    assert any("INSERT INTO tenants" in s for s, _ in executed)
    insert_sql, insert_params = next((s, p) for s, p in executed if "INSERT INTO personas" in s)
    assert "tenant_id" in insert_sql
    assert insert_params["tenant_id"] == tid


@pytest.mark.asyncio
async def test_memories_optional_owner_uses_require_clerk_user_and_validates_salience(monkeypatch):
    from fastapi import Request
    from fastapi import HTTPException
    from routers import memories as mem_router
    from services import auth as auth_mod

    called: dict[str, str | None] = {}

    async def _fake_require_clerk_user(authorization: str | None = None):
        called["authorization"] = authorization
        return auth_mod.ClerkUser(sub="owner_1", email="o@test")

    async def _fake_require_owner(_db, _handle, _user):
        return SimpleNamespace(id=uuid.uuid4())

    monkeypatch.setattr(auth_mod, "require_clerk_user", _fake_require_clerk_user)
    monkeypatch.setattr(mem_router, "require_persona_owner", _fake_require_owner)

    scope = {
        "type": "http",
        "method": "GET",
        "path": "/api/memories",
        "headers": [(b"authorization", b"Bearer test-jwt")],
    }
    req = Request(scope)
    assert await mem_router._try_optional_owner(req, SimpleNamespace(), "harshal") is True
    assert called["authorization"] == "Bearer test-jwt"

    with pytest.raises(HTTPException) as exc:
        mem_router._parse_salience(1.5)
    assert exc.value.status_code == 400
    with pytest.raises(HTTPException) as exc2:
        mem_router._parse_salience(float("nan"))
    assert exc2.value.status_code == 400


@pytest.mark.asyncio
async def test_notion_and_photos_connectors_include_tenant_id_and_put_bytes(monkeypatch):
    from cryptography.fernet import Fernet
    from db.session import get_db
    from routers import notion as notion_router
    from routers import photos as photos_router
    from services import embeddings
    from services.auth import ClerkUser, require_clerk_user

    monkeypatch.setenv("CONNECTOR_ENCRYPTION_KEY", Fernet.generate_key().decode("ascii"))
    monkeypatch.setattr(embeddings, "embed_text", lambda *a, **kw: _async_val(None))

    pid = uuid.uuid4()
    tid = uuid.uuid4()
    executed: list[tuple[str, dict[str, Any]]] = []

    class _FakeDB:
        async def execute(self, stmt, params=None):
            s = str(stmt)
            p = dict(params or {})
            executed.append((s, p))
            if "FROM personas" in s:
                return SimpleNamespace(
                    fetchone=lambda: SimpleNamespace(
                        id=pid, tenant_id=tid, clerk_user_id="owner_1", handle="harshal"
                    )
                )
            return SimpleNamespace(fetchone=lambda: None)

        async def commit(self):
            return None

    # Notion sync
    monkeypatch.setattr(notion_router, "exchange_notion_code", lambda _code: _async_val({"access_token": "ntn_tok"}))
    monkeypatch.setattr(
        notion_router,
        "search_notion_pages",
        lambda *_a, **_kw: _async_val(
            [{"id": "pg-1", "last_edited_time": "2026-12-01T00:00:00Z", "properties": {"Title": {"type": "title", "title": [{"plain_text": "Roadmap note"}]}}}]
        ),
    )

    app_notion = FastAPI()
    app_notion.include_router(notion_router.router)
    app_notion.dependency_overrides[get_db] = lambda: _FakeDB()
    app_notion.dependency_overrides[require_clerk_user] = lambda: ClerkUser(sub="owner_1", email="o@test")

    async with AsyncClient(transport=ASGITransport(app=app_notion), base_url="http://test") as client:
        r = await client.post("/api/notion/sync", json={"persona_handle": "harshal", "code": "oauth-code"})
    assert r.status_code == 200
    assert r.json()["chunks_saved"] == 1
    notion_ct = next(p for s, p in executed if "INSERT INTO connector_tokens" in s)
    notion_pm = next(p for s, p in executed if "INSERT INTO persona_memories" in s)
    assert notion_ct["tenant_id"] == tid
    assert notion_pm["tenant_id"] == tid

    # Photos ingest uses storage.put_bytes (not missing upload_public_bytes) + tenant_id
    executed.clear()
    put_calls: list[tuple[str, str, int, str]] = []

    class _FakeStorage:
        def put_bytes(self, bucket: str, key: str, data: bytes, content_type: str):
            put_calls.append((bucket, key, len(data), content_type))
            return key

        def public_url(self, key: str) -> str:
            return f"https://cdn.test/{key}"

    monkeypatch.setattr(photos_router, "R2Storage", lambda: _FakeStorage())
    monkeypatch.setattr(photos_router, "exchange_google_code", lambda _c: _async_val({"access_token": "gp_tok"}))
    monkeypatch.setattr(
        photos_router,
        "list_picker_media_items",
        lambda *_a: _async_val([{"id": "img1", "mediaFile": {"baseUrl": "https://gp.test/1", "filename": "Kyoto"}}]),
    )
    monkeypatch.setattr(photos_router, "download_picker_image", lambda *_a: _async_val(b"\xff\xd8\xffjpeg"))
    monkeypatch.setattr(photos_router, "delete_picker_session", lambda *_a: _async_val(None))

    app_photos = FastAPI()
    app_photos.include_router(photos_router.router)
    app_photos.dependency_overrides[get_db] = lambda: _FakeDB()
    app_photos.dependency_overrides[require_clerk_user] = lambda: ClerkUser(sub="owner_1", email="o@test")

    async with AsyncClient(transport=ASGITransport(app=app_photos), base_url="http://test") as client:
        r = await client.post(
            "/api/photos/ingest",
            json={"persona_handle": "harshal", "code": "oauth-code", "session_id": "sess-1"},
        )
    assert r.status_code == 200
    assert r.json()["count"] == 1
    assert len(put_calls) == 1
    assert put_calls[0][0] == "public"
    photo_pm = next(p for s, p in executed if "INSERT INTO persona_memories" in s)
    assert photo_pm["tenant_id"] == tid
    assert photo_pm["media_url"].startswith("https://cdn.test/")


@pytest.mark.asyncio
async def test_songs_internal_secret_bypasses_turnstile_only_when_verified(monkeypatch):
    from db.session import get_db
    from routers import songs as songs_router

    monkeypatch.setenv("TURNSTILE_SECRET_KEY", "ts-secret")
    monkeypatch.setenv("INTERNAL_API_SECRET", "voice-worker-secret")

    async def _fail_turnstile(*_a, **_kw):
        return False

    monkeypatch.setattr(songs_router, "verify_turnstile_token", _fail_turnstile)

    class _FakeDB:
        async def execute(self, stmt, params=None):
            return SimpleNamespace(fetchone=lambda: None, fetchall=lambda: [])

    app = FastAPI()
    app.include_router(songs_router.router)
    app.dependency_overrides[get_db] = lambda: _FakeDB()

    body = {"persona_handle": "harshal", "mood": "upbeat", "genre": "synthwave", "topic": "late night coding"}
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        r_no_hdr = await client.post("/api/songs", json=body)
        assert r_no_hdr.status_code == 403

        r_bad_hdr = await client.post("/api/songs", json=body, headers={"X-Internal-Secret": "wrong"})
        assert r_bad_hdr.status_code == 403

        # Valid X-Internal-Secret passes Turnstile and reaches persona lookup (404 on empty DB).
        r_ok_hdr = await client.post("/api/songs", json=body, headers={"X-Internal-Secret": "voice-worker-secret"})
        assert r_ok_hdr.status_code == 404


@pytest.mark.asyncio
async def test_takeover_telegram_alert_escapes_html_and_encodes_session_id(monkeypatch):
    from services import takeover as takeover_mod

    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "bot-tok")
    monkeypatch.setenv("TELEGRAM_ADMIN_CHAT_ID", "12345")
    monkeypatch.setenv("NEXT_PUBLIC_APP_URL", "https://parame.example.test")

    captured: dict[str, Any] = {}

    class _FakeClient:
        def __init__(self, **_kw):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_a):
            return False

        async def post(self, url: str, json: dict[str, Any]):
            captured["url"] = url
            captured["json"] = json
            return SimpleNamespace(status_code=200)

    class _FakeDB:
        async def execute(self, stmt, params=None):
            return SimpleNamespace(fetchone=lambda: SimpleNamespace(is_active=True))

        async def commit(self):
            return None

    monkeypatch.setattr(takeover_mod.httpx, "AsyncClient", _FakeClient)
    sent = await takeover_mod.check_and_trigger_vip_takeover(
        _FakeDB(),
        str(uuid.uuid4()),
        "Harshal <Admin>",
        "telegram:abc:123",
        "telegram",
        'I want to hire you <a href="https://evil.test">click</a>',
    )
    assert sent is True
    text_body = captured["json"]["text"]
    assert "<a href=" not in text_body
    assert "&lt;a href=" in text_body
    assert "&lt;Admin&gt;" in text_body
    btn_url = captured["json"]["reply_markup"]["inline_keyboard"][0][0]["url"]
    assert "telegram%3Aabc%3A123" in btn_url


@pytest.mark.asyncio
async def test_killswitch_invalidates_cache_and_memory_os_uses_delete_not_delete_key(monkeypatch):
    from routers import killswitch as ks_router
    from services import memory_os
    from services.ttl_cache import public_cache

    public_cache.set(("persona_public", 1, "harshal"), {"ok": True}, ttl_s=60.0)
    public_cache.set(("chat_persona", 1, "harshal"), {"ok": True}, ttl_s=60.0)
    public_cache.set(("songs_public", 1, "harshal", 20, "newest"), {"ok": True}, ttl_s=60.0)

    class _FakeDB:
        async def execute(self, stmt, params=None):
            return SimpleNamespace(fetchone=lambda: None)

        async def commit(self):
            return None

    class _FakeRedis:
        def __init__(self):
            self.deleted: list[str] = []
            self.kv: dict[str, Any] = {}

        async def set_json(self, key: str, value: Any, *, ttl_s: int = 60):
            self.kv[key] = value

        async def delete(self, key: str):
            self.deleted.append(key)
            self.kv.pop(key, None)

    fake_redis = _FakeRedis()
    pid = str(uuid.uuid4())
    await ks_router.freeze_persona_state(
        _FakeDB(),
        pid,
        redis_client=fake_redis,
        terminate_rooms_fn=lambda _p: _async_val(0),
    )
    assert public_cache.get(("persona_public", 1, "harshal")) == (False, None)
    assert public_cache.get(("chat_persona", 1, "harshal")) == (False, None)
    assert public_cache.get(("songs_public", 1, "harshal", 20, "newest")) == (False, None)

    # Verify memory_os.retain_memory calls cache.delete(...) (not non-existent delete_key)
    executed_sql: list[str] = []

    class _MemDB:
        def in_transaction(self):
            return True

        async def execute(self, stmt, params=None):
            executed_sql.append(str(stmt))
            return SimpleNamespace(fetchall=lambda: [], fetchone=lambda: None)

        async def commit(self):
            return None

    await memory_os.retain_memory(
        _MemDB(),
        pid,
        str(uuid.uuid4()),
        memory_os.MemCellDraft(narrative_text="Likes crisp systems."),
        embed=False,
        redis_client=fake_redis,
    )
    assert f"parame:id_block:{pid}:public" in fake_redis.deleted
    assert f"parame:id_block:{pid}:owner" in fake_redis.deleted
    assert all("SET LOCAL" not in s.upper() for s in executed_sql)


def test_jobs_error_mapping_and_build_face_modal_kwargs():
    from services.jobs import _build_modal_spawn_kwargs, classify_safe_job_error

    code, hint = classify_safe_job_error("sing_convert_failed: missing checkpoint")
    assert code == "sing_convert_failed"
    assert hint is not None

    code2, _ = classify_safe_job_error("train_voice_failed: boom")
    assert code2 == "train_voice_failed"

    code3, _ = classify_safe_job_error("Unsupported build mode 'flashavatar_mv'")
    assert code3 == "unsupported_build_mode"

    kwargs = _build_modal_spawn_kwargs(
        "build_face",
        "job-1",
        {
            "handle": "harshal",
            "photo_key": "avatars/harshal/uploads/a.jpg",
            "version": 2,
            "webhook_base_url": "https://api.test",
            "mode": "single_lam",
            "bundle_key": None,
            "look_name": "Studio",
            "ignored_extra": "drop-me",
        },
    )
    assert kwargs == {
        "job_id": "job-1",
        "handle": "harshal",
        "photo_key": "avatars/harshal/uploads/a.jpg",
        "version": 2,
        "webhook_base_url": "https://api.test",
        "mode": "single_lam",
        "bundle_key": None,
        "look_name": "Studio",
    }


@pytest.mark.asyncio
async def test_tts_router_dispatches_kokoro_and_qwen3tts_urls(monkeypatch):
    from services import tts as tts_mod

    captured: list[tuple[str, dict[str, Any]]] = []

    async def _fake_modal(env_var, handle, version, clean_text, timeout, tier_label, *, extra_payload=None):
        captured.append((env_var, extra_payload or {}))
        return (b"opus-bytes", tts_mod.OPUS_MEDIA_TYPE, None)

    monkeypatch.setattr(tts_mod, "_default_synth_modal", _fake_modal)
    router = tts_mod.TTSRouter()
    persona = {"handle": "harshal", "active_voice_version": 1}

    monkeypatch.setenv("VOICE_T2_PROVIDER", "kokoro")
    monkeypatch.setenv("MODAL_KOKORO_URL", "https://modal.test/kokoro")
    await router.synth(None, "Hello Kokoro", persona, "t2", cache_ok=False)
    assert captured[-1] == ("MODAL_KOKORO_URL", {"format": "opus_json"})

    monkeypatch.delenv("MODAL_S1MINI_URL", raising=False)
    monkeypatch.setenv("MODAL_QWEN3TTS_URL", "https://modal.test/qwen3")
    await router.synth(None, "Hello Qwen3", persona, "t1", cache_ok=False)
    assert captured[-1] == ("MODAL_QWEN3TTS_URL", {})


async def _async_val(val):
    return val
