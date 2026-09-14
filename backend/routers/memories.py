"""Memory Vault & Memory OS v2 routes with tenant isolation, R2 photos, graph, reflect, consolidate & export."""

from __future__ import annotations

import asyncio
import json
import logging
import uuid
from datetime import datetime
from typing import Any
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from db.session import get_db
from db.tenant import set_tenant_local
from services import embeddings, rag
from services.auth import ClerkUser, require_clerk_user, require_persona_owner
from services.memory_extractor import extract_memcells_from_text
from services.memory_os import (
    MemCellDraft,
    compute_retention_score,
    consolidate_memories,
    export_memory_pack,
    normalize_entity_tags,
    normalize_memory_type,
    normalize_visibility,
    recall_memories,
    reflect_on_memories,
    resolve_persona_tenant_id,
    retain_memory,
)
from services.storage import R2Storage, sanitize_key

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/memories", tags=["Memory Vault"])

MAX_PHOTO_BYTES = 10 * 1024 * 1024
ALLOWED_IMAGE_TYPES: dict[str, str] = {
    "image/jpeg": "jpg",
    "image/png": "png",
    "image/webp": "webp",
}


def get_storage() -> R2Storage:
    return R2Storage()


def _validate_http_url(value: str | None) -> str | None:
    if not value:
        return None
    parts = urlsplit(value.strip())
    if parts.scheme not in ("http", "https") or not parts.netloc:
        raise HTTPException(status_code=400, detail="media_url must be http or https")
    return value.strip()


def _parse_metadata(raw: Any) -> dict[str, Any]:
    if raw is None or raw == "":
        return {}
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str):
        try:
            parsed = json.loads(raw)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="metadata must be valid JSON") from exc
        if not isinstance(parsed, dict):
            raise HTTPException(status_code=400, detail="metadata must be a JSON object")
        return parsed
    raise HTTPException(status_code=400, detail="metadata must be a JSON object")


def _parse_iso_dt(raw: Any, field_name: str) -> datetime | None:
    if raw is None or raw == "":
        return None
    if isinstance(raw, datetime):
        return raw
    if isinstance(raw, str):
        cleaned = raw.strip()
        if not cleaned:
            return None
        try:
            return datetime.fromisoformat(cleaned.replace("Z", "+00:00"))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=f"{field_name} must be ISO-8601") from exc
    raise HTTPException(status_code=400, detail=f"{field_name} must be ISO-8601")


def _format_iso(value: Any) -> str | None:
    if value is None:
        return None
    return value.isoformat() if hasattr(value, "isoformat") else str(value)


def _format_memory_record(row: Any) -> dict[str, Any]:
    metadata = getattr(row, "metadata", None)
    captured_at = getattr(row, "captured_at", None)
    is_pinned = bool(getattr(row, "is_pinned", False))
    salience = float(getattr(row, "salience", 0.5) if getattr(row, "salience", None) is not None else 0.5)
    stability_days = float(getattr(row, "stability_days", 30.0) if getattr(row, "stability_days", None) is not None else 30.0)
    raw_tags = getattr(row, "entity_tags", None)
    tags = [str(t) for t in raw_tags] if isinstance(raw_tags, (list, tuple)) else []
    scene_raw = getattr(row, "scene_id", None)
    superseded_raw = getattr(row, "superseded_by", None)
    return {
        "id": str(row.id),
        "image_url": getattr(row, "media_url", None),
        "media_url": getattr(row, "media_url", None),
        "caption": getattr(row, "narrative_text", ""),
        "narrative_text": getattr(row, "narrative_text", ""),
        "source_type": getattr(row, "source_type", "manual"),
        "memory_type": str(getattr(row, "memory_type", "world_fact") or "world_fact"),
        "episode_summary": getattr(row, "episode_summary", None),
        "foresight_note": getattr(row, "foresight_note", None),
        "entity_tags": tags,
        "visibility": str(getattr(row, "visibility", "public") or "public"),
        "is_pinned": is_pinned,
        "salience": salience,
        "confidence": float(getattr(row, "confidence", 0.8) if getattr(row, "confidence", None) is not None else 0.8),
        "stability_days": stability_days,
        "recall_count": int(getattr(row, "recall_count", 0) or 0),
        "retention_score": compute_retention_score(
            is_pinned=is_pinned,
            salience=salience,
            stability_days=stability_days,
            last_recalled_at=getattr(row, "last_recalled_at", None),
            captured_at=captured_at,
        ),
        "scene_id": str(scene_raw) if scene_raw is not None else None,
        "superseded_by": str(superseded_raw) if superseded_raw is not None else None,
        "valid_from": _format_iso(getattr(row, "valid_from", None)),
        "valid_until": _format_iso(getattr(row, "valid_until", None)),
        "metadata": dict(metadata) if isinstance(metadata, dict) else {},
        "date": _format_iso(captured_at),
    }


