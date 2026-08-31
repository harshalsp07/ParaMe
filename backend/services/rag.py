"""Hybrid pgvector + Postgres FTS RAG retrieval with Reciprocal Rank Fusion."""

from __future__ import annotations

import logging
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any
from weakref import WeakKeyDictionary

from sqlalchemy import bindparam, text
from sqlalchemy.ext.asyncio import AsyncSession

from services import embeddings

logger = logging.getLogger(__name__)

CANDIDATE_LIMIT = 20
RRF_K = 60
DEFAULT_VECTOR_CAST = "halfvec"
_TRIVIAL_UTTERANCES = frozenset(
    {
        "hi",
        "hey",
        "hello",
        "yo",
        "sup",
        "yes",
        "yeah",
        "yep",
        "no",
        "nope",
        "ok",
        "okay",
        "sure",
        "thanks",
        "thank you",
        "bye",
        "goodbye",
        "nice",
        "cool",
        "got it",
        "alright",
        "sounds good",
    }
)


def is_trivial_utterance(query: str) -> bool:
    """Return True for short phatic greetings/acks that do not benefit from RAG."""
    cleaned = " ".join(query.lower().strip().strip(".,!?").split())
    return cleaned in _TRIVIAL_UTTERANCES

_EMBEDDING_TYPE_SQL = text("""
    SELECT format_type(a.atttypid, a.atttypmod) AS embedding_type
    FROM pg_attribute a
    WHERE a.attrelid = to_regclass('persona_memories')
      AND a.attname = 'embedding'
      AND NOT a.attisdropped
    LIMIT 1
""")

_VECTOR_SEARCH_SQL = {
    "halfvec": text("""
        SELECT id
        FROM persona_memories
        WHERE persona_id = :persona_id
          AND embedding IS NOT NULL
        ORDER BY embedding <=> CAST(:vector AS halfvec)
        LIMIT :candidate_limit
    """),
    "vector": text("""
        SELECT id
        FROM persona_memories
        WHERE persona_id = :persona_id
          AND embedding IS NOT NULL
        ORDER BY embedding <=> CAST(:vector AS vector)
        LIMIT :candidate_limit
    """),
}

_FTS_SEARCH_SQL = text("""
    SELECT id
    FROM persona_memories
    WHERE persona_id = :persona_id
      AND fts @@ websearch_to_tsquery('english', :query)
    ORDER BY ts_rank_cd(fts, websearch_to_tsquery('english', :query)) DESC
    LIMIT :candidate_limit
""")

_HYDRATE_MEMORIES_SQL = text("""
    SELECT
        id,
        source_type,
        media_url,
        narrative_text,
        metadata,
        captured_at
    FROM persona_memories
    WHERE persona_id = :persona_id
      AND id IN :ids
""").bindparams(bindparam("ids", expanding=True))

