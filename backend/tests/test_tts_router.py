from __future__ import annotations

import base64
import hashlib
import io
import json
import sys
import uuid
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from botocore.exceptions import ClientError
from fastapi import FastAPI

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


class _FakeDB:
    """In-memory AsyncSession double supporting personas, voice_models, usage_ledger, and chat logs."""

    def __init__(
        self,
        *,
        personas: list[dict[str, Any]] | None = None,
        voice_models: list[dict[str, Any]] | None = None,
        spend_cents: float = 0.0,
    ):
        self.personas = list(personas or [])
        self.voice_models = list(voice_models or [])
        self.spend_cents = spend_cents
        self.conversation_logs: list[dict[str, Any]] = []
        self.executed: list[tuple[str, dict[str, Any]]] = []
        self.closed = False
        self.commits = 0
        self.rollbacks = 0

    async def execute(self, statement: Any, params: dict[str, Any] | None = None) -> _FakeResult:
        if self.closed:
            raise RuntimeError("DB session is closed!")
        sql = str(statement)
        bound = dict(params or {})
        self.executed.append((sql, bound))

        if "FROM personas" in sql and "WHERE handle =" in sql:
            handle = bound["handle"]
            require_public = "is_public = true" in sql
            for persona in self.personas:
                if persona["handle"] == handle and (
                    not require_public or persona.get("is_public", True)
                ):
                    return _FakeResult([SimpleNamespace(**persona)])
            return _FakeResult([])

        if "FROM voice_models" in sql:
            pid = bound["persona_id"]
            rows = [
                m
                for m in self.voice_models
                if m["persona_id"] == pid
                and (m.get("status") is None or m.get("status") == "ready")
            ]
            rows.sort(key=lambda m: (m.get("version", 0), m.get("seq", 0)), reverse=True)
            return _FakeResult([SimpleNamespace(**m) for m in rows])

        if "SUM(est_cost_cents)" in sql and "FROM usage_ledger" in sql:
            return _FakeResult([SimpleNamespace(total_cents=self.spend_cents)])

        if "INSERT INTO conversation_logs" in sql:
            row_id = uuid.uuid4()
            self.conversation_logs.append({"id": row_id, **bound})
            return _FakeResult([SimpleNamespace(id=row_id)])

        raise AssertionError(f"Unexpected SQL: {sql}")

    async def commit(self) -> None:
        if self.closed:
            raise RuntimeError("DB session is closed!")
        self.commits += 1

    async def rollback(self) -> None:
        self.rollbacks += 1


class _FakeStorage:
    def __init__(self, initial: dict[tuple[str, str], bytes] | None = None):
        self.objects: dict[tuple[str, str], bytes] = dict(initial or {})
        self.put_calls: list[dict[str, Any]] = []
        self.get_calls: list[tuple[str, str]] = []

    def get_bytes(self, bucket: str, key: str) -> bytes | None:
        self.get_calls.append((bucket, key))
        return self.objects.get((bucket, key))

    def put_bytes(
        self,
        bucket: str,
        key: str,
        data: bytes,
        content_type: str,
        cache_control: str | None = None,
    ) -> str:
        self.put_calls.append(
            {
                "bucket": bucket,
                "key": key,
                "data": data,
                "content_type": content_type,
                "cache_control": cache_control,
            }
        )
        self.objects[(bucket, key)] = data
        return key


def _make_persona(*, is_public: bool = True, active_voice_version: int = 1) -> dict[str, Any]:
    return {
        "id": uuid.uuid4(),
        "handle": "harshal",
        "display_name": "Harshal",
        "bio": "Builder in Toronto.",
        "system_prompt": "You are Harshal's digital twin.",
        "traits": {"humor": 0.6},
        "is_public": is_public,
        "active_voice_version": active_voice_version,
    }


def _make_model(
    persona_id: uuid.UUID,
    *,
    tier: str,
    provider: str,
    version: int = 1,
    ref_id: str | None = None,
    status: str | None = "ready",
    seq: int = 1,
) -> dict[str, Any]:
    return {
        "id": uuid.uuid4(),
        "persona_id": persona_id,
        "tier": tier,
        "provider": provider,
        "version": version,
        "r2_key": f"voice/harshal/{tier}_v{version}.bin",
        "transcript": "hello",
        "ref_id": ref_id,
        "status": status,
        "seq": seq,
    }


def _parse_sse(raw: str) -> list[tuple[str, dict[str, Any]]]:
    events: list[tuple[str, dict[str, Any]]] = []
    for block in raw.split("\n\n"):
        if not block.strip():
            continue
        event_name = "message"
        data_lines: list[str] = []
        for line in block.splitlines():
            if line.startswith("event:"):
                event_name = line.split(":", 1)[1].strip()
            elif line.startswith("data:"):
                data_lines.append(line.split(":", 1)[1].strip())
        if data_lines:
            events.append((event_name, json.loads("\n".join(data_lines))))
    return events


