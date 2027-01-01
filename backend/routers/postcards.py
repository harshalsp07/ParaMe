"""Interactive shareable 3D Web Postcards API (/p/[postcardId])."""

from __future__ import annotations

import json
import uuid
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from db.session import get_db
from db.tenant import set_tenant_local
from services.auth import ClerkUser, require_clerk_user, require_persona_owner
from services.storage import R2Storage

router = APIRouter(prefix="/api/postcards", tags=["3D Postcards"])


def get_storage() -> R2Storage:
    return R2Storage()


def _safe_public_url(storage: R2Storage, key: str | None) -> str | None:
    if not key:
        return None
    try:
        return storage.public_url(key)
    except (RuntimeError, ValueError):
        return None


class CreatePostcardRequest(BaseModel):
    handle: str
    title: str = Field(..., min_length=1, max_length=120)
    audio_r2_key: str = Field(..., min_length=1)
    arkit_track_r2_key: str = Field(..., min_length=1)
    room_spz_r2_key: str | None = None
    camera_script_json: dict[str, Any] = Field(default_factory=dict)
    duration_ms: int = Field(default=0, ge=0, le=120_000)
    is_public: bool = True


@router.post("", status_code=201)
async def create_postcard(
    req: CreatePostcardRequest,
    user: ClerkUser = Depends(require_clerk_user),
    db: AsyncSession = Depends(get_db),
):
    persona = await require_persona_owner(db, req.handle.strip().lower(), user)
    if getattr(persona, "tenant_id", None) is not None:
        await set_tenant_local(db, persona.tenant_id)
    postcard_id = str(uuid.uuid4())
    await db.execute(
        text(
            """
            INSERT INTO postcards (
                id, tenant_id, persona_id, title, audio_r2_key, arkit_track_r2_key,
                room_spz_r2_key, camera_script_json, duration_ms, is_public
            )
            VALUES (
                :id, :tid, :pid, :title, :audio, :arkit, :room, CAST(:cam AS jsonb), :dur, :pub
            )
            """
        ),
        {
            "id": postcard_id,
            "tid": persona.tenant_id,
            "pid": persona.id,
            "title": req.title.strip(),
            "audio": req.audio_r2_key.strip(),
            "arkit": req.arkit_track_r2_key.strip(),
            "room": req.room_spz_r2_key.strip() if req.room_spz_r2_key else None,
            "cam": json.dumps(req.camera_script_json or {}),
            "dur": int(req.duration_ms),
            "pub": bool(req.is_public),
        },
    )
    await db.commit()
    return {"id": postcard_id, "share_path": f"/p/{postcard_id}"}


@router.get("/{postcard_id}")
async def get_postcard(
    postcard_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    storage: R2Storage = Depends(get_storage),
):
    res = await db.execute(
        text(
            """
            SELECT pc.id, pc.title, pc.audio_r2_key, pc.arkit_track_r2_key, pc.room_spz_r2_key,
                   pc.camera_script_json, pc.duration_ms, pc.remix_count, p.handle, p.display_name
            FROM postcards pc
            JOIN personas p ON p.id = pc.persona_id
            WHERE pc.id = :id AND pc.is_public = true
            LIMIT 1
            """
        ),
        {"id": str(postcard_id)},
    )
    row = res.fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="Postcard not found")
    return {
        "id": str(row.id),
        "title": row.title,
        "handle": row.handle,
        "display_name": row.display_name,
        "audio_r2_key": row.audio_r2_key,
        "arkit_track_r2_key": row.arkit_track_r2_key,
        "room_spz_r2_key": row.room_spz_r2_key,
        "audio_url": _safe_public_url(storage, row.audio_r2_key),
        "arkit_track_url": _safe_public_url(storage, row.arkit_track_r2_key),
        "room_spz_url": _safe_public_url(storage, row.room_spz_r2_key),
        "camera_script_json": row.camera_script_json or {},
        "duration_ms": int(row.duration_ms),
        "remix_count": int(row.remix_count),
    }


@router.post("/{postcard_id}/remix")
async def record_postcard_remix(postcard_id: uuid.UUID, db: AsyncSession = Depends(get_db)):
    res = await db.execute(
        text("SELECT increment_public_postcard_remix(CAST(:id AS uuid)) AS remix_count"),
        {"id": str(postcard_id)},
    )
    row = res.fetchone()
    if row is None or row.remix_count is None:
        raise HTTPException(status_code=404, detail="Postcard not found")
    await db.commit()
    return {"id": str(postcard_id), "remix_count": int(row.remix_count)}
