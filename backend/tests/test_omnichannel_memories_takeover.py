from __future__ import annotations

import ast
import hashlib
import hmac
import json
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
from fastapi import FastAPI
from fastapi.testclient import TestClient

REPO_ROOT = Path(__file__).resolve().parents[2]
BACKEND_DIR = REPO_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))


class _FakeResult:
    def __init__(self, rows: list[Any]):
        self._rows = rows

    def fetchall(self) -> list[Any]:
        return list(self._rows)

    def fetchone(self) -> Any:
        return self._rows[0] if self._rows else None


class _FakeStorage:
    def __init__(self) -> None:
        self.uploads: list[dict[str, Any]] = []

    def put_bytes(
        self,
        bucket: str,
        key: str,
        data: bytes,
        content_type: str,
        cache_control: str | None = None,
    ) -> str:
        self.uploads.append(
            {
                "bucket": bucket,
                "key": key,
                "data": data,
                "content_type": content_type,
                "cache_control": cache_control,
            }
        )
        return key

    def public_url(self, key: str) -> str:
        return f"https://cdn.example.com/{key}"


class _FakeDB:
    def __init__(
        self,
        personas: list[dict[str, Any]] | None = None,
        memories: list[dict[str, Any]] | None = None,
        takeover_sessions: list[dict[str, Any]] | None = None,
        conversation_logs: list[dict[str, Any]] | None = None,
    ) -> None:
        self.personas = list(personas or [])
        self.memories = list(memories or [])
        self.takeover_sessions = list(takeover_sessions or [])
        self.conversation_logs = list(conversation_logs or [])
        self.executed: list[tuple[str, dict[str, Any]]] = []
        self.commits = 0
        self.rollbacks = 0

    def _find_persona_by_id(self, pid: Any) -> dict[str, Any] | None:
        for p in self.personas:
            if str(p["id"]) == str(pid):
                return p
        return None

    async def execute(self, statement: Any, params: dict[str, Any] | None = None) -> _FakeResult:
        sql = str(statement)
        bound = dict(params or {})
        self.executed.append((sql, bound))

        # Guard: never allow "default" string in a UUID id comparison
        if "WHERE id = :id" in sql and str(bound.get("id", "")) == "default":
            raise AssertionError("Must never query UUID id column with 'default'")

        if "format_type" in sql:
            return _FakeResult([SimpleNamespace(embedding_type="halfvec(768)")])

        if "FROM persona_memories m" in sql and "JOIN personas p" in sql:
            mem_id = str(bound.get("id", ""))
            for m in self.memories:
                if str(m["id"]) == mem_id:
                    owner = self._find_persona_by_id(m["persona_id"])
                    if owner:
                        return _FakeResult(
                            [
                                SimpleNamespace(
                                    id=m["id"],
                                    persona_id=m["persona_id"],
                                    clerk_user_id=owner.get("clerk_user_id"),
                                )
                            ]
                        )
            return _FakeResult([])

        if "FROM takeover_sessions t" in sql and "JOIN personas p" in sql:
            sid = bound.get("session_id")
            for t in self.takeover_sessions:
                if t["session_id"] == sid:
                    p = self._find_persona_by_id(t["persona_id"])
                    if p:
                        return _FakeResult(
                            [
                                SimpleNamespace(
                                    session_id=t["session_id"],
                                    persona_id=t["persona_id"],
                                    channel=t["channel"],
                                    is_active=t["is_active"],
                                    triggered_by=t.get("triggered_by"),
                                    created_at=t.get("created_at"),
                                    updated_at=t.get("updated_at"),
                                    persona_handle=p["handle"],
                                    display_name=p["display_name"],
                                    clerk_user_id=p.get("clerk_user_id"),
                                )
                            ]
                        )
            return _FakeResult([])

        if "FROM conversation_logs c" in sql and "JOIN personas p" in sql:
            sid = bound.get("session_id")
            matches = [c for c in self.conversation_logs if c["session_id"] == sid]
            if matches:
                c = matches[-1]
                p = self._find_persona_by_id(c["persona_id"])
                if p:
                    return _FakeResult(
                        [
                            SimpleNamespace(
                                session_id=sid,
                                persona_id=c["persona_id"],
                                channel=c["channel"],
                                is_active=False,
                                triggered_by=None,
                                created_at=c.get("created_at"),
                                updated_at=c.get("created_at"),
                                persona_handle=p["handle"],
                                display_name=p["display_name"],
                                clerk_user_id=p.get("clerk_user_id"),
                            )
                        ]
                    )
            return _FakeResult([])

        if "FROM personas" in sql:
            if "telegram_bot_username" in sql:
                val = str(bound.get("val", "")).lower()
                for p in self.personas:
                    links = p.get("social_links") or {}
                    if str(links.get("telegram_bot_username", "")).lower() == val:
                        return _FakeResult([SimpleNamespace(**p)])
                return _FakeResult([])
            if "whatsapp_phone_number_id" in sql:
                val = str(bound.get("val", ""))
                for p in self.personas:
                    links = p.get("social_links") or {}
                    if str(links.get("whatsapp_phone_number_id", "")) == val:
                        return _FakeResult([SimpleNamespace(**p)])
                return _FakeResult([])
            if "discord_guild_id" in sql:
                val = str(bound.get("val", ""))
                for p in self.personas:
                    links = p.get("social_links") or {}
                    if str(links.get("discord_guild_id", "")) == val:
                        return _FakeResult([SimpleNamespace(**p)])
                return _FakeResult([])
            if "WHERE id = :pid" in sql or "SELECT tenant_id FROM personas" in sql:
                pid = str(bound.get("pid", ""))
                for p in self.personas:
                    if str(p["id"]) == pid:
                        return _FakeResult([SimpleNamespace(**p)])
                return _FakeResult([])
            if "WHERE handle = :handle" in sql:
                handle = str(bound.get("handle", "")).lower()
                require_public = "is_public = true" in sql
                for p in self.personas:
                    if p["handle"].lower() == handle and (
                        not require_public or p.get("is_public", True)
                    ):
                        return _FakeResult([SimpleNamespace(**p)])
                return _FakeResult([])

        if "INSERT INTO persona_memories" in sql:
            mem_id = bound.get("id") or uuid.uuid4()
            meta = bound.get("metadata")
            if isinstance(meta, str):
                meta = json.loads(meta)
            row = {
                "id": mem_id,
                "persona_id": bound.get("persona_id") or bound.get("pid"),
                "tenant_id": bound.get("tenant_id") or bound.get("tid"),
                "source_type": bound["source_type"],
                "media_url": bound.get("media_url"),
                "narrative_text": bound["narrative_text"],
                "metadata": meta or {},
                "embedding": bound.get("embedding"),
                "captured_at": bound.get("captured_at"),
                "created_at": datetime.now(timezone.utc),
            }
            self.memories.append(row)
            return _FakeResult([SimpleNamespace(**row)])

        if "FROM persona_memories" in sql and "SELECT" in sql:
            pid = str(bound.get("persona_id", ""))
            rows = [SimpleNamespace(**m) for m in self.memories if str(m["persona_id"]) == pid]
            return _FakeResult(rows)

        if "DELETE FROM persona_memories" in sql:
            mem_id = str(bound.get("id", ""))
            self.memories = [m for m in self.memories if str(m["id"]) != mem_id]
            return _FakeResult([])

        if "FROM conversation_logs" in sql and "SELECT" in sql:
            sid = bound.get("session_id")
            pid = bound.get("persona_id")
            rows = [
                SimpleNamespace(**c)
                for c in self.conversation_logs
                if c["session_id"] == sid and (pid is None or str(c["persona_id"]) == str(pid))
            ]
            return _FakeResult(rows)

        if "INSERT INTO conversation_logs" in sql:
            row_id = uuid.uuid4()
            sender = "human_takeover" if "'human_takeover'" in sql else bound.get("sender_type", "user")
            row = {
                "id": row_id,
                "persona_id": bound["persona_id"],
                "channel": bound["channel"],
                "session_id": bound["session_id"],
                "sender_type": sender,
                "message_text": bound["message_text"],
                "is_audio": bound.get("is_audio", False),
                "audio_url": bound.get("audio_url"),
                "created_at": datetime.now(timezone.utc),
            }
            self.conversation_logs.append(row)
            return _FakeResult([SimpleNamespace(id=row_id, created_at=row["created_at"])])

        if "FROM takeover_sessions" in sql and "SELECT" in sql:
            sid = bound.get("session_id")
            for t in self.takeover_sessions:
                if t["session_id"] == sid:
                    return _FakeResult([SimpleNamespace(**t)])
            return _FakeResult([])

        if "INSERT INTO takeover_sessions" in sql:
            sid = bound["session_id"]
            existing = next((t for t in self.takeover_sessions if t["session_id"] == sid), None)
            if existing is None:
                existing = {
                    "session_id": sid,
                    "persona_id": bound["persona_id"],
                    "channel": bound["channel"],
                    "is_active": True,
                    "triggered_by": (
                        "manual_takeover"
                        if "'manual_takeover'" in sql
                        else bound.get("triggered_by")
                    ),
                    "created_at": datetime.now(timezone.utc),
                    "updated_at": datetime.now(timezone.utc),
                }
                self.takeover_sessions.append(existing)
            elif "DO UPDATE" in sql:
                existing["is_active"] = True
                existing["updated_at"] = datetime.now(timezone.utc)
            return _FakeResult([SimpleNamespace(**existing)])

        if "UPDATE takeover_sessions" in sql:
            sid = bound["session_id"]
            for t in self.takeover_sessions:
                if t["session_id"] == sid:
                    t["is_active"] = False
                    t["updated_at"] = datetime.now(timezone.utc)
                    return _FakeResult([SimpleNamespace(**t)])
            return _FakeResult([])

        return _FakeResult([])

    async def commit(self) -> None:
        self.commits += 1

    async def rollback(self) -> None:
        self.rollbacks += 1