async def test_tier_selection_budget_exhausted_picks_t2_not_t1(monkeypatch):
    from services import tts

    monkeypatch.delenv("VOICE_T1_PROVIDER", raising=False)
    monkeypatch.delenv("FISH_AUDIO_API_KEY", raising=False)
    monkeypatch.setenv("MODAL_BUDGET_CENTS", "1000")

    persona = _make_persona(active_voice_version=1)
    db = _FakeDB(
        personas=[persona],
        voice_models=[
            _make_model(persona["id"], tier="t1_ref", provider="modal_s1mini", version=1),
            _make_model(persona["id"], tier="t2_piper", provider="modal_piper", version=1),
        ],
        spend_cents=910.0,  # > 90% cap
    )

    warm_called = False

    async def _warm() -> bool:
        nonlocal warm_called
        warm_called = True
        return True

    monkeypatch.setattr(tts, "t1_endpoint_warm", _warm)
    tier = await tts.resolve_session_tier(db, SimpleNamespace(**persona))
    assert tier == "t2"
    assert warm_called is False


async def test_tier_selection_no_voice_model_picks_t3(monkeypatch):
    from services import tts

    monkeypatch.delenv("VOICE_T1_PROVIDER", raising=False)
    monkeypatch.delenv("FISH_AUDIO_API_KEY", raising=False)

    persona = _make_persona(active_voice_version=0)
    db = _FakeDB(personas=[persona], voice_models=[])

    tier = await tts.resolve_session_tier(db, SimpleNamespace(**persona))
    assert tier == "t3"


async def test_tier_selection_fish_api_only_when_env_enabled(monkeypatch):
    from services import tts

    persona = _make_persona(active_voice_version=1)
    db = _FakeDB(
        personas=[persona],
        voice_models=[
            _make_model(
                persona["id"],
                tier="t1_ref",
                provider="fish_api",
                version=1,
                ref_id="933563129e564b19a115bedd57b7406a",
            ),
            _make_model(persona["id"], tier="t2_piper", provider="modal_piper", version=1),
        ],
    )
    p_obj = SimpleNamespace(**persona)

    # 1. Default VOICE_T1_PROVIDER (unset) -> never picks fish_api even with key + ref_id
    monkeypatch.delenv("VOICE_T1_PROVIDER", raising=False)
    monkeypatch.setenv("FISH_AUDIO_API_KEY", "test-fish-key")
    assert await tts.resolve_session_tier(db, p_obj) == "t2"

    # 2. VOICE_T1_PROVIDER=modal_s1mini -> still never picks fish_api
    monkeypatch.setenv("VOICE_T1_PROVIDER", "modal_s1mini")
    assert await tts.resolve_session_tier(db, p_obj) == "t2"

    # 3. VOICE_T1_PROVIDER=fish_api WITHOUT API key -> falls back to t2
    monkeypatch.setenv("VOICE_T1_PROVIDER", "fish_api")
    monkeypatch.delenv("FISH_AUDIO_API_KEY", raising=False)
    assert await tts.resolve_session_tier(db, p_obj) == "t2"

    # 4. VOICE_T1_PROVIDER=fish_api WITH key AND ref_id -> picks fish_api
    monkeypatch.setenv("FISH_AUDIO_API_KEY", "test-fish-key")
    assert await tts.resolve_session_tier(db, p_obj) == "fish_api"

    # 5. Even with hint="fish_api", missing env flag must not bypass guard
    monkeypatch.setenv("VOICE_T1_PROVIDER", "modal_s1mini")
    assert await tts.resolve_session_tier(db, p_obj, hint="fish_api") == "t2"

    # 6. Enabled env + key, but persona lacks fish_api ref_id -> falls back to t2
    db_no_ref = _FakeDB(
        personas=[persona],
        voice_models=[
            _make_model(persona["id"], tier="t1_ref", provider="fish_api", version=1, ref_id=""),
            _make_model(persona["id"], tier="t2_piper", provider="modal_piper", version=1),
        ],
    )
    monkeypatch.setenv("VOICE_T1_PROVIDER", "fish_api")
    assert await tts.resolve_session_tier(db_no_ref, p_obj) == "t2"


async def test_tier_selection_t1_warm_vs_cold_and_active_version_pinning(monkeypatch):
    from services import tts

    monkeypatch.delenv("VOICE_T1_PROVIDER", raising=False)
    monkeypatch.setenv("MODAL_BUDGET_CENTS", "2500")

    # active_voice_version=1 must NOT pick version 2 t1_ref
    persona = _make_persona(active_voice_version=1)
    db = _FakeDB(
        personas=[persona],
        voice_models=[
            _make_model(persona["id"], tier="t1_ref", provider="modal_s1mini", version=2),
            _make_model(persona["id"], tier="t2_piper", provider="modal_piper", version=1),
        ],
        spend_cents=10.0,
    )
    warm_checks = 0

    async def _warm_true() -> bool:
        nonlocal warm_checks
        warm_checks += 1
        return True

    async def _warm_false() -> bool:
        return False

    monkeypatch.setattr(tts, "t1_endpoint_warm", _warm_true)
    assert await tts.resolve_session_tier(db, SimpleNamespace(**persona)) == "t2"
    assert warm_checks == 0

    # Now add v1 t1_ref: warm -> t1, cold -> t2
    db.voice_models.append(
        _make_model(persona["id"], tier="t1_ref", provider="modal_s1mini", version=1)
    )
    assert await tts.resolve_session_tier(db, SimpleNamespace(**persona)) == "t1"
    assert warm_checks == 1

    monkeypatch.setattr(tts, "t1_endpoint_warm", _warm_false)
    assert await tts.resolve_session_tier(db, SimpleNamespace(**persona)) == "t2"

    # Explicit hint="t2" honors downgrade even when t1 is warm
    monkeypatch.setattr(tts, "t1_endpoint_warm", _warm_true)
    assert await tts.resolve_session_tier(db, SimpleNamespace(**persona), hint="t2") == "t2"

    # Non-ready models are ignored
    db_building = _FakeDB(
        personas=[persona],
        voice_models=[
            _make_model(
                persona["id"], tier="t1_ref", provider="modal_s1mini", version=1, status="building"
            ),
            _make_model(
                persona["id"], tier="t2_piper", provider="modal_piper", version=1, status="failed"
            ),
        ],
    )
    assert await tts.resolve_session_tier(db_building, SimpleNamespace(**persona)) == "t3"


