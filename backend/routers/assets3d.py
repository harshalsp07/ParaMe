"""3D Prop, Wardrobe & 1-Photo Room Forge router (TRELLIS.2-4B + SHARP/One2Scene + CC0 starters)."""

from __future__ import annotations

import json
import logging
import os
import uuid
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from db.session import get_db
from services.auth import ClerkUser, require_clerk_user, require_persona_owner
from services.billing_providers import CREDIT_COSTS
from services.credits import InsufficientCreditsError, refund_credits, reserve_for_tenant_job
from services.jobs import JobDispatchError, JobManager

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/assets3d", tags=["3D Asset Forge"])
_default_job_manager = JobManager()

AssetKind = Literal["prop", "wearable", "furniture", "pet", "room_vignette"]
RoomGenMode = Literal["sharp_diorama", "one2scene_360"]

STARTER_CC0_PROPS: tuple[dict[str, str], ...] = (
    {"id": "cc0_glasses_round", "title": "Round Glasses", "kind": "wearable", "slot": "head_eyes", "license": "CC0"},
    {"id": "cc0_headphones_studio", "title": "Studio Headphones", "kind": "wearable", "slot": "head_top", "license": "CC0"},
    {"id": "cc0_mug_espresso", "title": "Ceramic Mug", "kind": "prop", "slot": "hand_right", "license": "CC0"},
    {"id": "cc0_cap_classic", "title": "Classic Cap", "kind": "wearable", "slot": "head_top", "license": "CC0"},
)


class CreateAsset3DRequest(BaseModel):
    handle: str
    kind: AssetKind
    title: str = Field(..., min_length=1, max_length=100)
    prompt: str = Field(default="", max_length=600)
    attach_slot: str | None = Field(default=None, max_length=32)
    source_photo_key: str | None = None


class CreateRoom3DRequest(BaseModel):
    handle: str
    title: str = Field(..., min_length=1, max_length=100)
    photo_key: str = Field(..., min_length=1)
    mode: RoomGenMode = "sharp_diorama"


class EquipAssetRequest(BaseModel):
    handle: str
    is_equipped: bool
    transform_json: dict[str, Any] = Field(default_factory=dict)


@router.get("/starters")
async def list_cc0_starters():
    return {"starters": list(STARTER_CC0_PROPS)}


@router.get("/{handle}")
async def list_persona_assets(handle: str, db: AsyncSession = Depends(get_db)):
    clean = handle.strip().lower()
    res = await db.execute(
        text(
            """
            SELECT a.id, a.kind, a.attach_slot, a.title, a.prompt, a.glb_r2_key,
                   a.spz_r2_key, a.preview_png_key, a.transform_json, a.is_equipped
            FROM twin_3d_assets a
            JOIN personas p ON p.id = a.persona_id
            WHERE LOWER(p.handle) = :handle
            ORDER BY a.is_equipped DESC, a.created_at DESC
            LIMIT 100
            """
        ),
        {"handle": clean},
    )
    rows = res.fetchall()
    return {
        "assets": [
            {
                "id": str(r.id),
                "kind": r.kind,
                "attach_slot": r.attach_slot,
                "title": r.title,
                "prompt": r.prompt,
                "glb_r2_key": r.glb_r2_key,
                "spz_r2_key": r.spz_r2_key,
                "preview_png_key": r.preview_png_key,
                "transform_json": r.transform_json or {},
                "is_equipped": bool(r.is_equipped),
            }
            for r in rows
        ]
    }


@router.post("/generate", status_code=201)
async def queue_asset_generation(
    req: CreateAsset3DRequest,
    user: ClerkUser = Depends(require_clerk_user),
    db: AsyncSession = Depends(get_db),
):
    clean = req.handle.strip().lower()
    if not req.prompt.strip() and not req.source_photo_key:
        raise HTTPException(status_code=422, detail="Provide either prompt or source_photo_key.")
    persona = await require_persona_owner(db, clean, user)
    asset_id = str(uuid.uuid4())
    credit_cost = int(CREDIT_COSTS["asset_trellis_3d"])
    reserved_credits = 0
    if persona.tenant_id is not None:
        try:
            reserved_credits = await reserve_for_tenant_job(
                db,
                tenant_id=persona.tenant_id,
                credits=credit_cost,
                job_id=asset_id,
                description=f"3D asset forge ({req.kind}: {req.title.strip()[:40]})",
            )
        except InsufficientCreditsError as exc:
            await db.rollback()
            raise HTTPException(status_code=402, detail=str(exc)) from exc

    glb_key = f"assets3d/{clean}/{asset_id}.glb"
    preview_key = f"assets3d/{clean}/{asset_id}.png"
    await db.execute(
        text(
            """
            INSERT INTO twin_3d_assets (
                id, tenant_id, persona_id, kind, attach_slot, title, prompt,
                glb_r2_key, preview_png_key, transform_json, is_equipped
            )
            VALUES (
                :id, :tid, :pid, :kind, :slot, :title, :prompt,
                :glb, :preview, CAST(:transform AS jsonb), false
            )
            """
        ),
        {
            "id": asset_id,
            "tid": persona.tenant_id,
            "pid": persona.id,
            "kind": req.kind,
            "slot": req.attach_slot,
            "title": req.title.strip(),
            "prompt": req.prompt.strip(),
            "glb": glb_key,
            "preview": preview_key,
            "transform": json.dumps({}),
        },
    )
    await db.commit()

    job_id: str | None = None
    modal_fn = os.environ.get("MODAL_GENERATE_3D_ASSET_FN", "parame-voice:generate_3d_asset").strip()
    if modal_fn and os.environ.get("MODAL_DISPATCH_ENABLED", "").strip().lower() in ("1", "true", "yes"):
        try:
            job_id = await _default_job_manager.spawn(
                db,
                persona.id,
                "generate_3d_asset",
                {
                    "asset_id": asset_id,
                    "handle": clean,
                    "kind": req.kind,
                    "prompt": req.prompt.strip(),
                    "source_photo_key": req.source_photo_key,
                },
                modal_fn,
            )
        except JobDispatchError:
            logger.warning("Failed to dispatch generate_3d_asset for %s", asset_id)
            if reserved_credits > 0 and persona.tenant_id is not None:
                await refund_credits(
                    db,
                    tenant_id=persona.tenant_id,
                    credits=reserved_credits,
                    job_id=asset_id,
                    reason="Auto-refund after 3D asset dispatch error",
                )
                await db.commit()
            raise HTTPException(status_code=503, detail="3D asset worker unavailable; credits refunded.")

    return {
        "id": asset_id,
        "job_id": job_id,
        "provider": "trellis2_4b_mit",
        "credits_est": credit_cost,
        "credits_reserved": reserved_credits,
        "glb_r2_key": glb_key,
        "preview_png_key": preview_key,
    }


