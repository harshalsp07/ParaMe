import json
import sys
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import httpx
import jwt
import pytest
from botocore.exceptions import ClientError
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy.exc import IntegrityError

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))


def _generate_rsa_keypair(kid: str = "test-key-1"):
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    public_jwk = json.loads(
        jwt.algorithms.RSAAlgorithm.to_jwk(private_key.public_key())
    )
    public_jwk["kid"] = kid
    public_jwk["use"] = "sig"
    public_jwk["alg"] = "RS256"
    return private_key, public_jwk


TEST_ISSUER = "https://clerk.example.test"
TEST_JWKS_URL = f"{TEST_ISSUER}/.well-known/jwks.json"
PRIVATE_KEY, PUBLIC_JWK = _generate_rsa_keypair("clerk-kid-1")
OTHER_PRIVATE_KEY, _ = _generate_rsa_keypair("clerk-kid-other")


def _sign_jwt(
    *,
    sub: str | None = "user_owner_123",
    email: str | None = "owner@example.com",
    iss: str | None = TEST_ISSUER,
    exp_delta: timedelta = timedelta(minutes=15),
    alg: str = "RS256",
    kid: str = "clerk-kid-1",
    key=PRIVATE_KEY,
) -> str:
    payload: dict = {"exp": datetime.now(timezone.utc) + exp_delta}
    if sub is not None:
        payload["sub"] = sub
    if email is not None:
        payload["email"] = email
    if iss is not None:
        payload["iss"] = iss
    headers = {"kid": kid} if kid else None
    return jwt.encode(payload, key, algorithm=alg, headers=headers)


class FakeResult:
    def __init__(self, row=None, rows=None):
        self._row = row
        self._rows = list(rows) if rows is not None else ([] if row is None else [row])

    def fetchone(self):
        return self._row

    def fetchall(self):
        return list(self._rows)


class FakeAsyncSession:
    def __init__(self, handler):
        self._handler = handler
        self.executed: list[tuple[str, dict]] = []
        self.commits = 0
        self.rollbacks = 0

    async def execute(self, statement, params=None):
        sql = str(statement)
        bound = dict(params or {})
        self.executed.append((sql, bound))
        return self._handler(sql, bound)

    async def commit(self):
        self.commits += 1

    async def rollback(self):
        self.rollbacks += 1


def _build_test_app(fake_db: FakeAsyncSession, fake_storage=None) -> FastAPI:
    from db.session import get_db
    from routers import personas, voice_upload

    app = FastAPI()
    app.include_router(personas.router)
    app.include_router(voice_upload.router)

    async def override_get_db():
        yield fake_db

    app.dependency_overrides[get_db] = override_get_db
    if fake_storage is not None:
        app.dependency_overrides[voice_upload.get_storage] = lambda: fake_storage
    return app


def _mock_jwks_fetch(monkeypatch, jwks_payload=None):
    from services import auth

    auth.clear_jwks_cache()
    calls = {"count": 0}
    payload = jwks_payload if jwks_payload is not None else {"keys": [PUBLIC_JWK]}

    async def fake_get(self, url, *args, **kwargs):
        calls["count"] += 1
        assert url == TEST_JWKS_URL
        return httpx.Response(200, json=payload, request=httpx.Request("GET", url))

    monkeypatch.setattr(httpx.AsyncClient, "get", fake_get)
    monkeypatch.setenv("CLERK_JWKS_URL", TEST_JWKS_URL)
    monkeypatch.delenv("CLERK_ISSUER", raising=False)
    return calls


# ---------------------------------------------------------------------------
# R2Storage tests
# ---------------------------------------------------------------------------


