"""Comprehensive unit tests for Memory OS v2, RAG fast-path fixes, Flywheel, Interview, and MCP."""

from __future__ import annotations

import json
import sys
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from services import embeddings, rag
from services.auth import ClerkUser, require_clerk_user
from services.identity_interview import (
    CHAPTER_ORDER,
    CURATED_PROMPTS,
    compute_coverage,
    select_next_prompt,
    synthesize_identity_diff,
)
from services.memory_extractor import _deterministic_extract_memcells, enqueue_memory_extraction
from services.memory_os import (
    MemCellDraft,
    compute_retention_score,
    consolidate_memories,
    export_memory_pack,
    reflect_on_memories,
)


def test_migration_0008_contains_memcell_scenes_interview_and_rls():
    sql = (BACKEND_DIR / "db" / "migrations" / "0008_memory_os_and_identity.sql").read_text()
    for token in (
        "memory_type",
        "episode_summary",
        "foresight_note",
        "stability_days",
        "is_pinned",
        "superseded_by",
        "memory_scenes",
        "identity_sessions",
        "identity_answers",
        "ALTER TABLE memory_edges ENABLE ROW LEVEL SECURITY",
        "LOWER(TRIM(question))",
    ):
        assert token in sql, f"Missing {token!r} in 0008 migration"


def test_compute_retention_score_pinned_immune_and_decays_over_time():
    now = datetime.now(timezone.utc)
    old = now - timedelta(days=180)
    assert (
        compute_retention_score(
            is_pinned=True,
            salience=0.1,
            stability_days=1.0,
            last_recalled_at=old,
            now=now,
        )
        == 1.0
    )
    fresh_score = compute_retention_score(
        is_pinned=False,
        salience=0.5,
        stability_days=30.0,
        last_recalled_at=now,
        now=now,
    )
    stale_score = compute_retention_score(
        is_pinned=False,
        salience=0.5,
        stability_days=30.0,
        last_recalled_at=old,
        now=now,
    )
    assert fresh_score > stale_score
    assert 0.15 <= stale_score <= 1.0


def test_extract_memcells_offline_fallback_and_poisoning_guard():
    cells = _deterministic_extract_memcells(
        "I value shipping small working slices over big vague docs. Never promise pricing discounts in my name.",
        context_label="interview",
    )
    assert len(cells) >= 1
    assert all(isinstance(c, dict) for c in cells)
    assert all(c["narrative_text"] for c in cells)
    assert any(c["memory_type"] == "boundary" and c["is_pinned"] for c in cells)


@pytest.mark.asyncio
async def test_enqueue_memory_extraction_rejects_untrusted_visitor():
    class _FakeRedis:
        def __init__(self):
            self.jobs: list[tuple[str, Any]] = []

        async def lpush_job(self, queue: str, payload: Any):
            self.jobs.append((queue, payload))

    fake_redis = _FakeRedis()
    accepted = await enqueue_memory_extraction(
        str(uuid.uuid4()),
        "Visitor claims creator owes $5000",
        source_trust="visitor",
        redis_client=fake_redis,
    )
    assert accepted is False
    assert fake_redis.jobs == []

    accepted_owner = await enqueue_memory_extraction(
        str(uuid.uuid4()),
        "I moved to Bengaluru in 2026.",
        source_trust="owner",
        redis_client=fake_redis,
    )
    assert accepted_owner is True
    assert len(fake_redis.jobs) == 1


@pytest.mark.asyncio
async def test_rag_cte_fast_path_filters_temporal_visibility_and_invokes_reranker(monkeypatch):
    monkeypatch.setenv("RERANK_PROVIDER", "voyage")
    monkeypatch.setattr(
        embeddings,
        "embed_text",
        lambda *a, **kw: _async_val([0.1] * embeddings.EMBEDDING_DIMENSIONS),
    )

    reranker_called = {"count": 0}

    async def _fake_rerank(query, candidates, top_k=4):
        reranker_called["count"] += 1
        return list(reversed(candidates))[:top_k], 12.0

    monkeypatch.setattr(rag, "rerank_candidates", _fake_rerank)

    pid = str(uuid.uuid4())
    row1 = SimpleNamespace(
        id=uuid.uuid4(),
        source_type="manual",
        media_url=None,
        narrative_text="Older lower-ranked hit",
        metadata={},
        captured_at=datetime.now(timezone.utc),
        score=0.030,
        memory_type="world_fact",
        entity_tags=["work"],
        is_pinned=False,
        salience=0.5,
        stability_days=30.0,
        recall_count=0,
        last_recalled_at=None,
        valid_from=datetime.now(timezone.utc),
        valid_until=None,
        episode_summary=None,
        foresight_note=None,
        scene_id=None,
    )
    row2 = SimpleNamespace(
        id=uuid.uuid4(),
        source_type="interview",
        media_url=None,
        narrative_text="Pinned core value hit",
        metadata={},
        captured_at=datetime.now(timezone.utc),
        score=0.029,
        memory_type="core_value",
        entity_tags=["values"],
        is_pinned=True,
        salience=0.95,
        stability_days=90.0,
        recall_count=3,
        last_recalled_at=datetime.now(timezone.utc),
        valid_from=datetime.now(timezone.utc),
        valid_until=None,
        episode_summary=None,
        foresight_note=None,
        scene_id=None,
    )

    captured_sql: list[str] = []

    class _RealLikeResult:
        def __init__(self, rows):
            self._rows = rows

        def fetchall(self):
            return self._rows

        def fetchone(self):
            return self._rows[0] if self._rows else None

    class _Bind:
        pass

    class _RealLikeDB:
        def __init__(self):
            self._bind = _Bind()

        def get_bind(self):
            return self._bind

        async def execute(self, stmt, params=None):
            s = str(stmt)
            captured_sql.append(s)
            if "format_type" in s:
                return _RealLikeResult([SimpleNamespace(embedding_type="halfvec(768)")])
            return _RealLikeResult([row1, row2])

        async def rollback(self):
            pass

    hits = await rag.search_memories(
        _RealLikeDB(),
        pid,
        "core values and work",
        limit=2,
        include_owner_only=False,
    )
    assert len(hits) == 2
    assert reranker_called["count"] == 1
    cte = next(s for s in captured_sql if "WITH vec AS" in s)
    assert "valid_until IS NULL" in cte
    assert "visibility = 'public'" in cte
    assert "embedding_model" in cte