def _sample_persona(
    *,
    handle: str = "harshal",
    clerk_user_id: str = "user_owner_1",
    is_public: bool = True,
    social_links: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return {
        "id": uuid.uuid4(),
        "tenant_id": uuid.uuid4(),
        "clerk_user_id": clerk_user_id,
        "handle": handle,
        "display_name": handle.capitalize(),
        "bio": "Builder",
        "system_prompt": "You are an AI twin.",
        "avatar_glb_url": "https://cdn.example.com/a.glb",
        "avatar_provider": "avaturn",
        "voice_provider": "edge_tts",
        "voice_config": {},
        "traits": {"humor": 0.7},
        "social_links": social_links or {},
        "is_public": is_public,
        "active_avatar_id": None,
        "active_voice_version": 1,
        "consent_verified_at": None,
        "consent_embedding_key": None,
    }


def _make_async_session_factory(fake_db: _FakeDB):
    class _Ctx:
        async def __aenter__(self):
            return fake_db

        async def __aexit__(self, *exc):
            return False

    return lambda: _Ctx()


def test_telegram_bad_secret_401(monkeypatch):
    from routers import omnichannel

    monkeypatch.setenv("TELEGRAM_WEBHOOK_SECRET", "super-secret-token")

    app = FastAPI()
    app.include_router(omnichannel.router)
    client = TestClient(app)

    payload = {"message": {"chat": {"id": 42}, "text": "hello"}}

    # Missing header -> 401
    assert client.post("/webhooks/telegram", json=payload).status_code == 401

    # Wrong header -> 401
    resp = client.post(
        "/webhooks/telegram",
        json=payload,
        headers={"X-Telegram-Bot-Api-Secret-Token": "wrong"},
    )
    assert resp.status_code == 401

    # Non-ASCII header bytes must not crash (500); must return 401
    resp_unicode = client.post(
        "/webhooks/telegram",
        json=payload,
        headers=[(b"x-telegram-bot-api-secret-token", "héllo".encode("utf-8"))],
    )
    assert resp_unicode.status_code == 401
    assert omnichannel._safe_compare_digest("héllo", "super-secret-token") is False

    # Valid secret -> 200 (no message text so bg task is skipped cleanly)
    ok_resp = client.post(
        "/webhooks/telegram",
        json={"message": {"chat": {"id": 42}}},
        headers={"X-Telegram-Bot-Api-Secret-Token": "super-secret-token"},
    )
    assert ok_resp.status_code == 200


def test_whatsapp_bad_signature_401(monkeypatch):
    from routers import omnichannel

    secret = "wa-app-secret"
    monkeypatch.setenv("WHATSAPP_APP_SECRET", secret)

    app = FastAPI()
    app.include_router(omnichannel.router)
    client = TestClient(app)

    raw = json.dumps({"entry": []}).encode("utf-8")

    # Missing signature -> 401
    assert (
        client.post(
            "/webhooks/whatsapp",
            content=raw,
            headers={"Content-Type": "application/json"},
        ).status_code
        == 401
    )

    # Wrong signature -> 401
    assert (
        client.post(
            "/webhooks/whatsapp",
            content=raw,
            headers={
                "Content-Type": "application/json",
                "X-Hub-Signature-256": "sha256=deadbeef",
            },
        ).status_code
        == 401
    )

    # Valid HMAC signature -> 200
    sig = "sha256=" + hmac.new(secret.encode("utf-8"), raw, hashlib.sha256).hexdigest()
    ok = client.post(
        "/webhooks/whatsapp",
        content=raw,
        headers={
            "Content-Type": "application/json",
            "X-Hub-Signature-256": sig,
        },
    )
    assert ok.status_code == 200


def test_discord_ed25519_verification(monkeypatch):
    from routers import omnichannel

    priv_key = Ed25519PrivateKey.generate()
    pub_hex = priv_key.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw).hex()
    monkeypatch.setenv("DISCORD_PUBLIC_KEY", pub_hex)

    app = FastAPI()
    app.include_router(omnichannel.router)
    client = TestClient(app)

    raw = json.dumps({"type": 1}).encode("utf-8")
    ts = "1700000000"

    # Bad signature rejected even on PING (type=1)
    bad = client.post(
        "/webhooks/discord",
        content=raw,
        headers={
            "Content-Type": "application/json",
            "X-Signature-Ed25519": "00" * 64,
            "X-Signature-Timestamp": ts,
        },
    )
    assert bad.status_code == 401

    # Valid Ed25519 signature returns pong
    valid_sig = priv_key.sign(ts.encode("utf-8") + raw).hex()
    ok = client.post(
        "/webhooks/discord",
        content=raw,
        headers={
            "Content-Type": "application/json",
            "X-Signature-Ed25519": valid_sig,
            "X-Signature-Timestamp": ts,
        },
    )
    assert ok.status_code == 200
    assert ok.json() == {"type": 1}


