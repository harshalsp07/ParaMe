"""Hybrid pgvector + Postgres FTS RAG retrieval with Reciprocal Rank Fusion,
bi-temporal & visibility guards, FSRS retention boosting, reranking, and 1-hop graph expansion.
"""

from __future__ import annotations

import logging
import os
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any
from weakref import WeakKeyDictionary

from sqlalchemy import bindparam, text
from sqlalchemy.ext.asyncio import AsyncSession

from services import embeddings
from services.reranker import RerankCandidate, rerank_candidates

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


def _compute_retention(
    *,
    is_pinned: bool = False,
    salience: float = 0.5,
    stability_days: float = 30.0,
    last_recalled_at: datetime | str | None = None,
    captured_at: datetime | str | None = None,
) -> float:
    if is_pinned:
        return 1.0
    anchor = last_recalled_at or captured_at
    days_elapsed = 0.0
    if anchor is not None:
        if isinstance(anchor, str):
            try:
                anchor = datetime.fromisoformat(anchor.replace("Z", "+00:00"))
            except ValueError:
                anchor = None
        if isinstance(anchor, datetime):
            if anchor.tzinfo is None:
                anchor = anchor.replace(tzinfo=timezone.utc)
            days_elapsed = max(0.0, (datetime.now(timezone.utc) - anchor).total_seconds() / 86400.0)
    safe_stability = max(1.0, float(stability_days or 30.0))
    retrievability = 1.0 / (1.0 + days_elapsed / (9.0 * safe_stability))
    safe_salience = max(0.0, min(1.0, float(salience if salience is not None else 0.5)))
    return round(max(0.15, min(1.0, 0.72 * retrievability + 0.28 * safe_salience)), 4)


def _iso_or_none(value: Any) -> str | None:
    if value is None:
        return None
    return value.isoformat() if hasattr(value, "isoformat") else str(value)


def _build_filter_clause(
    *,
    table_alias: str = "",
    include_owner_only: bool = False,
    visitor_id: str | None = None,
    as_of: datetime | None = None,
    include_expired: bool = False,
    memory_types: Sequence[str] | None = None,
    for_vector: bool = False,
) -> tuple[str, dict[str, Any]]:
    p = f"{table_alias}." if table_alias else ""
    clauses: list[str] = [f"{p}persona_id = :persona_id"]
    params: dict[str, Any] = {}

    if as_of is not None:
        clauses.append(f"{p}valid_from <= :as_of")
        clauses.append(f"({p}valid_until IS NULL OR {p}valid_until > :as_of)")
        params["as_of"] = as_of
    elif not include_expired:
        clauses.append(f"{p}valid_until IS NULL")

    if include_owner_only:
        if visitor_id:
            clauses.append(f"({p}visibility IN ('public', 'owner_only') OR ({p}visibility = 'visitor' AND {p}visitor_id = :visitor_id))")
            params["visitor_id"] = visitor_id
        else:
            clauses.append(f"{p}visibility IN ('public', 'owner_only')")
    elif visitor_id:
        clauses.append(f"({p}visibility = 'public' OR ({p}visibility = 'visitor' AND {p}visitor_id = :visitor_id))")
        params["visitor_id"] = visitor_id
    else:
        clauses.append(f"{p}visibility = 'public'")

    if memory_types:
        clean_types = [str(t).strip().lower() for t in memory_types if str(t).strip()]
        if clean_types:
            clauses.append(f"{p}memory_type = ANY(:memory_types)")
            params["memory_types"] = clean_types

    if for_vector:
        clauses.append(f"{p}embedding IS NOT NULL")
        clauses.append(f"({p}embedding_model IS NULL OR {p}embedding_model = :active_model)")
        params["active_model"] = embeddings.EMBEDDING_MODEL

    return " AND ".join(clauses), params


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
    memory_type: str = "world_fact"
    entity_tags: list[str] = field(default_factory=list)
    is_pinned: bool = False
    salience: float = 0.5
    stability_days: float = 30.0
    recall_count: int = 0
    valid_from: str | None = None
    valid_until: str | None = None
    episode_summary: str | None = None
    foresight_note: str | None = None
    scene_id: str | None = None
    retention_score: float = 1.0
    via_edge: str | None = None
    vector_rank: int | None = None
    fts_rank: int | None = None
    rrf_score: float | None = None
    rerank_score: float | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "source_type": self.source_type,
            "media_url": self.media_url,
            "narrative_text": self.narrative_text,
            "metadata": self.metadata,
            "captured_at": self.captured_at,
            "score": self.score,
            "memory_type": self.memory_type,
            "entity_tags": self.entity_tags,
            "is_pinned": self.is_pinned,
            "salience": self.salience,
            "stability_days": self.stability_days,
            "recall_count": self.recall_count,
            "valid_from": self.valid_from,
            "valid_until": self.valid_until,
            "episode_summary": self.episode_summary,
            "foresight_note": self.foresight_note,
            "scene_id": self.scene_id,
            "retention_score": self.retention_score,
            "via_edge": self.via_edge,
            "vector_rank": self.vector_rank,
            "fts_rank": self.fts_rank,
            "rrf_score": self.rrf_score,
            "rerank_score": self.rerank_score,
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
    """Fuse ranked document ID lists via Reciprocal Rank Fusion."""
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