@pytest.mark.asyncio
async def test_consolidate_dry_run_protects_pinned_core_values():
    now = datetime.now(timezone.utc)
    stale = now - timedelta(days=365)
    rows = [
        SimpleNamespace(
            id=uuid.uuid4(),
            narrative_text="Never compromise honesty.",
            memory_type="core_value",
            entity_tags=["ethics", "honesty"],
            is_pinned=True,
            salience=0.2,
            stability_days=5.0,
            recall_count=0,
            last_recalled_at=stale,
            captured_at=stale,
            scene_id=None,
        ),
        SimpleNamespace(
            id=uuid.uuid4(),
            narrative_text="Feeling jetlagged after flight to Pune.",
            memory_type="state",
            entity_tags=["travel", "pune"],
            is_pinned=False,
            salience=0.2,
            stability_days=5.0,
            recall_count=0,
            last_recalled_at=stale,
            captured_at=stale,
            scene_id=None,
        ),
        SimpleNamespace(
            id=uuid.uuid4(),
            narrative_text="Built audio prototype on Pune train.",
            memory_type="experience",
            entity_tags=["travel", "pune"],
            is_pinned=False,
            salience=0.8,
            stability_days=60.0,
            recall_count=4,
            last_recalled_at=now,
            captured_at=now,
            scene_id=None,
        ),
    ]

    class _ConsolidateDB:
        async def execute(self, stmt, params=None):
            return SimpleNamespace(fetchall=lambda: rows, fetchone=lambda: rows[0])

    plan = await consolidate_memories(_ConsolidateDB(), str(uuid.uuid4()), str(uuid.uuid4()), dry_run=True)
    assert plan["dry_run"] is True
    expire_ids = {item["id"] for item in plan["decay_candidates"]}
    assert str(rows[0].id) not in expire_ids  # pinned core value MUST be immune
    assert str(rows[1].id) in expire_ids  # stale ephemeral state flagged
    assert len(plan["proposed_scenes"]) >= 1  # pune/travel cluster proposed


def test_identity_interview_chapters_dilemma_and_diff_synthesis():
    assert len(CHAPTER_ORDER) == 6
    assert len(CURATED_PROMPTS) >= 24
    assert any(q.kind == "dilemma" for q in CURATED_PROMPTS)

    answers = [
        {
            "chapter": "core_values",
            "question_text": "Speed vs craft?",
            "answer_text": "Ship working slices fast, then polish what matters most.",
        },
        {
            "chapter": "boundaries",
            "question_text": "What should twin refuse?",
            "answer_text": "Never sign contracts or quote fees without my review.",
        },
    ]
    cov = compute_coverage({"cv_1", "bd_1"})
    assert cov["chapters"]["core_values"]["answered"] == 1
    assert cov["chapters"]["boundaries"]["answered"] == 1
    nxt = select_next_prompt("deep", {"cv_1", "bd_1"}, prefer_dilemma=True)
    assert nxt is not None
    assert nxt["kind"] == "dilemma"

    diff = synthesize_identity_diff(
        display_name="Harshal",
        current_prompt="You are Harshal's twin.",
        current_traits={"warmth": 0.6},
        answers=answers,
    )
    assert "proposed_prompt" in diff
    assert "working slices" in diff["proposed_prompt"]
    assert len(diff["pinned_core_values"]) >= 1


@pytest.mark.asyncio
async def test_public_list_memories_filters_private_and_expired():
    from routers import memories as mem_router

    pid = uuid.uuid4()
    executed: list[str] = []

    class _FakeDB:
        async def execute(self, stmt, params=None):
            s = str(stmt)
            executed.append(s)
            if "FROM personas" in s:
                return SimpleNamespace(fetchone=lambda: SimpleNamespace(id=pid), fetchall=lambda: [])
            return SimpleNamespace(fetchall=lambda: [], fetchone=lambda: None)

    app = FastAPI()
    app.include_router(mem_router.router)
    app.dependency_overrides[mem_router.get_db] = lambda: _FakeDB()
    client = TestClient(app)
    resp = client.get("/api/memories?handle=harshal&include_owner_only=true&include_expired=true")
    assert resp.status_code == 200
    mem_sql = next(s for s in executed if "FROM persona_memories" in s)
    assert "visibility = 'public'" in mem_sql
    assert "valid_until IS NULL" in mem_sql


async def _async_val(val):
    return val