async def test_telegram_voice_fetches_getfile_once(monkeypatch):
    from routers import omnichannel
    from services.brain import DoneEvent, TokenEvent
    from services.tts import TTSResult

    persona = _sample_persona()
    fake_db = _FakeDB(personas=[persona])

    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "bot-token-123")
    monkeypatch.delenv("TELEGRAM_WEBHOOK_SECRET", raising=False)
    monkeypatch.setenv("ENVIRONMENT", "test")
    monkeypatch.delenv("ENV", raising=False)
    monkeypatch.delenv("NEXT_PUBLIC_APP_URL", raising=False)
    monkeypatch.setattr(omnichannel, "AsyncSessionLocal", _make_async_session_factory(fake_db))

    requested_urls: list[str] = []

    class _FakeResp:
        def __init__(self, json_data=None, content: bytes = b""):
            self._json = json_data or {}
            self.content = content
            self.status_code = 200

        def json(self):
            return self._json

    class _FakeAsyncClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        async def get(self, url: str, *args, **kwargs):
            requested_urls.append(url)
            if "getFile" in url:
                return _FakeResp({"ok": True, "result": {"file_path": "voice/file_9.oga"}})
            return _FakeResp(content=b"OGGDATA")

        async def post(self, url: str, *args, **kwargs):
            requested_urls.append(url)
            return _FakeResp({"ok": True})

    monkeypatch.setattr(httpx, "AsyncClient", _FakeAsyncClient)

    async def _fake_transcribe(audio_bytes: bytes, filename: str = "audio.ogg") -> str:
        assert audio_bytes == b"OGGDATA"
        return "tell me about your projects"

    monkeypatch.setattr(omnichannel, "transcribe_audio_with_groq", _fake_transcribe)

    tts_calls: list[dict[str, Any]] = []

    class _FakeTTSRouter:
        async def resolve_session_tier(self, db, p, hint=None):
            return "t1"

        async def synth(self, db, text_content, p, tier, cache_ok=True):
            tts_calls.append({"text": text_content, "tier": tier, "handle": p.handle})
            return TTSResult(
                audio=b"CLONED_OPUS_BYTES",
                media_type="audio/ogg; codecs=opus",
                tier="t1",
            )

    class _FakeBrain:
        async def respond(self, db, p, history, user_text, channel, session_id):
            yield TokenEvent(t="I built ParaMe.")
            yield DoneEvent(session_id=session_id, provider="gemini", timings_ms={})

    monkeypatch.setattr(omnichannel, "get_tts_router", lambda: _FakeTTSRouter())
    monkeypatch.setattr(omnichannel, "get_brain", lambda: _FakeBrain())

    app = FastAPI()
    app.include_router(omnichannel.router)
    with TestClient(app) as client:
        resp = client.post(
            "/webhooks/telegram",
            json={
                "message": {
                    "chat": {"id": 99},
                    "voice": {"file_id": "FILE_ABC"},
                }
            },
        )
    assert resp.status_code == 200

    get_file_calls = [u for u in requested_urls if "getFile" in u]
    assert len(get_file_calls) == 1
    assert any("/file/botbot-token-123/voice/file_9.oga" in u for u in requested_urls)
    assert any("/sendVoice" in u for u in requested_urls)
    assert tts_calls == [{"text": "I built ParaMe.", "tier": "t1", "handle": "harshal"}]