def _hit_to_item(hit: rag.MemoryHit, *, explain: bool = False) -> dict[str, Any]:
    item = {
        "id": hit.id,
        "image_url": hit.media_url,
        "media_url": hit.media_url,
        "caption": hit.narrative_text,
        "narrative_text": hit.narrative_text,
        "source_type": hit.source_type,
        "memory_type": hit.memory_type,
        "episode_summary": hit.episode_summary,
        "foresight_note": hit.foresight_note,
        "entity_tags": hit.entity_tags,
        "is_pinned": hit.is_pinned,
        "salience": hit.salience,
        "stability_days": hit.stability_days,
        "recall_count": hit.recall_count,
        "retention_score": hit.retention_score,
        "scene_id": hit.scene_id,
        "valid_from": hit.valid_from,
        "valid_until": hit.valid_until,
        "metadata": hit.metadata,
        "date": hit.captured_at,
        "score": hit.score,
    }
    if explain:
        item["explain"] = {
            "vector_rank": hit.vector_rank,
            "fts_rank": hit.fts_rank,
            "rrf_score": hit.rrf_score,
            "retention_score": hit.retention_score,
            "rerank_score": hit.rerank_score,
            "via_edge": hit.via_edge,
        }
    return item


def _parse_salience(raw: Any, default: float = 0.5) -> float:
    import math

    if raw is None or raw == "":
        return default
    if isinstance(raw, bool):
        raise HTTPException(status_code=400, detail="salience must be a number between 0.0 and 1.0")
    try:
        val = float(raw)
    except (TypeError, ValueError) as exc:
        raise HTTPException(status_code=400, detail="salience must be a number between 0.0 and 1.0") from exc
    if not math.isfinite(val) or val < 0.0 or val > 1.0:
        raise HTTPException(status_code=400, detail="salience must be between 0.0 and 1.0")
    return val


async def _try_optional_owner(
    request: Request,
    db: AsyncSession,
    persona_handle: str,
) -> bool:
    auth_header = (request.headers.get("authorization") or "").strip()
    if not auth_header.lower().startswith("bearer "):
        return False
    try:
        from services.auth import require_clerk_user

        user = await require_clerk_user(authorization=auth_header)
        await require_persona_owner(db, persona_handle, user)
        return True
    except Exception:
        return False


