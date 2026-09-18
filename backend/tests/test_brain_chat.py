from __future__ import annotations

import ast
import asyncio
import json
import sys
import uuid
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from google.genai import errors as genai_errors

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
    """In-memory AsyncSession double for chat, internal, and metrics tests."""

    def __init__(
        self,
        personas: list[dict[str, Any]] | None = None,
        latency_samples: list[float] | None = None,
        *,
        conversation_logs: list[dict[str, Any]] | None = None,
        recorded_latency: list[dict[str, Any]] | None = None,
        opened_sessions: list["_FakeDB"] | None = None,
    ):
        self.personas = list(personas or [])
        self.latency_samples = list(latency_samples or [])
        self.conversation_logs: list[dict[str, Any]] = (
            conversation_logs if conversation_logs is not None else []
        )
        self.recorded_latency: list[dict[str, Any]] = (
            recorded_latency if recorded_latency is not None else []
        )
        self.opened_sessions: list[_FakeDB] = (
            opened_sessions if opened_sessions is not None else []
        )
        self.executed: list[tuple[str, dict[str, Any]]] = []
        self.commits = 0
        self.rollbacks = 0
        self.closed = False

    def spawn_session(self) -> "_FakeDB":
        session = type(self)(
            personas=self.personas,
            latency_samples=self.latency_samples,
            conversation_logs=self.conversation_logs,
            recorded_latency=self.recorded_latency,
            opened_sessions=self.opened_sessions,
        )
        self.opened_sessions.append(session)
        return session

    async def __aenter__(self) -> "_FakeDB":
        return self

    async def __aexit__(self, exc_type: Any, exc: Any, tb: Any) -> bool:
        await self.close()
        return False

    async def close(self) -> None:
        self.closed = True

    def _ensure_open(self) -> None:
        if self.closed:
            raise RuntimeError("Attempted to use closed DB session")

    async def execute(self, statement: Any, params: dict[str, Any] | None = None) -> _FakeResult:
        self._ensure_open()
        sql = str(statement)
        bound = dict(params or {})
        self.executed.append((sql, bound))

        if "FROM personas" in sql and "WHERE handle =" in sql:
            handle = bound["handle"]
            require_public = "is_public = true" in sql
            for p in self.personas:
                if p["handle"] == handle and (not require_public or p.get("is_public", True)):
                    return _FakeResult([SimpleNamespace(**p)])
            return _FakeResult([])

        if "INSERT INTO conversation_logs" in sql:
            row_id = uuid.uuid4()
            entry = {"id": row_id, **bound}
            if "'user'" in sql:
                entry["sender_type"] = "user"
            elif "'persona'" in sql:
                entry["sender_type"] = "persona"
            self.conversation_logs.append(entry)
            return _FakeResult([SimpleNamespace(id=row_id)])

        if "INSERT INTO latency_samples" in sql:
            row_id = len(self.recorded_latency) + 1
            entry = {"id": row_id, **bound}
            self.recorded_latency.append(entry)
            if bound.get("e2e_ms") is not None:
                self.latency_samples.append(float(bound["e2e_ms"]))
            return _FakeResult([SimpleNamespace(id=row_id)])

        if "percentile_cont" in sql and "FROM latency_samples" in sql:
            vals = sorted(self.latency_samples)
            count = len(vals)
            if count == 0:
                return _FakeResult([SimpleNamespace(sample_count=0, p50_ms=None, p95_ms=None)])
            return _FakeResult(
                [
                    SimpleNamespace(
                        sample_count=count,
                        p50_ms=_percentile(vals, 0.5),
                        p95_ms=_percentile(vals, 0.95),
                    )
                ]
            )

        raise AssertionError(f"Unexpected SQL: {sql}")

    async def commit(self) -> None:
        self._ensure_open()
        self.commits += 1

    async def rollback(self) -> None:
        self._ensure_open()
        self.rollbacks += 1


def _percentile(sorted_vals: list[float], p: float) -> float:
    if len(sorted_vals) == 1:
        return sorted_vals[0]
    pos = (len(sorted_vals) - 1) * p
    low = int(pos)
    high = min(low + 1, len(sorted_vals) - 1)
    frac = pos - low
    return sorted_vals[low] + (sorted_vals[high] - sorted_vals[low]) * frac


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


def _sample_persona(*, is_public: bool = True) -> dict[str, Any]:
    return {
        "id": uuid.uuid4(),
        "handle": "harshal",
        "display_name": "Harshal",
        "bio": "Builder in Toronto.",
        "system_prompt": "You speak warmly and directly as Harshal's digital twin.",
        "traits": {"humor": 0.7, "formality": 0.3},
        "is_public": is_public,
    }


def _make_memory(mid: str = "mem-1", media_url: str | None = "https://cdn.example.com/kyoto.jpg"):
    from services.rag import MemoryHit

    return MemoryHit(
        id=mid,
        source_type="google_photos",
        media_url=media_url,
        narrative_text="Visited Fushimi Inari in Kyoto at sunrise.",
        metadata={"location": "Kyoto"},
        captured_at="2025-11-02T07:00:00Z",
        score=0.032,
    )


