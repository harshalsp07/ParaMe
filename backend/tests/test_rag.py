from __future__ import annotations

import importlib.util
import math
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
BACKEND_DIR = REPO_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))


def _load_seed_embeddings_module():
    script_path = REPO_ROOT / "tools" / "seed_embeddings.py"
    spec = importlib.util.spec_from_file_location("seed_embeddings", script_path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class _FakeResult:
    def __init__(self, rows: list[Any]):
        self._rows = rows

    def fetchall(self) -> list[Any]:
        return list(self._rows)

    def fetchone(self) -> Any:
        return self._rows[0] if self._rows else None


class _FakeSavepoint:
    def __init__(self, session: "_FakeAsyncSession"):
        self._session = session

    async def __aenter__(self):
        self._session.savepoints += 1
        return self

    async def __aexit__(self, exc_type, exc, tb):
        return False


class _FakeAsyncSession:
    """Minimal fake AsyncSession simulating persona_memories queries."""

    def __init__(
        self,
        memories: list[dict[str, Any]],
        *,
        vector_order: dict[str, list[str]] | None = None,
        fts_order: dict[str, list[str]] | None = None,
        embedding_type: str = "halfvec(768)",
        fail_vector: bool = False,
    ):
        self.memories = memories
        self.vector_order = vector_order or {}
        self.fts_order = fts_order or {}
        self.embedding_type = embedding_type
        self.fail_vector = fail_vector
        self.executed: list[tuple[str, dict[str, Any]]] = []
        self.savepoints = 0

    def begin_nested(self) -> _FakeSavepoint:
        return _FakeSavepoint(self)

    async def execute(self, statement: Any, params: dict[str, Any] | None = None) -> _FakeResult:
        sql = str(statement)
        bound = dict(params or {})
        self.executed.append((sql, bound))

        if "pg_attribute" in sql:
            return _FakeResult([SimpleNamespace(embedding_type=self.embedding_type)])

        if "embedding <=>" in sql:
            if self.fail_vector:
                raise RuntimeError("operator does not exist: vector <=> halfvec")
            persona_id = bound["persona_id"]
            allowed = {m["id"] for m in self.memories if m["persona_id"] == persona_id and m.get("embedding") is not None}
            ids = [doc_id for doc_id in self.vector_order.get(persona_id, []) if doc_id in allowed]
            return _FakeResult([SimpleNamespace(id=doc_id) for doc_id in ids[: bound["candidate_limit"]]])

        if "websearch_to_tsquery" in sql:
            persona_id = bound["persona_id"]
            allowed = {m["id"] for m in self.memories if m["persona_id"] == persona_id}
            ids = [doc_id for doc_id in self.fts_order.get(persona_id, []) if doc_id in allowed]
            return _FakeResult([SimpleNamespace(id=doc_id) for doc_id in ids[: bound["candidate_limit"]]])

        if "FROM persona_memories" in sql and "narrative_text" in sql:
            persona_id = bound["persona_id"]
            # Expanding bindparam expands into ids_1, ids_2, ... or passes "ids".
            if "ids" in bound:
                wanted = {str(v) for v in bound["ids"]}
            else:
                wanted = {str(v) for k, v in bound.items() if k.startswith("ids_")}
            rows = [
                SimpleNamespace(
                    id=m["id"],
                    source_type=m["source_type"],
                    media_url=m.get("media_url"),
                    narrative_text=m["narrative_text"],
                    metadata=m.get("metadata", {}),
                    captured_at=m.get("captured_at"),
                )
                for m in self.memories
                if m["persona_id"] == persona_id and str(m["id"]) in wanted
            ]
            return _FakeResult(rows)

        raise AssertionError(f"Unexpected SQL executed: {sql}")


class _FakeAsyncPGConn:
    """Minimal fake asyncpg connection for tools/seed_embeddings.py tests."""

    def __init__(self, rows: list[dict[str, Any]], embedding_type: str = "halfvec(768)"):
        self.rows = [dict(row) for row in rows]
        self.embedding_type = embedding_type
        self.queries: list[tuple[str, tuple[Any, ...]]] = []

    async def fetchval(self, sql: str, *args: Any) -> Any:
        self.queries.append((sql, args))
        if "pg_attribute" in sql:
            return self.embedding_type
        raise AssertionError(f"Unexpected fetchval SQL: {sql}")

    async def fetch(self, sql: str, *args: Any) -> list[dict[str, Any]]:
        self.queries.append((sql, args))
        if "narrative_text LIKE" in sql:
            needle = args[0].strip("%")
            return [
                {"id": r["id"], "narrative_text": r["narrative_text"]}
                for r in self.rows
                if needle in r["narrative_text"]
            ]
        if "WHERE embedding IS NULL" in sql:
            return [
                {"id": r["id"], "narrative_text": r["narrative_text"]}
                for r in self.rows
                if r["embedding"] is None
            ]
        raise AssertionError(f"Unexpected fetch SQL: {sql}")

    async def execute(self, sql: str, *args: Any) -> str:
        self.queries.append((sql, args))
        if "SET narrative_text =" in sql and "embedding = NULL" in sql:
            new_text, row_id = args
            for r in self.rows:
                if r["id"] == row_id:
                    r["narrative_text"] = new_text
                    r["embedding"] = None
                    return "UPDATE 1"
            return "UPDATE 0"
        if "SET embedding = CAST(" in sql:
            vector_str, row_id = args
            for r in self.rows:
                if r["id"] == row_id:
                    r["embedding"] = vector_str
                    return "UPDATE 1"
            return "UPDATE 0"
        raise AssertionError(f"Unexpected execute SQL: {sql}")


def test_rrf_ranks_doc_in_both_lists_first():
    from services.rag import rrf_fuse

    # doc_b appears in both lists at rank 2 -> 1/62 + 1/62 ≈ 0.03226
    # doc_a appears only in vector at rank 1 -> 1/61 ≈ 0.01639
    # doc_c appears only in FTS at rank 1 -> 1/61 ≈ 0.01639
    fused = rrf_fuse(
        vector_ids=["doc_a", "doc_b", "doc_a"],  # duplicate doc_a must not double-score
        fts_ids=["doc_c", "doc_b", "doc_b"],     # duplicate doc_b must not triple-score
        k=60,
        limit=3,
    )

    assert [doc_id for doc_id, _ in fused] == ["doc_b", "doc_a", "doc_c"]
    assert math.isclose(fused[0][1], (1.0 / 62) + (1.0 / 62), rel_tol=1e-9)
    assert math.isclose(fused[1][1], 1.0 / 61, rel_tol=1e-9)
    assert math.isclose(fused[2][1], 1.0 / 61, rel_tol=1e-9)


def test_rrf_edge_cases():
    from services.rag import rrf_fuse

    assert rrf_fuse([], [], limit=4) == []
    assert rrf_fuse(["a"], ["b"], limit=0) == []
    with pytest.raises(ValueError, match="k must be positive"):
        rrf_fuse(["a"], ["b"], k=0, limit=4)


async def test_embed_failure_returns_none_not_zero_vector(monkeypatch):
    from services import embeddings

    # 1. Missing GEMINI_API_KEY
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    assert await embeddings.embed_text("hello world") is None

    # 2. Empty / whitespace text
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    assert await embeddings.embed_text("   ") is None

    # Helper to stub genai.Client
    class _FakeClient:
        def __init__(self, *, api_key: str, handler):
            self.api_key = api_key
            self.calls: list[dict[str, Any]] = []
            self.closed = False
            self._handler = handler
            self.aio = SimpleNamespace(
                models=SimpleNamespace(embed_content=self._embed_content),
                aclose=self._aclose,
            )

        async def _embed_content(self, *, model: str, contents: str, config: Any):
            self.calls.append({"model": model, "contents": contents, "config": config})
            return await self._handler(model=model, contents=contents, config=config)

        async def _aclose(self):
            self.closed = True

    created: list[_FakeClient] = []

    def _install(handler):
        created.clear()

        def _factory(*, api_key: str):
            client = _FakeClient(api_key=api_key, handler=handler)
            created.append(client)
            return client

        monkeypatch.setattr(embeddings.genai, "Client", _factory)

    # 3. API raises
    async def _raise(**_kwargs):
        raise RuntimeError("boom")

    _install(_raise)
    assert await embeddings.embed_text("query") is None
    assert created[-1].closed is True

    # 4. Empty embeddings list
    async def _empty(**_kwargs):
        return SimpleNamespace(embeddings=[])

    _install(_empty)
    assert await embeddings.embed_text("query") is None

    # 5. Wrong dimensionality
    async def _wrong_dim(**_kwargs):
        return SimpleNamespace(embeddings=[SimpleNamespace(values=[0.1, 0.2, 0.3])])

    _install(_wrong_dim)
    assert await embeddings.embed_text("query") is None

    # 6. Non-finite values (NaN / Inf)
    async def _nan(**_kwargs):
        vals = [0.1] * 768
        vals[10] = float("nan")
        return SimpleNamespace(embeddings=[SimpleNamespace(values=vals)])

    _install(_nan)
    assert await embeddings.embed_text("query") is None

    async def _inf(**_kwargs):
        vals = [0.1] * 768
        vals[42] = float("inf")
        return SimpleNamespace(embeddings=[SimpleNamespace(values=vals)])

    _install(_inf)
    assert await embeddings.embed_text("query") is None

    # 7. Happy path returns exact 768 floats and requests gemini-embedding-001
    expected = [0.001 * i for i in range(768)]

    async def _ok(**_kwargs):
        return SimpleNamespace(embeddings=[SimpleNamespace(values=expected)])

    _install(_ok)
    result = await embeddings.embed_text("  Kyoto shrines  ", task_type="RETRIEVAL_DOCUMENT")
    assert result == expected
    assert len(result) == 768
    assert created[-1].api_key == "test-key"
    assert created[-1].closed is True
    call = created[-1].calls[0]
    assert call["model"] == "gemini-embedding-001"
    assert call["contents"] == "Kyoto shrines"
    assert call["config"].task_type == "RETRIEVAL_DOCUMENT"
    assert call["config"].output_dimensionality == 768


async def test_search_memories_falls_back_to_fts_when_embedding_fails(monkeypatch):
    from services import embeddings, rag

    async def _fail_embed(_text: str, task_type: str = "RETRIEVAL_QUERY"):
        return None

    monkeypatch.setattr(embeddings, "embed_text", _fail_embed)
    rag.reset_embedding_cast_cache()

    memories = [
        {
            "id": "m1",
            "persona_id": "p1",
            "source_type": "bio",
            "media_url": None,
            "narrative_text": "Visited Kyoto shrines in Japan.",
            "metadata": {"location": "Kyoto"},
            "captured_at": "2025-11-01T00:00:00Z",
            "embedding": [0.1] * 768,
        },
    ]
    db = _FakeAsyncSession(memories, fts_order={"p1": ["m1"]})

    hits = await rag.search_memories(db, "p1", "Kyoto shrines", limit=4)

    assert len(hits) == 1
    assert isinstance(hits[0], rag.MemoryHit)
    assert hits[0].id == "m1"
    assert hits[0].narrative_text == "Visited Kyoto shrines in Japan."
    assert math.isclose(hits[0].score, 1.0 / 61, rel_tol=1e-9)
    assert all("embedding <=>" not in sql for sql, _ in db.executed)
    assert any("websearch_to_tsquery" in sql for sql, _ in db.executed)


async def test_search_memories_falls_back_to_fts_when_vector_query_errors(monkeypatch):
    from services import embeddings, rag

    async def _ok_embed(_text: str, task_type: str = "RETRIEVAL_QUERY"):
        return [0.25] * 768

    monkeypatch.setattr(embeddings, "embed_text", _ok_embed)
    rag.reset_embedding_cast_cache()

    memories = [
        {
            "id": "m1",
            "persona_id": "p1",
            "source_type": "bio",
            "media_url": None,
            "narrative_text": "Built voice pipeline.",
            "metadata": {},
            "captured_at": None,
            "embedding": [0.25] * 768,
        },
    ]
    db = _FakeAsyncSession(
        memories,
        vector_order={"p1": ["m1"]},
        fts_order={"p1": ["m1"]},
        fail_vector=True,
    )

    hits = await rag.search_memories(db, "p1", "voice pipeline", limit=4)

    assert [h.id for h in hits] == ["m1"]
    assert db.savepoints >= 1
    assert math.isclose(hits[0].score, 1.0 / 61, rel_tol=1e-9)


async def test_search_memories_filters_by_persona_id(monkeypatch):
    from services import embeddings, rag

    async def _ok_embed(_text: str, task_type: str = "RETRIEVAL_QUERY"):
        return [0.5] * 768

    monkeypatch.setattr(embeddings, "embed_text", _ok_embed)
    rag.reset_embedding_cast_cache()

    memories = [
        {
            "id": "p1-mem",
            "persona_id": "persona-1",
            "source_type": "bio",
            "media_url": None,
            "narrative_text": "Harshal's memory",
            "metadata": {},
            "captured_at": None,
            "embedding": [0.5] * 768,
        },
        {
            "id": "p2-mem",
            "persona_id": "persona-2",
            "source_type": "bio",
            "media_url": None,
            "narrative_text": "Other person's secret memory",
            "metadata": {},
            "captured_at": None,
            "embedding": [0.5] * 768,
        },
    ]
    db = _FakeAsyncSession(
        memories,
        # Intentionally include p2-mem in p1's simulated candidate lists to verify SQL filtering.
        vector_order={"persona-1": ["p2-mem", "p1-mem"], "persona-2": ["p2-mem"]},
        fts_order={"persona-1": ["p2-mem", "p1-mem"], "persona-2": ["p2-mem"]},
    )

    hits = await rag.search_memories(db, "persona-1", "secret", limit=4)

    assert [h.id for h in hits] == ["p1-mem"]
    for sql, params in db.executed:
        if "persona_memories" in sql and "pg_attribute" not in sql:
            assert params["persona_id"] == "persona-1"

    # Also verify valid UUID strings are coerced to uuid.UUID for asyncpg compatibility.
    import uuid
    p_uuid = uuid.uuid4()
    m_uuid = uuid.uuid4()
    db_uuid = _FakeAsyncSession(
        [
            {
                "id": m_uuid,
                "persona_id": p_uuid,
                "source_type": "bio",
                "media_url": None,
                "narrative_text": "UUID memory",
                "metadata": {},
                "captured_at": None,
                "embedding": [0.5] * 768,
            }
        ],
        vector_order={p_uuid: [m_uuid]},
        fts_order={p_uuid: [m_uuid]},
    )
    uuid_hits = await rag.search_memories(db_uuid, str(p_uuid), "uuid", limit=4)
    assert [h.id for h in uuid_hits] == [str(m_uuid)]
    for sql, params in db_uuid.executed:
        if "persona_memories" in sql and "pg_attribute" not in sql:
            assert params["persona_id"] == p_uuid
            assert isinstance(params["persona_id"], uuid.UUID)
    hydrate_params = next(p for s, p in db_uuid.executed if "narrative_text" in s)
    assert hydrate_params["ids"] == [m_uuid]
    assert isinstance(hydrate_params["ids"][0], uuid.UUID)


async def test_search_memories_hybrid_fuses_and_uses_detected_cast(monkeypatch):
    from services import embeddings, rag

    async def _ok_embed(_text: str, task_type: str = "RETRIEVAL_QUERY"):
        return [0.1] * 768

    monkeypatch.setattr(embeddings, "embed_text", _ok_embed)

    memories = [
        {
            "id": "doc-a",
            "persona_id": "p1",
            "source_type": "bio",
            "media_url": None,
            "narrative_text": "A",
            "metadata": {},
            "captured_at": None,
            "embedding": [0.1] * 768,
        },
        {
            "id": "doc-b",
            "persona_id": "p1",
            "source_type": "notion",
            "media_url": "https://example.com/b",
            "narrative_text": "B",
            "metadata": {"k": "v"},
            "captured_at": None,
            "embedding": [0.2] * 768,
        },
        {
            "id": "doc-c",
            "persona_id": "p1",
            "source_type": "bio",
            "media_url": None,
            "narrative_text": "C",
            "metadata": {},
            "captured_at": None,
            "embedding": [0.3] * 768,
        },
    ]

    # halfvec(768)
    rag.reset_embedding_cast_cache()
    db_half = _FakeAsyncSession(
        memories,
        vector_order={"p1": ["doc-a", "doc-b"]},
        fts_order={"p1": ["doc-c", "doc-b"]},
        embedding_type="halfvec(768)",
    )
    hits_half = await rag.search_memories(db_half, "p1", "test query", limit=2)
    assert [h.id for h in hits_half] == ["doc-b", "doc-a"]
    vec_sql_half = next(sql for sql, _ in db_half.executed if "embedding <=>" in sql)
    assert "CAST(:vector AS halfvec)" in vec_sql_half

    # vector(768)
    rag.reset_embedding_cast_cache()
    db_vec = _FakeAsyncSession(
        memories,
        vector_order={"p1": ["doc-a", "doc-b"]},
        fts_order={"p1": ["doc-c", "doc-b"]},
        embedding_type="vector(768)",
    )
    hits_vec = await rag.search_memories(db_vec, "p1", "test query", limit=2)
    assert [h.id for h in hits_vec] == ["doc-b", "doc-a"]
    vec_sql_vec = next(sql for sql, _ in db_vec.executed if "embedding <=>" in sql)
    assert "CAST(:vector AS vector)" in vec_sql_vec


async def test_search_memories_empty_query_returns_empty(monkeypatch):
    from services import embeddings, rag

    called = False

    async def _spy(_text: str, task_type: str = "RETRIEVAL_QUERY"):
        nonlocal called
        called = True
        return [0.1] * 768

    monkeypatch.setattr(embeddings, "embed_text", _spy)
    db = _FakeAsyncSession([])
    assert await rag.search_memories(db, "p1", "   \n\t ", limit=4) == []
    assert called is False
    assert db.executed == []


async def test_rag_engine_shim_removed_and_no_legacy_genai():
    assert not (BACKEND_DIR / "services" / "rag_engine.py").exists()
    for folder in (BACKEND_DIR / "services", BACKEND_DIR / "routers"):
        for py_file in folder.glob("*.py"):
            source = py_file.read_text()
            assert "rag_engine" not in source, f"{py_file} still references rag_engine"
            assert "google.generativeai" not in source, f"{py_file} still imports google.generativeai"


async def test_seed_sql_and_seed_embeddings_cli_idempotent():
    seed_sql = (BACKEND_DIR / "db" / "seed.sql").read_text()
    assert "sub-450ms" not in seed_sql
    assert (
        "Architected a full-duplex voice pipeline using Silero VAD, Groq Whisper Turbo STT, Gemini Flash LLM, and streaming TTS."
        in seed_sql
    )

    se = _load_seed_embeddings_module()

    rows = [
        {"id": "1", "narrative_text": "Memory one", "embedding": None},
        {
            "id": "2",
            "narrative_text": "Architected a sub-450ms full-duplex voice pipeline using Silero VAD.",
            "embedding": "[0.9,0.9]",
        },
        {"id": "3", "narrative_text": "Already embedded", "embedding": "[0.1,0.2]"},
    ]
    conn = _FakeAsyncPGConn(rows)
    calls: list[tuple[str, str]] = []

    async def _fake_embed(text: str, task_type: str) -> list[float] | None:
        calls.append((text, task_type))
        return [0.01] * 768

    # Dry-run makes zero mutations and zero embedding calls
    dry_replaced = await se.replace_unverified_copy(conn, dry_run=True)
    assert dry_replaced == 1
    assert conn.rows[1]["narrative_text"] == rows[1]["narrative_text"]
    dry_backfill = await se.backfill_embeddings(conn, embed_fn=_fake_embed, dry_run=True)
    assert dry_backfill == (0, 0, 1)  # (embedded, failed, pending)
    assert calls == []

    # Real run replaces copy, resets its embedding, and embeds rows 1 and 2 as RETRIEVAL_DOCUMENT
    replaced = await se.replace_unverified_copy(conn, dry_run=False)
    assert replaced == 1
    assert "sub-450ms" not in conn.rows[1]["narrative_text"]
    assert conn.rows[1]["narrative_text"] == se.REPLACEMENT_COPY
    assert conn.rows[1]["embedding"] is None

    embedded, failed, pending = await se.backfill_embeddings(conn, embed_fn=_fake_embed, dry_run=False)
    assert (embedded, failed, pending) == (2, 0, 2)
    assert len(calls) == 2
    assert all(task_type == "RETRIEVAL_DOCUMENT" for _, task_type in calls)
    assert conn.rows[0]["embedding"] is not None
    assert conn.rows[1]["embedding"] is not None
    assert conn.rows[2]["embedding"] == "[0.1,0.2]"

    # Second run is completely idempotent
    calls.clear()
    assert await se.replace_unverified_copy(conn, dry_run=False) == 0
    assert await se.backfill_embeddings(conn, embed_fn=_fake_embed, dry_run=False) == (0, 0, 0)
    assert calls == []

    # Embedding failure leaves embedding NULL (never writes zero vector)
    conn_fail = _FakeAsyncPGConn([{"id": "9", "narrative_text": "Needs embed", "embedding": None}])

    async def _fail_embed(_text: str, _task_type: str) -> list[float] | None:
        return None

    assert await se.backfill_embeddings(conn_fail, embed_fn=_fail_embed, dry_run=False) == (0, 1, 1)
    assert conn_fail.rows[0]["embedding"] is None


@pytest.mark.asyncio
async def test_trivial_utterance_skips_rag_and_embed_cache_hits(monkeypatch):
    import uuid
    from services import embeddings, rag

    embeddings.reset_embedding_cache()
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    embed_calls = 0

    class _FakeAioModels:
        async def embed_content(self, **_kwargs):
            nonlocal embed_calls
            embed_calls += 1
            return SimpleNamespace(
                embeddings=[SimpleNamespace(values=[0.1] * embeddings.EMBEDDING_DIMENSIONS)]
            )

    class _FakeClient:
        def __init__(self, api_key: str) -> None:
            self.aio = SimpleNamespace(models=_FakeAioModels())

    monkeypatch.setattr(embeddings.genai, "Client", _FakeClient)

    assert rag.is_trivial_utterance("Hi!") is True
    assert rag.is_trivial_utterance("thanks") is True
    assert rag.is_trivial_utterance("Tell me about my Kyoto trip") is False

    # Trivial greetings bypass embeddings completely.
    hits = await rag.search_memories(None, str(uuid.uuid4()), "Hey!", limit=4)
    assert hits == []
    assert embed_calls == 0

    # Identical retrieval queries hit the in-memory LRU cache.
    v1 = await embeddings.embed_text("Favorite Kyoto spot", task_type="RETRIEVAL_QUERY")
    v2 = await embeddings.embed_text("favorite  kyoto spot", task_type="RETRIEVAL_QUERY")
    assert v1 is not None and v2 == v1
    assert embed_calls == 1