@router.get("")
async def list_memories(
    request: Request,
    handle: str | None = Query(default=None),
    persona: str | None = Query(default=None),
    q: str | None = Query(default=None),
    memory_type: str | None = Query(default=None),
    tag: str | None = Query(default=None),
    scene_id: str | None = Query(default=None),
    as_of: str | None = Query(default=None),
    include_owner_only: bool = Query(default=False),
    include_expired: bool = Query(default=False),
    explain: bool = Query(default=False),
    limit: int = Query(default=50, ge=1, le=100),
    db: AsyncSession = Depends(get_db),
):
    """List memories safely: unauthenticated callers ALWAYS receive only active public rows."""
    resolved_handle = (handle or persona or "").strip().lower()
    if not resolved_handle:
        raise HTTPException(status_code=400, detail="handle query parameter is required")

    is_owner = await _try_optional_owner(request, db, resolved_handle)
    allow_owner = bool(include_owner_only and is_owner)
    allow_expired = bool(include_expired and is_owner)

    p_sql = (
        "SELECT id, tenant_id FROM personas WHERE handle = :handle LIMIT 1"
        if is_owner
        else "SELECT id FROM personas WHERE handle = :handle AND is_public = true LIMIT 1"
    )
    p_res = await db.execute(text(p_sql), {"handle": resolved_handle})
    persona_row = p_res.fetchone()
    if not persona_row:
        raise HTTPException(status_code=404, detail="Persona not found")
    if allow_owner and getattr(persona_row, "tenant_id", None):
        await set_tenant_local(db, persona_row.tenant_id)

    as_of_dt = _parse_iso_dt(as_of, "as_of") if as_of else None
    if as_of_dt is not None and not is_owner:
        as_of_dt = None

    if q and q.strip():
        recalled = await recall_memories(
            db,
            str(persona_row.id),
            q.strip(),
            limit=limit,
            include_owner_only=allow_owner,
            as_of=as_of_dt,
            expand_graph=True,
            check_sufficiency=explain,
            explain=explain,
        )
        items = [_hit_to_item(h, explain=explain) for h in recalled["hits"]]
        out: dict[str, Any] = {"memories": items, "count": len(items)}
        if explain:
            out["explain_summary"] = {
                "rewritten_query": recalled["rewritten_query"],
                "is_low_confidence": recalled["is_low_confidence"],
                "max_score": recalled["max_score"],
                "graph_expanded_count": recalled["graph_expanded_count"],
            }
        return out

    clauses = ["persona_id = :persona_id"]
    params: dict[str, Any] = {"persona_id": persona_row.id, "limit": limit}
    if not allow_owner:
        clauses.append("visibility = 'public'")
    else:
        clauses.append("visibility IN ('public', 'owner_only')")

    if as_of_dt is not None:
        clauses.append("valid_from <= :as_of")
        clauses.append("(valid_until IS NULL OR valid_until > :as_of)")
        params["as_of"] = as_of_dt
    elif not allow_expired:
        clauses.append("valid_until IS NULL")

    if memory_type and memory_type.strip():
        clauses.append("memory_type = :memory_type")
        params["memory_type"] = normalize_memory_type(memory_type)
    if tag and tag.strip():
        clauses.append(":tag = ANY(entity_tags)")
        params["tag"] = tag.strip().lower()
    if scene_id and scene_id.strip():
        try:
            params["scene_id"] = uuid.UUID(scene_id.strip())
            clauses.append("scene_id = :scene_id")
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="Invalid scene_id") from exc

    m_res = await db.execute(
        text(
            f"""
            SELECT id, source_type, media_url, narrative_text, metadata, captured_at, created_at,
                   memory_type, episode_summary, foresight_note, entity_tags, visibility,
                   is_pinned, salience, confidence, stability_days, recall_count,
                   last_recalled_at, scene_id, superseded_by, valid_from, valid_until
            FROM persona_memories
            WHERE {' AND '.join(clauses)}
            ORDER BY is_pinned DESC, COALESCE(captured_at, created_at) DESC
            LIMIT :limit
            """
        ),
        params,
    )
    items = [_format_memory_record(row) for row in m_res.fetchall()]
    return {"memories": items, "count": len(items)}


@router.get("/scenes")
async def list_scenes(
    handle: str = Query(...),
    db: AsyncSession = Depends(get_db),
):
    clean = handle.strip().lower()
    p_res = await db.execute(
        text("SELECT id FROM personas WHERE handle = :handle AND is_public = true LIMIT 1"),
        {"handle": clean},
    )
    persona_row = p_res.fetchone()
    if not persona_row:
        raise HTTPException(status_code=404, detail="Persona not found")
    res = await db.execute(
        text(
            """
            SELECT id, title, summary, entity_tags, member_count, updated_at
            FROM memory_scenes
            WHERE persona_id = :pid
            ORDER BY member_count DESC, updated_at DESC
            LIMIT 40
            """
        ),
        {"pid": persona_row.id},
    )
    scenes = [
        {
            "id": str(r.id),
            "title": r.title,
            "summary": r.summary,
            "entity_tags": list(r.entity_tags or []),
            "member_count": int(r.member_count or 0),
            "updated_at": _format_iso(r.updated_at),
        }
        for r in res.fetchall()
    ]
    return {"scenes": scenes, "count": len(scenes)}