def test_sentence_buffer_respects_abbreviations_and_decimals():
    from services.sentence_splitter import SentenceBuffer

    buf = SentenceBuffer()
    tokens = [
        "Dr", ".", " Smith ", "scored ", "2", ".", "5 ",
        "on ", "tests, ", "e", ".", "g", ".", " Prof", ".", " Lee ",
        "and ", "Mrs", ".", " Patel ", "vs", ".", " Mr", ".", " Jones ",
        "at ", "St", ".", " Clair, ", "etc", ".", " ",
        "See ", "https://example.com/v2.1/docs ", "now", ".", ".", ". ",
        "then ", "smile! ", "Next ", "line here is long enough\n",
        "Bye!",
    ]

    emitted: list[str] = []
    for tok in tokens:
        emitted.extend(buf.push(tok))
    tail = buf.flush()
    if tail:
        emitted.append(tail)

    assert len(emitted) == 3
    assert emitted[0] == (
        "Dr. Smith scored 2.5 on tests, e.g. Prof. Lee and Mrs. Patel "
        "vs. Mr. Jones at St. Clair, etc. See https://example.com/v2.1/docs now... then smile!"
    )
    assert emitted[1] == "Next line here is long enough"
    assert emitted[2] == "Bye!"

    # Verify i.e. and Ms. as well, and short prefix waits until >= 18 chars
    buf2 = SentenceBuffer()
    assert buf2.push("Hi there! ") == []
    assert buf2.push("That is i.e. really great. ") == ["Hi there! That is i.e. really great."]
    assert buf2.push("Ask Ms. Chen about version 3.14 today. ") == [
        "Ask Ms. Chen about version 3.14 today."
    ]
    assert buf2.flush() is None


@pytest.mark.parametrize(
    ("chunks", "expected_mood", "expected_intensity", "expected_text"),
    [
        (
            ["<mo", 'od na', 'me="happy" int', 'ensity="0.6" />', " Hello there! ", "How are you doing today?"],
            "happy",
            0.6,
            "Hello there! How are you doing today?",
        ),
        (
            ["\n<mood ", 'name="warm" intensity="0.8">', "</mo", "od>  ", "Glad you dropped by today."],
            "warm",
            0.8,
            "Glad you dropped by today.",
        ),
        (
            ["[MO", "OD: enthus", "iastic] ", "Let's build something awesome together!"],
            "enthusiastic",
            0.6,
            "Let's build something awesome together!",
        ),
        (
            ['<mood name="ecstatic" intensity="1.9" />', " Still here and ready to chat."],
            "neutral",
            1.0,
            "Still here and ready to chat.",
        ),
        (
            ['<mood name="warm">', " </mood> Hi"],
            "warm",
            0.6,
            "Hi",
        ),
        (
            ['<mood name="warm">', "   ", "</mood> Hi"],
            "warm",
            0.6,
            "Hi",
        ),
        (
            ['<mood name="warm">', "</mood > Hi"],
            "warm",
            0.6,
            "Hi",
        ),
    ],
)
async def test_mood_tag_stripped_from_tokens_and_sentences(
    chunks: list[str],
    expected_mood: str,
    expected_intensity: float,
    expected_text: str,
):
    from services.brain import DoneEvent, MemoryEvent, MoodEvent, SentenceEvent, TokenEvent, TwinBrain

    captured_prompts: list[str] = []

    async def _search(_db, _pid, _q, limit=4):
        assert limit == 4
        return [_make_memory()]

    async def _gemini(system_prompt: str, _history: list[dict[str, str]], _user_text: str):
        captured_prompts.append(system_prompt)
        for ch in chunks:
            yield ch

    brain = TwinBrain(
        search_fn=_search,
        gemini_stream_fn=_gemini,
        primary_provider="gemini",
    )
    events = [
        ev
        async for ev in brain.respond(
            _FakeDB(),
            _sample_persona(),
            [{"role": "user", "content": "Hi"}],
            "Tell me about Kyoto",
            channel="voice",
            session_id="sess-1",
        )
    ]

    mood_events = [e for e in events if isinstance(e, MoodEvent)]
    memory_events = [e for e in events if isinstance(e, MemoryEvent)]
    token_text = "".join(e.t for e in events if isinstance(e, TokenEvent))
    sentence_events = [e for e in events if isinstance(e, SentenceEvent)]
    sentence_text = " ".join(e.text for e in sentence_events)
    done_events = [e for e in events if isinstance(e, DoneEvent)]

    assert len(mood_events) == 1
    assert mood_events[0].mood == expected_mood
    assert mood_events[0].intensity == pytest.approx(expected_intensity)
    assert len(memory_events) == 1
    assert memory_events[0].image_url == "https://cdn.example.com/kyoto.jpg"
    assert token_text == expected_text
    assert sentence_text == expected_text
    for forbidden in ("<mood", "</mood", "[MOOD:", "intensity="):
        assert forbidden not in token_text
        assert forbidden not in sentence_text
    assert len(done_events) == 1
    assert done_events[0].provider == "gemini"
    assert done_events[0].session_id == "sess-1"
    # System prompt includes AI digital twin disclosure and voice brevity rule
    assert "AI digital twin" in captured_prompts[0]
    assert "biological human" in captured_prompts[0].lower() or "never claim" in captured_prompts[0].lower()
    assert "1-2" in captured_prompts[0] or "spoken sentence" in captured_prompts[0].lower()


