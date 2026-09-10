"""Instant persona freeze / kill-switch (<1s DB + Redis + active LiveKit rooms)."""

from __future__ import annotations

import logging
import os
import uuid
from collections.abc import Awaitable, Callable
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from db.session import get_db
from services.auth import ClerkUser, require_clerk_user
from services.redis_cache import UpstashRedisCache, shared_redis
from services.ttl_cache import public_cache

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/personas", tags=["KillSwitch"])

TerminateRoomsFn = Callable[[str], Awaitable[int]]


def _invalidate_persona_caches() -> None:
    public_cache.invalidate_where(
        lambda k: isinstance(k, tuple)
        and len(k) >= 1
        and k[0] in ("persona_public", "chat_persona", "avatar_public", "internal_persona", "tts_persona", "songs_public")
    )


async def _terminate_livekit_rooms_for_persona(persona_id: str) -> int:
    api_key = os.environ.get("LIVEKIT_API_KEY", "").strip()
    api_secret = os.environ.get("LIVEKIT_API_SECRET", "").strip()
    livekit_url = os.environ.get("LIVEKIT_URL", "").strip()
    if not (api_key and api_secret and livekit_url):
        return 0
    try:
        from livekit import api as lk_api

        lk = lk_api.LiveKitAPI(url=livekit_url, api_key=api_key, api_secret=api_secret)
        try:
            rooms = await lk.room.list_rooms(lk_api.ListRoomsRequest())
            terminated = 0
            for room in getattr(rooms, "rooms", []):
                if persona_id in (getattr(room, "metadata", "") or ""):
                    await lk.room.delete_room(lk_api.DeleteRoomRequest(room=room.name))
                    terminated += 1
            return terminated
        finally:
            await lk.aclose()
    except Exception as exc:
        logger.warning("LiveKit room freeze termination skipped (%s)", type(exc).__name__)
        return 0


async def freeze_persona_state(
    db: Any,
    persona_id: str,
    *,
    redis_client: UpstashRedisCache | None = None,
    terminate_rooms_fn: TerminateRoomsFn | None = None,
) -> dict[str, Any]:
    cache = redis_client or shared_redis
    await db.execute(
        text("UPDATE personas SET is_public = false, updated_at = NOW() WHERE id = :pid"),
        {"pid": persona_id},
    )
    await db.commit()
    _invalidate_persona_caches()
    await cache.set_json(f"frozen:{persona_id}", 1, ttl_s=86400 * 30)
    terminator = terminate_rooms_fn or _terminate_livekit_rooms_for_persona
    rooms_terminated = await terminator(persona_id)
    return {
        "frozen": True,
        "persona_id": persona_id,
        "rooms_terminated": rooms_terminated,
    }


async def unfreeze_persona_state(
    db: Any,
    persona_id: str,
    *,
    redis_client: UpstashRedisCache | None = None,
) -> dict[str, Any]:
    cache = redis_client or shared_redis
    await db.execute(
        text("UPDATE personas SET is_public = true, updated_at = NOW() WHERE id = :pid"),
        {"pid": persona_id},
    )
    await db.commit()
    _invalidate_persona_caches()
    await cache.delete(f"frozen:{persona_id}")
    return {
        "frozen": False,
        "persona_id": persona_id,
    }


@router.post("/{persona_id}/freeze")
async def freeze_persona(
    persona_id: uuid.UUID,
    user: ClerkUser = Depends(require_clerk_user),
    db: AsyncSession = Depends(get_db),
):
    res = await db.execute(
        text("SELECT id, clerk_user_id FROM personas WHERE id = :pid LIMIT 1"),
        {"pid": persona_id},
    )
    persona = res.fetchone()
    if not persona:
        raise HTTPException(status_code=404, detail="Persona not found")
    if not persona.clerk_user_id or persona.clerk_user_id != user.sub:
        raise HTTPException(status_code=403, detail="Not authorized to freeze this persona")
    return await freeze_persona_state(db, str(persona.id))


@router.post("/{persona_id}/unfreeze")
async def unfreeze_persona(
    persona_id: uuid.UUID,
    user: ClerkUser = Depends(require_clerk_user),
    db: AsyncSession = Depends(get_db),
):
    res = await db.execute(
        text("SELECT id, clerk_user_id FROM personas WHERE id = :pid LIMIT 1"),
        {"pid": persona_id},
    )
    persona = res.fetchone()
    if not persona:
        raise HTTPException(status_code=404, detail="Persona not found")
    if not persona.clerk_user_id or persona.clerk_user_id != user.sub:
        raise HTTPException(status_code=403, detail="Not authorized to unfreeze this persona")
    return await unfreeze_persona_state(db, str(persona.id))