async def test_resolve_persona_never_queries_uuid_with_default_string(monkeypatch):
    from routers import omnichannel

    p_tg = _sample_persona(
        handle="alice",
        social_links={"telegram_bot_username": "AliceTwinBot"},
    )
    fake_db = _FakeDB(personas=[p_tg])

    # Unknown bot + missing fallback handle returns None, never "default"
    monkeypatch.setenv("DEFAULT_PERSONA_HANDLE", "nonexistent_twin")
    missing = await omnichannel.resolve_persona(
        fake_db,
        channel="telegram",
        bot_username="unknown_bot",
    )
    assert missing is None

    pid, name = await omnichannel.resolve_persona_id(fake_db, "nonexistent_twin", "telegram")
    assert pid is None
    assert name is None

    # Matched bot username resolves Alice's persona
    found = await omnichannel.resolve_persona(
        fake_db,
        channel="telegram",
        bot_username="alicetwinbot",
    )
    assert found is not None
    assert found.handle == "alice"

    for _, bound in fake_db.executed:
        assert bound.get("id") != "default"


def test_omnichannel_and_email_have_no_legacy_genai_or_edge_tts():
    for rel in ("backend/routers/omnichannel.py", "backend/routers/email.py"):
        src = (REPO_ROOT / rel).read_text()
        assert "google.generativeai" not in src, f"{rel} still imports google.generativeai"
        assert "rag_engine" not in src, f"{rel} still references rag_engine"
        assert "edge_tts" not in src, f"{rel} still imports edge_tts"
        assert "gemini-2.0-flash" not in src, f"{rel} still hardcodes gemini-2.0-flash"

        tree = ast.parse(src)
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                assert all(a.name not in ("google.generativeai", "edge_tts") for a in node.names)
            elif isinstance(node, ast.ImportFrom):
                assert node.module not in ("google.generativeai", "edge_tts", "services.rag_engine")