async def test_gemini_429_falls_back_to_groq_stream(monkeypatch):
    from services.brain import DoneEvent, MoodEvent, TokenEvent, TwinBrain

    async def _search(_db, _pid, _q, limit=4):
        return []

    async def _gemini_429(_sys, _hist, _user):
        raise genai_errors.APIError(429, {"error": {"message": "RESOURCE_EXHAUSTED"}})
        yield ""  # pragma: no cover

    async def _gemini_503(_sys, _hist, _user):
        raise genai_errors.APIError(503, {"error": {"message": "UNAVAILABLE"}})
        yield ""  # pragma: no cover

    async def _gemini_slow(_sys, _hist, _user):
        await asyncio.sleep(0.5)
        yield "too late"

    groq_calls = 0

    async def _groq(_sys, _hist, _user):
        nonlocal groq_calls
        groq_calls += 1
        yield '<mood name="thoughtful" intensity="0.5" /> '
        yield "Groq stepped in seamlessly."

    # 1. 429 fallback
    brain_429 = TwinBrain(search_fn=_search, gemini_stream_fn=_gemini_429, groq_stream_fn=_groq, primary_provider="gemini")
    evs_429 = [e async for e in brain_429.respond(_FakeDB(), _sample_persona(), [], "hi", "web", "s1")]
    assert [e for e in evs_429 if isinstance(e, DoneEvent)][0].provider == "groq"
    assert [e for e in evs_429 if isinstance(e, MoodEvent)][0].mood == "thoughtful"
    assert "".join(e.t for e in evs_429 if isinstance(e, TokenEvent)) == "Groq stepped in seamlessly."

    # 2. 5xx fallback
    brain_503 = TwinBrain(search_fn=_search, gemini_stream_fn=_gemini_503, groq_stream_fn=_groq, primary_provider="gemini")
    evs_503 = [e async for e in brain_503.respond(_FakeDB(), _sample_persona(), [], "hi", "web", "s2")]
    assert [e for e in evs_503 if isinstance(e, DoneEvent)][0].provider == "groq"

    # 3. First-token timeout fallback
    brain_timeout = TwinBrain(
        search_fn=_search,
        gemini_stream_fn=_gemini_slow,
        groq_stream_fn=_groq,
        first_token_timeout_s=0.05,
        primary_provider="gemini",
    )
    evs_to = [e async for e in brain_timeout.respond(_FakeDB(), _sample_persona(), [], "hi", "web", "s3")]
    assert [e for e in evs_to if isinstance(e, DoneEvent)][0].provider == "groq"

    # 4. Missing GEMINI_API_KEY fallback (using default Gemini path)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    brain_nokey = TwinBrain(search_fn=_search, groq_stream_fn=_groq, primary_provider="gemini")
    evs_nk = [e async for e in brain_nokey.respond(_FakeDB(), _sample_persona(), [], "hi", "web", "s4")]
    assert [e for e in evs_nk if isinstance(e, DoneEvent)][0].provider == "groq"
    assert groq_calls == 4

    # 5. Default primary is Groq, falling back to Gemini on Groq failure.
    gemini_called = False

    async def _gemini_fb(_sys, _hist, _user):
        nonlocal gemini_called
        gemini_called = True
        yield '<mood name="warm" intensity="0.6" /> Gemini backup ready.'

    async def _groq_fail(_sys, _hist, _user):
        raise asyncio.TimeoutError("groq slow")
        yield ""  # pragma: no cover

    brain_default = TwinBrain(search_fn=_search, groq_stream_fn=_groq, gemini_stream_fn=_gemini_fb)
    evs_def = [e async for e in brain_default.respond(_FakeDB(), _sample_persona(), [], "hi", "web", "s5")]
    assert [e for e in evs_def if isinstance(e, DoneEvent)][0].provider == "groq"
    assert not gemini_called

    brain_fb = TwinBrain(search_fn=_search, groq_stream_fn=_groq_fail, gemini_stream_fn=_gemini_fb)
    evs_fb = [e async for e in brain_fb.respond(_FakeDB(), _sample_persona(), [], "hi", "web", "s6")]
    assert [e for e in evs_fb if isinstance(e, DoneEvent)][0].provider == "gemini"
    assert gemini_called