def test_sanitize_key_rejects_traversal():
    from services.storage import sanitize_key

    assert (
        sanitize_key("voice_samples", "Harshal", "sample-1.wav")
        == "voice_samples/harshal/sample-1.wav"
    )
    assert (
        sanitize_key("assets/avatars", "alice_01", "model.glb")
        == "assets/avatars/alice_01/model.glb"
    )

    bad_cases = [
        ("..", "alice", "a.wav"),
        ("voice", "..", "a.wav"),
        ("voice", "alice", "../secret.wav"),
        ("voice", "alice", "a..b.wav"),
        ("/voice", "alice", "a.wav"),
        ("voice", "/alice", "a.wav"),
        ("voice", "alice", "/a.wav"),
        ("voice/", "alice", "a.wav"),
        ("voice", "alice/", "a.wav"),
        ("voice", "alice", "a.wav/"),
        ("voice samples", "alice", "a.wav"),
        ("voice", "alice bob", "a.wav"),
        ("voice", "alice", "my file.wav"),
        ("voice", "alice ", "a.wav"),
        ("voice", "alice", "a\tb.wav"),
        ("voice", "alice", "a\nb.wav"),
        ("voice", "alice/bob", "a.wav"),
        ("voice", "alice", "sub/a.wav"),
        ("voice", "alice", "a\\b.wav"),
        ("voice", "alice", "a\x00.wav"),
        ("", "alice", "a.wav"),
        ("voice", "", "a.wav"),
        ("voice", "alice", ""),
    ]
    for prefix, handle, filename in bad_cases:
        with pytest.raises(ValueError):
            sanitize_key(prefix, handle, filename)


def test_presign_put_public_sets_immutable_cache_hint(monkeypatch):
    from services.storage import R2Storage

    monkeypatch.delenv("R2_PUBLIC_BUCKET", raising=False)
    monkeypatch.delenv("R2_PRIVATE_BUCKET", raising=False)

    mock_client = MagicMock()
    mock_client.generate_presigned_url.return_value = "https://r2.example.com/signed-put"

    storage = R2Storage(client=mock_client, public_domain="https://cdn.parame.example/")
    url = storage.presign_put("public", "avatars/harshal/v1.glb", "model/gltf-binary")
    assert url == "https://r2.example.com/signed-put"
    mock_client.generate_presigned_url.assert_called_with(
        "put_object",
        Params={
            "Bucket": "parame-public",
            "Key": "avatars/harshal/v1.glb",
            "ContentType": "model/gltf-binary",
            "CacheControl": "public, max-age=31536000, immutable",
        },
        ExpiresIn=900,
    )

    mock_client.reset_mock()
    storage.presign_put("private", "voice_samples/harshal/s1.wav", "audio/wav", expires_s=300)
    mock_client.generate_presigned_url.assert_called_with(
        "put_object",
        Params={
            "Bucket": "parame-private",
            "Key": "voice_samples/harshal/s1.wav",
            "ContentType": "audio/wav",
        },
        ExpiresIn=300,
    )


def test_storage_operations_and_head_object():
    from services.storage import R2Storage

    mock_client = MagicMock()
    mock_client.generate_presigned_url.return_value = "https://r2.example.com/signed-get"
    mock_client.head_object.return_value = {"ContentLength": 1234, "ContentType": "audio/wav"}

    storage = R2Storage(
        public_bucket="pub-b",
        private_bucket="priv-b",
        public_domain="https://cdn.parame.example/",
        client=mock_client,
    )

    assert storage.public_url("avatars/harshal/v1.glb") == (
        "https://cdn.parame.example/avatars/harshal/v1.glb"
    )
    assert storage.presign_get("private", "voice_samples/harshal/s1.wav", 120) == (
        "https://r2.example.com/signed-get"
    )
    mock_client.generate_presigned_url.assert_called_with(
        "get_object",
        Params={"Bucket": "priv-b", "Key": "voice_samples/harshal/s1.wav"},
        ExpiresIn=120,
    )

    returned_key = storage.put_bytes(
        "public", "avatars/harshal/v1.glb", b"glb-bytes", "model/gltf-binary"
    )
    assert returned_key == "avatars/harshal/v1.glb"
    mock_client.put_object.assert_called_with(
        Bucket="pub-b",
        Key="avatars/harshal/v1.glb",
        Body=b"glb-bytes",
        ContentType="model/gltf-binary",
        CacheControl="public, max-age=31536000, immutable",
    )

    storage.put_bytes(
        "private",
        "voice_samples/harshal/s1.wav",
        b"wav-bytes",
        "audio/wav",
        cache_control="no-store",
    )
    mock_client.put_object.assert_called_with(
        Bucket="priv-b",
        Key="voice_samples/harshal/s1.wav",
        Body=b"wav-bytes",
        ContentType="audio/wav",
        CacheControl="no-store",
    )

    assert storage.head_object("private", "voice_samples/harshal/s1.wav") == {
        "ContentLength": 1234,
        "ContentType": "audio/wav",
    }

    mock_client.head_object.side_effect = ClientError(
        {"Error": {"Code": "404", "Message": "Not Found"}, "ResponseMetadata": {"HTTPStatusCode": 404}},
        "HeadObject",
    )
    assert storage.head_object("private", "voice_samples/harshal/missing.wav") is None

    mock_client.head_object.side_effect = ClientError(
        {"Error": {"Code": "500", "Message": "Internal Error"}, "ResponseMetadata": {"HTTPStatusCode": 500}},
        "HeadObject",
    )
    with pytest.raises(ClientError):
        storage.head_object("private", "voice_samples/harshal/boom.wav")

    unconfigured = R2Storage(client=mock_client, public_domain=None)
    with pytest.raises(RuntimeError):
        unconfigured.public_url("avatars/harshal/v1.glb")

    with pytest.raises(ValueError):
        storage.presign_put("other", "avatars/harshal/v1.glb", "model/gltf-binary")