async def test_r2_cache_hit_skips_provider_call():
    from services.storage import PUBLIC_IMMUTABLE_CACHE_CONTROL
    from services.tts import TTSRouter

    persona = SimpleNamespace(**_make_persona(active_voice_version=3))
    db = _FakeDB(personas=[vars(persona)])
    storage = _FakeStorage()
    provider_calls = 0

    async def _fake_t2(_handle: str, _version: int, _text: str):
        nonlocal provider_calls
        provider_calls += 1
        return b"opus-bytes", "audio/ogg; codecs=opus", [{"t_ms": 0, "dur_ms": 80, "viseme": "aa"}]

    router = TTSRouter(storage=storage, t2_synth_fn=_fake_t2)

    # First call: miss -> calls provider -> writes exact R2 key with immutable Cache-Control
    res1 = await router.synth(db, "Hello   from   ParaMe!", persona, "t2")
    expected_norm = "Hello from ParaMe!"
    expected_hash = hashlib.sha256(expected_norm.encode("utf-8")).hexdigest()
    expected_key = f"tts-cache/harshal/3/t2/{expected_hash}.opus"

    assert provider_calls == 1
    assert res1.cached is False
    assert res1.audio == b"opus-bytes"
    assert res1.media_type == "audio/ogg; codecs=opus"
    assert res1.tier == "t2"
    assert res1.phonemes == [{"t_ms": 0, "dur_ms": 80, "viseme": "aa"}]
    assert len(storage.put_calls) == 1
    assert storage.put_calls[0]["bucket"] == "public"
    assert storage.put_calls[0]["key"] == expected_key
    assert storage.put_calls[0]["content_type"] == "audio/ogg; codecs=opus"
    assert storage.put_calls[0]["cache_control"] == PUBLIC_IMMUTABLE_CACHE_CONTROL

    # Second call with equivalent whitespace: cache hit -> skips provider
    res2 = await router.synth(db, "  Hello\t\nfrom ParaMe!  ", persona, "t2")
    assert provider_calls == 1
    assert res2.cached is True
    assert res2.audio == b"opus-bytes"
    assert res2.media_type == "audio/ogg; codecs=opus"
    assert res2.tier == "t2"
    assert res2.phonemes is None

    # Acronym case sensitivity avoids wrong pronunciation collision ("US" vs "us")
    res3 = await router.synth(db, "US news", persona, "t2")
    res4 = await router.synth(db, "us news", persona, "t2")
    assert res3.cached is False
    assert res4.cached is False
    assert provider_calls == 3


async def test_r2_cache_skipped_for_long_text_and_cache_ok_false():
    from services.tts import TTSRouter

    persona = SimpleNamespace(**_make_persona(active_voice_version=1))
    db = _FakeDB(personas=[vars(persona)])
    storage = _FakeStorage()
    calls = 0

    async def _fake_t3(_text: str, voice: str | None = None):
        nonlocal calls
        calls += 1
        return b"mp3-bytes", "audio/mpeg"

    router = TTSRouter(storage=storage, t3_synth_fn=_fake_t3)

    # 221 chars -> skip cache get and put
    long_text = "a" * 221
    r_long = await router.synth(db, long_text, persona, "t3")
    assert r_long.cached is False
    assert r_long.media_type == "audio/mpeg"
    assert storage.get_calls == []
    assert storage.put_calls == []

    # Exactly 220 chars -> eligible for caching
    exact_220 = "b" * 220
    r_220 = await router.synth(db, exact_220, persona, "t3")
    assert r_220.cached is False
    assert len(storage.put_calls) == 1
    assert storage.put_calls[0]["content_type"] == "audio/mpeg"

    # cache_ok=False -> skips cache get and put
    storage.get_calls.clear()
    storage.put_calls.clear()
    r_nocache = await router.synth(db, exact_220, persona, "t3", cache_ok=False)
    assert r_nocache.cached is False
    assert storage.get_calls == []
    assert storage.put_calls == []
    assert calls == 3