@router.get("/graph")
async def get_memory_graph(
    handle: str = Query(...),
    user: ClerkUser = Depends(require_clerk_user),
    db: AsyncSession = Depends(get_db),
):
    """Return owner memory relationship graph (capped at 120 nodes / 240 edges)."""
    persona = await require_persona_owner(db, handle, user)
    tenant_id = getattr(persona, "tenant_id", None) or await resolve_persona_tenant_id(db, str(persona.id))
    await set_tenant_local(db, tenant_id)
    n_res = await db.execute(
        text(
            """
            SELECT id, narrative_text, memory_type, is_pinned, salience,
                   entity_tags, visibility, valid_from, valid_until
            FROM persona_memories
            WHERE persona_id = :pid
            ORDER BY is_pinned DESC, valid_until NULLS FIRST, salience DESC
            LIMIT 120
            """
        ),
        {"pid": persona.id},
    )
    nodes = [
        {
            "id": str(r.id),
            "label": str(r.narrative_text)[:72],
            "memory_type": str(getattr(r, "memory_type", "world_fact") or "world_fact"),
            "is_pinned": bool(getattr(r, "is_pinned", False)),
            "salience": float(getattr(r, "salience", 0.5) or 0.5),
            "entity_tags": list(getattr(r, "entity_tags", None) or []),
            "visibility": str(getattr(r, "visibility", "public") or "public"),
            "expired": getattr(r, "valid_until", None) is not None,
        }
        for r in n_res.fetchall()
    ]
    node_ids = {n["id"] for n in nodes}
    e_res = await db.execute(
        text(
            """
            SELECT id, source_memory_id, target_memory_id, relation, valid_until
            FROM memory_edges
            WHERE persona_id = :pid
            ORDER BY created_at DESC
            LIMIT 240
            """
        ),
        {"pid": persona.id},
    )
    edges = [
        {
            "id": str(r.id),
            "source": str(r.source_memory_id),
            "target": str(r.target_memory_id),
            "relation": str(r.relation),
            "expired": getattr(r, "valid_until", None) is not None,
        }
        for r in e_res.fetchall()
        if str(r.source_memory_id) in node_ids and str(r.target_memory_id) in node_ids
    ]
    return {"nodes": nodes, "edges": edges}


class ExtractPreviewRequest(BaseModel):
    text: str = Field(..., min_length=1, max_length=4000)
    context_label: str = "note"


@router.post("/extract-preview")
async def extract_preview(
    req: ExtractPreviewRequest,
    user: ClerkUser = Depends(require_clerk_user),
):
    del user
    cells = await extract_memcells_from_text(req.text, context_label=req.context_label)
    return {"memcells": cells}


class ExplainRecallRequest(BaseModel):
    handle: str
    query: str = Field(..., min_length=1, max_length=600)
    limit: int = Field(default=6, ge=1, le=20)
    as_of: str | None = None
    include_owner_only: bool = True


@router.post("/explain-recall")
async def explain_recall(
    req: ExplainRecallRequest,
    user: ClerkUser = Depends(require_clerk_user),
    db: AsyncSession = Depends(get_db),
):
    persona = await require_persona_owner(db, req.handle, user)
    tenant_id = getattr(persona, "tenant_id", None) or await resolve_persona_tenant_id(db, str(persona.id))
    await set_tenant_local(db, tenant_id)
    as_of_dt = _parse_iso_dt(req.as_of, "as_of") if req.as_of else None
    res = await recall_memories(
        db,
        str(persona.id),
        req.query.strip(),
        limit=req.limit,
        include_owner_only=req.include_owner_only,
        as_of=as_of_dt,
        expand_graph=True,
        check_sufficiency=True,
        explain=True,
    )
    return {
        "query": res["query"],
        "rewritten_query": res["rewritten_query"],
        "is_low_confidence": res["is_low_confidence"],
        "max_score": res["max_score"],
        "graph_expanded_count": res["graph_expanded_count"],
        "hits": [_hit_to_item(h, explain=True) for h in res["hits"]],
    }


class ReflectRequest(BaseModel):
    handle: str
    question: str = Field(..., min_length=1, max_length=600)
    include_owner_only: bool = True


@router.post("/reflect")
async def reflect_endpoint(
    req: ReflectRequest,
    user: ClerkUser = Depends(require_clerk_user),
    db: AsyncSession = Depends(get_db),
):
    persona = await require_persona_owner(db, req.handle, user)
    tenant_id = getattr(persona, "tenant_id", None) or await resolve_persona_tenant_id(db, str(persona.id))
    await set_tenant_local(db, tenant_id)
    return await reflect_on_memories(
        db,
        str(persona.id),
        req.question.strip(),
        include_owner_only=req.include_owner_only,
    )