_HYBRID_RRF_CTE_SQL = {
    "halfvec": text("""
        WITH vec AS (
            SELECT id, ROW_NUMBER() OVER (ORDER BY embedding <=> CAST(:vector AS halfvec)) AS r
            FROM persona_memories
            WHERE persona_id = :persona_id
              AND embedding IS NOT NULL
            ORDER BY embedding <=> CAST(:vector AS halfvec)
            LIMIT :candidate_limit
        ),
        fts AS (
            SELECT id, ROW_NUMBER() OVER (ORDER BY ts_rank_cd(fts, websearch_to_tsquery('english', :query)) DESC) AS r
            FROM persona_memories
            WHERE persona_id = :persona_id
              AND fts @@ websearch_to_tsquery('english', :query)
            ORDER BY ts_rank_cd(fts, websearch_to_tsquery('english', :query)) DESC
            LIMIT :candidate_limit
        ),
        fused AS (
            SELECT
                COALESCE(vec.id, fts.id) AS id,
                COALESCE(1.0 / (:rrf_k + vec.r), 0.0) + COALESCE(1.0 / (:rrf_k + fts.r), 0.0) AS score,
                COALESCE(vec.r, 999999) AS first_rank
            FROM vec
            FULL OUTER JOIN fts ON vec.id = fts.id
            ORDER BY score DESC, first_rank ASC, id ASC
            LIMIT :limit
        )
        SELECT
            m.id,
            m.source_type,
            m.media_url,
            m.narrative_text,
            m.metadata,
            m.captured_at,
            fused.score
        FROM fused
        JOIN persona_memories m
          ON m.id = fused.id
         AND m.persona_id = :persona_id
        ORDER BY fused.score DESC, fused.first_rank ASC, m.id ASC
    """),
    "vector": text("""
        WITH vec AS (
            SELECT id, ROW_NUMBER() OVER (ORDER BY embedding <=> CAST(:vector AS vector)) AS r
            FROM persona_memories
            WHERE persona_id = :persona_id
              AND embedding IS NOT NULL
            ORDER BY embedding <=> CAST(:vector AS vector)
            LIMIT :candidate_limit
        ),
        fts AS (
            SELECT id, ROW_NUMBER() OVER (ORDER BY ts_rank_cd(fts, websearch_to_tsquery('english', :query)) DESC) AS r
            FROM persona_memories
            WHERE persona_id = :persona_id
              AND fts @@ websearch_to_tsquery('english', :query)
            ORDER BY ts_rank_cd(fts, websearch_to_tsquery('english', :query)) DESC
            LIMIT :candidate_limit
        ),
        fused AS (
            SELECT
                COALESCE(vec.id, fts.id) AS id,
                COALESCE(1.0 / (:rrf_k + vec.r), 0.0) + COALESCE(1.0 / (:rrf_k + fts.r), 0.0) AS score,
                COALESCE(vec.r, 999999) AS first_rank
            FROM vec
            FULL OUTER JOIN fts ON vec.id = fts.id
            ORDER BY score DESC, first_rank ASC, id ASC
            LIMIT :limit
        )
        SELECT
            m.id,
            m.source_type,
            m.media_url,
            m.narrative_text,
            m.metadata,
            m.captured_at,
            fused.score
        FROM fused
        JOIN persona_memories m
          ON m.id = fused.id
         AND m.persona_id = :persona_id
        ORDER BY fused.score DESC, fused.first_rank ASC, m.id ASC
    """),
}

_cast_cache: WeakKeyDictionary[Any, str] = WeakKeyDictionary()


@dataclass(slots=True)
class MemoryHit:
    id: str
    source_type: str
    media_url: str | None
    narrative_text: str
    metadata: dict[str, Any]
    captured_at: str | None
    score: float

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "source_type": self.source_type,
            "media_url": self.media_url,
            "narrative_text": self.narrative_text,
            "metadata": self.metadata,
            "captured_at": self.captured_at,
            "score": self.score,
        }


def reset_embedding_cast_cache() -> None:
    """Clear cached pgvector column cast detection (primarily for tests)."""
    _cast_cache.clear()


def format_pgvector(values: Sequence[float]) -> str:
    """Format a validated 768-dim embedding as a Postgres vector/halfvec literal."""
    validated = embeddings.validate_embedding(values)
    if validated is None:
        raise ValueError(
            f"Expected {embeddings.EMBEDDING_DIMENSIONS} finite numeric embedding values"
        )
    return "[" + ",".join(str(v) for v in validated) + "]"


