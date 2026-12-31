"""Opt-in Live Pulse presence endpoints, hard-gated by killswitch & privacy controls."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from db.session import get_db
from db.tenant import set_tenant_local
from services.auth import ClerkUser, require_clerk_user, require_persona_owner
from services.live_pulse import PulseKind, sanitize_pulse_payload
from services.redis_cache import shared_redis

router = APIRouter(prefix="/api/pulse", tags=["Live Pulse"])


class UpsertPulseRequest(BaseModel):
    handle: str
    kind: PulseKind
    payload: dict[str, Any] = Field(default_factory=dict)
    ttl_minutes: int = Field(default=60, ge=5, le=1440)


@router.put("")
async def upsert_live_pulse(
    req: UpsertPulseRequest,
    user: ClerkUser = Depends(require_clerk_user),
    db: AsyncSession = Depends(get_db),
):
    persona = await require_persona_owner(db, req.handle.strip().lower(), user)
    if getattr(persona, "tenant_id", None) is not None:
        await set_tenant_local(db, persona.tenant_id)
    if await shared_redis.is_kill_switch_active(str(persona.id)):
        raise HTTPException(status_code=423, detail="Twin killswitch is active; Live Pulse paused.")
    clean_payload = sanitize_pulse_payload(req.kind, req.payload)
    expires_at = datetime.now(timezone.utc) + timedelta(minutes=int(req.ttl_minutes))
    await db.execute(
        text(
            """
            INSERT INTO persona_live_pulse (tenant_id, persona_id, kind, payload_json, expires_at, updated_at)
            VALUES (:tid, :pid, :kind, CAST(:payload AS jsonb), :exp, NOW())
            ON CONFLICT (persona_id, kind)
            DO UPDATE SET payload_json = EXCLUDED.payload_json,
                          expires_at = EXCLUDED.expires_at,
                          updated_at = NOW()
            """
        ),
        {
            "tid": persona.tenant_id,
            "pid": persona.id,
            "kind": req.kind,
            "payload": json.dumps(clean_payload),
            "exp": expires_at,
        },
    )
    await db.commit()
    return {"kind": req.kind, "payload": clean_payload, "expires_at": expires_at.isoformat()}


@router.get("/{handle}")
async def get_live_pulse(handle: str, db: AsyncSession = Depends(get_db)):
    clean = handle.strip().lower()
    p_res = await db.execute(
        text("SELECT id, tenant_id, is_public FROM personas WHERE LOWER(handle) = :handle LIMIT 1"),
        {"handle": clean},
    )
    persona = p_res.fetchone()
    if persona is None or getattr(persona, "is_public", True) is False:
        raise HTTPException(status_code=404, detail="Persona not found")
    if await shared_redis.is_kill_switch_active(str(persona.id)):
        return {"handle": clean, "paused": True, "items": []}
    if getattr(persona, "tenant_id", None) is not None:
        await set_tenant_local(db, persona.tenant_id)

    res = await db.execute(
        text(
            """
            SELECT kind, payload_json, expires_at
            FROM persona_live_pulse
            WHERE persona_id = :pid AND expires_at > NOW()
            ORDER BY updated_at DESC
            """
        ),
        {"pid": persona.id},
    )
    return {
        "handle": clean,
        "paused": False,
        "items": [
            {
                "kind": r.kind,
                "payload": r.payload_json or {},
                "expires_at": r.expires_at.isoformat() if r.expires_at else None,
            }
            for r in res.fetchall()
        ],
    }