def test_email_send_requires_clerk_auth(monkeypatch):
    from routers import email

    monkeypatch.setenv("RESEND_API_KEY", "re_test")
    app = FastAPI()
    app.include_router(email.router)
    client = TestClient(app)

    resp = client.post(
        "/webhooks/email/send",
        json={"to": "a@example.com", "subject": "Hi", "body": "Hello"},
    )
    assert resp.status_code == 401


def test_memory_create_embeds_and_stores(monkeypatch):
    from db.session import get_db
    from routers import memories
    from services import embeddings
    from services.auth import ClerkUser, require_clerk_user

    persona = _sample_persona(handle="harshal", clerk_user_id="user_owner_1")
    fake_db = _FakeDB(personas=[persona])
    fake_storage = _FakeStorage()

    embed_calls: list[tuple[str, str]] = []

    async def _fake_embed(text_val: str, task_type: str = "RETRIEVAL_QUERY"):
        embed_calls.append((text_val, task_type))
        return [0.02] * 768

    monkeypatch.setattr(embeddings, "embed_text", _fake_embed)
    monkeypatch.setattr(memories, "get_storage", lambda: fake_storage)

    app = FastAPI()
    app.include_router(memories.router)

    async def _override_db():
        yield fake_db

    app.dependency_overrides[get_db] = _override_db
    client = TestClient(app)

    # Unauthenticated POST -> 401
    unauth = client.post(
        "/api/memories",
        data={"handle": "harshal", "narrative_text": "My Kyoto trip"},
    )
    assert unauth.status_code == 401

    # Non-owner POST -> 403
    app.dependency_overrides[require_clerk_user] = lambda: ClerkUser(sub="user_other")
    forbidden = client.post(
        "/api/memories",
        data={"handle": "harshal", "narrative_text": "Unauthorized"},
    )
    assert forbidden.status_code == 403

    # Owner POST with photo uploads to R2 public & embeds with RETRIEVAL_DOCUMENT
    app.dependency_overrides[require_clerk_user] = lambda: ClerkUser(sub="user_owner_1")
    created = client.post(
        "/api/memories",
        data={
            "handle": "harshal",
            "narrative_text": "Built a custom robot arm in 2025.",
            "source_type": "manual",
            "metadata": json.dumps({"location": "Austin"}),
        },
        files={"photo": ("arm.png", b"\x89PNGFAKE", "image/png")},
    )
    assert created.status_code == 201, created.text
    body = created.json()
    assert body["caption"] == "Built a custom robot arm in 2025."
    assert body["image_url"].startswith("https://cdn.example.com/memories/harshal/")
    assert len(fake_storage.uploads) == 1
    assert fake_storage.uploads[0]["bucket"] == "public"
    assert embed_calls == [("Built a custom robot arm in 2025.", "RETRIEVAL_DOCUMENT")]
    assert len(fake_db.memories) == 1
    assert fake_db.memories[0]["embedding"] is not None

    # Verify JSONB cast and halfvec cast in SQL
    insert_sqls = [sql for sql, _ in fake_db.executed if "INSERT INTO persona_memories" in sql]
    assert insert_sqls
    assert "CAST(:metadata AS jsonb)" in insert_sqls[0]
    assert "CAST(:embedding AS halfvec)" in insert_sqls[0]

    # Public GET works with both ?handle= and ?persona= matching api.memories() shape
    get_by_handle = client.get("/api/memories?handle=harshal")
    assert get_by_handle.status_code == 200
    assert get_by_handle.json()["memories"][0]["id"] == body["id"]

    get_by_persona = client.get("/api/memories?persona=harshal")
    assert get_by_persona.status_code == 200
    assert get_by_persona.json()["memories"][0]["image_url"] == body["image_url"]

    # Non-owner DELETE -> 403
    app.dependency_overrides[require_clerk_user] = lambda: ClerkUser(sub="user_other")
    del_forbidden = client.delete(f"/api/memories/{body['id']}")
    assert del_forbidden.status_code == 403

    # Owner DELETE -> 200
    app.dependency_overrides[require_clerk_user] = lambda: ClerkUser(sub="user_owner_1")
    del_ok = client.delete(f"/api/memories/{body['id']}")
    assert del_ok.status_code == 200
    assert fake_db.memories == []