def rrf_fuse(
    vector_ids: list[str],
    fts_ids: list[str],
    k: int = RRF_K,
    limit: int = 4,
) -> list[tuple[str, float]]:
    """Fuse ranked document ID lists via Reciprocal Rank Fusion.

    Duplicate IDs within a single ranked list are deduplicated (keeping the
    highest rank) so a document cannot double-score within one retriever.
    """
    if k <= 0:
        raise ValueError("k must be positive")
    if limit <= 0:
        return []

    scores: dict[str, float] = {}
    first_seen: dict[str, int] = {}
    seen_order = 0

    for ranked_list in (vector_ids, fts_ids):
        deduped: list[str] = []
        seen_in_list: set[str] = set()
        for raw_id in ranked_list:
            doc_id = str(raw_id)
            if doc_id not in seen_in_list:
                seen_in_list.add(doc_id)
                deduped.append(doc_id)

        for rank, doc_id in enumerate(deduped, start=1):
            if doc_id not in first_seen:
                first_seen[doc_id] = seen_order
                seen_order += 1
            scores[doc_id] = scores.get(doc_id, 0.0) + 1.0 / (k + rank)

    ranked = sorted(
        scores.items(),
        key=lambda item: (-item[1], first_seen[item[0]], item[0]),
    )
    return ranked[:limit]


def _coerce_id_param(doc_id: str) -> Any:
    try:
        return uuid.UUID(doc_id)
    except (ValueError, TypeError, AttributeError):
        return doc_id


async def _execute_with_savepoint(
    db: AsyncSession,
    statement: Any,
    params: dict[str, Any],
) -> Any:
    begin_nested = getattr(db, "begin_nested", None)
    if callable(begin_nested):
        async with begin_nested():
            return await db.execute(statement, params)
    return await db.execute(statement, params)


async def _detect_embedding_cast(db: AsyncSession) -> str:
    bind: Any = None
    get_bind = getattr(db, "get_bind", None)
    if callable(get_bind):
        try:
            bind = get_bind()
        except Exception:
            bind = None
    if bind is not None:
        cached = _cast_cache.get(bind)
        if cached is not None:
            return cached

    try:
        result = await _execute_with_savepoint(db, _EMBEDDING_TYPE_SQL, {})
        row = result.fetchone()
        col_type = str(row.embedding_type).lower() if row and row.embedding_type else ""
    except Exception:
        logger.debug("Could not detect persona_memories.embedding type", exc_info=True)
        return DEFAULT_VECTOR_CAST

    if col_type.startswith("halfvec"):
        cast_type = "halfvec"
    elif col_type.startswith("vector"):
        cast_type = "vector"
    else:
        return DEFAULT_VECTOR_CAST

    if bind is not None:
        try:
            _cast_cache[bind] = cast_type
        except TypeError:
            pass
    return cast_type


async def _vector_candidates(
    db: AsyncSession,
    persona_id: Any,
    query_vector: Sequence[float],
    candidate_limit: int,
) -> list[str]:
    cast_type = await _detect_embedding_cast(db)
    sql = _VECTOR_SEARCH_SQL[cast_type]
    vector_literal = format_pgvector(query_vector)
    try:
        result = await _execute_with_savepoint(
            db,
            sql,
            {
                "persona_id": persona_id,
                "vector": vector_literal,
                "candidate_limit": candidate_limit,
            },
        )
        return [str(row.id) for row in result.fetchall()]
    except Exception:
        logger.warning("pgvector search failed; falling back to FTS-only", exc_info=True)
        return []


async def _fts_candidates(
    db: AsyncSession,
    persona_id: Any,
    query: str,
    candidate_limit: int,
) -> list[str]:
    try:
        result = await _execute_with_savepoint(
            db,
            _FTS_SEARCH_SQL,
            {
                "persona_id": persona_id,
                "query": query,
                "candidate_limit": candidate_limit,
            },
        )
        return [str(row.id) for row in result.fetchall()]
    except Exception:
        logger.warning("FTS search failed", exc_info=True)
        return []