def _row_to_hit(
    row: Any,
    *,
    score: float,
    vector_rank: int | None = None,
    fts_rank: int | None = None,
    rrf_score: float | None = None,
    via_edge: str | None = None,
) -> MemoryHit:
    metadata = dict(row.metadata) if isinstance(getattr(row, "metadata", None), Mapping) else {}
    is_pinned = bool(getattr(row, "is_pinned", False))
    salience = float(getattr(row, "salience", 0.5) if getattr(row, "salience", None) is not None else 0.5)
    stability_days = float(
        getattr(row, "stability_days", 30.0) if getattr(row, "stability_days", None) is not None else 30.0
    )
    retention = _compute_retention(
        is_pinned=is_pinned,
        salience=salience,
        stability_days=stability_days,
        last_recalled_at=getattr(row, "last_recalled_at", None),
        captured_at=getattr(row, "captured_at", None),
    )
    raw_tags = getattr(row, "entity_tags", None)
    tags = [str(t) for t in raw_tags] if isinstance(raw_tags, (list, tuple)) else []
    scene_raw = getattr(row, "scene_id", None)
    return MemoryHit(
        id=str(row.id),
        source_type=str(getattr(row, "source_type", "manual") or "manual"),
        media_url=getattr(row, "media_url", None),
        narrative_text=str(getattr(row, "narrative_text", "") or ""),
        metadata=metadata,
        captured_at=_iso_or_none(getattr(row, "captured_at", None)),
        score=float(score),
        memory_type=str(getattr(row, "memory_type", "world_fact") or "world_fact"),
        entity_tags=tags,
        is_pinned=is_pinned,
        salience=salience,
        stability_days=stability_days,
        recall_count=int(getattr(row, "recall_count", 0) or 0),
        valid_from=_iso_or_none(getattr(row, "valid_from", None)),
        valid_until=_iso_or_none(getattr(row, "valid_until", None)),
        episode_summary=getattr(row, "episode_summary", None),
        foresight_note=getattr(row, "foresight_note", None),
        scene_id=str(scene_raw) if scene_raw is not None else None,
        retention_score=retention,
        via_edge=via_edge,
        vector_rank=vector_rank,
        fts_rank=fts_rank,
        rrf_score=rrf_score,
    )


def _apply_retention_boost(hits: list[MemoryHit]) -> list[MemoryHit]:
    for h in hits:
        boost = 0.85 + 0.15 * h.retention_score
        if h.is_pinned:
            boost *= 1.08
        h.score = round(h.score * boost, 6)
    hits.sort(key=lambda item: item.score, reverse=True)
    return hits


async def _maybe_rerank(query: str, hits: list[MemoryHit], *, limit: int) -> list[MemoryHit]:
    provider = os.environ.get("RERANK_PROVIDER", "none").strip().lower()
    if len(hits) <= 1 or provider in ("", "none"):
        return hits[:limit]
    try:
        ranked_cands, _rerank_ms = await rerank_candidates(
            query,
            [RerankCandidate(id=h.id, text=h.narrative_text, score=h.score) for h in hits],
            top_k=limit,
        )
    except Exception:
        logger.debug("Reranker failed; keeping retention-boosted RRF order", exc_info=True)
        return hits[:limit]
    hit_map = {h.id: h for h in hits}
    out: list[MemoryHit] = []
    for cand in ranked_cands:
        hit = hit_map.get(cand.id)
        if hit is not None:
            hit.rerank_score = float(getattr(cand, "score", hit.score))
            out.append(hit)
    return out[:limit] if out else hits[:limit]


