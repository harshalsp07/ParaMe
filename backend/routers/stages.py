"""Multi-Twin Dyadic Stage API (/stage/[stageId]) supporting debates, duets & Time-Capsule self-debates."""

from __future__ import annotations

import uuid
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from db.session import get_db
from services.auth import ClerkUser, require_clerk_user, require_persona_owner

router = APIRouter(prefix="/api/stages", tags=["Multi-Twin Stage"])

StageMode = Literal["conversation", "debate", "duet", "time_capsule"]


class CreateStageRequest(BaseModel):
    host_handle: str
    guest_handle: str
    topic: str = Field(..., min_length=2, max_length=200)
    mode: StageMode = "conversation"
    turn_cap: int = Field(default=16, ge=2, le=32)
    room_spz_r2_key: str | None = None


@router.post("", status_code=201)
async def create_stage(
    req: CreateStageRequest,
    user: ClerkUser = Depends(require_clerk_user),
    db: AsyncSession = Depends(get_db),
):
    host_clean = req.host_handle.strip().lower()
    guest_clean = req.guest_handle.strip().lower()
    host = await require_persona_owner(db, host_clean, user)

    if req.mode == "time_capsule":
        guest_id = host.id
    else:
        g_res = await db.execute(
            text(
                """
                SELECT id, allow_duet_collab
                FROM personas
                WHERE LOWER(handle) = :handle
                LIMIT 1
                """
            ),
            {"handle": guest_clean},
        )
        guest = g_res.fetchone()
        if guest is None:
            raise HTTPException(status_code=404, detail="Guest twin not found")
        if str(guest.id) != str(host.id) and not bool(guest.allow_duet_collab):
            raise HTTPException(
                status_code=403,
                detail="Guest twin has not enabled multi-twin collaborations.",
            )
        guest_id = guest.id

    stage_id = str(uuid.uuid4())
    await db.execute(
        text(
            """
            INSERT INTO multi_twin_sessions (
                id, tenant_id, host_persona_id, guest_persona_id, topic, mode, turn_cap, room_spz_r2_key
            )
            VALUES (:id, :tid, :hid, :gid, :topic, :mode, :cap, :room)
            """
        ),
        {
            "id": stage_id,
            "tid": host.tenant_id,
            "hid": host.id,
            "gid": guest_id,
            "topic": req.topic.strip(),
            "mode": req.mode,
            "cap": int(req.turn_cap),
            "room": req.room_spz_r2_key,
        },
    )
    await db.commit()
    return {
        "id": stage_id,
        "mode": req.mode,
        "stereo_pan": {"host": -0.35, "guest": 0.35},
        "turn_cap": int(req.turn_cap),
        "stage_path": f"/stage/{stage_id}",
    }


@router.get("/{stage_id}")
async def get_stage(stage_id: uuid.UUID, db: AsyncSession = Depends(get_db)):
    res = await db.execute(
        text(
            """
            SELECT s.id, s.topic, s.mode, s.turn_cap, s.room_spz_r2_key, s.status,
                   hp.handle AS host_handle, gp.handle AS guest_handle
            FROM multi_twin_sessions s
            JOIN personas hp ON hp.id = s.host_persona_id
            JOIN personas gp ON gp.id = s.guest_persona_id
            WHERE s.id = :id
            LIMIT 1
            """
        ),
        {"id": str(stage_id)},
    )
    row = res.fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="Stage session not found")
    return {
        "id": str(row.id),
        "host_handle": row.host_handle,
        "guest_handle": row.guest_handle,
        "topic": row.topic,
        "mode": row.mode,
        "turn_cap": int(row.turn_cap),
        "room_spz_r2_key": row.room_spz_r2_key,
        "status": row.status,
        "stereo_pan": {"host": -0.35, "guest": 0.35},
    }


class StageNextTurnRequest(BaseModel):
    turn_index: int = Field(default=0, ge=0, le=32)
    last_utterance: str = Field(default="", max_length=1000)


@router.post("/{stage_id}/next-turn")
async def advance_stage_turn(
    stage_id: uuid.UUID,
    req: StageNextTurnRequest,
    db: AsyncSession = Depends(get_db),
):
    """Arbitrate stereo-panned turn order (`±0.35`) for a live multi-twin or Time-Capsule stage."""
    import sys
    from pathlib import Path

    repo_root = str(Path(__file__).resolve().parents[2])
    if repo_root not in sys.path:
        sys.path.insert(0, repo_root)
    from agent.stage_arbitrator import StageArbitrator

    stage = await get_stage(stage_id, db)
    arb = StageArbitrator(
        host_handle=str(stage["host_handle"]),
        guest_handle=str(stage["guest_handle"]),
        turn_cap=int(stage["turn_cap"]),
        turn_index=int(req.turn_index),
    )
    return arb.next_turn(req.last_utterance)
