"""Memory Vault CRUD routes with R2 photo uploads and real 768-dim embeddings."""

from __future__ import annotations

import asyncio
import json
import logging
import uuid
from datetime import datetime
from typing import Any
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from db.session import get_db
from services import embeddings, rag
from services.auth import ClerkUser, require_clerk_user, require_persona_owner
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


def _parse_captured_at(raw: Any) -> datetime | None:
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
            raise HTTPException(status_code=400, detail="captured_at must be ISO-8601") from exc
    raise HTTPException(status_code=400, detail="captured_at must be ISO-8601")


def _format_memory_record(row: Any) -> dict[str, Any]:
    captured_at = getattr(row, "captured_at", None)
    date_str: str | None = None
    if captured_at is not None:
        date_str = captured_at.isoformat() if hasattr(captured_at, "isoformat") else str(captured_at)
    metadata = getattr(row, "metadata", None)
    return {
        "id": str(row.id),
        "image_url": getattr(row, "media_url", None),
        "media_url": getattr(row, "media_url", None),
        "caption": getattr(row, "narrative_text", ""),
        "narrative_text": getattr(row, "narrative_text", ""),
        "source_type": getattr(row, "source_type", "manual"),
        "metadata": dict(metadata) if isinstance(metadata, dict) else {},
        "date": date_str,
    }


@router.get("")
async def list_memories(
    handle: str | None = Query(default=None),
    persona: str | None = Query(default=None),
    q: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=100),
    db: AsyncSession = Depends(get_db),
):
    """List public memories for a persona (accepts both ?handle= and ?persona=)."""
    resolved_handle = (handle or persona or "").strip().lower()
    if not resolved_handle:
        raise HTTPException(status_code=400, detail="handle query parameter is required")

    p_res = await db.execute(
        text("SELECT id FROM personas WHERE handle = :handle AND is_public = true LIMIT 1"),
        {"handle": resolved_handle},
    )
    persona_row = p_res.fetchone()
    if not persona_row:
        raise HTTPException(status_code=404, detail="Persona not found")

    if q and q.strip():
        hits = await rag.search_memories(db, str(persona_row.id), q.strip(), limit=limit)
        items = [
            {
                "id": hit.id,
                "image_url": hit.media_url,
                "media_url": hit.media_url,
                "caption": hit.narrative_text,
                "narrative_text": hit.narrative_text,
                "source_type": hit.source_type,
                "metadata": hit.metadata,
                "date": hit.captured_at,
                "score": hit.score,
            }
            for hit in hits
        ]
        return {"memories": items, "count": len(items)}

    m_res = await db.execute(
        text(
            """
            SELECT id, source_type, media_url, narrative_text, metadata, captured_at, created_at
            FROM persona_memories
            WHERE persona_id = :persona_id
            ORDER BY COALESCE(captured_at, created_at) DESC
            LIMIT :limit
            """
        ),
        {"persona_id": persona_row.id, "limit": limit},
    )
    items = [_format_memory_record(row) for row in m_res.fetchall()]
    return {"memories": items, "count": len(items)}


@router.post("", status_code=status.HTTP_201_CREATED)
async def create_memory(
    request: Request,
    user: ClerkUser = Depends(require_clerk_user),
    db: AsyncSession = Depends(get_db),
):
    """Create a persona memory with optional photo upload to R2 public and 768-dim embedding."""
    content_type = (request.headers.get("content-type") or "").lower()
    photo_bytes: bytes | None = None
    photo_mime: str | None = None

    if "multipart/form-data" in content_type or "application/x-www-form-urlencoded" in content_type:
        form = await request.form()
        raw_handle = str(form.get("handle") or "").strip().lower()
        narrative_text = str(form.get("narrative_text") or form.get("caption") or "").strip()
        source_type = str(form.get("source_type") or "manual").strip() or "manual"
        metadata = _parse_metadata(form.get("metadata"))
        captured_at = _parse_captured_at(form.get("captured_at"))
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
        metadata = _parse_metadata(body.get("metadata"))
        captured_at = _parse_captured_at(body.get("captured_at"))
        media_url = _validate_http_url(body.get("media_url")) if body.get("media_url") else None

    if not raw_handle:
        raise HTTPException(status_code=400, detail="handle is required")
    if not narrative_text:
        raise HTTPException(status_code=400, detail="narrative_text is required")

    persona = await require_persona_owner(db, raw_handle, user)
    memory_id = uuid.uuid4()

    if photo_bytes is not None and photo_mime is not None:
        ext = ALLOWED_IMAGE_TYPES[photo_mime]
        storage = get_storage()
        key = sanitize_key("memories", persona.handle, f"{memory_id}.{ext}")
        await asyncio.to_thread(
            storage.put_bytes,
            "public",
            key,
            photo_bytes,
            photo_mime,
        )
        media_url = storage.public_url(key)

    vector = await embeddings.embed_text(narrative_text, task_type="RETRIEVAL_DOCUMENT")
    params: dict[str, Any] = {
        "id": memory_id,
        "persona_id": persona.id,
        "source_type": source_type[:30],
        "media_url": media_url,
        "narrative_text": narrative_text,
        "metadata": json.dumps(metadata),
        "captured_at": captured_at,
    }

    if vector is not None:
        cast_type = await rag._detect_embedding_cast(db)
        params["embedding"] = rag.format_pgvector(vector)
        insert_sql = text(
            f"""
            INSERT INTO persona_memories (
                id, persona_id, source_type, media_url, narrative_text,
                metadata, embedding, captured_at
            )
            VALUES (
                :id, :persona_id, :source_type, :media_url, :narrative_text,
                CAST(:metadata AS jsonb), CAST(:embedding AS {cast_type}), :captured_at
            )
            RETURNING id, source_type, media_url, narrative_text, metadata, captured_at
            """
        )
    else:
        insert_sql = text(
            """
            INSERT INTO persona_memories (
                id, persona_id, source_type, media_url, narrative_text,
                metadata, embedding, captured_at
            )
            VALUES (
                :id, :persona_id, :source_type, :media_url, :narrative_text,
                CAST(:metadata AS jsonb), NULL, :captured_at
            )
            RETURNING id, source_type, media_url, narrative_text, metadata, captured_at
            """
        )

    res = await db.execute(insert_sql, params)
    row = res.fetchone()
    await db.commit()
    return _format_memory_record(row)


@router.delete("/{memory_id}")
async def delete_memory(
    memory_id: str,
    user: ClerkUser = Depends(require_clerk_user),
    db: AsyncSession = Depends(get_db),
):
    """Delete a persona memory owned by the authenticated Clerk user."""
    try:
        mem_uuid = uuid.UUID(memory_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Invalid memory id") from exc

    res = await db.execute(
        text(
            """
            SELECT m.id, m.persona_id, p.clerk_user_id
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

    await db.execute(
        text("DELETE FROM persona_memories WHERE id = :id"),
        {"id": mem_uuid},
    )
    await db.commit()
    return {"status": "deleted", "id": str(mem_uuid)}