async def _vector_candidates(
    db: AsyncSession,
    persona_id: Any,
    query_vector: Sequence[float],
    candidate_limit: int,
    *,
    where_clause: str | None = None,
    extra_params: dict[str, Any] | None = None,
) -> list[str]:
    cast_type = await _detect_embedding_cast(db)
    sql = (
        text(
            f"""
            SELECT id
            FROM persona_memories
            WHERE {where_clause}
            ORDER BY embedding <=> CAST(:vector AS {cast_type})
            LIMIT :candidate_limit
            """
        )
        if where_clause
        else _VECTOR_SEARCH_SQL[cast_type]
    )
    vector_literal = format_pgvector(query_vector)
    params: dict[str, Any] = {
        "persona_id": persona_id,
        "vector": vector_literal,
        "candidate_limit": candidate_limit,
    }
    if extra_params:
        params.update(extra_params)
    try:
        result = await _execute_with_savepoint(db, sql, params)
        return [str(row.id) for row in result.fetchall()]
    except Exception:
        logger.warning("pgvector search failed; falling back to FTS-only", exc_info=True)
        return []


async def _fts_candidates(
    db: AsyncSession,
    persona_id: Any,
    query: str,
    candidate_limit: int,
    *,
    where_clause: str | None = None,
    extra_params: dict[str, Any] | None = None,
) -> list[str]:
    sql = (
        text(
            f"""
            SELECT id
            FROM persona_memories
            WHERE {where_clause}
              AND fts @@ websearch_to_tsquery('english', :query)
            ORDER BY ts_rank_cd(fts, websearch_to_tsquery('english', :query)) DESC
            LIMIT :candidate_limit
            """
        )
        if where_clause
        else _FTS_SEARCH_SQL
    )
    params: dict[str, Any] = {
        "persona_id": persona_id,
        "query": query,
        "candidate_limit": candidate_limit,
    }
    if extra_params:
        params.update(extra_params)
    try:
        result = await _execute_with_savepoint(db, sql, params)
        return [str(row.id) for row in result.fetchall()]
    except Exception:
        logger.warning("FTS search failed", exc_info=True)
        return []


async def expand_graph_neighbors(
    db: AsyncSession,
    persona_id: str,
    seed_ids: Sequence[str],
    *,
    include_owner_only: bool = False,
    visitor_id: str | None = None,
    as_of: datetime | None = None,
    limit: int = 3,
) -> list[MemoryHit]:
    """Traverse active bidirectional 1-hop memory_edges (supports, part_of, related_to)."""
    clean_seeds = [str(s) for s in seed_ids if s]
    if not clean_seeds or limit <= 0:
        return []
    where_clause, filter_params = _build_filter_clause(
        table_alias="m",
        include_owner_only=include_owner_only,
        visitor_id=visitor_id,
        as_of=as_of,
    )
    sql = text(
        f"""
        SELECT
            m.id, m.source_type, m.media_url, m.narrative_text, m.metadata, m.captured_at,
            m.memory_type, m.entity_tags, m.is_pinned, m.salience, m.stability_days,
            m.recall_count, m.last_recalled_at, m.valid_from, m.valid_until,
            m.episode_summary, m.foresight_note, m.scene_id,
            e.relation AS via_edge
        FROM memory_edges e
        JOIN persona_memories m
          ON (
              (e.source_memory_id = ANY(:seed_ids) AND m.id = e.target_memory_id)
              OR (e.target_memory_id = ANY(:seed_ids) AND m.id = e.source_memory_id)
          )
        WHERE e.persona_id = :persona_id
          AND e.valid_until IS NULL
          AND e.relation IN ('supports', 'part_of', 'related_to')
          AND NOT (m.id = ANY(:seed_ids))
          AND {where_clause}
        ORDER BY m.is_pinned DESC, m.salience DESC
        LIMIT :neighbor_limit
        """
    )
    params: dict[str, Any] = {
        "persona_id": _coerce_id_param(persona_id),
        "seed_ids": [_coerce_id_param(s) for s in clean_seeds],
        "neighbor_limit": limit,
    }
    params.update(filter_params)
    try:
        res = await _execute_with_savepoint(db, sql, params)
        return [
            _row_to_hit(row, score=0.014, via_edge=str(getattr(row, "via_edge", "related_to")))
            for row in res.fetchall()
        ]
    except Exception:
        logger.debug("1-hop graph expansion unavailable", exc_info=True)
        return []