# ---------------------------------------------------------------------------
# Clerk JWT Auth & Personas route tests
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_put_persona_requires_jwt_401(monkeypatch):
    _mock_jwks_fetch(monkeypatch)
    fake_db = FakeAsyncSession(lambda sql, params: FakeResult(None))
    app = _build_test_app(fake_db)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        # Missing header
        res = await client.put("/api/personas/harshal", json={"bio": "hi"})
        assert res.status_code == 401

        # Malformed header
        res = await client.put(
            "/api/personas/harshal",
            json={"bio": "hi"},
            headers={"Authorization": "Basic abc"},
        )
        assert res.status_code == 401

        # Expired token
        expired = _sign_jwt(exp_delta=timedelta(minutes=-5))
        res = await client.put(
            "/api/personas/harshal",
            json={"bio": "hi"},
            headers={"Authorization": f"Bearer {expired}"},
        )
        assert res.status_code == 401

        # Wrong issuer
        wrong_iss = _sign_jwt(iss="https://evil.example.test")
        res = await client.put(
            "/api/personas/harshal",
            json={"bio": "hi"},
            headers={"Authorization": f"Bearer {wrong_iss}"},
        )
        assert res.status_code == 401

        # Invalid signature (signed with different RSA key)
        bad_sig = _sign_jwt(key=OTHER_PRIVATE_KEY)
        res = await client.put(
            "/api/personas/harshal",
            json={"bio": "hi"},
            headers={"Authorization": f"Bearer {bad_sig}"},
        )
        assert res.status_code == 401

        # Non-RS256 algorithm (HS256)
        hs_token = jwt.encode(
            {
                "sub": "user_owner_123",
                "iss": TEST_ISSUER,
                "exp": datetime.now(timezone.utc) + timedelta(minutes=10),
            },
            "super-secret-symmetric-key-that-is-32-bytes",
            algorithm="HS256",
        )
        res = await client.put(
            "/api/personas/harshal",
            json={"bio": "hi"},
            headers={"Authorization": f"Bearer {hs_token}"},
        )
        assert res.status_code == 401

        # Missing sub
        no_sub = _sign_jwt(sub=None)
        res = await client.put(
            "/api/personas/harshal",
            json={"bio": "hi"},
            headers={"Authorization": f"Bearer {no_sub}"},
        )
        assert res.status_code == 401

        # Unset CLERK_JWKS_URL fails closed
        monkeypatch.delenv("CLERK_JWKS_URL", raising=False)
        valid_token = _sign_jwt()
        res = await client.put(
            "/api/personas/harshal",
            json={"bio": "hi"},
            headers={"Authorization": f"Bearer {valid_token}"},
        )
        assert res.status_code in (401, 503)

    assert fake_db.executed == []


@pytest.mark.asyncio
async def test_jwks_cache_and_clerk_issuer_override(monkeypatch):
    from services import auth

    calls = _mock_jwks_fetch(monkeypatch)
    fake_now = [1000.0]
    monkeypatch.setattr(auth.time, "monotonic", lambda: fake_now[0])

    token = _sign_jwt(sub="user_1", email="u1@example.com")
    user1 = await auth.require_clerk_user(f"Bearer {token}")
    assert user1 == auth.ClerkUser(sub="user_1", email="u1@example.com")
    assert calls["count"] == 1

    # Within 3600s TTL: cache hit
    fake_now[0] += 3599.0
    user2 = await auth.require_clerk_user(f"Bearer {token}")
    assert user2.sub == "user_1"
    assert calls["count"] == 1

    # Past TTL: refetch
    fake_now[0] += 2.0
    await auth.require_clerk_user(f"Bearer {token}")
    assert calls["count"] == 2

    # Explicit CLERK_ISSUER override
    monkeypatch.setenv("CLERK_ISSUER", "https://custom-issuer.example")
    custom_token = _sign_jwt(iss="https://custom-issuer.example")
    assert (await auth.require_clerk_user(f"Bearer {custom_token}")).sub == "user_owner_123"
    with pytest.raises(Exception) as exc:
        await auth.require_clerk_user(f"Bearer {token}")
    assert getattr(exc.value, "status_code", None) == 401