def test_cache_key_rejects_path_traversal():
    from services.tts import build_cache_key

    key = build_cache_key("Harshal", 2, "t1", "Hello world")
    assert key.startswith("tts-cache/harshal/2/t1/")
    assert key.endswith(".opus")

    for bad_handle in ("../evil", "a/b", "a\\b", "has space", "", "a\x00b"):
        with pytest.raises(ValueError):
            build_cache_key(bad_handle, 1, "t1", "hi")

    for bad_version in (-1, True, False, "1", "../1"):
        with pytest.raises(ValueError):
            build_cache_key("harshal", bad_version, "t1", "hi")  # type: ignore[arg-type]

    for bad_tier in ("t4", "../t1", "t1/../../etc", ""):
        with pytest.raises(ValueError):
            build_cache_key("harshal", 1, bad_tier, "hi")


async def test_fish_api_adapter_sends_auth_and_model_headers(monkeypatch):
    from services import fish_api

    monkeypatch.setenv("VOICE_T1_PROVIDER", "fish_api")
    monkeypatch.setenv("FISH_AUDIO_API_KEY", "sk-fish-super-secret")
    monkeypatch.setenv("FISH_AUDIO_MODEL", "s2.1-pro-custom")

    captured: list[httpx.Request] = []

    def _handler(request: httpx.Request) -> httpx.Response:
        captured.append(request)
        return httpx.Response(
            200,
            headers={"content-type": "audio/ogg; codecs=opus"},
            content=b"OggS-fake-fish-audio",
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(_handler)) as client:
        audio = await fish_api.synth_fish_s2(
            "Hello from Fish S2!",
            "933563129e564b19a115bedd57b7406a",
            client=client,
        )

    assert audio == b"OggS-fake-fish-audio"
    assert len(captured) == 1
    req = captured[0]
    assert req.method == "POST"
    assert str(req.url) == "https://api.fish.audio/v1/tts"
    assert req.headers["authorization"] == "Bearer sk-fish-super-secret"
    assert req.headers["model"] == "s2.1-pro-custom"
    body = json.loads(req.content.decode("utf-8"))
    assert body["text"] == "Hello from Fish S2!"
    assert body["reference_id"] == "933563129e564b19a115bedd57b7406a"
    assert body["format"] == "opus"

    # Explicit non-default model argument overrides env default
    async with httpx.AsyncClient(transport=httpx.MockTransport(_handler)) as client:
        await fish_api.synth_fish_s2(
            "Explicit model",
            "933563129e564b19a115bedd57b7406a",
            model="s2.1-pro",
            client=client,
        )
    assert captured[1].headers["model"] == "s2.1-pro"


async def test_fish_api_adapter_disabled_and_redacts_errors(monkeypatch):
    from services import fish_api

    # Disabled unless VOICE_T1_PROVIDER == "fish_api"
    monkeypatch.setenv("VOICE_T1_PROVIDER", "modal_s1mini")
    monkeypatch.setenv("FISH_AUDIO_API_KEY", "sk-fish-secret-999")
    with pytest.raises(fish_api.FishAPIError, match="disabled"):
        await fish_api.synth_fish_s2("hi", "ref-1")

    # Missing API key
    monkeypatch.setenv("VOICE_T1_PROVIDER", "fish_api")
    monkeypatch.delenv("FISH_AUDIO_API_KEY", raising=False)
    with pytest.raises(fish_api.FishAPIError, match="not configured"):
        await fish_api.synth_fish_s2("hi", "ref-1")

    # Upstream 500 must not leak API key or raw body
    monkeypatch.setenv("FISH_AUDIO_API_KEY", "sk-fish-secret-999")

    def _fail_handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, content=b"internal leak sk-fish-secret-999 db-pass")

    async with httpx.AsyncClient(transport=httpx.MockTransport(_fail_handler)) as client:
        with pytest.raises(fish_api.FishAPIError) as exc_info:
            await fish_api.synth_fish_s2("hi", "ref-1", client=client)
    msg = str(exc_info.value)
    assert "sk-fish-secret-999" not in msg
    assert "db-pass" not in msg
    assert "500" in msg