def test_takeover_release_requires_owner_jwt(monkeypatch):
    from db.session import get_db
    from routers import takeover
    from services.auth import ClerkUser, require_clerk_user

    persona = _sample_persona(handle="harshal", clerk_user_id="user_owner_1")
    session_id = "room_harshal_abc123"
    fake_db = _FakeDB(
        personas=[persona],
        takeover_sessions=[
            {
                "session_id": session_id,
                "persona_id": persona["id"],
                "channel": "web",
                "is_active": True,
                "triggered_by": "hire me",
                "created_at": datetime.now(timezone.utc),
                "updated_at": datetime.now(timezone.utc),
            }
        ],
        conversation_logs=[
            {
                "id": uuid.uuid4(),
                "persona_id": persona["id"],
                "channel": "web",
                "session_id": session_id,
                "sender_type": "user",
                "message_text": "Want to hire you for a project",
                "is_audio": False,
                "audio_url": None,
                "created_at": datetime.now(timezone.utc),
            }
        ],
    )

    monkeypatch.setenv("LIVEKIT_API_KEY", "lk_key_test")
    monkeypatch.setenv("LIVEKIT_API_SECRET", "lk_secret_test_must_be_32_chars_long!!")
    monkeypatch.setenv("LIVEKIT_URL", "wss://test.livekit.cloud")

    app = FastAPI()
    app.include_router(takeover.router)

    async def _override_db():
        yield fake_db

    app.dependency_overrides[get_db] = _override_db
    client = TestClient(app)

    # Unauthenticated -> 401 on all routes
    assert client.get(f"/api/takeover/{session_id}").status_code == 401
    assert client.post(f"/api/takeover/{session_id}/message", json={"text": "hi"}).status_code == 401
    assert client.post(f"/api/takeover/{session_id}/release").status_code == 401
    assert client.post(f"/api/takeover/{session_id}/token").status_code == 401

    # Non-owner -> 403 on all routes
    app.dependency_overrides[require_clerk_user] = lambda: ClerkUser(sub="user_other")
    assert client.get(f"/api/takeover/{session_id}").status_code == 403
    assert client.post(f"/api/takeover/{session_id}/message", json={"text": "hi"}).status_code == 403
    assert client.post(f"/api/takeover/{session_id}/release").status_code == 403
    assert client.post(f"/api/takeover/{session_id}/token").status_code == 403

    # Owner GET returns session + history
    app.dependency_overrides[require_clerk_user] = lambda: ClerkUser(sub="user_owner_1")
    detail = client.get(f"/api/takeover/{session_id}")
    assert detail.status_code == 200
    assert detail.json()["is_active"] is True
    assert len(detail.json()["messages"]) == 1

    # Owner POST /message logs human_takeover
    msg = client.post(f"/api/takeover/{session_id}/message", json={"text": "Hey, real Harshal here!"})
    assert msg.status_code == 200
    assert msg.json()["sender_type"] == "human_takeover"
    assert any(c["sender_type"] == "human_takeover" for c in fake_db.conversation_logs)

    # Owner POST /token mints LiveKit token without spawning AI agent
    tok = client.post(f"/api/takeover/{session_id}/token")
    assert tok.status_code == 200
    assert tok.json()["room_name"] == session_id
    assert tok.json()["token"]

    # Owner POST /release deactivates takeover so AI autopilot resumes
    rel = client.post(f"/api/takeover/{session_id}/release")
    assert rel.status_code == 200
    assert rel.json()["is_active"] is False
    assert fake_db.takeover_sessions[0]["is_active"] is False