async def test_chat_stream_sse_event_order_and_disconnect_cancels():
    from db.session import get_db
    from routers import chat
    from services.brain import TwinBrain

    app = FastAPI()
    app.include_router(chat.router)

    db = _FakeDB(personas=[_sample_persona()])

    async def _override_db():
        yield db

    async def _search(_db, _pid, _q, limit=4):
        return [_make_memory()]

    async def _gemini(_sys, _hist, _user):
        yield '<mood name="happy" intensity="0.7" /> '
        yield "Hello friend, welcome back! "
        yield "Let us explore Kyoto memories together."

    async def _tts(sentence_text: str, _persona: Any):
        return {"audio_b64": f"b64:{len(sentence_text)}", "phonemes": [{"p": "AA", "t": 0.0}]}

    app.dependency_overrides[get_db] = _override_db
    app.dependency_overrides[chat.get_session_factory] = lambda: db.spawn_session
    app.dependency_overrides[chat.get_brain] = lambda: TwinBrain(search_fn=_search, gemini_stream_fn=_gemini)
    app.dependency_overrides[chat.get_tts_fn] = lambda: _tts

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        resp = await client.post(
            "/api/twin/chat/stream",
            json={
                "persona_handle": "harshal",
                "message": "Tell me about Kyoto",
                "channel": "web",
                "session_id": "sse-sess",
                "speak": True,
            },
        )

    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("text/event-stream")
    assert resp.headers["cache-control"] == "no-cache"
    assert resp.headers["x-accel-buffering"] == "no"

    parsed = _parse_sse(resp.text)
    names = [n for n, _ in parsed]
    assert names[0] == "memory"
    assert "mood" in names
    assert "token" in names
    assert "sentence" in names
    assert names[-1] == "done"
    assert names.index("memory") < names.index("token")
    assert names.index("mood") < names.index("token")

    sentence_payloads = [p for n, p in parsed if n == "sentence"]
    assert sentence_payloads[0]["audio_b64"].startswith("b64:")
    assert sentence_payloads[0]["phonemes"] == [{"p": "AA", "t": 0.0}]
    done_payload = parsed[-1][1]
    assert done_payload["session_id"] == "sse-sess"
    assert done_payload["provider"] == "gemini"

    # Now test disconnect cancels underlying LLM generator immediately
    closed = False
    yielded = 0

    async def _infinite_gemini(_sys, _hist, _user):
        nonlocal closed, yielded
        try:
            yield '<mood name="neutral" intensity="0.5" /> '
            for i in range(50):
                yielded += 1
                yield f"chunk-{i} "
        finally:
            closed = True

    class _DisconnectRequest:
        def __init__(self):
            self.checks = 0

        async def is_disconnected(self) -> bool:
            self.checks += 1
            return self.checks >= 3

    req = chat.ChatRequest(
        persona_handle="harshal",
        message="Stream forever",
        channel="web",
        session_id="disc-sess",
    )
    brain = TwinBrain(search_fn=_search, gemini_stream_fn=_infinite_gemini)
    streaming_resp = await chat.chat_stream(
        req,
        request=_DisconnectRequest(),  # type: ignore[arg-type]
        db=db,
        brain=brain,
        tts_fn=None,
        session_factory=db.spawn_session,
    )
    collected: list[str] = []
    async for chunk in streaming_resp.body_iterator:
        collected.append(chunk.decode() if isinstance(chunk, bytes) else chunk)

    assert closed is True
    assert yielded < 5


async def test_internal_logs_rejects_bad_secret_and_runs_no_llm(monkeypatch):
    from db.session import get_db
    from routers import internal
    from services.brain import TwinBrain

    app = FastAPI()
    app.include_router(internal.router)

    db = _FakeDB(personas=[_sample_persona()])

    async def _override_db():
        yield db

    llm_called = False

    async def _boom_gemini(_sys, _hist, _user):
        nonlocal llm_called
        llm_called = True
        raise AssertionError("LLM must never be called by /internal/logs")
        yield ""  # pragma: no cover

    async def _ok_gemini(_sys, _hist, _user):
        yield '<mood name="warm" intensity="0.7" /> Hello voice world!'

    async def _no_mem(_db, _pid, _q, limit=4):
        return []

    app.dependency_overrides[get_db] = _override_db
    app.dependency_overrides[internal.get_session_factory] = lambda: db.spawn_session
    app.dependency_overrides[internal.get_brain] = lambda: TwinBrain(
        search_fn=_no_mem,
        gemini_stream_fn=_boom_gemini,
    )

    pid = str(db.personas[0]["id"])
    payload = {
        "persona_id": pid,
        "channel": "voice",
        "session_id": "voice-1",
        "sender_type": "user",
        "message_text": "Hello from voice room",
    }

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        # 1. Missing env secret -> 503
        monkeypatch.delenv("INTERNAL_API_SECRET", raising=False)
        r_unset = await client.post(
            "/internal/logs",
            json=payload,
            headers={"X-Internal-Secret": "anything"},
        )
        assert r_unset.status_code == 503

        # 2. Missing / wrong header -> 401
        monkeypatch.setenv("INTERNAL_API_SECRET", "super-secret-token")
        r_missing = await client.post("/internal/logs", json=payload)
        assert r_missing.status_code == 401

        r_bad = await client.post(
            "/internal/logs",
            json=payload,
            headers={"X-Internal-Secret": "wrong-token"},
        )
        assert r_bad.status_code == 401

        # 3. Invalid sender_type -> 422
        r_invalid = await client.post(
            "/internal/logs",
            json={**payload, "sender_type": "system_hack"},
            headers={"X-Internal-Secret": "super-secret-token"},
        )
        assert r_invalid.status_code == 422

        # 4. Valid secret -> pure INSERT, zero LLM calls
        r_ok = await client.post(
            "/internal/logs",
            json=payload,
            headers={"X-Internal-Secret": "super-secret-token"},
        )
        assert r_ok.status_code == 200
        assert r_ok.json()["status"] == "logged"
        assert llm_called is False
        assert len(db.conversation_logs) == 1
        assert db.conversation_logs[0]["sender_type"] == "user"
        assert db.conversation_logs[0]["message_text"] == "Hello from voice room"

        # 5. /internal/latency records row cleanly
        r_lat = await client.post(
            "/internal/latency",
            json={"persona_id": pid, "tier": "t1", "e2e_ms": 620.5, "llm_ttft_ms": 210.0},
            headers={"X-Internal-Secret": "super-secret-token"},
        )
        assert r_lat.status_code == 200
        assert len(db.recorded_latency) == 1
        assert db.recorded_latency[0]["e2e_ms"] == 620.5

        # 6. /internal/brain/stream emits NDJSON
        app.dependency_overrides[internal.get_brain] = lambda: TwinBrain(
            search_fn=_no_mem,
            gemini_stream_fn=_ok_gemini,
        )
        r_ndjson = await client.post(
            "/internal/brain/stream",
            json={"persona_handle": "harshal", "message": "Hey", "channel": "voice", "session_id": "v2"},
            headers={"X-Internal-Secret": "super-secret-token"},
        )
        assert r_ndjson.status_code == 200
        assert r_ndjson.headers["content-type"].startswith("application/x-ndjson")
        lines = [json.loads(line) for line in r_ndjson.text.splitlines() if line.strip()]
        types = [obj["type"] for obj in lines]
        assert "mood" in types
        assert "token" in types
        assert types[-1] == "done"


