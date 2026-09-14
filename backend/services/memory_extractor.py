"""Async Graphiti-lite MemCell extractor backed by Upstash Redis job queue and Memory OS v2."""

from __future__ import annotations

import json
import logging
import os
import re
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from services.memory_os import (
    MemCellDraft,
    TRUSTED_SOURCE_TYPES,
    normalize_entity_tags,
    normalize_memory_type,
    normalize_visibility,
    resolve_persona_tenant_id,
    retain_memory,
)
from services.redis_cache import UpstashRedisCache, shared_redis

logger = logging.getLogger(__name__)

MEMORY_EXTRACTION_QUEUE = "parame:memory_extract"
_ALLOWED_TRUST_LEVELS = frozenset({"owner", "interview", "flywheel", "ingest", "manual"})


async def enqueue_memory_extraction(
    persona_id: str,
    fact_text: str,
    *,
    entity_tags: list[str] | None = None,
    supersedes_tag: str | None = None,
    source_trust: str = "owner",
    memory_type: str = "world_fact",
    visibility: str = "public",
    is_pinned: bool = False,
    redis_client: UpstashRedisCache | None = None,
) -> bool:
    """Queue one trusted MemCell extraction job; rejects anonymous/untrusted writes (MemoryArena defense)."""
    trust = (source_trust or "").strip().lower()
    if trust not in _ALLOWED_TRUST_LEVELS:
        logger.debug("Rejected untrusted memory extraction job trust=%s", trust)
        return False
    cleaned = (fact_text or "").strip()
    if not persona_id or not cleaned:
        return False
    cache = redis_client or shared_redis
    await cache.lpush_job(
        MEMORY_EXTRACTION_QUEUE,
        {
            "persona_id": persona_id,
            "fact_text": cleaned,
            "entity_tags": normalize_entity_tags(entity_tags),
            "supersedes_tag": supersedes_tag,
            "source_trust": trust,
            "memory_type": normalize_memory_type(memory_type),
            "visibility": normalize_visibility(visibility),
            "is_pinned": bool(is_pinned),
        },
    )
    return True


def _deterministic_extract_memcells(raw_text: str, *, context_label: str = "note") -> list[dict[str, Any]]:
    """Offline rule-based fallback extracting typed MemCell candidates cleanly."""
    text_clean = (raw_text or "").strip()
    if not text_clean:
        return []
    sentences = [
        s.strip()
        for s in re.split(r"(?<=[.!?])\s+|\n+", text_clean)
        if len(s.strip()) >= 12
    ]
    if not sentences:
        sentences = [text_clean]

    cells: list[dict[str, Any]] = []
    for sent in sentences[:4]:
        low = sent.lower()
        if any(k in low for k in ("never ", "don't ", "do not ", "boundary", "private", "avoid ")):
            mtype = "boundary"
            pinned = True
        elif any(k in low for k in ("value", "believe", "principle", "matter most", "non-negotiable")):
            mtype = "core_value"
            pinned = True
        elif any(k in low for k in ("currently", "right now", "this quarter", "today", "working on")):
            mtype = "state"
            pinned = False
        elif any(k in low for k in ("prefer", "favorite", "love ", "hate ", "like to")):
            mtype = "preference"
            pinned = False
        elif any(k in low for k in ("disagree", "think ", "opinion", "stance")):
            mtype = "stance"
            pinned = False
        elif any(k in low for k in ("remember when", "once ", "years ago", "learned when", "failed")):
            mtype = "experience"
            pinned = False
        else:
            mtype = "world_fact"
            pinned = False

        tags = normalize_entity_tags(
            [w for w in re.findall(r"\b[a-z]{4,}\b", low) if w not in {"that", "this", "with", "from", "have", "what", "when", "they", "them", "about", "because", "would", "could", "should", "always", "never", "really", "think"}][:3]
            + ([context_label] if context_label and context_label != "note" else [])
        )
        cells.append(
            {
                "narrative_text": sent[:500],
                "memory_type": mtype,
                "episode_summary": sent[:110],
                "foresight_note": "Review in 90 days." if mtype == "state" else None,
                "entity_tags": tags,
                "visibility": "public",
                "is_pinned": pinned,
                "salience": 0.85 if pinned else (0.65 if mtype in ("stance", "experience") else 0.55),
            }
        )
    return cells