class ConsolidateRequest(BaseModel):
    handle: str
    dry_run: bool = True
    apply_clusters: bool = False
    merge_pairs: list[tuple[str, str]] = Field(default_factory=list)
    expire_ids: list[str] = Field(default_factory=list)


@router.post("/consolidate")
async def consolidate_endpoint(
    req: ConsolidateRequest,
    user: ClerkUser = Depends(require_clerk_user),
    db: AsyncSession = Depends(get_db),
):
    persona = await require_persona_owner(db, req.handle, user)
    tenant_id = await resolve_persona_tenant_id(db, str(persona.id))
    return await consolidate_memories(
        db,
        str(persona.id),
        tenant_id,
        dry_run=req.dry_run,
        apply_clusters=req.apply_clusters,
        merge_pairs=req.merge_pairs,
        expire_ids=req.expire_ids,
    )


@router.get("/export")
async def export_memories(
    handle: str = Query(...),
    format: str = Query(default="markdown", pattern="^(markdown|json)$"),
    include_owner_only: bool = Query(default=True),
    user: ClerkUser = Depends(require_clerk_user),
    db: AsyncSession = Depends(get_db),
):
    persona = await require_persona_owner(db, handle, user)
    tenant_id = getattr(persona, "tenant_id", None) or await resolve_persona_tenant_id(db, str(persona.id))
    await set_tenant_local(db, tenant_id)
    pack = await export_memory_pack(db, str(persona.id), include_owner_only=include_owner_only)
    if format == "markdown":
        return PlainTextResponse(
            content=pack["markdown"],
            media_type="text/markdown; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="{persona.handle}-memory-pack.md"'},
        )
    return pack