@router.post("/rooms/generate", status_code=201)
async def queue_room_generation(
    req: CreateRoom3DRequest,
    user: ClerkUser = Depends(require_clerk_user),
    db: AsyncSession = Depends(get_db),
):
    clean = req.handle.strip().lower()
    persona = await require_persona_owner(db, clean, user)
    room_id = str(uuid.uuid4())
    cost_key = "room_sharp_3dgs" if req.mode == "sharp_diorama" else "room_one2scene_360"
    credit_cost = int(CREDIT_COSTS[cost_key])
    reserved_credits = 0
    if persona.tenant_id is not None:
        try:
            reserved_credits = await reserve_for_tenant_job(
                db,
                tenant_id=persona.tenant_id,
                credits=credit_cost,
                job_id=room_id,
                description=f"3D room forge ({req.mode}: {req.title.strip()[:40]})",
            )
        except InsufficientCreditsError as exc:
            await db.rollback()
            raise HTTPException(status_code=402, detail=str(exc)) from exc

    spz_key = f"scenes/{clean}/{room_id}.spz"
    preview_key = f"scenes/{clean}/{room_id}.png"
    await db.execute(
        text(
            """
            INSERT INTO twin_3d_assets (
                id, tenant_id, persona_id, kind, title, prompt, spz_r2_key, preview_png_key
            )
            VALUES (:id, :tid, :pid, 'room_vignette', :title, :prompt, :spz, :preview)
            """
        ),
        {
            "id": room_id,
            "tid": persona.tenant_id,
            "pid": persona.id,
            "title": req.title.strip(),
            "prompt": req.mode,
            "spz": spz_key,
            "preview": preview_key,
        },
    )
    await db.commit()

    job_id: str | None = None
    modal_fn = os.environ.get("MODAL_GENERATE_3D_ROOM_FN", "parame-voice:generate_3d_room").strip()
    if modal_fn and os.environ.get("MODAL_DISPATCH_ENABLED", "").strip().lower() in ("1", "true", "yes"):
        try:
            job_id = await _default_job_manager.spawn(
                db,
                persona.id,
                "generate_3d_room",
                {
                    "room_id": room_id,
                    "handle": clean,
                    "photo_key": req.photo_key,
                    "mode": req.mode,
                },
                modal_fn,
            )
        except JobDispatchError:
            logger.warning("Failed to dispatch generate_3d_room for %s", room_id)
            if reserved_credits > 0 and persona.tenant_id is not None:
                await refund_credits(
                    db,
                    tenant_id=persona.tenant_id,
                    credits=reserved_credits,
                    job_id=room_id,
                    reason="Auto-refund after 3D room dispatch error",
                )
                await db.commit()
            raise HTTPException(status_code=503, detail="3D room worker unavailable; credits refunded.")

    return {
        "id": room_id,
        "job_id": job_id,
        "mode": req.mode,
        "credits_est": credit_cost,
        "credits_reserved": reserved_credits,
        "spz_r2_key": spz_key,
        "preview_png_key": preview_key,
    }


@router.patch("/{asset_id}/equip")
async def equip_asset(
    asset_id: uuid.UUID,
    req: EquipAssetRequest,
    user: ClerkUser = Depends(require_clerk_user),
    db: AsyncSession = Depends(get_db),
):
    persona = await require_persona_owner(db, req.handle.strip().lower(), user)
    res = await db.execute(
        text(
            """
            UPDATE twin_3d_assets
            SET is_equipped = :eq,
                transform_json = CAST(:tx AS jsonb),
                updated_at = NOW()
            WHERE id = :id AND persona_id = :pid
            RETURNING id
            """
        ),
        {
            "id": str(asset_id),
            "pid": persona.id,
            "eq": bool(req.is_equipped),
            "tx": json.dumps(req.transform_json or {}),
        },
    )
    if res.fetchone() is None:
        raise HTTPException(status_code=404, detail="Asset not found")
    await db.commit()
    return {"id": str(asset_id), "is_equipped": bool(req.is_equipped)}