async def extract_memcells_from_text(
    raw_text: str,
    *,
    context_label: str = "note",
) -> list[dict[str, Any]]:
    """Extract 1–4 structured MemCells via Groq JSON mode, falling back deterministically offline."""
    cleaned = (raw_text or "").strip()
    if not cleaned:
        return []

    api_key = os.environ.get("GROQ_API_KEY", "").strip()
    if api_key:
        try:
            import httpx

            async with httpx.AsyncClient(timeout=5.0) as client:
                resp = await client.post(
                    "https://api.groq.com/openai/v1/chat/completions",
                    headers={"Authorization": f"Bearer {api_key}"},
                    json={
                        "model": os.environ.get("GROQ_MODEL", "llama-3.1-8b-instant"),
                        "max_tokens": 500,
                        "temperature": 0.1,
                        "response_format": {"type": "json_object"},
                        "messages": [
                            {
                                "role": "system",
                                "content": (
                                    "Extract 1 to 4 atomic personal memories from the user's text as JSON: "
                                    '{"memcells": [{"narrative_text": "...", "memory_type": '
                                    '"world_fact|experience|core_value|boundary|preference|stance|state|episode|qa_pair", '
                                    '"episode_summary": "short 6-12 word title", "foresight_note": "optional review/expiry note or null", '
                                    '"entity_tags": ["tag1", "tag2"], "visibility": "public|owner_only", '
                                    '"is_pinned": false, "salience": 0.0-1.0}]}.'
                                ),
                            },
                            {"role": "user", "content": f"Context: {context_label}\n\n{cleaned[:3000]}"},
                        ],
                    },
                )
                if resp.status_code == 200:
                    raw_json = resp.json()["choices"][0]["message"]["content"]
                    parsed = json.loads(raw_json)
                    items = parsed.get("memcells") if isinstance(parsed, dict) else None
                    if isinstance(items, list) and items:
                        validated: list[dict[str, Any]] = []
                        for item in items[:4]:
                            if not isinstance(item, dict):
                                continue
                            ntext = str(item.get("narrative_text") or "").strip()
                            if not ntext:
                                continue
                            validated.append(
                                {
                                    "narrative_text": ntext[:500],
                                    "memory_type": normalize_memory_type(item.get("memory_type")),
                                    "episode_summary": str(item.get("episode_summary") or "").strip()[:140] or None,
                                    "foresight_note": str(item.get("foresight_note") or "").strip()[:180] or None,
                                    "entity_tags": normalize_entity_tags(item.get("entity_tags")),
                                    "visibility": normalize_visibility(item.get("visibility")),
                                    "is_pinned": bool(item.get("is_pinned", False)),
                                    "salience": max(0.0, min(1.0, float(item.get("salience", 0.6) or 0.6))),
                                }
                            )
                        if validated:
                            return validated
        except Exception:
            logger.debug("LLM MemCell extraction failed; using deterministic fallback", exc_info=True)

    return _deterministic_extract_memcells(cleaned, context_label=context_label)


async def process_one_memory_job(
    db: AsyncSession,
    *,
    redis_client: UpstashRedisCache | None = None,
) -> dict[str, Any] | None:
    """Consume one trusted job and retain it through Memory OS v2 (tenant_id + embedding + edges)."""
    cache = redis_client or shared_redis
    job = await cache.rpop_job(MEMORY_EXTRACTION_QUEUE)
    if not job:
        return None
    persona_id = str(job.get("persona_id") or "")
    fact_text = str(job.get("fact_text") or "").strip()
    trust = str(job.get("source_trust") or "owner").strip().lower()
    if not persona_id or not fact_text or trust not in _ALLOWED_TRUST_LEVELS:
        return None

    source_type = trust if trust in TRUSTED_SOURCE_TYPES else "chat_fact"
    tenant_id = await resolve_persona_tenant_id(db, persona_id)
    result = await retain_memory(
        db,
        persona_id,
        tenant_id,
        MemCellDraft(
            narrative_text=fact_text,
            memory_type=normalize_memory_type(job.get("memory_type")),
            entity_tags=normalize_entity_tags(job.get("entity_tags")),
            visibility=normalize_visibility(job.get("visibility")),
            is_pinned=bool(job.get("is_pinned", False)),
            supersedes_tag=str(job.get("supersedes_tag") or "").strip().lower() or None,
            source_type=source_type,
        ),
        embed=True,
        redis_client=cache,
    )
    return {"new_memory_id": result["id"], "superseded": result["superseded"]}