@router.post("", status_code=status.HTTP_201_CREATED)
async def create_memory(
    request: Request,
    user: ClerkUser = Depends(require_clerk_user),
    db: AsyncSession = Depends(get_db),
):
    """Create a typed MemCell with tenant_id, optional R2 photo, and 768-dim embedding."""
    content_type = (request.headers.get("content-type") or "").lower()
    photo_bytes: bytes | None = None
    photo_mime: str | None = None

    if "multipart/form-data" in content_type or "application/x-www-form-urlencoded" in content_type:
        form = await request.form()
        raw_handle = str(form.get("handle") or "").strip().lower()
        narrative_text = str(form.get("narrative_text") or form.get("caption") or "").strip()
        source_type = str(form.get("source_type") or "manual").strip() or "manual"
        memory_type = normalize_memory_type(str(form.get("memory_type") or "world_fact"))
        episode_summary = str(form.get("episode_summary") or "").strip() or None
        foresight_note = str(form.get("foresight_note") or "").strip() or None
        raw_tags = str(form.get("entity_tags") or "").strip()
        entity_tags = [t.strip() for t in raw_tags.split(",") if t.strip()] if raw_tags else []
        visibility = normalize_visibility(str(form.get("visibility") or "public"))
        is_pinned = str(form.get("is_pinned") or "").strip().lower() in ("1", "true", "yes")
        salience = _parse_salience(form.get("salience"))
        supersedes_tag = str(form.get("supersedes_tag") or "").strip().lower() or None
        metadata = _parse_metadata(form.get("metadata"))
        captured_at = _parse_iso_dt(form.get("captured_at"), "captured_at")
        valid_until = _parse_iso_dt(form.get("valid_until"), "valid_until")
        media_url = _validate_http_url(str(form.get("media_url"))) if form.get("media_url") else None

        upload = form.get("photo")
        if upload is not None and hasattr(upload, "read"):
            raw_mime = (getattr(upload, "content_type", "") or "").strip().lower()
            if raw_mime not in ALLOWED_IMAGE_TYPES:
                raise HTTPException(
                    status_code=400,
                    detail="photo must be image/jpeg, image/png, or image/webp",
                )
            data = await upload.read(MAX_PHOTO_BYTES + 1)
            if len(data) > MAX_PHOTO_BYTES:
                raise HTTPException(status_code=413, detail="photo exceeds 10 MB limit")
            if data:
                photo_bytes = data
                photo_mime = raw_mime
    else:
        try:
            body = await request.json()
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="Invalid JSON body") from exc
        if not isinstance(body, dict):
            raise HTTPException(status_code=400, detail="JSON body must be an object")
        raw_handle = str(body.get("handle") or "").strip().lower()
        narrative_text = str(body.get("narrative_text") or body.get("caption") or "").strip()
        source_type = str(body.get("source_type") or "manual").strip() or "manual"
        memory_type = normalize_memory_type(body.get("memory_type"))
        episode_summary = str(body.get("episode_summary") or "").strip() or None
        foresight_note = str(body.get("foresight_note") or "").strip() or None
        raw_tags = body.get("entity_tags")
        entity_tags = (
            [str(t).strip() for t in raw_tags if str(t).strip()]
            if isinstance(raw_tags, list)
            else ([t.strip() for t in str(raw_tags or "").split(",") if t.strip()] if raw_tags else [])
        )
        visibility = normalize_visibility(body.get("visibility"))
        is_pinned = bool(body.get("is_pinned", False))
        salience = _parse_salience(body.get("salience"))
        supersedes_tag = str(body.get("supersedes_tag") or "").strip().lower() or None
        metadata = _parse_metadata(body.get("metadata"))
        captured_at = _parse_iso_dt(body.get("captured_at"), "captured_at")
        valid_until = _parse_iso_dt(body.get("valid_until"), "valid_until")
        media_url = _validate_http_url(body.get("media_url")) if body.get("media_url") else None

    if not raw_handle:
        raise HTTPException(status_code=400, detail="handle is required")
    if not narrative_text:
        raise HTTPException(status_code=400, detail="narrative_text is required")

    persona = await require_persona_owner(db, raw_handle, user)
    tenant_id = await resolve_persona_tenant_id(db, str(persona.id))
    media_r2_key: str | None = None

    if photo_bytes is not None and photo_mime is not None:
        ext = ALLOWED_IMAGE_TYPES[photo_mime]
        storage = get_storage()
        key = sanitize_key("memories", persona.handle, f"{uuid.uuid4()}.{ext}")
        await asyncio.to_thread(storage.put_bytes, "public", key, photo_bytes, photo_mime)
        media_r2_key = key
        media_url = storage.public_url(key)

    retained = await retain_memory(
        db,
        str(persona.id),
        tenant_id,
        MemCellDraft(
            narrative_text=narrative_text,
            memory_type=memory_type,
            episode_summary=episode_summary,
            foresight_note=foresight_note,
            entity_tags=normalize_entity_tags(entity_tags),
            visibility=visibility,
            salience=salience,
            is_pinned=is_pinned,
            supersedes_tag=supersedes_tag,
            source_type=source_type[:40],
            media_url=media_url,
            media_r2_key=media_r2_key,
            captured_at=captured_at,
            valid_until=valid_until,
            metadata=metadata,
        ),
        embed=True,
    )
    return {
        "id": retained["id"],
        "image_url": media_url,
        "media_url": media_url,
        "caption": narrative_text,
        "narrative_text": narrative_text,
        "source_type": source_type[:40],
        "memory_type": retained["memory_type"],
        "episode_summary": episode_summary,
        "foresight_note": foresight_note,
        "entity_tags": retained["entity_tags"],
        "visibility": retained["visibility"],
        "is_pinned": retained["is_pinned"],
        "salience": salience,
        "superseded": retained["superseded"],
        "metadata": metadata,
        "date": _format_iso(captured_at),
    }


class UpdateMemoryRequest(BaseModel):
    narrative_text: str | None = Field(default=None, min_length=1, max_length=4000)
    memory_type: str | None = None
    episode_summary: str | None = Field(default=None, max_length=240)
    foresight_note: str | None = Field(default=None, max_length=240)
    entity_tags: list[str] | None = None
    visibility: str | None = None
    is_pinned: bool | None = None
    salience: float | None = Field(default=None, ge=0.0, le=1.0)
    expire: bool | None = None
    restore: bool | None = None