async def test_voice_warm_endpoint_debounce_and_budget_guard(monkeypatch):
    from routers import tts as tts_router_mod
    from services.tts import TTSRouter

    tts_router_mod.reset_warm_debounce()
    monkeypatch.delenv("VOICE_T1_PROVIDER", raising=False)
    monkeypatch.setenv("MODAL_BUDGET_CENTS", "1000")
    monkeypatch.setenv("MODAL_S1MINI_URL", "https://s1mini.example.test")
    monkeypatch.setenv("MODAL_PIPER_URL", "https://piper.example.test")

    persona = _make_persona(is_public=True, active_voice_version=1)
    private_persona = {**_make_persona(is_public=False, active_voice_version=1), "handle": "secret"}
    db = _FakeDB(
        personas=[persona, private_persona],
        voice_models=[
            _make_model(persona["id"], tier="t1_ref", provider="modal_s1mini", version=1),
            _make_model(persona["id"], tier="t2_piper", provider="modal_piper", version=1),
        ],
        spend_cents=100.0,
    )

    warmed: list[str] = []

    async def _trigger_warm(tier: str) -> bool:
        warmed.append(tier)
        return True

    app = FastAPI()
    app.include_router(tts_router_mod.voice_router)

    async def _override_db():
        yield db

    app.dependency_overrides[tts_router_mod.get_db] = _override_db
    app.dependency_overrides[tts_router_mod.get_tts_router] = lambda: TTSRouter(
        warm_trigger_fn=_trigger_warm
    )

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        # Unknown and private personas -> 404
        assert (await client.post("/api/voice/warm", json={"persona_handle": "nobody"})).status_code == 404
        assert (await client.post("/api/voice/warm", json={"persona_handle": "secret"})).status_code == 404
        assert warmed == []

        # First warm triggers t1
        r1 = await client.post("/api/voice/warm", json={"persona_handle": "harshal"})
        assert r1.status_code == 200
        assert r1.json() == {"tier": "t1", "warming": True}
        assert warmed == ["t1"]

        # Immediate repeat is debounced (no second Modal POST)
        r2 = await client.post("/api/voice/warm", json={"persona_handle": "harshal"})
        assert r2.status_code == 200
        assert r2.json() == {"tier": "t1", "warming": False}
        assert warmed == ["t1"]

        # Exhausted budget blocks t1 warm and falls back to t2 Piper
        tts_router_mod.reset_warm_debounce()
        db.spend_cents = 950.0
        r3 = await client.post("/api/voice/warm", json={"persona_handle": "harshal"})
        assert r3.status_code == 200
        assert r3.json() == {"tier": "t2", "warming": True}
        assert warmed == ["t1", "t2"]

        # fish_api enabled -> returns warming=False without hitting Modal
        tts_router_mod.reset_warm_debounce()
        monkeypatch.setenv("VOICE_T1_PROVIDER", "fish_api")
        monkeypatch.setenv("FISH_AUDIO_API_KEY", "sk-fish")
        db.voice_models.append(
            _make_model(
                persona["id"],
                tier="t1_ref",
                provider="fish_api",
                version=1,
                ref_id="ref-abc",
            )
        )
        r4 = await client.post("/api/voice/warm", json={"persona_handle": "harshal"})
        assert r4.status_code == 200
        assert r4.json() == {"tier": "fish_api", "warming": False}
        assert warmed == ["t1", "t2"]


async def test_tts_endpoint_uses_router_and_redacts_errors():
    from routers import tts as tts_router_mod
    from services.tts import TTSError, TTSRouter

    persona = _make_persona(is_public=True, active_voice_version=1)
    db = _FakeDB(
        personas=[persona],
        voice_models=[_make_model(persona["id"], tier="t2_piper", provider="modal_piper", version=1)],
    )
    storage = _FakeStorage()

    async def _t2(_handle: str, _version: int, _text: str):
        return b"opus-ok", "audio/ogg; codecs=opus", None

    async def _t3(_text: str, voice: str | None = None):
        if voice == "boom":
            raise TTSError("SECRET_UPSTREAM_KEY leaked")
        return b"mp3-ok", "audio/mpeg"

    app = FastAPI()
    app.include_router(tts_router_mod.router)

    async def _override_db():
        yield db

    app.dependency_overrides[tts_router_mod.get_db] = _override_db
    app.dependency_overrides[tts_router_mod.get_tts_router] = lambda: TTSRouter(
        storage=storage,
        t2_synth_fn=_t2,
        t3_synth_fn=_t3,
    )

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        assert (await client.post("/api/tts", json={"text": "   "})).status_code == 400

        # Legacy request without persona_handle routes to t3
        r_leg = await client.post("/api/tts", json={"text": "Hi legacy"})
        assert r_leg.status_code == 200
        assert r_leg.content == b"mp3-ok"
        assert r_leg.headers["content-type"].startswith("audio/mpeg")
        assert r_leg.headers["x-tts-tier"] == "t3"

        # Non-t3 tier without persona_handle rejected cleanly
        r_bad = await client.post("/api/tts", json={"text": "Hi", "tier": "t1"})
        assert r_bad.status_code == 400

        # Persona request uses TTSRouter + cache headers
        r_p1 = await client.post("/api/tts", json={"text": "Hello", "persona_handle": "harshal"})
        assert r_p1.status_code == 200
        assert r_p1.content == b"opus-ok"
        assert r_p1.headers["x-tts-tier"] == "t2"
        assert r_p1.headers["x-tts-cached"] == "false"

        r_p2 = await client.post("/api/tts", json={"text": "Hello", "persona_handle": "harshal"})
        assert r_p2.status_code == 200
        assert r_p2.headers["x-tts-cached"] == "true"

        # Error redaction
        r_err = await client.post("/api/tts", json={"text": "Fail", "voice": "boom"})
        assert r_err.status_code == 502
        assert "SECRET_UPSTREAM_KEY" not in r_err.text
        assert r_err.json()["detail"] == "TTS synthesis failed"