async def search_memories(
    db: AsyncSession,
    persona_id: str,
    query: str,
    limit: int = 4,
) -> list[MemoryHit]:
    """Run hybrid pgvector top-20 + Postgres FTS top-20 retrieval fused with RRF.

    Gracefully degrades to FTS-only when embedding generation returns None or
    the vector query fails. Always scopes retrieval to persona_id.
    """
    if not isinstance(query, str):
        return []
    cleaned_query = query.strip()
    if not cleaned_query or limit <= 0 or is_trivial_utterance(cleaned_query):
        return []

    candidate_limit = max(CANDIDATE_LIMIT, limit)
    persona_id_param = _coerce_id_param(persona_id)
    embed_timeout = embeddings.DEFAULT_QUERY_EMBED_TIMEOUT_S
    try:
        query_vector = await embeddings.embed_text(
            cleaned_query,
            task_type="RETRIEVAL_QUERY",
            timeout_s=embed_timeout,
        )
    except TypeError:
        # Backward compatibility for test stubs accepting (text, task_type=...).
        query_vector = await embeddings.embed_text(
            cleaned_query,
            task_type="RETRIEVAL_QUERY",
        )

    # Single-RTT fast path on real SQLAlchemy engines (avoids ~8 extra cross-region RTTs).
    has_real_bind = False
    get_bind = getattr(db, "get_bind", None)
    if callable(get_bind):
        try:
            has_real_bind = get_bind() is not None
        except Exception:
            has_real_bind = False

    if has_real_bind and query_vector is not None:
        cast_type = await _detect_embedding_cast(db)
        cte_sql = _HYBRID_RRF_CTE_SQL[cast_type]
        vector_literal = format_pgvector(query_vector)
        try:
            result = await db.execute(
                cte_sql,
                {
                    "persona_id": persona_id_param,
                    "vector": vector_literal,
                    "query": cleaned_query,
                    "candidate_limit": candidate_limit,
                    "rrf_k": RRF_K,
                    "limit": limit,
                },
            )
            hits: list[MemoryHit] = []
            for row in result.fetchall():
                captured_at = None
                if row.captured_at is not None:
                    captured_at = (
                        row.captured_at.isoformat()
                        if hasattr(row.captured_at, "isoformat")
                        else str(row.captured_at)
                    )
                metadata = dict(row.metadata) if isinstance(row.metadata, Mapping) else {}
                hits.append(
                    MemoryHit(
                        id=str(row.id),
                        source_type=row.source_type,
                        media_url=row.media_url,
                        narrative_text=row.narrative_text,
                        metadata=metadata,
                        captured_at=captured_at,
                        score=float(row.score),
                    )
                )
            return hits
        except Exception:
            logger.warning("Combined hybrid RRF CTE failed; falling back to split search", exc_info=True)
            rollback = getattr(db, "rollback", None)
            if callable(rollback):
                await rollback()

    vector_ids: list[str] = []
    if query_vector is not None:
        vector_ids = await _vector_candidates(db, persona_id_param, query_vector, candidate_limit)

    fts_ids = await _fts_candidates(db, persona_id_param, cleaned_query, candidate_limit)

    fused = rrf_fuse(vector_ids, fts_ids, k=RRF_K, limit=limit)
    if not fused:
        return []

    id_params = [_coerce_id_param(doc_id) for doc_id, _ in fused]
    result = await db.execute(
        _HYDRATE_MEMORIES_SQL,
        {
            "persona_id": persona_id_param,
            "ids": id_params,
        },
    )
    rows_by_id = {str(row.id): row for row in result.fetchall()}

    hits: list[MemoryHit] = []
    for doc_id, score in fused:
        row = rows_by_id.get(doc_id)
        if row is None:
            continue
        captured_at = None
        if row.captured_at is not None:
            captured_at = (
                row.captured_at.isoformat()
                if hasattr(row.captured_at, "isoformat")
                else str(row.captured_at)
            )
        metadata = dict(row.metadata) if isinstance(row.metadata, Mapping) else {}
        hits.append(
            MemoryHit(
                id=str(row.id),
                source_type=row.source_type,
                media_url=row.media_url,
                narrative_text=row.narrative_text,
                metadata=metadata,
                captured_at=captured_at,
                score=float(score),
            )
        )
    return hits