@pytest.mark.asyncio
async def test_put_persona_wrong_owner_403(monkeypatch):
    _mock_jwks_fetch(monkeypatch)
    persona_id = uuid.uuid4()

    def handler(sql, params):
        if params.get("handle") == "harshal":
            return FakeResult(
                SimpleNamespace(id=persona_id, handle="harshal", clerk_user_id="user_owner_123")
            )
        if params.get("handle") == "unowned":
            return FakeResult(
                SimpleNamespace(id=persona_id, handle="unowned", clerk_user_id=None)
            )
        return FakeResult(None)

    fake_db = FakeAsyncSession(handler)
    app = _build_test_app(fake_db)
    other_token = _sign_jwt(sub="user_attacker_999")

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        res = await client.put(
            "/api/personas/harshal",
            json={"bio": "pwned"},
            headers={"Authorization": f"Bearer {other_token}"},
        )
        assert res.status_code == 403

        res_unowned = await client.put(
            "/api/personas/unowned",
            json={"bio": "claimed"},
            headers={"Authorization": f"Bearer {other_token}"},
        )
        assert res_unowned.status_code == 403

        res_missing = await client.put(
            "/api/personas/nobody",
            json={"bio": "hi"},
            headers={"Authorization": f"Bearer {other_token}"},
        )
        assert res_missing.status_code == 404

    assert fake_db.commits == 0


@pytest.mark.asyncio
async def test_put_persona_jsonb_cast_sql(monkeypatch):
    _mock_jwks_fetch(monkeypatch)
    persona_id = uuid.uuid4()

    def handler(sql, params):
        if sql.lstrip().upper().startswith("SELECT"):
            return FakeResult(
                SimpleNamespace(id=persona_id, handle="harshal", clerk_user_id="user_owner_123")
            )
        return FakeResult(SimpleNamespace(id=persona_id))

    fake_db = FakeAsyncSession(handler)
    app = _build_test_app(fake_db)
    owner_token = _sign_jwt(sub="user_owner_123")

    payload = {
        "bio": "Systems engineer",
        "voice_config": {"voice": "en-US-AriaNeural", "rate": "+5%"},
        "traits": {"humor": 0.8, "formality": 0.2},
        "social_links": {"github": "https://github.com/harshal"},
        "clerk_user_id": "user_hijack",
        "consent_embedding_key": "private/evil.npy",
    }

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        res = await client.put(
            "/api/personas/harshal",
            json=payload,
            headers={"Authorization": f"Bearer {owner_token}"},
        )

    assert res.status_code == 200
    assert res.json() == {"status": "updated", "id": str(persona_id)}
    assert fake_db.commits == 1

    update_sql, update_params = fake_db.executed[-1]
    assert update_sql.lstrip().upper().startswith("UPDATE PERSONAS SET")
    assert "voice_config = CAST(:voice_config AS jsonb)" in update_sql
    assert "traits = CAST(:traits AS jsonb)" in update_sql
    assert "social_links = CAST(:social_links AS jsonb)" in update_sql
    assert "updated_at = NOW()" in update_sql
    assert "clerk_user_id" not in update_sql
    assert "consent_embedding_key" not in update_sql
    assert "clerk_user_id" not in update_params
    assert "consent_embedding_key" not in update_params
    assert json.loads(update_params["voice_config"]) == payload["voice_config"]
    assert json.loads(update_params["traits"]) == payload["traits"]
    assert json.loads(update_params["social_links"]) == payload["social_links"]
    assert update_params["bio"] == "Systems engineer"


