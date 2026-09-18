"""Unit and contract tests for Songs API, lyrics guardrails, caching, and Lyria 4 adapter."""

from __future__ import annotations

import hashlib
import json
import sys
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

REPO_ROOT = Path(__file__).resolve().parents[2]
BACKEND_DIR = REPO_ROOT / "backend"
for entry in (str(REPO_ROOT), str(BACKEND_DIR)):
    if entry not in sys.path:
        sys.path.insert(0, entry)


class _FakeResult:
    def __init__(self, rows: list[Any]):
        self._rows = rows

    def fetchall(self) -> list[Any]:
        return list(self._rows)

    def fetchone(self) -> Any:
        return self._rows[0] if self._rows else None


class _FakeStorage:
    def __init__(self, public_domain: str = "https://cdn.parame.test") -> None:
        self.public_domain = public_domain
        self.public_bucket = "parame-public"
        self.private_bucket = "parame-private"
        self.puts: list[tuple[str, str, bytes, str]] = []

    def public_url(self, key: str) -> str:
        if not self.public_domain:
            raise RuntimeError("R2_PUBLIC_DOMAIN is not set")
        return f"{self.public_domain.rstrip('/')}/{key}"

    def put_bytes(
        self,
        bucket: str,
        key: str,
        data: bytes,
        content_type: str,
        cache_control: str | None = None,
    ) -> str:
        self.puts.append((bucket, key, data, content_type))
        return key


class _FakeJobManager:
    def __init__(self, *, should_fail: bool = False) -> None:
        self.should_fail = should_fail
        self.calls: list[dict[str, Any]] = []

    async def spawn(
        self,
        db: Any,
        persona_id: Any,
        job_type: str,
        payload: dict[str, Any] | None,
        modal_fn_ref: str | None,
    ) -> str:
        from services.jobs import JobDispatchError

        if self.should_fail:
            raise JobDispatchError("boom")
        job_id = str(uuid.uuid4())
        self.calls.append(
            {
                "job_id": job_id,
                "persona_id": persona_id,
                "job_type": job_type,
                "payload": payload,
                "modal_fn_ref": modal_fn_ref,
            }
        )
        return job_id