async def test_chat_logs_user_and_persona_separately():
    from db.session import get_db
    from routers import chat
    from services.brain import TwinBrain

    # Ensure deprecated google.generativeai is completely gone from chat.py
    chat_source = (BACKEND_DIR / "routers" / "chat.py").read_text()
    assert "google.generativeai" not in chat_source
    tree = ast.parse(chat_source)
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            assert all(alias.name != "google.generativeai" for alias in node.names)
        if isinstance(node, ast.ImportFrom):
            assert node.module != "google.generativeai"

    app = FastAPI()
    app.include_router(chat.router)

    db = _FakeDB(personas=[_sample_persona(is_public=True), {**_sample_persona(is_public=False), "handle": "private"}])

    async def _override_db():
        yield db

    async def _no_mem(_db, _pid, _q, limit=4):
        return [_make_memory()]

    async def _gemini(_sys, _hist, _user):
        yield '<mood name="happy" intensity="0.75" /> '
        yield "Hey! Great to hear from you."

    app.dependency_overrides[get_db] = _override_db
    app.dependency_overrides[chat.get_session_factory] = lambda: db.spawn_session
    app.dependency_overrides[chat.get_brain] = lambda: TwinBrain(search_fn=_no_mem, gemini_stream_fn=_gemini)

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        # 404 for missing and private persona, with zero logs written
        r_missing = await client.post("/api/twin/chat", json={"persona_handle": "nobody", "message": "hi"})
        assert r_missing.status_code == 404
        r_private = await client.post("/api/twin/chat/stream", json={"persona_handle": "private", "message": "hi"})
        assert r_private.status_code == 404
        assert db.conversation_logs == []

        # Non-streaming POST /api/twin/chat logs user + persona separately
        r_json = await client.post(
            "/api/twin/chat",
            json={"persona_handle": "harshal", "message": "How is Toronto?", "session_id": "json-s1"},
        )
        assert r_json.status_code == 200
        body = r_json.json()
        assert body["reply"] == "Hey! Great to hear from you."
        assert body["mood"] == "happy"
        assert body["session_id"] == "json-s1"
        assert len(body["memories"]) == 1
        assert [row["sender_type"] for row in db.conversation_logs] == ["user", "persona"]
        assert db.conversation_logs[0]["message_text"] == "How is Toronto?"
        assert db.conversation_logs[1]["message_text"] == "Hey! Great to hear from you."

        # Streaming POST /api/twin/chat/stream also logs user + persona separately
        db.conversation_logs.clear()
        r_stream = await client.post(
            "/api/twin/chat/stream",
            json={"persona_handle": "harshal", "message": "Stream check", "session_id": "sse-s1"},
        )
        assert r_stream.status_code == 200
        assert [row["sender_type"] for row in db.conversation_logs] == ["user", "persona"]
        assert db.conversation_logs[0]["message_text"] == "Stream check"
        assert db.conversation_logs[1]["message_text"] == "Hey! Great to hear from you."


async def test_public_metrics_endpoint():
    from db.session import get_db
    from routers import internal

    app = FastAPI()
    app.include_router(internal.public_metrics_router)

    # Fewer than 10 samples -> nulls
    db_few = _FakeDB(latency_samples=[100.0] * 9)

    async def _override_few():
        yield db_few

    app.dependency_overrides[get_db] = _override_few
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        r_few = await client.get("/api/metrics/public")
        assert r_few.status_code == 200
        assert r_few.json() == {"sample_count": 9, "p50_ms": None, "p95_ms": None}

        # 10+ samples -> rounded p50 / p95
        db_many = _FakeDB(latency_samples=[100.0 * i for i in range(1, 21)])

        async def _override_many():
            yield db_many

        app.dependency_overrides[get_db] = _override_many
        r_many = await client.get("/api/metrics/public")
        assert r_many.status_code == 200
        data = r_many.json()
        assert data["sample_count"] == 20
        assert data["p50_ms"] == 1050.0
        assert data["p95_ms"] == 1905.0