async def search_memories(
    db: AsyncSession,
    persona_id: str,
    query: str,
    limit: int = 4,
    *,
    include_owner_only: bool = False,
    visitor_id: str | None = None,
    as_of: datetime | None = None,
    memory_types: Sequence[str] | None = None,
    include_expired: bool = False,
    explain: bool = False,
    embed_timeout_s: float | None = None,
) -> list[MemoryHit]:
    """Run hybrid pgvector top-20 + Postgres FTS top-20 retrieval fused with RRF.

    Fixes D1: applies temporal/visibility/embedding_model filters on BOTH the single-RTT
    Neon fast path and split fallback, boosts by FSRS retention, and runs rerank_candidates
    after fetching an expanded candidate pool.
    """
    if not isinstance(query, str):
        return []
    cleaned_query = query.strip()
    if not cleaned_query or limit <= 0 or is_trivial_utterance(cleaned_query):
        return []

    candidate_limit = max(CANDIDATE_LIMIT, limit)
    rerank_active = os.environ.get("RERANK_PROVIDER", "none").strip().lower() not in ("", "none")
    cte_fetch_limit = max(limit * 3, 12) if rerank_active or explain else limit
    persona_id_param = _coerce_id_param(persona_id)
    embed_timeout = (
        float(embed_timeout_s)
        if embed_timeout_s is not None and embed_timeout_s > 0
        else embeddings.DEFAULT_QUERY_EMBED_TIMEOUT_S
    )

    try:
        query_vector = await embeddings.embed_text(
            cleaned_query,
            task_type="RETRIEVAL_QUERY",
            timeout_s=embed_timeout,
        )
    except TypeError:
        query_vector = await embeddings.embed_text(
            cleaned_query,
            task_type="RETRIEVAL_QUERY",
        )

    has_real_bind = False
    get_bind = getattr(db, "get_bind", None)
    if callable(get_bind):
        try:
            has_real_bind = get_bind() is not None
        except Exception:
            has_real_bind = False

    if has_real_bind and query_vector is not None:
        cast_type = await _detect_embedding_cast(db)
        vec_where, vec_params = _build_filter_clause(
            include_owner_only=include_owner_only,
            visitor_id=visitor_id,
            as_of=as_of,
            include_expired=include_expired,
            memory_types=memory_types,
            for_vector=True,
        )
        fts_where, fts_params = _build_filter_clause(
            include_owner_only=include_owner_only,
            visitor_id=visitor_id,
            as_of=as_of,
            include_expired=include_expired,
            memory_types=memory_types,
            for_vector=False,
        )
        cte_sql = text(
            f"""
            WITH vec AS (
                SELECT id, ROW_NUMBER() OVER (ORDER BY embedding <=> CAST(:vector AS {cast_type})) AS r
                FROM persona_memories
                WHERE {vec_where}
                ORDER BY embedding <=> CAST(:vector AS {cast_type})
                LIMIT :candidate_limit
            ),
            fts AS (
                SELECT id, ROW_NUMBER() OVER (ORDER BY ts_rank_cd(fts, websearch_to_tsquery('english', :query)) DESC) AS r
                FROM persona_memories
                WHERE {fts_where}
                  AND fts @@ websearch_to_tsquery('english', :query)
                ORDER BY ts_rank_cd(fts, websearch_to_tsquery('english', :query)) DESC
                LIMIT :candidate_limit
            ),
            fused AS (
                SELECT
                    COALESCE(vec.id, fts.id) AS id,
                    vec.r AS vec_rank,
                    fts.r AS fts_rank,
                    COALESCE(1.0 / (:rrf_k + vec.r), 0.0) + COALESCE(1.0 / (:rrf_k + fts.r), 0.0) AS score,
                    COALESCE(vec.r, 999999) AS first_rank
                FROM vec
                FULL OUTER JOIN fts ON vec.id = fts.id
                ORDER BY score DESC, first_rank ASC, id ASC
                LIMIT :fetch_limit
            )
            SELECT
                m.id, m.source_type, m.media_url, m.narrative_text, m.metadata, m.captured_at,
                m.memory_type, m.entity_tags, m.is_pinned, m.salience, m.stability_days,
                m.recall_count, m.last_recalled_at, m.valid_from, m.valid_until,
                m.episode_summary, m.foresight_note, m.scene_id,
                fused.vec_rank, fused.fts_rank, fused.score
            FROM fused
            JOIN persona_memories m
              ON m.id = fused.id
             AND m.persona_id = :persona_id
            ORDER BY fused.score DESC, fused.first_rank ASC, m.id ASC
            """
        )
        cte_params: dict[str, Any] = {
            "persona_id": persona_id_param,
            "vector": format_pgvector(query_vector),
            "query": cleaned_query,
            "candidate_limit": candidate_limit,
            "rrf_k": RRF_K,
            "fetch_limit": cte_fetch_limit,
        }
        cte_params.update(fts_params)
        cte_params.update(vec_params)
        try:
            result = await db.execute(cte_sql, cte_params)
            hits = [
                _row_to_hit(
                    row,
                    score=float(row.score),
                    vector_rank=int(row.vec_rank) if getattr(row, "vec_rank", None) is not None else None,
                    fts_rank=int(row.fts_rank) if getattr(row, "fts_rank", None) is not None else None,
                    rrf_score=round(float(row.score), 6),
                )
                for row in result.fetchall()
            ]
            hits = _apply_retention_boost(hits)
            return await _maybe_rerank(cleaned_query, hits, limit=limit)
        except Exception:
            logger.warning("Combined hybrid RRF CTE failed; falling back to split search", exc_info=True)
            rollback = getattr(db, "rollback", None)
            if callable(rollback):
                await rollback()

    use_custom_filters = (
        include_owner_only
        or visitor_id is not None
        or as_of is not None
        or include_expired
        or bool(memory_types)
    )
    vec_where_fb: str | None = None
    vec_params_fb: dict[str, Any] | None = None
    fts_where_fb: str | None = None
    fts_params_fb: dict[str, Any] | None = None
    if use_custom_filters or has_real_bind:
        vec_where_fb, vec_params_fb = _build_filter_clause(
            include_owner_only=include_owner_only,
            visitor_id=visitor_id,
            as_of=as_of,
            include_expired=include_expired,
            memory_types=memory_types,
            for_vector=True,
        )
        fts_where_fb, fts_params_fb = _build_filter_clause(
            include_owner_only=include_owner_only,
            visitor_id=visitor_id,
            as_of=as_of,
            include_expired=include_expired,
            memory_types=memory_types,
            for_vector=False,
        )

    vector_ids: list[str] = []
    if query_vector is not None:
        vector_ids = await _vector_candidates(
            db,
            persona_id_param,
            query_vector,
            candidate_limit,
            where_clause=vec_where_fb,
            extra_params=vec_params_fb,
        )

    fts_ids = await _fts_candidates(
        db,
        persona_id_param,
        cleaned_query,
        candidate_limit,
        where_clause=fts_where_fb,
        extra_params=fts_params_fb,
    )

    fused = rrf_fuse(vector_ids, fts_ids, k=RRF_K, limit=cte_fetch_limit)
    if not fused:
        return []

    vec_rank_map = {doc_id: idx for idx, doc_id in enumerate(vector_ids, start=1)}
    fts_rank_map = {doc_id: idx for idx, doc_id in enumerate(fts_ids, start=1)}
    id_params = [_coerce_id_param(doc_id) for doc_id, _ in fused]
    result = await db.execute(
        _HYDRATE_MEMORIES_SQL,
        {
            "persona_id": persona_id_param,
            "ids": id_params,
        },
    )
    rows_by_id = {str(row.id): row for row in result.fetchall()}

    hits = []
    for doc_id, score in fused:
        row = rows_by_id.get(doc_id)
        if row is None:
            continue
        hits.append(
            _row_to_hit(
                row,
                score=float(score),
                vector_rank=vec_rank_map.get(doc_id),
                fts_rank=fts_rank_map.get(doc_id),
                rrf_score=round(float(score), 6),
            )
        )
    if has_real_bind or explain:
        hits = _apply_retention_boost(hits)
    return await _maybe_rerank(cleaned_query, hits, limit=limit)