def test_is_production_handles_prod_and_https_app_url(monkeypatch):
    from routers import omnichannel

    for var in ("ENVIRONMENT", "ENV", "NEXT_PUBLIC_APP_URL"):
        monkeypatch.delenv(var, raising=False)
    # Fail closed when env is unset
    assert omnichannel._is_production() is True

    # Fail closed on webhook when secret unset and env unset
    monkeypatch.delenv("TELEGRAM_WEBHOOK_SECRET", raising=False)
    app = FastAPI()
    app.include_router(omnichannel.router)
    client = TestClient(app)
    assert client.post("/webhooks/telegram", json={"message": {"chat": {"id": 1}}}).status_code == 401

    # Explicit non-prod environments allow local/test runs without secrets
    for non_prod in ("dev", "development", "local", "test"):
        monkeypatch.setenv("ENVIRONMENT", non_prod)
        assert omnichannel._is_production() is False

    # prod / production always fail closed
    monkeypatch.setenv("ENVIRONMENT", "prod")
    assert omnichannel._is_production() is True
    monkeypatch.delenv("ENVIRONMENT", raising=False)

    monkeypatch.setenv("ENV", "production")
    assert omnichannel._is_production() is True
    monkeypatch.delenv("ENV", raising=False)

    # https:// NEXT_PUBLIC_APP_URL always fails closed even if ENVIRONMENT=dev
    monkeypatch.setenv("ENVIRONMENT", "dev")
    monkeypatch.setenv("NEXT_PUBLIC_APP_URL", "https://parame.harshalsp.com")
    assert omnichannel._is_production() is True
    assert client.post("/webhooks/telegram", json={"message": {"chat": {"id": 1}}}).status_code == 401


def test_email_send_requires_persona_owner_and_validates_payload(monkeypatch):
    from db.session import get_db
    from routers import email
    from services.auth import ClerkUser, require_clerk_user

    persona = _sample_persona(handle="harshal", clerk_user_id="user_owner_1")
    fake_db = _FakeDB(personas=[persona])
    monkeypatch.setenv("RESEND_API_KEY", "re_test")

    sent_payloads: list[dict[str, Any]] = []

    class _FakeResp:
        status_code = 200

        def json(self):
            return {"id": "email_1"}

    class _FakeAsyncClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        async def post(self, url: str, *args, **kwargs):
            sent_payloads.append({"url": url, "json": kwargs.get("json")})
            return _FakeResp()

    monkeypatch.setattr(httpx, "AsyncClient", _FakeAsyncClient)

    app = FastAPI()
    app.include_router(email.router)

    async def _override_db():
        yield fake_db

    app.dependency_overrides[get_db] = _override_db
    app.dependency_overrides[require_clerk_user] = lambda: ClerkUser(sub="user_other")
    client = TestClient(app)

    # Malformed JSON -> 400
    bad_json = client.post(
        "/webhooks/email/send",
        content=b"{not-json",
        headers={"Content-Type": "application/json"},
    )
    assert bad_json.status_code == 400

    # Missing persona_handle -> 400
    no_handle = client.post(
        "/webhooks/email/send",
        json={"to": "a@example.com", "subject": "Hi", "body": "Hello"},
    )
    assert no_handle.status_code == 400

    # Non-string field -> 400
    bad_type = client.post(
        "/webhooks/email/send",
        json={"persona_handle": "harshal", "to": ["a@example.com"], "subject": "Hi", "body": "Hello"},
    )
    assert bad_type.status_code == 400

    # Authenticated non-owner -> 403
    forbidden = client.post(
        "/webhooks/email/send",
        json={"persona_handle": "harshal", "to": "a@example.com", "subject": "Hi", "body": "Hello"},
    )
    assert forbidden.status_code == 403
    assert sent_payloads == []

    # Persona owner -> 200
    app.dependency_overrides[require_clerk_user] = lambda: ClerkUser(sub="user_owner_1")
    ok = client.post(
        "/webhooks/email/send",
        json={"persona_handle": "harshal", "to": "a@example.com", "subject": "Hi", "body": "Hello"},
    )
    assert ok.status_code == 200
    assert len(sent_payloads) == 1


def test_memory_upload_reads_bounded_bytes_and_rejects_oversized_413(monkeypatch):
    from db.session import get_db
    from routers import memories
    from services.auth import ClerkUser, require_clerk_user

    persona = _sample_persona(handle="harshal", clerk_user_id="user_owner_1")
    fake_db = _FakeDB(personas=[persona])

    app = FastAPI()
    app.include_router(memories.router)

    async def _override_db():
        yield fake_db

    app.dependency_overrides[get_db] = _override_db
    app.dependency_overrides[require_clerk_user] = lambda: ClerkUser(sub="user_owner_1")
    client = TestClient(app)

    oversized = b"x" * (memories.MAX_PHOTO_BYTES + 10)
    resp = client.post(
        "/api/memories",
        data={"handle": "harshal", "narrative_text": "Too large"},
        files={"photo": ("huge.png", oversized, "image/png")},
    )
    assert resp.status_code == 413
    assert fake_db.memories == []

    src = (BACKEND_DIR / "routers" / "memories.py").read_text()
    assert "upload.read(MAX_PHOTO_BYTES + 1)" in src