async def test_chat_stream_speak_true_resolves_tier_once_and_avoids_closed_db():
    from routers import chat
    from services.brain import TwinBrain
    from services.tts import TTSRouter

    persona = _make_persona(is_public=True, active_voice_version=2)
    db = _FakeDB(
        personas=[persona],
        voice_models=[_make_model(persona["id"], tier="t2_piper", provider="modal_piper", version=2)],
    )
    storage = _FakeStorage()
    synth_calls: list[dict[str, Any]] = []

    class _SpyRouter(TTSRouter):
        def __init__(self) -> None:
            super().__init__(storage=storage, t2_synth_fn=self._synth_t2)
            self.resolve_calls = 0

        async def resolve_session_tier(self, session, p, hint=None, *, voice_models=None):
            self.resolve_calls += 1
            return await super().resolve_session_tier(
                session, p, hint=hint, voice_models=voice_models
            )

        async def synth(self, session, text, p, tier, cache_ok=True, *, voice_models=None):
            # Must not rely on an open DB session inside StreamingResponse!
            assert session is None
            synth_calls.append({"text": text, "tier": tier})
            return await super().synth(
                session, text, p, tier, cache_ok=cache_ok, voice_models=voice_models
            )

        async def _synth_t2(self, handle: str, version: int, text: str):
            assert handle == "harshal"
            assert version == 2
            return f"audio:{text}".encode("utf-8"), "audio/ogg; codecs=opus", [{"t_ms": 0, "dur_ms": 50, "viseme": "sil"}]

    spy = _SpyRouter()

    async def _no_mem(_db, _pid, _q, limit=4):
        return []

    async def _gemini(_sys, _hist, _user):
        yield '<mood name="happy" intensity="0.7" /> '
        yield "First sentence is here! "
        yield "Second sentence comes right after."

    app = FastAPI()
    app.include_router(chat.router)

    async def _override_db():
        yield db

    class _SessionCM:
        async def __aenter__(self):
            return db

        async def __aexit__(self, exc_type, exc, tb):
            return False

    app.dependency_overrides[chat.get_db] = _override_db
    app.dependency_overrides[chat.get_session_factory] = lambda: _SessionCM
    app.dependency_overrides[chat.get_brain] = lambda: TwinBrain(
        search_fn=_no_mem,
        gemini_stream_fn=_gemini,
    )
    app.dependency_overrides[chat.get_tts_router] = lambda: spy

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        resp = await client.post(
            "/api/twin/chat/stream",
            json={
                "persona_handle": "harshal",
                "message": "Say two sentences",
                "channel": "web",
                "session_id": "tts-chat-1",
                "speak": True,
            },
        )

    assert resp.status_code == 200
    events = _parse_sse(resp.text)
    sentences = [payload for name, payload in events if name == "sentence"]
    assert len(sentences) == 2
    assert spy.resolve_calls == 1
    assert [c["tier"] for c in synth_calls] == ["t2", "t2"]
    assert base64.b64decode(sentences[0]["audio_b64"]) == f"audio:{sentences[0]['text']}".encode("utf-8")
    assert sentences[0]["media_type"] == "audio/ogg; codecs=opus"
    assert sentences[0]["tier"] == "t2"
    assert sentences[0]["cached"] is False
    assert sentences[0]["phonemes"] == [{"t_ms": 0, "dur_ms": 50, "viseme": "sil"}]
    assert events[-1][0] == "done"


async def test_synth_does_not_switch_tier_mid_call_on_failure():
    from services.tts import TTSError, TTSRouter

    persona = SimpleNamespace(**_make_persona(active_voice_version=1))
    db = _FakeDB(
        personas=[vars(persona)],
        voice_models=[
            _make_model(persona.id, tier="t1_ref", provider="modal_s1mini", version=1),
            _make_model(persona.id, tier="t2_piper", provider="modal_piper", version=1),
        ],
    )
    t2_called = False

    async def _fail_t1(_handle: str, _version: int, _text: str):
        raise RuntimeError("SECRET_MODAL_TOKEN")

    async def _t2(_handle: str, _version: int, _text: str):
        nonlocal t2_called
        t2_called = True
        return b"should-not-switch", "audio/ogg; codecs=opus", None

    router = TTSRouter(storage=_FakeStorage(), t1_synth_fn=_fail_t1, t2_synth_fn=_t2)
    with pytest.raises(TTSError) as exc_info:
        await router.synth(db, "Stay on t1", persona, "t1", cache_ok=False)

    assert t2_called is False
    assert "SECRET_MODAL_TOKEN" not in str(exc_info.value)