def test_cors_origins_never_allows_wildcard_with_credentials(monkeypatch):
    # Parse main.py safely without importing email/omnichannel (migrated in Task 24)
    main_source = (BACKEND_DIR / "main.py").read_text()
    compile(main_source, str(BACKEND_DIR / "main.py"), "exec")

    # Verify wildcard filtering helper directly via AST extraction or exec of helper block
    assert "internal.router" in main_source
    assert "public_metrics_router" in main_source

    namespace: dict[str, Any] = {}
    tree = ast.parse(main_source)
    helper_node = next(
        node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == "parse_cors_origins"
    )
    helper_mod = ast.Module(body=[helper_node], type_ignores=[])
    exec("import os", namespace)
    exec(compile(helper_mod, "main.py", "exec"), namespace)
    parse_cors_origins = namespace["parse_cors_origins"]

    monkeypatch.setenv("CORS_ORIGINS", " * , https://parame.app , , https://staging.parame.app ")
    assert parse_cors_origins() == ["https://parame.app", "https://staging.parame.app"]

    monkeypatch.setenv("CORS_ORIGINS", "*")
    assert parse_cors_origins() == []

    monkeypatch.delenv("CORS_ORIGINS", raising=False)
    monkeypatch.setenv("NEXT_PUBLIC_APP_URL", "https://app.parame.dev")
    assert parse_cors_origins() == ["https://app.parame.dev"]

    monkeypatch.delenv("CORS_ORIGINS", raising=False)
    monkeypatch.delenv("NEXT_PUBLIC_APP_URL", raising=False)
    assert parse_cors_origins() == ["http://localhost:3000", "http://localhost:3001"]


async def test_internal_non_ascii_secret_and_malformed_persona_id(monkeypatch):
    from fastapi import HTTPException

    from db.session import get_db
    from routers import internal

    monkeypatch.setenv("INTERNAL_API_SECRET", "super-secret-token")

    # Direct UTF-8 non-ASCII check
    with pytest.raises(HTTPException) as exc_info:
        internal.require_internal_secret("日本語-secret")
    assert exc_info.value.status_code == 401

    app = FastAPI()
    app.include_router(internal.router)
    db = _FakeDB(personas=[_sample_persona()])

    async def _override_db():
        yield db

    app.dependency_overrides[get_db] = _override_db
    pid = str(db.personas[0]["id"])

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        # Latin-1 non-ASCII header bytes must return 401, never 500
        r_non_ascii = await client.post(
            "/internal/logs",
            json={
                "persona_id": pid,
                "channel": "voice",
                "session_id": "s1",
                "sender_type": "user",
                "message_text": "hi",
            },
            headers=[(b"x-internal-secret", b"s\xe9cret")],
        )
        assert r_non_ascii.status_code == 401

        # Malformed persona_id must return 422 on both /logs and /latency
        r_bad_log_uuid = await client.post(
            "/internal/logs",
            json={
                "persona_id": "not-a-uuid",
                "channel": "voice",
                "session_id": "s1",
                "sender_type": "user",
                "message_text": "hi",
            },
            headers={"X-Internal-Secret": "super-secret-token"},
        )
        assert r_bad_log_uuid.status_code == 422

        r_bad_lat_uuid = await client.post(
            "/internal/latency",
            json={"persona_id": "not-a-uuid", "e2e_ms": 120.0},
            headers={"X-Internal-Secret": "super-secret-token"},
        )
        assert r_bad_lat_uuid.status_code == 422


