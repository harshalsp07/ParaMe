"""Memory OS v2: Native Postgres + pgvector + FTS + Upstash Redis memory engine.

Unifies:
- Hindsight primitives: Retain, Recall, Reflect
- EverMemOS primitives: typed MemCell c=(E, F, P, M), MemScenes, Active Sufficiency
- Letta primitives: Pinned Identity Block + Scene Directory + portable Markdown/JSON export
- Zep/Graphiti primitives: bi-temporal valid_from/valid_until/superseded_by + bidirectional edges
- MemArchitect governance: FSRS-inspired retention decay, recall reinforcement, pin immunity
- MemoryArena defense: strict source_trust write gating against visitor poisoning
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import uuid
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Protocol

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from db.tenant import set_tenant_local, with_tenant_db
from services import embeddings
from services.rag import (
    MemoryHit,
    _coerce_id_param,
    _detect_embedding_cast,
    expand_graph_neighbors,
    format_pgvector,
    search_memories,
)
from services.redis_cache import UpstashRedisCache, shared_redis

logger = logging.getLogger(__name__)

VALID_MEMORY_TYPES: frozenset[str] = frozenset(
    {
        "world_fact",
        "experience",
        "core_value",
        "boundary",
        "preference",
        "stance",
        "state",
        "episode",
        "qa_pair",
    }
)
VALID_VISIBILITIES: frozenset[str] = frozenset({"public", "owner_only", "visitor"})
PROTECTED_MEMORY_TYPES: frozenset[str] = frozenset({"core_value", "boundary"})
TRUSTED_SOURCE_TYPES: frozenset[str] = frozenset(
    {"owner", "interview", "flywheel", "ingest", "manual", "chat_fact", "github", "markdown", "notion", "photo", "voice_note"}
)
_IDENTITY_BLOCK_CACHE_TTL_S = 60
_STOP_WORDS = frozenset(
    {"the", "and", "for", "that", "this", "with", "from", "have", "what", "when", "where", "your", "about", "into"}
)


def _now_utc() -> datetime:
    return datetime.now(timezone.utc)


def normalize_memory_type(raw: str | None) -> str:
    val = (raw or "world_fact").strip().lower()
    return val if val in VALID_MEMORY_TYPES else "world_fact"


def normalize_visibility(raw: str | None) -> str:
    val = (raw or "public").strip().lower()
    return val if val in VALID_VISIBILITIES else "public"


def normalize_entity_tags(tags: Sequence[str] | None, *, limit: int = 12) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for raw in tags or ():
        clean = " ".join(str(raw).strip().lower().split())[:48]
        if not clean or clean in seen:
            continue
        seen.add(clean)
        out.append(clean)
        if len(out) >= limit:
            break
    return out


def compute_retention_score(
    *,
    is_pinned: bool = False,
    salience: float = 0.5,
    stability_days: float = 30.0,
    last_recalled_at: datetime | str | None = None,
    captured_at: datetime | str | None = None,
    now: datetime | None = None,
) -> float:
    """Compute FSRS-inspired retrievability blended with salience into [0.15, 1.0].

    Pinned memories are permanently immune to decay and always return 1.0.
    """
    if is_pinned:
        return 1.0
    ref_time = now or _now_utc()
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
            days_elapsed = max(0.0, (ref_time - anchor).total_seconds() / 86400.0)
    safe_stability = max(1.0, float(stability_days or 30.0))
    retrievability = 1.0 / (1.0 + days_elapsed / (9.0 * safe_stability))
    safe_salience = max(0.0, min(1.0, float(salience if salience is not None else 0.5)))
    blended = 0.72 * retrievability + 0.28 * safe_salience
    return round(max(0.15, min(1.0, blended)), 4)


@dataclass(slots=True)
class MemCellDraft:
    """Typed atomic memory unit modeled on EverMemOS MemCell c = (E, F, P, M)."""

    narrative_text: str
    memory_type: str = "world_fact"
    episode_summary: str | None = None
    foresight_note: str | None = None
    entity_tags: list[str] = field(default_factory=list)
    visibility: str = "public"
    visitor_id: str | None = None
    valid_from: datetime | None = None
    valid_until: datetime | None = None
    salience: float = 0.5
    confidence: float = 0.8
    stability_days: float = 30.0
    is_pinned: bool = False
    supersedes_tag: str | None = None
    source_type: str = "manual"
    external_id: str | None = None
    media_url: str | None = None
    media_r2_key: str | None = None
    captured_at: datetime | None = None
    scene_id: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)


class MemoryBackend(Protocol):
    """Pluggable seam allowing future external backends (e.g., Hindsight)."""

    async def retain(
        self,
        db: AsyncSession,
        persona_id: str,
        tenant_id: str,
        draft: MemCellDraft,
        *,
        embed: bool = True,
    ) -> dict[str, Any]: ...

    async def recall(
        self,
        db: AsyncSession,
        persona_id: str,
        query: str,
        *,
        limit: int = 4,
        include_owner_only: bool = False,
        visitor_id: str | None = None,
        as_of: datetime | None = None,
        expand_graph: bool = True,
        check_sufficiency: bool = False,
        explain: bool = False,
    ) -> dict[str, Any]: ...

    async def reflect(
        self,
        db: AsyncSession,
        persona_id: str,
        question: str,
        *,
        include_owner_only: bool = False,
    ) -> dict[str, Any]: ...


async def resolve_persona_tenant_id(db: AsyncSession, persona_id: str) -> str:
    """Resolve authoritative tenant_id for a persona (raises LookupError if missing)."""
    res = await db.execute(
        text("SELECT tenant_id FROM personas WHERE id = :pid LIMIT 1"),
        {"pid": _coerce_id_param(persona_id)},
    )
    row = res.fetchone()
    if row is None or not getattr(row, "tenant_id", None):
        raise LookupError(f"Tenant not found for persona {persona_id}")
    return str(row.tenant_id)


async def _safe_embed(text_value: str) -> tuple[str | None, str | None]:
    try:
        vec = await embeddings.embed_text(text_value, task_type="RETRIEVAL_DOCUMENT", timeout_s=2.5)
    except TypeError:
        vec = await embeddings.embed_text(text_value, task_type="RETRIEVAL_DOCUMENT")
    except Exception:
        logger.debug("Embedding generation failed during retain; storing NULL", exc_info=True)
        return None, None
    if vec is None:
        return None, None
    try:
        return format_pgvector(vec), embeddings.EMBEDDING_MODEL
    except ValueError:
        return None, None


async def retain_memory(
    db: AsyncSession,
    persona_id: str,
    tenant_id: str | None,
    draft: MemCellDraft,
    *,
    embed: bool = True,
    commit: bool = True,
    redis_client: UpstashRedisCache | None = None,
) -> dict[str, Any]:
    """Store a typed MemCell with tenant_id, 768-dim embedding, and bi-temporal superseding."""
    cleaned_text = (draft.narrative_text or "").strip()
    if not cleaned_text:
        raise ValueError("narrative_text must be non-empty")

    resolved_tenant = tenant_id or await resolve_persona_tenant_id(db, persona_id)
    mem_type = normalize_memory_type(draft.memory_type)
    visibility = normalize_visibility(draft.visibility)
    tags = normalize_entity_tags(draft.entity_tags)
    supersedes_tag = (draft.supersedes_tag or "").strip().lower() or None
    salience = max(0.0, min(1.0, float(draft.salience)))
    confidence = max(0.0, min(1.0, float(draft.confidence)))
    stability_days = max(1.0, float(draft.stability_days))
    if mem_type in PROTECTED_MEMORY_TYPES and not draft.is_pinned and draft.source_type == "interview":
        is_pinned = True
    else:
        is_pinned = bool(draft.is_pinned)

    vec_literal: str | None = None
    embed_model: str | None = None
    if embed:
        embed_input = cleaned_text
        if draft.episode_summary:
            embed_input = f"{draft.episode_summary.strip()} — {cleaned_text}"
        vec_literal, embed_model = await _safe_embed(embed_input)

    persona_param = _coerce_id_param(persona_id)
    tenant_param = _coerce_id_param(resolved_tenant)
    new_id = str(uuid.uuid4())
    new_id_param = _coerce_id_param(new_id)
    metadata_json = json.dumps(draft.metadata or {})

    async def _write(session: AsyncSession) -> list[str]:
        superseded_ids: list[str] = []
        cast_type = await _detect_embedding_cast(session) if vec_literal is not None else "halfvec"
        if supersedes_tag:
            old_res = await session.execute(
                text(
                    """
                    UPDATE persona_memories
                    SET valid_until = NOW(),
                        superseded_by = :new_id,
                        updated_at = NOW()
                    WHERE persona_id = :pid
                      AND valid_until IS NULL
                      AND is_pinned = false
                      AND :tag = ANY(entity_tags)
                    RETURNING id
                    """
                ),
                {"pid": persona_param, "tag": supersedes_tag, "new_id": new_id_param},
            )
            superseded_ids = [str(r.id) for r in old_res.fetchall()]

        await session.execute(
            text(
                f"""
                INSERT INTO persona_memories (
                    id, persona_id, tenant_id, source_type, external_id,
                    media_url, media_r2_key, narrative_text, metadata,
                    embedding, embedding_model, captured_at,
                    memory_type, episode_summary, foresight_note, scene_id,
                    entity_tags, visibility, visitor_id,
                    valid_from, valid_until, salience, confidence,
                    stability_days, is_pinned, updated_at
                )
                VALUES (
                    :id, :pid, :tid, :source_type, :external_id,
                    :media_url, :media_r2_key, :narrative_text, CAST(:metadata AS jsonb),
                    CAST(:embedding AS {cast_type}), :embedding_model, COALESCE(:captured_at, NOW()),
                    :memory_type, :episode_summary, :foresight_note, :scene_id,
                    :entity_tags, :visibility, :visitor_id,
                    COALESCE(:valid_from, NOW()), :valid_until, :salience, :confidence,
                    :stability_days, :is_pinned, NOW()
                )
                """
            ),
            {
                "id": new_id_param,
                "pid": persona_param,
                "tid": tenant_param,
                "source_type": (draft.source_type or "manual").strip()[:40],
                "external_id": draft.external_id,
                "media_url": draft.media_url,
                "media_r2_key": draft.media_r2_key,
                "narrative_text": cleaned_text,
                "metadata": metadata_json,
                "embedding": vec_literal,
                "embedding_model": embed_model,
                "captured_at": draft.captured_at,
                "memory_type": mem_type,
                "episode_summary": (draft.episode_summary or "").strip() or None,
                "foresight_note": (draft.foresight_note or "").strip() or None,
                "scene_id": _coerce_id_param(draft.scene_id) if draft.scene_id else None,
                "entity_tags": tags,
                "visibility": visibility,
                "visitor_id": draft.visitor_id,
                "valid_from": draft.valid_from,
                "valid_until": draft.valid_until,
                "salience": salience,
                "confidence": confidence,
                "stability_days": stability_days,
                "is_pinned": is_pinned,
            },
        )

        for old_id in superseded_ids:
            await session.execute(
                text(
                    """
                    INSERT INTO memory_edges (persona_id, tenant_id, source_memory_id, target_memory_id, relation)
                    VALUES (:pid, :tid, :src, :dst, 'supersedes')
                    """
                ),
                {
                    "pid": persona_param,
                    "tid": tenant_param,
                    "src": new_id_param,
                    "dst": _coerce_id_param(old_id),
                },
            )

        if draft.scene_id:
            await session.execute(
                text(
                    """
                    UPDATE memory_scenes
                    SET member_count = (
                        SELECT COUNT(*) FROM persona_memories
                        WHERE scene_id = :sid AND valid_until IS NULL
                    ),
                        updated_at = NOW()
                    WHERE id = :sid AND persona_id = :pid
                    """
                ),
                {"sid": _coerce_id_param(draft.scene_id), "pid": persona_param},
            )
        return superseded_ids

    if commit and hasattr(db, "begin") and not getattr(db, "in_transaction", lambda: False)():
        async with with_tenant_db(db, resolved_tenant) as session:
            superseded_ids = await _write(session)
    else:
        if hasattr(db, "execute"):
            try:
                await set_tenant_local(db, resolved_tenant)
            except Exception:
                pass
        superseded_ids = await _write(db)
        if commit and hasattr(db, "commit"):
            await db.commit()

    cache = redis_client or shared_redis
    try:
        await cache.delete(f"parame:id_block:{persona_id}:public")
        await cache.delete(f"parame:id_block:{persona_id}:owner")
    except Exception:
        pass

    return {
        "id": new_id,
        "persona_id": persona_id,
        "tenant_id": resolved_tenant,
        "memory_type": mem_type,
        "visibility": visibility,
        "entity_tags": tags,
        "is_pinned": is_pinned,
        "embedded": vec_literal is not None,
        "superseded": superseded_ids,
    }


async def load_identity_context_block(
    db: AsyncSession,
    persona_id: str,
    *,
    include_owner_only: bool = False,
    max_chars: int = 1400,
    redis_client: UpstashRedisCache | None = None,
) -> dict[str, Any]:
    """Load Letta-style Pinned Identity Block + progressive-disclosure Scene Directory."""
    cache_key = f"parame:id_block:{persona_id}:{'owner' if include_owner_only else 'public'}"
    cache = redis_client or shared_redis
    try:
        cached = await cache.get_json(cache_key)
        if isinstance(cached, dict) and "text" in cached:
            return cached
    except Exception:
        pass

    pid_param = _coerce_id_param(persona_id)
    vis_clause = "visibility IN ('public', 'owner_only')" if include_owner_only else "visibility = 'public'"
    pinned_rows: list[Any] = []
    scene_rows: list[Any] = []

    try:
        p_res = await db.execute(
            text(
                f"""
                SELECT id, memory_type, narrative_text, valid_until
                FROM persona_memories
                WHERE persona_id = :pid
                  AND valid_until IS NULL
                  AND {vis_clause}
                  AND (is_pinned = true OR memory_type IN ('core_value', 'boundary'))
                ORDER BY is_pinned DESC, salience DESC, updated_at DESC
                LIMIT 10
                """
            ),
            {"pid": pid_param},
        )
        pinned_rows = list(p_res.fetchall())
    except Exception:
        logger.debug("Pinned identity query unavailable", exc_info=True)

    try:
        s_res = await db.execute(
            text(
                """
                SELECT id, title, summary, member_count
                FROM memory_scenes
                WHERE persona_id = :pid
                  AND member_count > 0
                ORDER BY member_count DESC, updated_at DESC
                LIMIT 8
                """
            ),
            {"pid": pid_param},
        )
        scene_rows = list(s_res.fetchall())
    except Exception:
        logger.debug("Memory scenes directory unavailable", exc_info=True)

    values: list[str] = []
    boundaries: list[str] = []
    for row in pinned_rows:
        mtype = str(getattr(row, "memory_type", "world_fact") or "world_fact")
        txt = str(getattr(row, "narrative_text", "") or "").strip()
        if not txt:
            continue
        if mtype == "boundary":
            boundaries.append(txt)
        else:
            values.append(txt)

    scene_titles = [
        f"{str(getattr(r, 'title', '')).strip()} ({int(getattr(r, 'member_count', 0) or 0)})"
        for r in scene_rows
        if str(getattr(r, "title", "") or "").strip()
    ]

    sections: list[str] = []
    if values:
        sections.append("Core Values & Stances:\n" + "\n".join(f"- {v}" for v in values[:6]))
    if boundaries:
        sections.append("Boundaries (must respect):\n" + "\n".join(f"- {b}" for b in boundaries[:4]))
    if scene_titles:
        sections.append("Life Chapters (MemScenes — call recall_memory for details): " + ", ".join(scene_titles))

    block_text = "\n\n".join(sections)[:max_chars].strip()
    payload = {
        "text": block_text,
        "core_values": values[:6],
        "boundaries": boundaries[:4],
        "scene_titles": [str(getattr(r, "title", "")).strip() for r in scene_rows if str(getattr(r, "title", "")).strip()],
    }
    try:
        await cache.set_json(cache_key, payload, ttl_s=_IDENTITY_BLOCK_CACHE_TTL_S)
    except Exception:
        pass
    return payload


_memory_http_clients: dict[int, Any] = {}


def _get_memory_http_client() -> Any:
    """Return a loop-scoped pooled httpx.AsyncClient so 220 ms query rewrites skip TLS setup."""
    import httpx

    loop = asyncio.get_running_loop()
    key = id(loop)
    client = _memory_http_clients.get(key)
    if client is None or client.is_closed:
        client = httpx.AsyncClient(
            timeout=httpx.Timeout(connect=1.5, read=6.0, write=2.0, pool=1.5),
            limits=httpx.Limits(max_keepalive_connections=6, max_connections=12),
        )
        _memory_http_clients[key] = client
    return client


async def _rewrite_query_once(query: str, scene_titles: list[str]) -> str | None:
    """Single fast sufficiency rewrite (<= 220 ms cap) using Groq with pooled HTTP keep-alive."""
    api_key = os.environ.get("GROQ_API_KEY", "").strip()
    if not api_key:
        return None
    try:
        hints = f" Known chapters: {', '.join(scene_titles[:6])}." if scene_titles else ""
        client = _get_memory_http_client()
        resp = await client.post(
            "https://api.groq.com/openai/v1/chat/completions",
            headers={"Authorization": f"Bearer {api_key}"},
            timeout=0.28,
            json={
                "model": os.environ.get("GROQ_MODEL", "llama-3.1-8b-instant"),
                "max_tokens": 32,
                "temperature": 0.0,
                "messages": [
                    {
                        "role": "system",
                        "content": f"Rewrite the user question into 4-8 crisp search keywords for a personal memory database.{hints} Reply with keywords only.",
                    },
                    {"role": "user", "content": query},
                ],
            },
        )
        if resp.status_code != 200:
            return None
        content = (
            resp.json()
            .get("choices", [{}])[0]
            .get("message", {})
            .get("content", "")
            .strip()
        )
        if content and content.lower() != query.lower():
            return content[:160]
    except Exception:
        return None
    return None


async def _bump_recall_stats(db: AsyncSession, memory_ids: list[str]) -> None:
    if not memory_ids:
        return
    try:
        await db.execute(
            text(
                """
                UPDATE persona_memories
                SET recall_count = COALESCE(recall_count, 0) + 1,
                    last_recalled_at = NOW(),
                    stability_days = LEAST(365.0, COALESCE(stability_days, 30.0) * 1.35)
                WHERE id = ANY(:ids)
                """
            ),
            {"ids": [_coerce_id_param(mid) for mid in memory_ids]},
        )
        if hasattr(db, "commit"):
            await db.commit()
    except Exception:
        logger.debug("Recall reinforcement skipped", exc_info=True)


async def recall_memories(
    db: AsyncSession,
    persona_id: str,
    query: str,
    *,
    limit: int = 4,
    include_owner_only: bool = False,
    visitor_id: str | None = None,
    as_of: datetime | None = None,
    expand_graph: bool = True,
    check_sufficiency: bool = False,
    explain: bool = False,
    reinforce: bool = False,
) -> dict[str, Any]:
    """Run hybrid Recall + optional 1-hop graph expansion + Active Sufficiency rewrite."""
    hits = await search_memories(
        db,
        persona_id,
        query,
        limit=limit,
        include_owner_only=include_owner_only,
        visitor_id=visitor_id,
        as_of=as_of,
        explain=explain,
    )
    rewritten_query: str | None = None
    max_score = max((h.score for h in hits), default=0.0)
    low_conf = (not hits) or (max_score <= 0.1 and max_score < 0.012) or (max_score > 0.1 and max_score < 0.38)

    if check_sufficiency and low_conf:
        id_block = await load_identity_context_block(db, persona_id, include_owner_only=include_owner_only)
        rewritten_query = await _rewrite_query_once(query, id_block.get("scene_titles", []))
        if rewritten_query:
            extra_hits = await search_memories(
                db,
                persona_id,
                rewritten_query,
                limit=limit,
                include_owner_only=include_owner_only,
                visitor_id=visitor_id,
                as_of=as_of,
                explain=explain,
            )
            seen = {h.id for h in hits}
            for eh in extra_hits:
                if eh.id not in seen:
                    seen.add(eh.id)
                    hits.append(eh)
            hits.sort(key=lambda h: h.score, reverse=True)
            hits = hits[:limit]
            max_score = max((h.score for h in hits), default=0.0)
            low_conf = (not hits) or (max_score <= 0.1 and max_score < 0.012) or (max_score > 0.1 and max_score < 0.38)

    graph_hits: list[MemoryHit] = []
    if expand_graph and hits:
        graph_hits = await expand_graph_neighbors(
            db,
            persona_id,
            [h.id for h in hits],
            include_owner_only=include_owner_only,
            visitor_id=visitor_id,
            as_of=as_of,
            limit=max(2, limit // 2 + 1),
        )
        existing = {h.id for h in hits}
        for gh in graph_hits:
            if gh.id not in existing:
                existing.add(gh.id)
                hits.append(gh)

    if reinforce and hits:
        await _bump_recall_stats(db, [h.id for h in hits])

    return {
        "query": query,
        "rewritten_query": rewritten_query,
        "is_low_confidence": low_conf,
        "max_score": round(max_score, 4),
        "graph_expanded_count": len(graph_hits),
        "hits": hits,
    }


def _extract_keywords(text_val: str) -> set[str]:
    return {
        tok
        for tok in re.findall(r"[a-z0-9]{3,}", (text_val or "").lower())
        if tok not in _STOP_WORDS
    }


def _jaccard(a: set[str], b: set[str]) -> float:
    if not a or not b:
        return 0.0
    return len(a & b) / float(len(a | b))


async def reflect_on_memories(
    db: AsyncSession,
    persona_id: str,
    question: str,
    *,
    include_owner_only: bool = False,
) -> dict[str, Any]:
    """Hindsight Reflect: synthesize a cited answer and detect active vs. historical conflicts."""
    recalled = await recall_memories(
        db,
        persona_id,
        question,
        limit=8,
        include_owner_only=include_owner_only,
        expand_graph=True,
        check_sufficiency=True,
    )
    hits: list[MemoryHit] = recalled["hits"]
    if not hits:
        return {
            "answer": "No matching memories found yet for that question. Add a note or answer a prompt in the Interview studio.",
            "citations": [],
            "conflicts": [],
            "confidence": 0.0,
            "memory_types_used": [],
        }

    # Check if any active memory supersedes or contradicts another via shared tags.
    conflicts: list[dict[str, Any]] = []
    by_tag: dict[str, list[MemoryHit]] = defaultdict(list)
    for h in hits:
        for t in h.entity_tags or []:
            by_tag[t].append(h)
    for tag, group in by_tag.items():
        if len(group) >= 2:
            active_items = [g for g in group if not g.valid_until]
            expired_items = [g for g in group if g.valid_until]
            if active_items and expired_items:
                conflicts.append(
                    {
                        "tag": tag,
                        "active_id": active_items[0].id,
                        "superseded_id": expired_items[0].id,
                        "note": f"Updated memory replaced an earlier note tagged '{tag}'.",
                    }
                )

    citations = [
        {
            "id": h.id,
            "memory_type": h.memory_type,
            "excerpt": h.narrative_text[:180],
            "score": round(h.score, 4),
            "is_pinned": h.is_pinned,
        }
        for h in hits
    ]
    types_used = sorted({h.memory_type for h in hits})
    confidence = round(min(1.0, max((0.45 if h.score > 0.0 else 0.2 for h in hits), default=0.0) + 0.08 * min(5, len(hits))), 2)

    api_key = os.environ.get("GROQ_API_KEY", "").strip()
    if api_key:
        try:
            context = "\n".join(
                f"[{h.id}] ({h.memory_type}{', pinned' if h.is_pinned else ''}): {h.narrative_text}"
                for h in hits[:8]
            )
            client = _get_memory_http_client()
            resp = await client.post(
                "https://api.groq.com/openai/v1/chat/completions",
                headers={"Authorization": f"Bearer {api_key}"},
                timeout=6.0,
                json={
                    "model": os.environ.get("GROQ_MODEL", "qwen/qwen3.8-27b"),
                    "max_tokens": 260,
                    "temperature": 0.2,
                    "messages": [
                        {
                            "role": "system",
                            "content": "Answer concisely using ONLY the supplied memories. Cite memory IDs inline in square brackets like [id]. Flag any contradictions honestly.",
                        },
                        {"role": "user", "content": f"Question: {question}\n\nMemories:\n{context}"},
                    ],
                },
            )
            if resp.status_code == 200:
                synth = (
                    resp.json()
                    .get("choices", [{}])[0]
                    .get("message", {})
                    .get("content", "")
                    .strip()
                )
                if synth:
                    return {
                        "answer": synth,
                        "citations": citations,
                        "conflicts": conflicts,
                        "confidence": confidence,
                        "memory_types_used": types_used,
                    }
        except Exception:
            logger.debug("Reflect LLM call unavailable; using deterministic synthesis", exc_info=True)

    # Deterministic offline fallback so Reflect always returns grounded citations.
    summary_lines = [f"- {h.narrative_text} [{h.id}]" for h in hits[:4]]
    return {
        "answer": "Based on your stored memories:\n" + "\n".join(summary_lines),
        "citations": citations,
        "conflicts": conflicts,
        "confidence": confidence,
        "memory_types_used": types_used,
    }


async def consolidate_memories(
    db: AsyncSession,
    persona_id: str,
    tenant_id: str | None,
    *,
    dry_run: bool = True,
    apply_clusters: bool = False,
    merge_pairs: list[tuple[str, str]] | None = None,
    expire_ids: list[str] | None = None,
) -> dict[str, Any]:
    """MemArchitect sleep-time consolidation: preview-first clustering, dedupes, and decay.

    HARD SAFETY RULE: never mutates on dry_run=True and never proposes or applies decay
    to is_pinned memories, core_value, or boundary items.
    """
    pid_param = _coerce_id_param(persona_id)
    res = await db.execute(
        text(
            """
            SELECT id, narrative_text, memory_type, entity_tags, salience,
                   stability_days, recall_count, last_recalled_at, captured_at,
                   is_pinned, scene_id
            FROM persona_memories
            WHERE persona_id = :pid
              AND valid_until IS NULL
            ORDER BY is_pinned DESC, captured_at DESC
            LIMIT 250
            """
        ),
        {"pid": pid_param},
    )
    rows = list(res.fetchall())

    # 1. Proposed MemScene clusters (min 2 active memories sharing an entity tag).
    tag_groups: dict[str, list[Any]] = defaultdict(list)
    for r in rows:
        for tag in (getattr(r, "entity_tags", None) or []):
            clean = str(tag).strip().lower()
            if clean:
                tag_groups[clean].append(r)

    proposed_scenes: list[dict[str, Any]] = []
    for tag, members in sorted(tag_groups.items(), key=lambda kv: -len(kv[1])):
        if len(members) >= 2:
            proposed_scenes.append(
                {
                    "title": tag.replace("-", " ").title(),
                    "entity_tags": [tag],
                    "member_ids": [str(m.id) for m in members],
                    "member_count": len(members),
                    "summary": f"{len(members)} active memories connected around {tag}.",
                }
            )
            if len(proposed_scenes) >= 12:
                break

    # 2. Near-duplicate pairs (normalized Jaccard >= 0.78).
    kw_by_id = {str(r.id): _extract_keywords(str(r.narrative_text)) for r in rows}
    duplicate_candidates: list[dict[str, Any]] = []
    for i in range(len(rows)):
        for j in range(i + 1, len(rows)):
            a, b = rows[i], rows[j]
            sim = _jaccard(kw_by_id[str(a.id)], kw_by_id[str(b.id)])
            if sim >= 0.78:
                duplicate_candidates.append(
                    {
                        "keep_id": str(a.id),
                        "duplicate_id": str(b.id),
                        "similarity": round(sim, 3),
                        "keep_excerpt": str(a.narrative_text)[:120],
                        "duplicate_excerpt": str(b.narrative_text)[:120],
                    }
                )
                if len(duplicate_candidates) >= 20:
                    break
        if len(duplicate_candidates) >= 20:
            break

    # 3. Low-utility decay candidates (strictly exclude pinned, core_value, and boundary).
    decay_candidates: list[dict[str, Any]] = []
    for r in rows:
        is_pinned = bool(getattr(r, "is_pinned", False))
        mtype = str(getattr(r, "memory_type", "world_fact") or "world_fact")
        if is_pinned or mtype in PROTECTED_MEMORY_TYPES:
            continue
        salience = float(getattr(r, "salience", 0.5) or 0.5)
        recall_count = int(getattr(r, "recall_count", 0) or 0)
        retention = compute_retention_score(
            is_pinned=False,
            salience=salience,
            stability_days=float(getattr(r, "stability_days", 30.0) or 30.0),
            last_recalled_at=getattr(r, "last_recalled_at", None),
            captured_at=getattr(r, "captured_at", None),
        )
        if mtype in ("state", "episode") and salience < 0.35 and recall_count == 0 and retention < 0.25:
            decay_candidates.append(
                {
                    "id": str(r.id),
                    "memory_type": mtype,
                    "retention_score": retention,
                    "salience": salience,
                    "excerpt": str(r.narrative_text)[:120],
                }
            )

    applied = {"scenes_created": 0, "merged": 0, "expired": 0}
    if not dry_run:
        resolved_tenant = tenant_id or await resolve_persona_tenant_id(db, persona_id)
        tid_param = _coerce_id_param(resolved_tenant)
        protected_ids = {
            str(r.id)
            for r in rows
            if bool(getattr(r, "is_pinned", False))
            or str(getattr(r, "memory_type", "world_fact")) in PROTECTED_MEMORY_TYPES
        }

        async def _apply_writes(session: AsyncSession) -> None:
            if apply_clusters:
                for sc in proposed_scenes:
                    sc_id = str(uuid.uuid4())
                    await session.execute(
                        text(
                            """
                            INSERT INTO memory_scenes (id, persona_id, tenant_id, title, summary, entity_tags, member_count)
                            VALUES (:id, :pid, :tid, :title, :summary, :tags, :cnt)
                            """
                        ),
                        {
                            "id": _coerce_id_param(sc_id),
                            "pid": pid_param,
                            "tid": tid_param,
                            "title": sc["title"],
                            "summary": sc["summary"],
                            "tags": sc["entity_tags"],
                            "cnt": sc["member_count"],
                        },
                    )
                    await session.execute(
                        text(
                            """
                            UPDATE persona_memories
                            SET scene_id = :sid, updated_at = NOW()
                            WHERE persona_id = :pid AND id = ANY(:mids) AND scene_id IS NULL
                            """
                        ),
                        {
                            "sid": _coerce_id_param(sc_id),
                            "pid": pid_param,
                            "mids": [_coerce_id_param(mid) for mid in sc["member_ids"]],
                        },
                    )
                    applied["scenes_created"] += 1

            for keep_id, dup_id in merge_pairs or ():
                if dup_id in protected_ids:
                    continue
                await session.execute(
                    text(
                        """
                        UPDATE persona_memories
                        SET valid_until = NOW(), superseded_by = :keep, updated_at = NOW()
                        WHERE id = :dup AND persona_id = :pid AND is_pinned = false
                          AND memory_type NOT IN ('core_value', 'boundary')
                        """
                    ),
                    {"keep": _coerce_id_param(keep_id), "dup": _coerce_id_param(dup_id), "pid": pid_param},
                )
                await session.execute(
                    text(
                        """
                        INSERT INTO memory_edges (persona_id, tenant_id, source_memory_id, target_memory_id, relation)
                        VALUES (:pid, :tid, :keep, :dup, 'supersedes')
                        """
                    ),
                    {
                        "pid": pid_param,
                        "tid": tid_param,
                        "keep": _coerce_id_param(keep_id),
                        "dup": _coerce_id_param(dup_id),
                    },
                )
                applied["merged"] += 1

            for exp_id in expire_ids or ():
                if exp_id in protected_ids:
                    continue
                await session.execute(
                    text(
                        """
                        UPDATE persona_memories
                        SET valid_until = NOW(), updated_at = NOW()
                        WHERE id = :eid AND persona_id = :pid AND is_pinned = false
                          AND memory_type NOT IN ('core_value', 'boundary')
                        """
                    ),
                    {"eid": _coerce_id_param(exp_id), "pid": pid_param},
                )
                applied["expired"] += 1

        if hasattr(db, "begin") and not getattr(db, "in_transaction", lambda: False)():
            async with with_tenant_db(db, resolved_tenant) as session:
                await _apply_writes(session)
        else:
            try:
                await set_tenant_local(db, resolved_tenant)
            except Exception:
                pass
            await _apply_writes(db)
            if hasattr(db, "commit"):
                await db.commit()

    return {
        "dry_run": dry_run,
        "proposed_scenes": proposed_scenes,
        "duplicate_candidates": duplicate_candidates,
        "decay_candidates": decay_candidates,
        "applied": applied,
    }


async def export_memory_pack(
    db: AsyncSession,
    persona_id: str,
    *,
    include_owner_only: bool = False,
) -> dict[str, Any]:
    """Export Letta-style portable JSON + Markdown Memory Pack."""
    pid_param = _coerce_id_param(persona_id)
    p_res = await db.execute(
        text("SELECT handle, display_name, system_prompt, traits FROM personas WHERE id = :pid LIMIT 1"),
        {"pid": pid_param},
    )
    persona = p_res.fetchone()
    if persona is None:
        raise LookupError("Persona not found")

    vis_clause = "visibility IN ('public', 'owner_only')" if include_owner_only else "visibility = 'public'"
    m_res = await db.execute(
        text(
            f"""
            SELECT id, memory_type, narrative_text, episode_summary, foresight_note,
                   entity_tags, visibility, is_pinned, salience, valid_from, valid_until
            FROM persona_memories
            WHERE persona_id = :pid AND {vis_clause}
            ORDER BY is_pinned DESC, valid_until NULLS FIRST, valid_from DESC
            LIMIT 500
            """
        ),
        {"pid": pid_param},
    )
    memories = [
        {
            "id": str(r.id),
            "memory_type": str(getattr(r, "memory_type", "world_fact")),
            "narrative_text": str(getattr(r, "narrative_text", "")),
            "episode_summary": getattr(r, "episode_summary", None),
            "foresight_note": getattr(r, "foresight_note", None),
            "entity_tags": list(getattr(r, "entity_tags", None) or []),
            "visibility": str(getattr(r, "visibility", "public")),
            "is_pinned": bool(getattr(r, "is_pinned", False)),
            "salience": float(getattr(r, "salience", 0.5) or 0.5),
            "valid_from": r.valid_from.isoformat() if hasattr(getattr(r, "valid_from", None), "isoformat") else None,
            "valid_until": r.valid_until.isoformat() if hasattr(getattr(r, "valid_until", None), "isoformat") else None,
        }
        for r in m_res.fetchall()
    ]

    display_name = str(getattr(persona, "display_name", "Twin"))
    core_values = [m for m in memories if not m["valid_until"] and m["memory_type"] == "core_value"]
    boundaries = [m for m in memories if not m["valid_until"] and m["memory_type"] == "boundary"]
    active = [m for m in memories if not m["valid_until"] and m["memory_type"] not in ("core_value", "boundary")]
    expired = [m for m in memories if m["valid_until"]]

    md_lines = [
        f"# {display_name} — ParaMe Memory Pack",
        f"Exported: {_now_utc().isoformat()}",
        "",
        "## System Prompt",
        str(getattr(persona, "system_prompt", "") or ""),
        "",
        "## Core Values",
        *(f"- {m['narrative_text']}" for m in core_values),
        *([] if core_values else ["- None yet."]),
        "",
        "## Boundaries",
        *(f"- {m['narrative_text']}" for m in boundaries),
        *([] if boundaries else ["- None yet."]),
        "",
        "## Active Memories",
        *(
            f"- [{m['memory_type']}] {m['narrative_text']}"
            + (f" (tags: {', '.join(m['entity_tags'])})" if m["entity_tags"] else "")
            for m in active
        ),
        *([] if active else ["- None yet."]),
        "",
        "## Historical / Superseded Timeline",
        *(
            f"- [{m['valid_from'] or '?'} → {m['valid_until']}] {m['narrative_text']}"
            for m in expired
        ),
        *([] if expired else ["- None yet."]),
    ]

    return {
        "handle": str(getattr(persona, "handle", "")),
        "display_name": display_name,
        "exported_at": _now_utc().isoformat(),
        "system_prompt": str(getattr(persona, "system_prompt", "") or ""),
        "counts": {
            "core_values": len(core_values),
            "boundaries": len(boundaries),
            "active": len(active),
            "historical": len(expired),
        },
        "memories": memories,
        "markdown": "\n".join(md_lines) + "\n",
    }


class PostgresMemoryBackend:
    """Default zero-extra-RAM MemoryBackend running on Postgres 16 + pgvector + FTS + Redis."""

    async def retain(
        self,
        db: AsyncSession,
        persona_id: str,
        tenant_id: str,
        draft: MemCellDraft,
        *,
        embed: bool = True,
    ) -> dict[str, Any]:
        return await retain_memory(db, persona_id, tenant_id, draft, embed=embed)

    async def recall(
        self,
        db: AsyncSession,
        persona_id: str,
        query: str,
        *,
        limit: int = 4,
        include_owner_only: bool = False,
        visitor_id: str | None = None,
        as_of: datetime | None = None,
        expand_graph: bool = True,
        check_sufficiency: bool = False,
        explain: bool = False,
    ) -> dict[str, Any]:
        return await recall_memories(
            db,
            persona_id,
            query,
            limit=limit,
            include_owner_only=include_owner_only,
            visitor_id=visitor_id,
            as_of=as_of,
            expand_graph=expand_graph,
            check_sufficiency=check_sufficiency,
            explain=explain,
        )

    async def reflect(
        self,
        db: AsyncSession,
        persona_id: str,
        question: str,
        *,
        include_owner_only: bool = False,
    ) -> dict[str, Any]:
        return await reflect_on_memories(
            db,
            persona_id,
            question,
            include_owner_only=include_owner_only,
        )


default_memory_backend: MemoryBackend = PostgresMemoryBackend()


# ------------------------------------------------------------------------------
# Memory OS v3: Visitor Relationship Tracking & Temporal Belief Revisions
# ------------------------------------------------------------------------------

async def load_visitor_relationship(
    db: AsyncSession,
    persona_id: str,
    visitor_id: str | None,
) -> dict[str, Any] | None:
    """Load isolated per-visitor familiarity metadata (never written to persona_memories)."""
    clean_vid = (visitor_id or "").strip()[:64]
    if not clean_vid:
        return None
    try:
        res = await db.execute(
            text(
                """
                SELECT familiarity_score, interaction_count, last_seen_at,
                       preferred_topics, relationship_notes, consent_granted
                FROM visitor_relationships
                WHERE persona_id = :pid AND visitor_id = :vid
                LIMIT 1
                """
            ),
            {"pid": _coerce_id_param(persona_id), "vid": clean_vid},
        )
        row = res.fetchone()
        if row is None:
            return None
        return {
            "familiarity_score": float(row.familiarity_score or 0.1),
            "interaction_count": int(row.interaction_count or 1),
            "last_seen_at": row.last_seen_at.isoformat() if row.last_seen_at else None,
            "preferred_topics": list(row.preferred_topics or []),
            "relationship_notes": str(row.relationship_notes or ""),
            "consent_granted": bool(row.consent_granted),
        }
    except Exception:
        logger.debug("Non-fatal visitor_relationships read skipped", exc_info=True)
        return None


async def record_belief_revision(
    db: AsyncSession,
    *,
    persona_id: str,
    tenant_id: str,
    topic_key: str,
    stance_summary: str,
    memory_id: str | None = None,
    previous_memory_id: str | None = None,
    confidence: float = 0.8,
    contradiction_reason: str | None = None,
) -> str:
    """Record a temporal belief supersession row closing any active revision for `topic_key`."""
    rev_id = str(uuid.uuid4())
    clean_topic = " ".join(topic_key.strip().lower().split())[:120] or "general"
    await db.execute(
        text(
            """
            UPDATE persona_belief_revisions
            SET valid_until = NOW()
            WHERE persona_id = :pid
              AND topic_key = :topic
              AND valid_until IS NULL
            """
        ),
        {"pid": _coerce_id_param(persona_id), "topic": clean_topic},
    )
    await db.execute(
        text(
            """
            INSERT INTO persona_belief_revisions (
                id, tenant_id, persona_id, topic_key, memory_id, previous_memory_id,
                stance_summary, confidence, contradiction_reason
            )
            VALUES (
                :id, :tid, :pid, :topic, :mid, :prev_mid, :summary, :conf, :reason
            )
            """
        ),
        {
            "id": rev_id,
            "tid": _coerce_id_param(tenant_id),
            "pid": _coerce_id_param(persona_id),
            "topic": clean_topic,
            "mid": _coerce_id_param(memory_id) if memory_id else None,
            "prev_mid": _coerce_id_param(previous_memory_id) if previous_memory_id else None,
            "summary": stance_summary.strip()[:1000],
            "conf": max(0.0, min(1.0, float(confidence))),
            "reason": (contradiction_reason or "")[:240] or None,
        },
    )
    return rev_id