@pytest.mark.asyncio
async def test_post_persona_sets_clerk_user_id_and_rejects_duplicates_409(monkeypatch):
    _mock_jwks_fetch(monkeypatch)
    created_id = uuid.uuid4()

    # Happy path
    def create_handler(sql, params):
        if "SELECT id FROM personas WHERE handle =" in sql:
            return FakeResult(None)
        if "SELECT id FROM personas WHERE clerk_user_id =" in sql:
            return FakeResult(None)
        return FakeResult(SimpleNamespace(id=created_id))

    fake_db = FakeAsyncSession(create_handler)
    app = _build_test_app(fake_db)
    token = _sign_jwt(sub="user_new_456")

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        unauth = await client.post("/api/personas", json={"handle": "alice"})
        assert unauth.status_code == 401

        bad_handle = await client.post(
            "/api/personas",
            json={"handle": "../evil"},
            headers={"Authorization": f"Bearer {token}"},
        )
        assert bad_handle.status_code == 400

        res = await client.post(
            "/api/personas",
            json={
                "handle": "Alice",
                "display_name": "Alice",
                "traits": {"humor": 0.9},
            },
            headers={"Authorization": f"Bearer {token}"},
        )
        assert res.status_code == 201
        assert res.json() == {"status": "created", "id": str(created_id), "handle": "alice"}

    insert_sql, insert_params = fake_db.executed[-1]
    assert "INSERT INTO personas" in insert_sql
    assert "clerk_user_id" in insert_sql
    assert insert_params["clerk_user_id"] == "user_new_456"
    assert insert_params["handle"] == "alice"
    assert "CAST(:traits AS jsonb)" in insert_sql
    assert json.loads(insert_params["traits"]) == {"humor": 0.9}
    assert fake_db.commits == 1

    # Duplicate handle -> 409
    dup_handle_db = FakeAsyncSession(
        lambda sql, params: FakeResult(SimpleNamespace(id=created_id))
        if "WHERE handle =" in sql
        else FakeResult(None)
    )
    async with AsyncClient(
        transport=ASGITransport(app=_build_test_app(dup_handle_db)), base_url="http://test"
    ) as client:
        res = await client.post(
            "/api/personas",
            json={"handle": "alice"},
            headers={"Authorization": f"Bearer {token}"},
        )
        assert res.status_code == 409

    # User already owns a persona -> 409
    dup_owner_db = FakeAsyncSession(
        lambda sql, params: FakeResult(SimpleNamespace(id=created_id))
        if "WHERE clerk_user_id =" in sql
        else FakeResult(None)
    )
    async with AsyncClient(
        transport=ASGITransport(app=_build_test_app(dup_owner_db)), base_url="http://test"
    ) as client:
        res = await client.post(
            "/api/personas",
            json={"handle": "alice-2"},
            headers={"Authorization": f"Bearer {token}"},
        )
        assert res.status_code == 409

    # Concurrent IntegrityError -> 409
    def race_handler(sql, params):
        if sql.lstrip().upper().startswith("INSERT"):
            raise IntegrityError("INSERT", params, Exception("duplicate key"))
        return FakeResult(None)

    race_db = FakeAsyncSession(race_handler)
    async with AsyncClient(
        transport=ASGITransport(app=_build_test_app(race_db)), base_url="http://test"
    ) as client:
        res = await client.post(
            "/api/personas",
            json={"handle": "alice-race"},
            headers={"Authorization": f"Bearer {token}"},
        )
        assert res.status_code == 409
        assert race_db.rollbacks == 1


@pytest.mark.asyncio
async def test_get_persona_hides_private_fields():
    persona_id = uuid.uuid4()
    row = SimpleNamespace(
        id=persona_id,
        handle="harshal",
        display_name="Harshal",
        bio="Builder",
        system_prompt="You are Harshal.",
        avatar_glb_url="https://cdn.parame.example/avatars/harshal/v1.glb",
        avatar_provider="custom",
        voice_provider="edge_tts",
        voice_config={"voice": "en-US-ChristopherNeural"},
        traits={"humor": 0.7},
        social_links={"github": "harshal"},
        is_public=True,
        clerk_user_id="user_secret_clerk_id",
        consent_embedding_key="consent/harshal/embedding.npy",
    )
    fake_db = FakeAsyncSession(lambda sql, params: FakeResult(row=row, rows=[row]))
    app = _build_test_app(fake_db)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        res = await client.get("/api/personas/harshal")
        assert res.status_code == 200
        assert (
            res.headers.get("cache-control")
            == "public, s-maxage=60, stale-while-revalidate=300"
        )
        body = res.json()
        assert body["handle"] == "harshal"
        assert "clerk_user_id" not in body
        assert "consent_embedding_key" not in body

        list_res = await client.get("/api/personas")
        assert list_res.status_code == 200
        for item in list_res.json():
            assert "clerk_user_id" not in item
            assert "consent_embedding_key" not in item

    for sql, _ in fake_db.executed:
        assert "clerk_user_id" not in sql
        assert "consent_embedding_key" not in sql