async def test_error_redaction_rollback_and_completed_ordering(monkeypatch):
    from db.session import get_db
    from routers import chat, internal
    from services.brain import TwinBrain

    monkeypatch.setenv("INTERNAL_API_SECRET", "super-secret-token")

    app = FastAPI()
    app.include_router(chat.router)
    app.include_router(internal.router)

    class _FailOnPersonaLogDB(_FakeDB):
        async def execute(self, statement: Any, params: dict[str, Any] | None = None):
            sql = str(statement)
            bound = dict(params or {})
            if "INSERT INTO conversation_logs" in sql and bound.get("sender_type") == "persona":
                raise RuntimeError("SECRET_DB_PASSWORD leaked in stack")
            return await super().execute(statement, params)

    async def _no_mem(_db, _pid, _q, limit=4):
        return []

    async def _ok_gemini(_sys, _hist, _user):
        yield '<mood name="happy" intensity="0.7" /> Hello there friend!'

    async def _boom_gemini(_sys, _hist, _user):
        raise RuntimeError("SECRET_PROVIDER_KEY=sk-123")
        yield ""  # pragma: no cover

    async def _both_fail_gemini(_sys, _hist, _user):
        raise genai_errors.APIError(429, {"error": {"message": "QUOTA"}})
        yield ""  # pragma: no cover

    async def _both_fail_groq(_sys, _hist, _user):
        raise RuntimeError("GROQ_INTERNAL_SECRET_DETAIL")
        yield ""  # pragma: no cover

    # 1. Failing persona log insert keeps completed=False, rolls back DB, emits generic SSE error
    db_log_fail = _FailOnPersonaLogDB(personas=[_sample_persona()])

    async def _override_log_fail():
        yield db_log_fail

    app.dependency_overrides[get_db] = _override_log_fail
    app.dependency_overrides[chat.get_session_factory] = lambda: db_log_fail.spawn_session
    app.dependency_overrides[chat.get_brain] = lambda: TwinBrain(
        search_fn=_no_mem,
        gemini_stream_fn=_ok_gemini,
    )

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        r_sse_fail = await client.post(
            "/api/twin/chat/stream",
            json={"persona_handle": "harshal", "message": "hi"},
        )
        assert r_sse_fail.status_code == 200
        events = _parse_sse(r_sse_fail.text)
        assert any(name == "done" for name, _ in events)
        assert "SECRET_DB_PASSWORD" not in r_sse_fail.text
        assert db_log_fail.rollbacks == 0
        assert sum(s.rollbacks for s in db_log_fail.opened_sessions) == 1
        assert all(s.closed for s in db_log_fail.opened_sessions)

        # 2. Non-streaming /api/twin/chat redacts TwinBrainError detail on 503
        db_ok = _FakeDB(personas=[_sample_persona()])

        async def _override_ok():
            yield db_ok

        app.dependency_overrides[get_db] = _override_ok
        app.dependency_overrides[chat.get_brain] = lambda: TwinBrain(
            search_fn=_no_mem,
            gemini_stream_fn=_both_fail_gemini,
            groq_stream_fn=_both_fail_groq,
            primary_provider="gemini",
        )
        r_503 = await client.post(
            "/api/twin/chat",
            json={"persona_handle": "harshal", "message": "hi"},
        )
        assert r_503.status_code == 503
        assert r_503.json()["detail"] == "Unable to generate a response right now."
        assert "GROQ_INTERNAL_SECRET_DETAIL" not in r_503.text

        # 3. /internal/brain/stream emits generic NDJSON error line on LLM exception
        #    without touching or rolling back any DB session during LLM streaming
        db_ndjson = _FakeDB(personas=[_sample_persona()])

        async def _override_ndjson():
            yield db_ndjson

        app.dependency_overrides[get_db] = _override_ndjson
        app.dependency_overrides[internal.get_session_factory] = lambda: db_ndjson.spawn_session
        app.dependency_overrides[internal.get_brain] = lambda: TwinBrain(
            search_fn=_no_mem,
            gemini_stream_fn=_boom_gemini,
        )
        r_ndjson = await client.post(
            "/internal/brain/stream",
            json={"persona_handle": "harshal", "message": "hi", "channel": "voice"},
            headers={"X-Internal-Secret": "super-secret-token"},
        )
        assert r_ndjson.status_code == 200
        lines = [json.loads(line) for line in r_ndjson.text.splitlines() if line.strip()]
        assert lines == [{"type": "error", "detail": "Brain stream failed."}]
        assert "sk-123" not in r_ndjson.text
        assert db_ndjson.rollbacks == 0
        assert all(s.closed for s in db_ndjson.opened_sessions)


async def test_chat_stream_disconnect_during_tts_skips_sentence():
    from routers import chat
    from services.brain import TwinBrain

    db = _FakeDB(personas=[_sample_persona()])

    async def _no_mem(_db, _pid, _q, limit=4):
        return []

    async def _gemini(_sys, _hist, _user):
        yield '<mood name="happy" intensity="0.7" /> '
        yield "Hello there friend, nice to meet you today."

    disconnected = False

    async def _slow_tts(_sentence_text: str, _persona: Any):
        nonlocal disconnected
        disconnected = True
        return {"audio_b64": "should-not-emit", "phonemes": []}

    class _FlipDisconnectRequest:
        async def is_disconnected(self) -> bool:
            return disconnected

    req = chat.ChatRequest(
        persona_handle="harshal",
        message="Speak then disconnect",
        channel="web",
        session_id="tts-disc",
        speak=True,
    )
    brain = TwinBrain(search_fn=_no_mem, gemini_stream_fn=_gemini)
    streaming_resp = await chat.chat_stream(
        req,
        request=_FlipDisconnectRequest(),  # type: ignore[arg-type]
        db=db,
        brain=brain,
        tts_fn=_slow_tts,
        session_factory=db.spawn_session,
    )
    raw = "".join(
        [
            chunk.decode() if isinstance(chunk, bytes) else chunk
            async for chunk in streaming_resp.body_iterator
        ]
    )
    events = _parse_sse(raw)
    assert disconnected is True
    assert all(name != "sentence" for name, _ in events)
    assert "should-not-emit" not in raw


async def test_groq_fallback_first_token_timeout():
    from services.brain import TwinBrain, TwinBrainError

    groq_closed = False

    async def _no_mem(_db, _pid, _q, limit=4):
        return []

    async def _gemini_429(_sys, _hist, _user):
        raise genai_errors.APIError(429, {"error": {"message": "RESOURCE_EXHAUSTED"}})
        yield ""  # pragma: no cover

    async def _groq_stalled(_sys, _hist, _user):
        nonlocal groq_closed
        try:
            await asyncio.sleep(5.0)
            yield "never arrives"
        finally:
            groq_closed = True

    brain = TwinBrain(
        search_fn=_no_mem,
        gemini_stream_fn=_gemini_429,
        groq_stream_fn=_groq_stalled,
        groq_first_token_timeout_s=0.05,
        primary_provider="gemini",
    )
    with pytest.raises(TwinBrainError, match="Both Gemini and Groq failed"):
        async for _ in brain.respond(_FakeDB(), _sample_persona(), [], "hi", "web", "s-to"):
            pass
    assert groq_closed is True