async def test_omnichannel_session_ids_scoped_by_persona_and_takeover_filters_persona(monkeypatch):
    from db.session import get_db
    from routers import omnichannel, takeover
    from services.auth import ClerkUser, require_clerk_user

    owner_a = _sample_persona(handle="alice", clerk_user_id="user_a")
    owner_b = _sample_persona(handle="bob", clerk_user_id="user_b")
    shared_sid = "shared_bare_session"
    fake_db = _FakeDB(
        personas=[owner_a, owner_b],
        takeover_sessions=[
            {
                "session_id": shared_sid,
                "persona_id": owner_a["id"],
                "channel": "web",
                "is_active": True,
                "triggered_by": "hire",
                "created_at": datetime.now(timezone.utc),
                "updated_at": datetime.now(timezone.utc),
            }
        ],
        conversation_logs=[
            {
                "id": uuid.uuid4(),
                "persona_id": owner_a["id"],
                "channel": "web",
                "session_id": shared_sid,
                "sender_type": "user",
                "message_text": "Alice secret message",
                "is_audio": False,
                "audio_url": None,
                "created_at": datetime.now(timezone.utc),
            },
            {
                "id": uuid.uuid4(),
                "persona_id": owner_b["id"],
                "channel": "web",
                "session_id": shared_sid,
                "sender_type": "user",
                "message_text": "Bob secret message",
                "is_audio": False,
                "audio_url": None,
                "created_at": datetime.now(timezone.utc),
            },
        ],
    )

    # Scoped session ID helper includes channel and persona_id
    scoped_tg = omnichannel.format_omnichannel_session_id("telegram", owner_a["id"], 999)
    assert scoped_tg == f"telegram:{owner_a['id']}:999"
    assert takeover._extract_external_id("telegram", scoped_tg) == "999"
    assert takeover._extract_external_id("telegram", "999") == "999"

    app = FastAPI()
    app.include_router(takeover.router)

    async def _override_db():
        yield fake_db

    app.dependency_overrides[get_db] = _override_db
    app.dependency_overrides[require_clerk_user] = lambda: ClerkUser(sub="user_a")
    client = TestClient(app)

    resp = client.get(f"/api/takeover/{shared_sid}")
    assert resp.status_code == 200
    msgs = resp.json()["messages"]
    assert [m["message_text"] for m in msgs] == ["Alice secret message"]
    assert any("persona_id = :persona_id" in sql for sql, _ in fake_db.executed)


def test_discord_rejects_non_numeric_channel_id(monkeypatch):
    from routers import omnichannel, takeover

    monkeypatch.setenv("DISCORD_BOT_TOKEN", "bot-tok")
    monkeypatch.delenv("DISCORD_PUBLIC_KEY", raising=False)
    monkeypatch.setenv("ENVIRONMENT", "test")
    monkeypatch.delenv("ENV", raising=False)
    monkeypatch.delenv("NEXT_PUBLIC_APP_URL", raising=False)

    app = FastAPI()
    app.include_router(omnichannel.router)
    client = TestClient(app)

    resp = client.post(
        "/webhooks/discord",
        json={"channel_id": "123/../../guilds/evil", "content": "hello"},
    )
    assert resp.status_code == 200
    assert resp.json() == {"status": "ignored"}

    import asyncio
    delivered = asyncio.run(
        takeover._dispatch_channel_reply("discord", "123/../../evil", "hello")
    )
    assert delivered is False


def test_takeover_token_activates_session_for_audio_only_takeover(monkeypatch):
    from db.session import get_db
    from routers import takeover
    from services.auth import ClerkUser, require_clerk_user

    persona = _sample_persona(handle="harshal", clerk_user_id="user_owner_1")
    session_id = "room_harshal_audio_only"
    fake_db = _FakeDB(
        personas=[persona],
        conversation_logs=[
            {
                "id": uuid.uuid4(),
                "persona_id": persona["id"],
                "channel": "web",
                "session_id": session_id,
                "sender_type": "user",
                "message_text": "Can we talk live?",
                "is_audio": False,
                "audio_url": None,
                "created_at": datetime.now(timezone.utc),
            }
        ],
    )

    monkeypatch.setenv("LIVEKIT_API_KEY", "lk_key_test")
    monkeypatch.setenv("LIVEKIT_API_SECRET", "lk_secret_test_must_be_32_chars_long!!")
    monkeypatch.setenv("LIVEKIT_URL", "wss://test.livekit.cloud")

    app = FastAPI()
    app.include_router(takeover.router)

    async def _override_db():
        yield fake_db

    app.dependency_overrides[get_db] = _override_db
    app.dependency_overrides[require_clerk_user] = lambda: ClerkUser(sub="user_owner_1")
    client = TestClient(app)

    assert fake_db.takeover_sessions == []
    resp = client.post(f"/api/takeover/{session_id}/token")
    assert resp.status_code == 200
    assert resp.json()["token"]
    assert len(fake_db.takeover_sessions) == 1
    assert fake_db.takeover_sessions[0]["is_active"] is True
    assert fake_db.takeover_sessions[0]["triggered_by"] == "manual_takeover"