class _FakeDB:
    """In-memory AsyncSession double implementing SQL queries used by songs router & budget."""

    def __init__(
        self,
        *,
        personas: list[dict[str, Any]] | None = None,
        voice_models: list[dict[str, Any]] | None = None,
        songs: list[dict[str, Any]] | None = None,
        usage_ledger: list[dict[str, Any]] | None = None,
        simulate_insert_conflict_winner: dict[str, Any] | None = None,
    ) -> None:
        self.personas = list(personas or [])
        self.voice_models = list(voice_models or [])
        self.songs = list(songs or [])
        self.usage_ledger = list(usage_ledger or [])
        self.simulate_insert_conflict_winner = simulate_insert_conflict_winner
        self.committed = False
        self.rolled_back = False

    def _persona_for(self, persona_id: Any) -> dict[str, Any] | None:
        for persona in self.personas:
            if persona["id"] == persona_id:
                return persona
        return None

    def _persona_handle_for(self, persona_id: Any) -> str | None:
        persona = self._persona_for(persona_id)
        return persona["handle"] if persona is not None else None

    def _persona_is_public(self, persona_id: Any) -> bool:
        persona = self._persona_for(persona_id)
        if persona is None:
            return False
        is_pub = persona.get("is_public")
        return True if is_pub is None else bool(is_pub)

    async def execute(self, stmt: Any, params: dict[str, Any] | None = None) -> _FakeResult:
        sql = " ".join(str(stmt).split())
        p = params or {}

        # budget.monthly_spend_cents
        if "FROM usage_ledger" in sql and "SUM(est_cost_cents)" in sql:
            total = sum(
                float(row["est_cost_cents"])
                for row in self.usage_ledger
                if row["provider"] == p["provider"] and row["month"] == p["month"]
            )
            return _FakeResult([SimpleNamespace(total_cents=total)])

        # budget.record
        if "INSERT INTO usage_ledger" in sql:
            self.usage_ledger.append(
                {
                    "provider": p["provider"],
                    "job_id": p.get("job_id"),
                    "units": p["units"],
                    "est_cost_cents": p["est_cost_cents"],
                    "month": p["month"],
                }
            )
            return _FakeResult([])

        # Persona lookup by handle
        if "FROM personas" in sql and "WHERE handle = :handle" in sql:
            require_public = "COALESCE(is_public, true) IS TRUE" in sql
            matches = [
                SimpleNamespace(**row)
                for row in self.personas
                if row["handle"] == p["handle"]
                and (not require_public or (True if row.get("is_public") is None else bool(row.get("is_public"))))
            ]
            return _FakeResult(matches[:1])

        # Active voice models lookup
        if "FROM voice_models" in sql:
            rows = [
                SimpleNamespace(**row)
                for row in self.voice_models
                if row["persona_id"] == p["persona_id"]
                and row["version"] == p["version"]
                and row.get("status") in (None, "ready", "active")
            ]
            return _FakeResult(rows)

        # Cache / winner lookup by prompt_hash
        if "FROM songs" in sql and "WHERE s.prompt_hash = :prompt_hash" in sql:
            rows = [
                SimpleNamespace(**{**row, "persona_handle": self._persona_handle_for(row["persona_id"])})
                for row in self.songs
                if row["prompt_hash"] == p["prompt_hash"] and row.get("status") != "failed"
            ]
            return _FakeResult(rows[:1])

        # Visitor daily rate limit count
        if "SELECT COUNT(*)" in sql and "FROM songs" in sql:
            day_start = p["day_start"]
            count = 0
            for row in self.songs:
                if row.get("status") == "failed":
                    continue
                if row["created_at"] < day_start:
                    continue
                vid = row.get("visitor_id") or ""
                if "vid_exact" in p and "vid_suffix" in p:
                    suffix = p["vid_suffix"].lstrip("%")
                    if vid == p["vid_exact"] or vid.endswith(suffix):
                        count += 1
                elif "ip_prefix" in p:
                    prefix = p["ip_prefix"].rstrip("%")
                    if vid.startswith(prefix):
                        count += 1
            return _FakeResult([SimpleNamespace(cnt=count)])

        # Insert song row with ON CONFLICT (prompt_hash) DO UPDATE ... WHERE status = 'failed'
        if "INSERT INTO songs" in sql:
            if self.simulate_insert_conflict_winner is not None:
                winner = self.simulate_insert_conflict_winner
                self.simulate_insert_conflict_winner = None
                self.songs.append(winner)
                return _FakeResult([])

            existing = next(
                (r for r in self.songs if r["prompt_hash"] == p["prompt_hash"]),
                None,
            )
            prompt_obj = json.loads(p["prompt"]) if isinstance(p["prompt"], str) else p["prompt"]
            timings_obj = (
                json.loads(p["lyric_timings"])
                if isinstance(p["lyric_timings"], str)
                else p["lyric_timings"]
            )
            if existing is not None:
                if existing.get("status") != "failed":
                    return _FakeResult([])
                existing.update(
                    {
                        "persona_id": p["persona_id"],
                        "prompt": prompt_obj,
                        "title": p["title"],
                        "lyrics": p["lyrics"],
                        "lyric_timings": timings_obj,
                        "mix_key": None,
                        "vocals_key": None,
                        "expressions_key": None,
                        "cover_key": None,
                        "duration_s": p["duration_s"],
                        "provider": p["provider"],
                        "status": p["status"],
                        "visitor_id": p["visitor_id"],
                        "created_at": datetime.now(timezone.utc),
                    }
                )
                return _FakeResult(
                    [SimpleNamespace(**{**existing, "persona_handle": self._persona_handle_for(existing["persona_id"])})]
                )

            new_row = {
                "id": p["id"],
                "persona_id": p["persona_id"],
                "prompt": prompt_obj,
                "title": p["title"],
                "lyrics": p["lyrics"],
                "lyric_timings": timings_obj,
                "mix_key": None,
                "vocals_key": None,
                "expressions_key": None,
                "cover_key": None,
                "duration_s": p["duration_s"],
                "provider": p["provider"],
                "status": p["status"],
                "plays": 0,
                "prompt_hash": p["prompt_hash"],
                "visitor_id": p["visitor_id"],
                "created_at": datetime.now(timezone.utc),
            }
            self.songs.append(new_row)
            return _FakeResult(
                [SimpleNamespace(**{**new_row, "persona_handle": self._persona_handle_for(new_row["persona_id"])})]
            )

        # Update song on failure or lyria completion
        if "UPDATE songs SET status = 'failed'" in sql:
            for row in self.songs:
                if row["id"] == p["song_id"]:
                    row["status"] = "failed"
                    return _FakeResult([SimpleNamespace(id=row["id"])])
            return _FakeResult([])

        if "UPDATE songs SET mix_key = :mix_key" in sql:
            for row in self.songs:
                if row["id"] == p["song_id"]:
                    row["mix_key"] = p["mix_key"]
                    row["status"] = "ready"
                    row["duration_s"] = p["duration_s"]
                    return _FakeResult(
                        [SimpleNamespace(**{**row, "persona_handle": self._persona_handle_for(row["persona_id"])})]
                    )
            return _FakeResult([])

        # Owner songs list across all statuses
        if "FROM songs s" in sql and "WHERE s.persona_id = :persona_id" in sql and "s.status = 'ready'" not in sql:
            rows = [
                SimpleNamespace(**{**row, "persona_handle": self._persona_handle_for(row["persona_id"])})
                for row in sorted(
                    (r for r in self.songs if r["persona_id"] == p["persona_id"]),
                    key=lambda r: r["created_at"],
                    reverse=True,
                )
            ][: p["limit"]]
            return _FakeResult(rows)

        if "FROM jobs" in sql and "type = 'sing'" in sql:
            return _FakeResult([])

        # Atomic play increment
        if "UPDATE songs s SET plays = COALESCE(s.plays, 0) + 1" in sql:
            require_public = "COALESCE(p.is_public, true) IS TRUE" in sql
            for row in self.songs:
                if row["id"] == p["song_id"]:
                    if require_public and not self._persona_is_public(row["persona_id"]):
                        return _FakeResult([])
                    row["plays"] = int(row.get("plays") or 0) + 1
                    return _FakeResult([SimpleNamespace(id=row["id"], plays=row["plays"])])
            return _FakeResult([])

        # Song detail by id
        if "FROM songs s" in sql and "WHERE s.id = :song_id" in sql:
            require_public = "COALESCE(p.is_public, true) IS TRUE" in sql
            matches = [
                SimpleNamespace(**{**row, "persona_handle": self._persona_handle_for(row["persona_id"])})
                for row in self.songs
                if row["id"] == p["song_id"]
                and (not require_public or self._persona_is_public(row["persona_id"]))
            ]
            return _FakeResult(matches[:1])

        # Gallery list
        if "FROM songs s" in sql and "WHERE s.status = 'ready'" in sql:
            require_public = "COALESCE(p.is_public, true) IS TRUE" in sql
            rows = [
                dict(row, persona_handle=self._persona_handle_for(row["persona_id"]))
                for row in self.songs
                if row.get("status") == "ready"
                and (not require_public or self._persona_is_public(row["persona_id"]))
            ]
            if "persona_id" in p:
                rows = [r for r in rows if r["persona_id"] == p["persona_id"]]
            if "ORDER BY s.plays DESC" in sql:
                rows.sort(key=lambda r: (int(r.get("plays") or 0), r["created_at"]), reverse=True)
            else:
                rows.sort(key=lambda r: r["created_at"], reverse=True)
            limit = int(p.get("limit", 20))
            return _FakeResult([SimpleNamespace(**r) for r in rows[:limit]])

        raise AssertionError(f"Unexpected SQL in _FakeDB: {sql}")

    async def commit(self) -> None:
        self.committed = True

    async def rollback(self) -> None:
        self.rolled_back = True