async def test_streaming_generators_never_reuse_closed_request_db():
    from routers import chat, internal
    from services.brain import TwinBrain

    class _OpenRequest:
        async def is_disconnected(self) -> bool:
            return False

    # 1. /api/twin/chat/stream: close request DB right after StreamingResponse is returned
    chat_request_db = _FakeDB(personas=[_sample_persona()])
    chat_rag_closed_before_llm: list[bool] = []

    async def _chat_search(search_db, _pid, _q, limit=4):
        assert search_db is not chat_request_db
        assert search_db.closed is False
        return [_make_memory()]

    async def _chat_gemini(_sys, _hist, _user):
        # rag_db must already be closed before LLM streaming begins
        chat_rag_closed_before_llm.append(all(s.closed for s in chat_request_db.opened_sessions))
        yield '<mood name="happy" intensity="0.7" /> '
        yield "Streamed safely without holding request DB."

    chat_resp = await chat.chat_stream(
        chat.ChatRequest(
            persona_handle="harshal",
            message="Hello after close",
            channel="web",
            session_id="closed-sse",
        ),
        request=_OpenRequest(),  # type: ignore[arg-type]
        db=chat_request_db,
        brain=TwinBrain(search_fn=_chat_search, gemini_stream_fn=_chat_gemini),
        tts_fn=None,
        session_factory=chat_request_db.spawn_session,
    )
    # Simulate FastAPI closing Depends(get_db) before iterating StreamingResponse
    await chat_request_db.close()

    sse_raw = "".join(
        [
            chunk.decode() if isinstance(chunk, bytes) else chunk
            async for chunk in chat_resp.body_iterator
        ]
    )
    sse_events = _parse_sse(sse_raw)
    assert sse_events[-1][0] == "done"
    assert chat_rag_closed_before_llm == [True]
    assert len(chat_request_db.opened_sessions) == 2
    assert all(s.closed for s in chat_request_db.opened_sessions)
    assert [row["sender_type"] for row in chat_request_db.conversation_logs] == ["user", "persona"]

    # 2. /internal/brain/stream: close request DB right after StreamingResponse is returned
    internal_request_db = _FakeDB(personas=[_sample_persona()])
    internal_rag_closed_before_llm: list[bool] = []

    async def _internal_search(search_db, _pid, _q, limit=4):
        assert search_db is not internal_request_db
        assert search_db.closed is False
        return []

    async def _internal_gemini(_sys, _hist, _user):
        internal_rag_closed_before_llm.append(
            all(s.closed for s in internal_request_db.opened_sessions)
        )
        yield '<mood name="warm" intensity="0.6" /> '
        yield "Internal NDJSON safe."

    ndjson_resp = await internal.internal_brain_stream(
        internal.InternalBrainRequest(
            persona_handle="harshal",
            message="Voice after close",
            channel="voice",
            session_id="closed-ndjson",
        ),
        request=_OpenRequest(),  # type: ignore[arg-type]
        db=internal_request_db,
        brain=TwinBrain(search_fn=_internal_search, gemini_stream_fn=_internal_gemini),
        session_factory=internal_request_db.spawn_session,
    )
    await internal_request_db.close()

    ndjson_raw = "".join(
        [
            chunk.decode() if isinstance(chunk, bytes) else chunk
            async for chunk in ndjson_resp.body_iterator
        ]
    )
    ndjson_lines = [json.loads(line) for line in ndjson_raw.splitlines() if line.strip()]
    assert ndjson_lines[-1]["type"] == "done"
    assert internal_rag_closed_before_llm == [True]
    # 1 session for RAG, plus optional 2nd short-lived session for unanswered_questions flywheel persist.
    assert len(internal_request_db.opened_sessions) in (1, 2)
    assert all(s.closed for s in internal_request_db.opened_sessions)


def test_voice_prompt_adaptive_groq_reasoning_and_fast_first_chunk():
    from services.brain import _build_groq_kwargs, build_system_prompt
    from services.sentence_splitter import SentenceBuffer

    prompt = build_system_prompt(_sample_persona(), [], "voice")
    assert "multi-sentence explanations" in prompt
    assert "Reply in 1-2 short spoken sentences" not in prompt

    assert _build_groq_kwargs("openai/gpt-oss-120b") == {"reasoning_effort": "low"}
    assert _build_groq_kwargs("llama-3.3-70b-versatile") == {}

    buf = SentenceBuffer(fast_first_chunk=True)
    # First chunk splits cleanly at a clause comma once >= 36 chars.
    first = buf.push("Sure thing, when you look closely at how real-time audio works, ")
    assert first == ["Sure thing, when you look closely at how real-time audio works,"]
    # Subsequent chunk waits for a true sentence terminator rather than splitting on commas.
    second = buf.push("it uses small frames, steady clocks, ")
    assert second == []
    third = buf.push("and smart buffering to sound crisp. ")
    assert third == ["it uses small frames, steady clocks, and smart buffering to sound crisp."]