@pytest.mark.asyncio
async def test_voice_upload_requires_auth_owner_and_uses_r2_storage(monkeypatch):
    _mock_jwks_fetch(monkeypatch)
    persona_id = uuid.uuid4()
    fake_storage = MagicMock()
    fake_storage.put_bytes.side_effect = lambda bucket, key, data, content_type: key

    def handler(sql, params):
        if sql.lstrip().upper().startswith("SELECT"):
            if params.get("handle") == "harshal":
                return FakeResult(
                    SimpleNamespace(
                        id=persona_id, handle="harshal", clerk_user_id="user_owner_123"
                    )
                )
            return FakeResult(None)
        return FakeResult(SimpleNamespace(id=persona_id))

    fake_db = FakeAsyncSession(handler)
    app = _build_test_app(fake_db, fake_storage=fake_storage)
    audio_bytes = b"\x00" * 12000
    owner_token = _sign_jwt(sub="user_owner_123")
    other_token = _sign_jwt(sub="user_other_999")

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        # Missing JWT -> 401
        res = await client.post(
            "/api/voice/upload",
            data={"handle": "harshal"},
            files={"audio_file": ("sample.wav", audio_bytes, "audio/wav")},
        )
        assert res.status_code == 401

        # Wrong owner -> 403
        res = await client.post(
            "/api/voice/upload",
            data={"handle": "harshal"},
            files={"audio_file": ("sample.wav", audio_bytes, "audio/wav")},
            headers={"Authorization": f"Bearer {other_token}"},
        )
        assert res.status_code == 403

        # Missing persona -> 404
        res = await client.post(
            "/api/voice/upload",
            data={"handle": "ghost"},
            files={"audio_file": ("sample.wav", audio_bytes, "audio/wav")},
            headers={"Authorization": f"Bearer {owner_token}"},
        )
        assert res.status_code == 404
        fake_storage.put_bytes.assert_not_called()

        # Short sample -> 400
        res = await client.post(
            "/api/voice/upload",
            data={"handle": "harshal"},
            files={"audio_file": ("sample.wav", b"short", "audio/wav")},
            headers={"Authorization": f"Bearer {owner_token}"},
        )
        assert res.status_code == 400
        fake_storage.put_bytes.assert_not_called()

        # Happy path
        res = await client.post(
            "/api/voice/upload",
            data={"handle": "Harshal"},
            files={"audio_file": ("sample.wav", audio_bytes, "audio/wav")},
            headers={"Authorization": f"Bearer {owner_token}"},
        )
        assert res.status_code == 200
        data = res.json()
        assert data["status"] == "success"
        assert data["file_url"].startswith("voice_samples/harshal/")
        assert data["file_url"].endswith(".wav")
        assert data["key"] == data["file_url"]

    fake_storage.put_bytes.assert_called_once()
    call_args = fake_storage.put_bytes.call_args
    assert call_args.args[0] == "private"
    assert call_args.args[1] == data["key"]
    assert call_args.args[2] == audio_bytes
    assert call_args.kwargs["content_type"] == "audio/wav"

    update_sql = next(sql for sql, _ in fake_db.executed if sql.lstrip().upper().startswith("UPDATE"))
    assert "CAST(:file_url AS text)" in update_sql
    assert fake_db.commits == 1

    # Unconfigured R2Storage -> 503
    unconfigured_storage = MagicMock()
    unconfigured_storage.put_bytes.side_effect = RuntimeError("R2 not configured")
    app_503 = _build_test_app(fake_db, fake_storage=unconfigured_storage)
    async with AsyncClient(transport=ASGITransport(app=app_503), base_url="http://test") as client:
        res = await client.post(
            "/api/voice/upload",
            data={"handle": "harshal"},
            files={"audio_file": ("sample.wav", audio_bytes, "audio/wav")},
            headers={"Authorization": f"Bearer {owner_token}"},
        )
        assert res.status_code == 503