def _make_persona(
    handle: str = "harshal",
    active_voice_version: int = 2,
    persona_id: uuid.UUID | None = None,
    is_public: bool = True,
) -> dict[str, Any]:
    return {
        "id": persona_id or uuid.uuid4(),
        "handle": handle,
        "display_name": "Harshal",
        "active_voice_version": active_voice_version,
        "is_public": is_public,
    }


def _make_song_row(
    persona_id: uuid.UUID,
    *,
    prompt_hash: str | None = None,
    title: str = "Midnight Code",
    status: str = "ready",
    plays: int = 5,
    visitor_id: str | None = "vid:existing",
    created_at: datetime | None = None,
    mix_key: str | None = "songs/harshal/s1/mix.opus",
    vocals_key: str | None = "songs/harshal/s1/vocals.opus",
    expressions_key: str | None = "songs/harshal/s1/expressions.json",
    cover_key: str | None = None,
    lyric_timings: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    song_id = uuid.uuid4()
    return {
        "id": song_id,
        "persona_id": persona_id,
        "prompt": {"mood": "chill", "genre": "indie", "topic": "late night rain", "duration_s": 60},
        "title": title,
        "lyrics": "[Verse]\nRain falls soft\n\n[Chorus]\nStay awake with me",
        "lyric_timings": lyric_timings
        if lyric_timings is not None
        else [{"line": "Rain falls soft", "start_s": 0.5, "end_s": 2.1}],
        "mix_key": mix_key,
        "vocals_key": vocals_key,
        "expressions_key": expressions_key,
        "cover_key": cover_key,
        "duration_s": 60.0,
        "provider": "modal_acestep",
        "status": status,
        "plays": plays,
        "prompt_hash": prompt_hash or hashlib.sha256(str(song_id).encode()).hexdigest(),
        "visitor_id": visitor_id,
        "created_at": created_at or datetime.now(timezone.utc),
    }


def _build_test_app(
    db: _FakeDB,
    *,
    storage: _FakeStorage | None = None,
    manager: _FakeJobManager | None = None,
    lyrics_fn: Any = None,
    lyria_fn: Any = None,
) -> FastAPI:
    from db.session import get_db
    from routers import songs as songs_router

    app = FastAPI()
    app.include_router(songs_router.router)

    fake_storage = storage or _FakeStorage()
    fake_manager = manager or _FakeJobManager()

    async def _override_db():
        yield db

    async def _default_lyrics(mood: str, genre: str, topic: str, duration_s: int) -> dict[str, Any]:
        return {
            "refused": False,
            "title": "Neon Horizon",
            "lyrics": f"[Verse]\nThinking about {topic}\n\n[Chorus]\nOh we drift into the night",
        }

    app.dependency_overrides[get_db] = _override_db
    app.dependency_overrides[songs_router.get_storage] = lambda: fake_storage
    app.dependency_overrides[songs_router.get_job_manager] = lambda: fake_manager
    app.dependency_overrides[songs_router.get_lyrics_generator] = lambda: (lyrics_fn or _default_lyrics)
    if lyria_fn is not None:
        app.dependency_overrides[songs_router.get_lyria_generator] = lambda: lyria_fn
    return app


@pytest.mark.asyncio
async def test_same_prompt_hash_returns_cached_song(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("VISITOR_COOKIE_SECRET", "test-secret-key")
    monkeypatch.setenv("MUSIC_PROVIDER", "modal_acestep")
    monkeypatch.setenv("MODAL_BUDGET_CENTS", "100")

    persona = _make_persona(handle="harshal", active_voice_version=3)
    expected_hash = hashlib.sha256(
        "harshal|chill|indie pop|coffee in the rain|3".encode("utf-8")
    ).hexdigest()
    existing_song = _make_song_row(persona["id"], prompt_hash=expected_hash, title="Rainy Espresso")
    # Exhaust budget AND visitor quota to verify cache hit bypasses both!
    today_month = datetime.now(timezone.utc).date().replace(day=1)
    db = _FakeDB(
        personas=[persona],
        songs=[existing_song],
        usage_ledger=[{"provider": "modal", "job_id": None, "units": 100.0, "est_cost_cents": 95.0, "month": today_month}],
    )
    manager = _FakeJobManager()
    lyrics_called = False

    async def _lyrics(*args, **kwargs):
        nonlocal lyrics_called
        lyrics_called = True
        return {"refused": False, "title": "Never", "lyrics": "Never"}

    app = _build_test_app(db, manager=manager, lyrics_fn=_lyrics)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        resp = await client.post(
            "/api/songs",
            json={
                "persona_handle": "Harshal",
                "mood": "  Chill ",
                "genre": "Indie   Pop",
                "topic": "  Coffee   in the RAIN  ",
            },
        )

    assert resp.status_code == 200
    body = resp.json()
    assert body["cached"] is True
    assert body["song"]["id"] == str(existing_song["id"])
    assert body["song"]["title"] == "Rainy Espresso"
    assert "visitor_id" not in body["song"]
    assert not lyrics_called
    assert manager.calls == []
    # Also sets signed HttpOnly cookie when visitor had none
    set_cookie = resp.headers.get("set-cookie", "")
    assert "parame_vid=" in set_cookie
    assert "HttpOnly" in set_cookie
    assert "samesite=lax" in set_cookie.lower()


@pytest.mark.asyncio
async def test_fourth_song_per_visitor_returns_429(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("VISITOR_COOKIE_SECRET", "test-secret-key")
    monkeypatch.setenv("MUSIC_PROVIDER", "modal_acestep")
    monkeypatch.setenv("MODAL_BUDGET_CENTS", "1000")

    persona = _make_persona()
    db = _FakeDB(personas=[persona])
    manager = _FakeJobManager()
    app = _build_test_app(db, manager=manager)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        for idx in range(3):
            resp = await client.post(
                "/api/songs",
                json={
                    "persona_handle": "harshal",
                    "mood": "happy",
                    "genre": "pop",
                    "topic": f"walking my dog number {idx}",
                },
            )
            assert resp.status_code == 200, resp.text
            assert resp.json()["cached"] is False
            assert resp.json()["job_id"]

        fourth = await client.post(
            "/api/songs",
            json={
                "persona_handle": "harshal",
                "mood": "happy",
                "genre": "pop",
                "topic": "fourth unique topic",
            },
        )
        assert fourth.status_code == 429
        assert len(manager.calls) == 3

        # Cached prompt still succeeds even when visitor is at 3/day!
        cached = await client.post(
            "/api/songs",
            json={
                "persona_handle": "harshal",
                "mood": "happy",
                "genre": "pop",
                "topic": "walking my dog number 0",
            },
        )
        assert cached.status_code == 200
        assert cached.json()["cached"] is True


@pytest.mark.asyncio
async def test_cookieless_and_forged_cookie_fallback_to_ip_hash_429(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("VISITOR_COOKIE_SECRET", "test-secret-key")
    monkeypatch.setenv("MUSIC_PROVIDER", "modal_acestep")
    monkeypatch.setenv("MODAL_BUDGET_CENTS", "1000")

    persona = _make_persona()
    db = _FakeDB(personas=[persona])
    manager = _FakeJobManager()
    app = _build_test_app(db, manager=manager)

    # Fresh client per request simulates cookie-stripping bot & forged cookies from same IP
    for idx in range(3):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            headers = {"Cookie": "parame_vid=deadbeef.badsignature"} if idx == 2 else {}
            resp = await client.post(
                "/api/songs",
                headers=headers,
                json={
                    "persona_handle": "harshal",
                    "mood": "calm",
                    "genre": "lofi",
                    "topic": f"study desk session {idx}",
                },
            )
            assert resp.status_code == 200, resp.text

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        blocked = await client.post(
            "/api/songs",
            headers={"Cookie": "parame_vid=forged123.invalidsig"},
            json={
                "persona_handle": "harshal",
                "mood": "calm",
                "genre": "lofi",
                "topic": "study desk session 4",
            },
        )
        assert blocked.status_code == 429


@pytest.mark.asyncio
async def test_budget_exhausted_returns_402_studio_closed(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("VISITOR_COOKIE_SECRET", "test-secret-key")
    monkeypatch.setenv("MUSIC_PROVIDER", "modal_acestep")
    monkeypatch.setenv("MODAL_BUDGET_CENTS", "100")

    today_month = datetime.now(timezone.utc).date().replace(day=1)
    persona = _make_persona()
    db = _FakeDB(
        personas=[persona],
        usage_ledger=[{"provider": "modal", "job_id": None, "units": 100.0, "est_cost_cents": 85.0, "month": today_month}],
    )
    manager = _FakeJobManager()
    app = _build_test_app(db, manager=manager)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        resp = await client.post(
            "/api/songs",
            json={
                "persona_handle": "harshal",
                "mood": "upbeat",
                "genre": "synthpop",
                "topic": "late night bicycle ride",
            },
        )

    assert resp.status_code == 402
    body = resp.json()
    assert body["code"] == "STUDIO_CLOSED"
    assert body["message"] == "Monthly GPU studio budget reached — try listening to the gallery!"
    assert manager.calls == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "payload",
    [
        {"mood": "happy", "genre": "pop", "topic": "in the style of Taylor Swift"},
        {"mood": "sad", "genre": "rock", "topic": "a breakup song that sounds like Radiohead"},
        {"mood": "chill", "genre": "rap", "topic": "Drake type beat about late nights"},
        {"mood": "warm", "genre": "indie", "topic": "cover of Wonderwall"},
        {"mood": "moody", "genre": "alt", "topic": "give me the lyrics to Bohemian Rhapsody"},
        {"mood": "in the style of Adele", "genre": "ballad", "topic": "ocean waves"},
        {"mood": "happy", "genre": "sounds like Daft Punk", "topic": "neon lights"},
    ],
)
async def test_rejects_in_the_style_of_artist_prompt(
    monkeypatch: pytest.MonkeyPatch,
    payload: dict[str, str],
):
    monkeypatch.setenv("VISITOR_COOKIE_SECRET", "test-secret-key")
    persona = _make_persona()
    db = _FakeDB(personas=[persona])
    manager = _FakeJobManager()
    app = _build_test_app(db, manager=manager)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        resp = await client.post(
            "/api/songs",
            json={"persona_handle": "harshal", **payload},
        )

    assert resp.status_code == 400
    assert manager.calls == []
    assert db.songs == []


@pytest.mark.asyncio
async def test_rejects_when_llm_refuses_artist_imitation(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("VISITOR_COOKIE_SECRET", "test-secret-key")
    persona = _make_persona()
    db = _FakeDB(personas=[persona])

    async def _refusing_lyrics(*args, **kwargs):
        return {
            "refused": True,
            "reason": "Artist imitation and copyrighted lyrics are not allowed.",
        }

    app = _build_test_app(db, lyrics_fn=_refusing_lyrics)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        resp = await client.post(
            "/api/songs",
            json={
                "persona_handle": "harshal",
                "mood": "energetic",
                "genre": "pop",
                "topic": "subtle coded artist imitation request",
            },
        )

    assert resp.status_code == 400
    assert db.songs == []


@pytest.mark.asyncio
async def test_lyria_adapter_disabled_by_default(monkeypatch: pytest.MonkeyPatch):
    from services import lyria_api

    monkeypatch.delenv("MUSIC_PROVIDER", raising=False)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)
    assert lyria_api.is_lyria_enabled() is False

    with pytest.raises(lyria_api.LyriaAPIError, match="disabled"):
        await lyria_api.generate_lyria_song("A calm acoustic song about dawn")

    monkeypatch.setenv("MUSIC_PROVIDER", "modal_acestep")
    monkeypatch.setenv("GEMINI_API_KEY", "fake-key")
    assert lyria_api.is_lyria_enabled() is False

    monkeypatch.setenv("MUSIC_PROVIDER", "lyria_api")
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    assert lyria_api.is_lyria_enabled() is False

    monkeypatch.setenv("GEMINI_API_KEY", "fake-key")
    assert lyria_api.is_lyria_enabled() is True


@pytest.mark.asyncio
async def test_lyria_generate_song_parses_interaction_and_redacts_errors(
    monkeypatch: pytest.MonkeyPatch,
):
    import base64
    from services import lyria_api

    monkeypatch.setenv("MUSIC_PROVIDER", "lyria_api")
    monkeypatch.setenv("GEMINI_API_KEY", "super-secret-api-key")

    expected_audio = b"LYRIA_AUDIO_BYTES"
    encoded_audio = base64.b64encode(expected_audio).decode("ascii")

    class _FakeInteractions:
        def __init__(self, result: Any = None, exc: Exception | None = None) -> None:
            self._result = result
            self._exc = exc
            self.kwargs: dict[str, Any] = {}

        async def create(self, **kwargs):
            self.kwargs = kwargs
            if self._exc is not None:
                raise self._exc
            return self._result

    fake_interaction = SimpleNamespace(
        steps=[
            SimpleNamespace(
                type="model_output",
                content=[
                    SimpleNamespace(type="text", text="[Verse]\nMorning mist"),
                    SimpleNamespace(type="audio", data=encoded_audio),
                ],
            )
        ]
    )
    interactions_ok = _FakeInteractions(result=fake_interaction)
    fake_client_ok = SimpleNamespace(aio=SimpleNamespace(interactions=interactions_ok))
    res = await lyria_api.generate_lyria_song(
        "Warm indie folk about dawn",
        duration_s=500,
        client=fake_client_ok,
    )
    assert res.audio_bytes == expected_audio
    assert res.mime_type == "audio/mp3"
    assert res.lyrics == "[Verse]\nMorning mist"
    assert res.model == "lyria-4"
    assert interactions_ok.kwargs["model"] == "lyria-4"
    assert interactions_ok.kwargs["response_format"] == {"type": "audio", "mime_type": "audio/mp3"}
    assert "90 seconds" in interactions_ok.kwargs["input"]

    # Empty audio -> LyriaAPIError
    fake_client_empty = SimpleNamespace(
        aio=SimpleNamespace(interactions=_FakeInteractions(result=SimpleNamespace(steps=[])))
    )
    with pytest.raises(lyria_api.LyriaAPIError, match="empty audio"):
        await lyria_api.generate_lyria_song("Dawn song", client=fake_client_empty)

    # Underlying error containing secret -> sanitized LyriaAPIError
    fake_client_err = SimpleNamespace(
        aio=SimpleNamespace(
            interactions=_FakeInteractions(exc=RuntimeError("boom super-secret-api-key"))
        )
    )
    with pytest.raises(lyria_api.LyriaAPIError) as exc_info:
        await lyria_api.generate_lyria_song("Dawn song", client=fake_client_err)
    assert "super-secret-api-key" not in str(exc_info.value)


@pytest.mark.asyncio
async def test_dispatch_failure_marks_song_failed_and_returns_503(
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setenv("VISITOR_COOKIE_SECRET", "test-secret-key")
    monkeypatch.setenv("MUSIC_PROVIDER", "modal_acestep")
    monkeypatch.setenv("MODAL_BUDGET_CENTS", "1000")

    persona = _make_persona()
    db = _FakeDB(personas=[persona])
    manager = _FakeJobManager(should_fail=True)
    app = _build_test_app(db, manager=manager)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        resp = await client.post(
            "/api/songs",
            json={
                "persona_handle": "harshal",
                "mood": "warm",
                "genre": "indie",
                "topic": "evening walk",
            },
        )
    assert resp.status_code == 503
    assert len(db.songs) == 1
    assert db.songs[0]["status"] == "failed"


@pytest.mark.asyncio
async def test_music_provider_lyria_api_routing_and_budget(monkeypatch: pytest.MonkeyPatch):
    from services.lyria_api import LyriaGenerationResult

    monkeypatch.setenv("VISITOR_COOKIE_SECRET", "test-secret-key")
    monkeypatch.setenv("MUSIC_PROVIDER", "lyria_api")
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)

    persona = _make_persona()
    db = _FakeDB(personas=[persona])
    storage = _FakeStorage()
    manager = _FakeJobManager()

    # Without API key, MUSIC_PROVIDER=lyria_api fails closed with 503
    app = _build_test_app(db, storage=storage, manager=manager)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        disabled_resp = await client.post(
            "/api/songs",
            json={
                "persona_handle": "harshal",
                "mood": "bright",
                "genre": "folk",
                "topic": "sunrise trail",
            },
        )
    assert disabled_resp.status_code == 503

    # With API key enabled, routes to lyria adapter, uploads mix, records $0.10 budget
    monkeypatch.setenv("GEMINI_API_KEY", "fake-gemini-key")
    monkeypatch.setenv("MODAL_BUDGET_CENTS", "100")

    async def _fake_lyria(prompt: str, duration_s: int) -> LyriaGenerationResult:
        assert "sunrise trail" in prompt.lower() or "folk" in prompt.lower()
        return LyriaGenerationResult(
            audio_bytes=b"FAKE_MP3_BYTES",
            mime_type="audio/mp3",
            lyrics="[Verse]\nSunrise trail",
            model="lyria-4",
        )

    app_enabled = _build_test_app(db, storage=storage, manager=manager, lyria_fn=_fake_lyria)
    async with AsyncClient(transport=ASGITransport(app=app_enabled), base_url="http://test") as client:
        ok_resp = await client.post(
            "/api/songs",
            json={
                "persona_handle": "harshal",
                "mood": "bright",
                "genre": "folk",
                "topic": "sunrise trail",
                "duration_s": 45,
            },
        )
    assert ok_resp.status_code == 200, ok_resp.text
    body = ok_resp.json()
    assert body["cached"] is False
    assert body["song"]["provider"] == "lyria_api"
    assert body["song"]["status"] == "ready"
    assert body["song"]["mix_url"].startswith("https://cdn.parame.test/songs/harshal/")
    assert body["song"]["mix_url"].endswith(".mp3")
    assert manager.calls == []
    assert any(r["provider"] == "lyria" and r["est_cost_cents"] == 10.0 for r in db.usage_ledger)
    assert len(storage.puts) == 1

    # Exhaust lyria budget -> 402 STUDIO_CLOSED
    today_month = datetime.now(timezone.utc).date().replace(day=1)
    db_full = _FakeDB(
        personas=[persona],
        usage_ledger=[{"provider": "lyria", "job_id": None, "units": 9.0, "est_cost_cents": 85.0, "month": today_month}],
    )
    app_full = _build_test_app(db_full, storage=storage, manager=manager, lyria_fn=_fake_lyria)
    async with AsyncClient(transport=ASGITransport(app=app_full), base_url="http://test") as client:
        closed_resp = await client.post(
            "/api/songs",
            json={
                "persona_handle": "harshal",
                "mood": "calm",
                "genre": "ambient",
                "topic": "mountain clouds",
            },
        )
    assert closed_resp.status_code == 402
    assert closed_resp.json()["code"] == "STUDIO_CLOSED"


@pytest.mark.asyncio
async def test_duration_clamped_and_sing_payload_contract(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("VISITOR_COOKIE_SECRET", "test-secret-key")
    monkeypatch.setenv("MUSIC_PROVIDER", "modal_acestep")
    monkeypatch.setenv("MODAL_BUDGET_CENTS", "1000")

    persona = _make_persona(active_voice_version=2)
    db = _FakeDB(
        personas=[persona],
        voice_models=[
            {
                "id": uuid.uuid4(),
                "persona_id": persona["id"],
                "tier": "rvc",
                "provider": "applio",
                "version": 2,
                "r2_key": "voice/harshal/v2/model.pth",
                "status": "ready",
                "metrics": {"index_key": "voice/harshal/v2/model.index", "median_f0_hz": 132.5},
            },
            {
                "id": uuid.uuid4(),
                "persona_id": persona["id"],
                "tier": "seed_vc_ref",
                "provider": "seed_vc",
                "version": 2,
                "r2_key": "voice/harshal/refs/sing_ref.wav",
                "status": "ready",
                "metrics": {},
            },
        ],
    )
    manager = _FakeJobManager()
    app = _build_test_app(db, manager=manager)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        low_resp = await client.post(
            "/api/songs",
            json={
                "persona_handle": "harshal",
                "mood": "warm",
                "genre": "acoustic",
                "topic": "short campfire tune",
                "duration_s": 5,
            },
        )
        high_resp = await client.post(
            "/api/songs",
            json={
                "persona_handle": "harshal",
                "mood": "warm",
                "genre": "acoustic",
                "topic": "long mountain ballad",
                "duration_s": 240,
            },
        )

    assert low_resp.status_code == 200
    assert high_resp.status_code == 200
    assert len(manager.calls) == 2

    import ast

    sing_source = (REPO_ROOT / "gpu" / "sing.py").read_text(encoding="utf-8")
    sing_tree = ast.parse(sing_source, filename=str(REPO_ROOT / "gpu" / "sing.py"))
    sing_params: set[str] | None = None
    for node in ast.walk(sing_tree):
        if isinstance(node, ast.FunctionDef) and node.name == "sing":
            sing_params = {arg.arg for arg in node.args.args}
            break
    assert sing_params is not None, "Could not locate def sing(...) in gpu/sing.py"

    low_call = manager.calls[0]
    assert low_call["job_type"] == "sing"
    assert low_call["modal_fn_ref"] == "parame-voice:sing"
    assert set(low_call["payload"].keys()) <= sing_params
    assert "rvc_index_key" not in low_call["payload"]
    assert low_call["payload"]["duration_s"] == 20
    assert low_call["payload"]["handle"] == "harshal"
    assert low_call["payload"]["rvc_key"] == "voice/harshal/v2/model.pth"
    assert low_call["payload"]["seed_vc_ref_key"] == "voice/harshal/refs/sing_ref.wav"
    assert low_call["payload"]["target_median_f0_hz"] == 132.5
    assert "webhook_base_url" in low_call["payload"]
    assert low_call["payload"]["webhook_base_url"] is None
    assert "song_id" in low_call["payload"]
    assert "lyrics" in low_call["payload"]
    assert "style_tags" in low_call["payload"]

    assert manager.calls[1]["payload"]["duration_s"] == 90

    monkeypatch.setenv("BACKEND_PUBLIC_URL", "https://api.parame.test")
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        wh_resp = await client.post(
            "/api/songs",
            json={
                "persona_handle": "harshal",
                "mood": "warm",
                "genre": "acoustic",
                "topic": "webhook callback verification song",
                "duration_s": 30,
            },
        )
    assert wh_resp.status_code == 200
    assert manager.calls[2]["payload"]["webhook_base_url"] == "https://api.parame.test"


@pytest.mark.asyncio
async def test_private_persona_returns_404_across_all_endpoints(
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setenv("VISITOR_COOKIE_SECRET", "test-secret-key")
    monkeypatch.setenv("MUSIC_PROVIDER", "modal_acestep")
    monkeypatch.setenv("MODAL_BUDGET_CENTS", "1000")

    public_persona = _make_persona(handle="public_twin", is_public=True)
    private_persona = _make_persona(handle="private_twin", is_public=False)
    public_song = _make_song_row(public_persona["id"], title="Public Song", status="ready", plays=3)
    private_song = _make_song_row(private_persona["id"], title="Private Song", status="ready", plays=7)

    db = _FakeDB(personas=[public_persona, private_persona], songs=[public_song, private_song])
    manager = _FakeJobManager()
    app = _build_test_app(db, manager=manager)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        # create_song rejects private persona with 404 and spawns nothing
        create_resp = await client.post(
            "/api/songs",
            json={
                "persona_handle": "private_twin",
                "mood": "calm",
                "genre": "indie",
                "topic": "secret garden",
            },
        )
        assert create_resp.status_code == 404
        assert manager.calls == []

        # list_songs filtered by private persona returns 404
        filtered_resp = await client.get("/api/songs?persona=private_twin")
        assert filtered_resp.status_code == 404

        # list_songs unfiltered excludes private persona's song
        gallery_resp = await client.get("/api/songs")
        assert gallery_resp.status_code == 200
        assert [s["title"] for s in gallery_resp.json()["songs"]] == ["Public Song"]

        # get_song rejects private persona's song with 404
        detail_resp = await client.get(f"/api/songs/{private_song['id']}")
        assert detail_resp.status_code == 404

        # record_song_play rejects private persona's song with 404 without incrementing plays
        play_resp = await client.post(f"/api/songs/{private_song['id']}/play")
        assert play_resp.status_code == 404
        assert private_song["plays"] == 7


@pytest.mark.asyncio
async def test_gallery_detail_play_and_error_codes(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("VISITOR_COOKIE_SECRET", "test-secret-key")
    persona = _make_persona(handle="harshal")
    now = datetime.now(timezone.utc)
    older_popular = _make_song_row(
        persona["id"],
        title="Popular Old",
        plays=42,
        created_at=now - timedelta(days=2),
        cover_key="songs/harshal/s_old/cover.png",
    )
    newer_quiet = _make_song_row(
        persona["id"],
        title="Newest Song",
        plays=1,
        created_at=now,
    )
    queued = _make_song_row(
        persona["id"],
        title="Still Cooking",
        status="queued",
        plays=0,
        created_at=now + timedelta(seconds=10),
    )

    db = _FakeDB(personas=[persona], songs=[older_popular, newer_quiet, queued])
    app = _build_test_app(db)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        # Gallery default newest (excludes non-ready queued song)
        list_resp = await client.get("/api/songs?persona=harshal&limit=20")
        assert list_resp.status_code == 200
        items = list_resp.json()["songs"]
        assert [s["title"] for s in items] == ["Newest Song", "Popular Old"]
        assert items[0]["mix_url"].startswith("https://cdn.parame.test/")
        assert items[0]["vocals_url"].startswith("https://cdn.parame.test/")
        assert items[0]["expressions_url"].startswith("https://cdn.parame.test/")
        assert items[1]["cover_url"] == "https://cdn.parame.test/songs/harshal/s_old/cover.png"

        # Sort by plays
        popular_resp = await client.get("/api/songs?persona=harshal&sort=plays&limit=1")
        assert popular_resp.status_code == 200
        assert [s["title"] for s in popular_resp.json()["songs"]] == ["Popular Old"]

        # Limit > 50 rejected
        bad_limit = await client.get("/api/songs?persona=harshal&limit=100")
        assert bad_limit.status_code == 422

        # Unknown persona -> 404
        unknown_persona = await client.get("/api/songs?persona=nobody")
        assert unknown_persona.status_code == 404

        # Detail
        detail_resp = await client.get(f"/api/songs/{newer_quiet['id']}")
        assert detail_resp.status_code == 200
        detail = detail_resp.json()
        assert detail["id"] == str(newer_quiet["id"])
        assert detail["mix_url"] == "https://cdn.parame.test/songs/harshal/s1/mix.opus"
        assert detail["vocals_url"] == "https://cdn.parame.test/songs/harshal/s1/vocals.opus"
        assert detail["expressions_url"] == "https://cdn.parame.test/songs/harshal/s1/expressions.json"
        assert detail["lyric_timings"] == [{"line": "Rain falls soft", "start_s": 0.5, "end_s": 2.1}]
        assert "visitor_id" not in detail

        # Play increment
        play_resp = await client.post(f"/api/songs/{newer_quiet['id']}/play")
        assert play_resp.status_code == 200
        assert play_resp.json() == {"id": str(newer_quiet["id"]), "plays": 2}

        # Malformed UUID -> 422
        assert (await client.get("/api/songs/not-a-uuid")).status_code == 422
        assert (await client.post("/api/songs/not-a-uuid/play")).status_code == 422

        # Unknown song UUID -> 404
        missing_id = uuid.uuid4()
        assert (await client.get(f"/api/songs/{missing_id}")).status_code == 404
        assert (await client.post(f"/api/songs/{missing_id}/play")).status_code == 404

        # POST unknown persona -> 404
        missing_persona_post = await client.post(
            "/api/songs",
            json={
                "persona_handle": "missing",
                "mood": "calm",
                "genre": "indie",
                "topic": "raindrops",
            },
        )
        assert missing_persona_post.status_code == 404


def test_signed_cookie_verification_and_tampering(monkeypatch: pytest.MonkeyPatch):
    from routers import songs as songs_router

    monkeypatch.setenv("VISITOR_COOKIE_SECRET", "alpha-secret")
    vid, signed = songs_router.issue_visitor_cookie()
    assert songs_router.verify_visitor_cookie(signed) == vid
    assert songs_router.verify_visitor_cookie(None) is None
    assert songs_router.verify_visitor_cookie("not-signed") is None
    assert songs_router.verify_visitor_cookie(f"{vid}.{'0' * 64}") is None
    assert songs_router.verify_visitor_cookie(f"{'a' * 32}.{signed.split('.')[1]}") is None

    monkeypatch.setenv("VISITOR_COOKIE_SECRET", "beta-secret")
    assert songs_router.verify_visitor_cookie(signed) is None


@pytest.mark.asyncio
async def test_concurrent_prompt_hash_conflict_returns_cached_song(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("VISITOR_COOKIE_SECRET", "test-secret-key")
    monkeypatch.setenv("MUSIC_PROVIDER", "modal_acestep")
    monkeypatch.setenv("MODAL_BUDGET_CENTS", "1000")

    persona = _make_persona(handle="harshal", active_voice_version=1)
    expected_hash = hashlib.sha256("harshal|warm|jazz|midnight train|1".encode("utf-8")).hexdigest()
    winner = _make_song_row(persona["id"], prompt_hash=expected_hash, title="Race Winner")
    db = _FakeDB(personas=[persona], simulate_insert_conflict_winner=winner)
    manager = _FakeJobManager()
    app = _build_test_app(db, manager=manager)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        resp = await client.post(
            "/api/songs",
            json={
                "persona_handle": "harshal",
                "mood": "warm",
                "genre": "jazz",
                "topic": "midnight train",
            },
        )
    assert resp.status_code == 200
    assert resp.json()["cached"] is True
    assert resp.json()["song"]["title"] == "Race Winner"
    assert manager.calls == []


def test_main_mounts_songs_router():
    import ast
    from routers import songs as songs_router

    # Parse main.py via AST without importing legacy routers/omnichannel.py (migrated in Task 24)
    source = (BACKEND_DIR / "main.py").read_text(encoding="utf-8")
    tree = ast.parse(source, filename=str(BACKEND_DIR / "main.py"))
    imported_songs = any(
        isinstance(node, ast.ImportFrom)
        and node.module == "routers"
        and any(alias.name == "songs" for alias in node.names)
        for node in ast.walk(tree)
    )
    included_router = any(
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "include_router"
        and len(node.args) == 1
        and isinstance(node.args[0], ast.Attribute)
        and isinstance(node.args[0].value, ast.Name)
        and node.args[0].value.id == "songs"
        and node.args[0].attr == "router"
        for node in ast.walk(tree)
    )
    assert imported_songs, "backend/main.py must import songs from routers"
    assert included_router, "backend/main.py must call app.include_router(songs.router)"

    app = FastAPI()
    app.include_router(songs_router.router)
    paths = {route.path for route in app.routes}
    assert "/api/songs" in paths
    assert "/api/songs/mine" in paths
    assert "/api/songs/{song_id}" in paths
    assert "/api/songs/{song_id}/play" in paths


@pytest.mark.asyncio
async def test_list_my_songs_returns_all_statuses_for_owner_only(monkeypatch: pytest.MonkeyPatch):
    from services import auth as auth_svc
    from services.auth import ClerkUser

    persona = {
        "id": uuid.uuid4(),
        "clerk_user_id": "owner_1",
        "handle": "harshalsp",
        "display_name": "Harshal SP",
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
    now = datetime.now(timezone.utc)
    songs_rows = [
        {
            "id": uuid.uuid4(),
            "persona_id": persona["id"],
            "prompt": {"mood": "warm", "genre": "lo-fi", "topic": "rain"},
            "title": "Queued Track",
            "lyrics": "[Verse]\nhi",
            "lyric_timings": [],
            "mix_key": None,
            "vocals_key": None,
            "expressions_key": None,
            "cover_key": None,
            "duration_s": 35.0,
            "provider": "modal_acestep",
            "status": "composing",
            "plays": 0,
            "created_at": now,
        },
        {
            "id": uuid.uuid4(),
            "persona_id": persona["id"],
            "prompt": {"mood": "hopeful", "genre": "indie pop", "topic": "stars"},
            "title": "Ready Track",
            "lyrics": "[Chorus]\nshine",
            "lyric_timings": [{"line": "shine", "start_s": 0.0, "end_s": 2.0}],
            "mix_key": "songs/harshalsp/r/mix.opus",
            "vocals_key": None,
            "expressions_key": None,
            "cover_key": None,
            "duration_s": 40.0,
            "provider": "modal_acestep",
            "status": "ready",
            "plays": 3,
            "created_at": now - timedelta(minutes=5),
        },
    ]
    db = _FakeDB(personas=[persona], songs=songs_rows)
    app = _build_test_app(db, storage=_FakeStorage(), manager=_FakeJobManager())

    # Unauthenticated -> 401
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        assert (await client.get("/api/songs/mine?handle=harshalsp")).status_code == 401

    # Different user -> 403
    app.dependency_overrides[auth_svc.require_clerk_user] = lambda: ClerkUser(sub="intruder_2")
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        assert (await client.get("/api/songs/mine?handle=harshalsp")).status_code == 403

    # Owner -> 200 with all statuses
    app.dependency_overrides[auth_svc.require_clerk_user] = lambda: ClerkUser(sub="owner_1")
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        res = await client.get("/api/songs/mine?handle=harshalsp")
    assert res.status_code == 200
    body = res.json()
    assert body["count"] == 2
    assert {s["status"] for s in body["songs"]} == {"composing", "ready"}