@router.patch("/{memory_id}")
async def update_memory(
    memory_id: str,
    req: UpdateMemoryRequest,
    user: ClerkUser = Depends(require_clerk_user),
    db: AsyncSession = Depends(get_db),
):
    try:
        mem_uuid = uuid.UUID(memory_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Invalid memory id") from exc

    res = await db.execute(
        text(
            """
            SELECT m.id, m.persona_id, p.clerk_user_id, p.tenant_id
            FROM persona_memories m
            JOIN personas p ON p.id = m.persona_id
            WHERE m.id = :id
            LIMIT 1
            """
        ),
        {"id": mem_uuid},
    )
    owner_row = res.fetchone()
    if not owner_row:
        raise HTTPException(status_code=404, detail="Memory not found")
    if not owner_row.clerk_user_id or owner_row.clerk_user_id != user.sub:
        raise HTTPException(status_code=403, detail="Not authorized to update this memory")
    if getattr(owner_row, "tenant_id", None):
        await set_tenant_local(db, owner_row.tenant_id)

    sets = ["updated_at = NOW()"]
    params: dict[str, Any] = {"id": mem_uuid}

    if req.narrative_text is not None:
        sets.append("narrative_text = :narrative_text")
        params["narrative_text"] = req.narrative_text.strip()
        vec = await embeddings.embed_text(req.narrative_text.strip(), task_type="RETRIEVAL_DOCUMENT")
        if vec is not None:
            cast_type = await rag._detect_embedding_cast(db)
            sets.append(f"embedding = CAST(:embedding AS {cast_type})")
            sets.append("embedding_model = :embedding_model")
            params["embedding"] = rag.format_pgvector(vec)
            params["embedding_model"] = embeddings.EMBEDDING_MODEL
    if req.memory_type is not None:
        sets.append("memory_type = :memory_type")
        params["memory_type"] = normalize_memory_type(req.memory_type)
    if req.episode_summary is not None:
        sets.append("episode_summary = :episode_summary")
        params["episode_summary"] = req.episode_summary.strip() or None
    if req.foresight_note is not None:
        sets.append("foresight_note = :foresight_note")
        params["foresight_note"] = req.foresight_note.strip() or None
    if req.entity_tags is not None:
        sets.append("entity_tags = :entity_tags")
        params["entity_tags"] = normalize_entity_tags(req.entity_tags)
    if req.visibility is not None:
        sets.append("visibility = :visibility")
        params["visibility"] = normalize_visibility(req.visibility)
    if req.is_pinned is not None:
        sets.append("is_pinned = :is_pinned")
        params["is_pinned"] = bool(req.is_pinned)
    if req.salience is not None:
        sets.append("salience = :salience")
        params["salience"] = float(req.salience)
    if req.expire:
        sets.append("valid_until = NOW()")
    elif req.restore:
        sets.append("valid_until = NULL")
        sets.append("superseded_by = NULL")

    upd = await db.execute(
        text(
            f"""
            UPDATE persona_memories
            SET {', '.join(sets)}
            WHERE id = :id
            RETURNING id, source_type, media_url, narrative_text, metadata, captured_at,
                      memory_type, episode_summary, foresight_note, entity_tags, visibility,
                      is_pinned, salience, confidence, stability_days, recall_count,
                      last_recalled_at, scene_id, superseded_by, valid_from, valid_until
            """
        ),
        params,
    )
    row = upd.fetchone()
    await db.commit()
    return _format_memory_record(row)


@router.delete("/{memory_id}")
async def delete_memory(
    memory_id: str,
    user: ClerkUser = Depends(require_clerk_user),
    db: AsyncSession = Depends(get_db),
):
    """Delete a memory owned by the authenticated user and return snapshot for 6s Undo."""
    try:
        mem_uuid = uuid.UUID(memory_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Invalid memory id") from exc

    res = await db.execute(
        text(
            """
            SELECT m.*, p.clerk_user_id, p.tenant_id AS persona_tenant_id
            FROM persona_memories m
            JOIN personas p ON p.id = m.persona_id
            WHERE m.id = :id
            LIMIT 1
            """
        ),
        {"id": mem_uuid},
    )
    row = res.fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Memory not found")
    if not row.clerk_user_id or row.clerk_user_id != user.sub:
        raise HTTPException(status_code=403, detail="Not authorized to delete this memory")
    tenant_id = getattr(row, "persona_tenant_id", None) or getattr(row, "tenant_id", None)
    if tenant_id:
        await set_tenant_local(db, tenant_id)

    snapshot = _format_memory_record(row)
    await db.execute(text("DELETE FROM persona_memories WHERE id = :id"), {"id": mem_uuid})
    await db.commit()
    return {"status": "deleted", "id": str(mem_uuid), "snapshot": snapshot}