async def test_t1_endpoint_warm_respects_url_timeout_and_secret(monkeypatch):
    from services import tts

    monkeypatch.delenv("MODAL_S1MINI_URL", raising=False)
    assert await tts.t1_endpoint_warm() is False

    monkeypatch.setenv("MODAL_S1MINI_URL", "https://s1mini.example.test/")
    monkeypatch.setenv("INTERNAL_API_SECRET", "internal-tok")
    seen: list[httpx.Request] = []

    def _ok(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"ok": True})

    async with httpx.AsyncClient(transport=httpx.MockTransport(_ok)) as client:
        assert await tts.t1_endpoint_warm(client=client) is True
    assert str(seen[0].url) == "https://s1mini.example.test/health"
    assert seen[0].headers["x-internal-secret"] == "internal-tok"

    def _timeout(_request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timed out")

    async with httpx.AsyncClient(transport=httpx.MockTransport(_timeout)) as client:
        assert await tts.t1_endpoint_warm(client=client) is False


def test_storage_get_bytes_returns_none_on_404_and_closes_body():
    from services.storage import R2Storage

    closed = False

    class _FakeBody:
        def read(self) -> bytes:
            return b"cached-opus"

        def close(self) -> None:
            nonlocal closed
            closed = True

    class _FakeClient:
        def __init__(self) -> None:
            self.mode = "ok"

        def get_object(self, Bucket: str, Key: str):
            if self.mode == "ok":
                assert Bucket == "parame-public"
                assert Key == "tts-cache/harshal/1/t1/abc.opus"
                return {"Body": _FakeBody()}
            if self.mode == "404":
                raise ClientError(
                    {"Error": {"Code": "NoSuchKey"}, "ResponseMetadata": {"HTTPStatusCode": 404}},
                    "GetObject",
                )
            raise ClientError(
                {"Error": {"Code": "InternalError"}, "ResponseMetadata": {"HTTPStatusCode": 500}},
                "GetObject",
            )

    client = _FakeClient()
    storage = R2Storage(client=client)

    assert storage.get_bytes("public", "tts-cache/harshal/1/t1/abc.opus") == b"cached-opus"
    assert closed is True

    client.mode = "404"
    assert storage.get_bytes("public", "tts-cache/harshal/1/t1/missing.opus") is None

    client.mode = "500"
    with pytest.raises(ClientError):
        storage.get_bytes("public", "tts-cache/harshal/1/t1/err.opus")

    with pytest.raises(ValueError):
        storage.get_bytes("public", "../secret")


def test_main_registers_voice_router():
    main_source = (BACKEND_DIR / "main.py").read_text()
    assert "tts.voice_router" in main_source


async def test_chat_stream_speak_true_degrades_gracefully_on_tts_error():
    from routers import chat
    from services.brain import TwinBrain
    from services.tts import TTSError, TTSRouter

    persona = _make_persona(is_public=True, active_voice_version=1)
    db = _FakeDB(personas=[persona], voice_models=[])

    async def _fail_t3(_text: str, _voice: str | None = None):
        raise TTSError("UPSTREAM_SECRET_TOKEN")

    async def _no_mem(_db, _pid, _q, limit=4):
        return []

    async def _gemini(_sys, _hist, _user):
        yield '<mood name="neutral" intensity="0.5" /> '
        yield "Still delivers text safely."

    app = FastAPI()
    app.include_router(chat.router)

    async def _override_db():
        yield db

    class _SessionCM:
        async def __aenter__(self):
            return db

        async def __aexit__(self, exc_type, exc, tb):
            return False

    app.dependency_overrides[chat.get_db] = _override_db
    app.dependency_overrides[chat.get_session_factory] = lambda: _SessionCM
    app.dependency_overrides[chat.get_brain] = lambda: TwinBrain(
        search_fn=_no_mem,
        gemini_stream_fn=_gemini,
    )
    app.dependency_overrides[chat.get_tts_router] = lambda: TTSRouter(
        storage=_FakeStorage(),
        t3_synth_fn=_fail_t3,
    )

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        resp = await client.post(
            "/api/twin/chat/stream",
            json={
                "persona_handle": "harshal",
                "message": "Hello",
                "channel": "web",
                "session_id": "tts-fail-chat",
                "speak": True,
            },
        )

    assert resp.status_code == 200
    assert "UPSTREAM_SECRET_TOKEN" not in resp.text
    events = _parse_sse(resp.text)
    sentences = [payload for name, payload in events if name == "sentence"]
    assert len(sentences) == 1
    assert sentences[0]["text"] == "Still delivers text safely."
    assert "audio_b64" not in sentences[0]
    assert events[-1][0] == "done"


async def test_r2_cache_io_runs_off_event_loop_thread():
    import threading

    from services.tts import TTSRouter, reset_ram_tts_cache

    reset_ram_tts_cache()
    loop_thread_id = threading.get_ident()
    get_thread_ids: list[int] = []
    put_thread_ids: list[int] = []

    class _ThreadRecordingStorage:
        def __init__(self) -> None:
            self.objects: dict[tuple[str, str], bytes] = {}

        def get_bytes(self, bucket: str, key: str) -> bytes | None:
            get_thread_ids.append(threading.get_ident())
            return self.objects.get((bucket, key))

        def put_bytes(
            self,
            bucket: str,
            key: str,
            data: bytes,
            content_type: str,
            cache_control: str | None = None,
        ) -> str:
            put_thread_ids.append(threading.get_ident())
            self.objects[(bucket, key)] = data
            return key

    persona = SimpleNamespace(**_make_persona(active_voice_version=1))
    db = _FakeDB(personas=[vars(persona)])

    async def _fake_t3(_text: str, _voice: str | None = None):
        return b"mp3-bytes", "audio/mpeg"

    router = TTSRouter(storage=_ThreadRecordingStorage(), t3_synth_fn=_fake_t3)
    res_miss = await router.synth(db, "Offload check", persona, "t3")
    reset_ram_tts_cache()
    res_hit = await router.synth(db, "Offload check", persona, "t3")

    assert res_miss.cached is False
    assert res_hit.cached is True
    assert len(get_thread_ids) == 2
    assert len(put_thread_ids) == 1
    assert all(tid != loop_thread_id for tid in get_thread_ids)
    assert all(tid != loop_thread_id for tid in put_thread_ids)


async def test_ram_lru_cache_and_long_text_chunking():
    from services.tts import TTSRouter, _split_long_tts_text, reset_ram_tts_cache

    reset_ram_tts_cache()
    persona = SimpleNamespace(**_make_persona(active_voice_version=1))
    db = _FakeDB(personas=[vars(persona)])
    calls = 0

    async def _fake_t3(_text: str, _voice: str | None = None):
        nonlocal calls
        calls += 1
        return b"mp3-ram", "audio/mpeg"

    router = TTSRouter(storage=_FakeStorage(), t3_synth_fn=_fake_t3)
    r1 = await router.synth(db, "Hey there, good to see you!", persona, "t3")
    r2 = await router.synth(db, "Hey there, good to see you!", persona, "t3")
    assert r1.cached is False and r2.cached is True
    assert calls == 1

    long_text = ("This is a long spoken explanation sentence. " * 60).strip()
    parts = _split_long_tts_text(long_text, max_len=2000)
    assert len(parts) >= 2
    assert all(len(p) <= 2000 for p in parts)


async def test_tts_stream_endpoint_returns_streaming_headers():
    from routers import tts as tts_router_mod
    from services.tts import TTSRouter, reset_ram_tts_cache

    reset_ram_tts_cache()

    async def _fake_t3(text: str, _voice: str | None = None):
        return f"audio:{text}".encode("utf-8"), "audio/mpeg"

    app = FastAPI()
    app.include_router(tts_router_mod.router)
    app.dependency_overrides[tts_router_mod.get_tts_router] = lambda: TTSRouter(
        storage=_FakeStorage(),
        t3_synth_fn=_fake_t3,
    )
    app.dependency_overrides[tts_router_mod.get_db] = lambda: _FakeDB()

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        resp = await client.post("/api/tts/stream", json={"text": "Stream me!"})
    assert resp.status_code == 200
    assert resp.headers["x-tts-tier"] == "t3"
    assert resp.headers["x-accel-buffering"] == "no"
    assert resp.content == b"audio:Stream me!"


async def test_t3_cache_does_not_collide_across_different_voices():
    from services.tts import DEFAULT_EDGE_VOICE, TTSRouter

    persona = SimpleNamespace(**_make_persona(active_voice_version=1))
    db = _FakeDB(personas=[vars(persona)])
    storage = _FakeStorage()

    async def _voice_tagged_t3(text: str, voice: str | None = None):
        resolved = (voice or DEFAULT_EDGE_VOICE).strip() or DEFAULT_EDGE_VOICE
        return f"{resolved}:{text}".encode("utf-8"), "audio/mpeg"

    router = TTSRouter(storage=storage, t3_synth_fn=_voice_tagged_t3)

    # Populate cache with the default voice.
    res_default_1 = await router.synth(db, "Same text", persona, "t3", voice=DEFAULT_EDGE_VOICE)
    assert res_default_1.cached is False
    assert res_default_1.audio == f"{DEFAULT_EDGE_VOICE}:Same text".encode("utf-8")

    # Different voice for the same persona + text must NOT receive the default voice's cached audio.
    res_alt = await router.synth(db, "Same text", persona, "t3", voice="en-GB-SoniaNeural")
    assert res_alt.cached is False
    assert res_alt.audio == b"en-GB-SoniaNeural:Same text"

    # Second distinct non-default voice must also NOT collide with either previous voice.
    res_alt_2 = await router.synth(db, "Same text", persona, "t3", voice="en-US-AriaNeural")
    assert res_alt_2.cached is False
    assert res_alt_2.audio == b"en-US-AriaNeural:Same text"

    # Default voice still hits cache cleanly.
    res_default_2 = await router.synth(db, "Same text", persona, "t3", voice=None)
    assert res_default_2.cached is True
    assert res_default_2.audio == f"{DEFAULT_EDGE_VOICE}:Same text".encode("utf-8")


async def test_t1_provider_routing_and_warm_respect_qwen3tts(monkeypatch):
    from services import tts

    monkeypatch.setenv("VOICE_T1_PROVIDER", "qwen3tts")
    monkeypatch.setenv("MODAL_S1MINI_URL", "https://s1mini.example.test")
    monkeypatch.setenv("MODAL_QWEN3TTS_URL", "https://qwen3.example.test")
    monkeypatch.setenv("INTERNAL_API_SECRET", "internal-tok")
    assert tts._active_t1_env_var() == "MODAL_QWEN3TTS_URL"

    seen_urls: list[str] = []

    class _FakeClient:
        def __init__(self, **_kwargs: Any):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args: Any):
            return None

        async def post(self, url: str, **_kwargs: Any):
            seen_urls.append(url)
            return httpx.Response(200, json={"ready": True})

    monkeypatch.setattr(tts.httpx, "AsyncClient", _FakeClient)
    assert await tts._default_trigger_warm("t1") is True
    assert seen_urls == ["https://qwen3.example.test/warm"]

    monkeypatch.setenv("VOICE_T2_PROVIDER", "kokoro")
    monkeypatch.setenv("MODAL_KOKORO_URL", "https://kokoro.example.test")
    assert await tts._default_trigger_warm("t2") is True
    assert seen_urls[-1] == "https://kokoro.example.test/warm"

