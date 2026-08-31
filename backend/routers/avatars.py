"""Avatars API for presigned photo uploads, build triggers, versioning, and rollback."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import uuid
from typing import Any

from botocore.exceptions import ClientError
from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel, field_validator, model_validator
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from db.session import get_db
from services import budget
from services.auth import ClerkUser, require_clerk_user, require_persona_owner
from services.jobs import JobDispatchError, JobManager
from services.storage import R2Storage, _validate_key, _validate_segment
from services.ttl_cache import bind_cache_key, public_cache

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/avatars", tags=["Avatars"])

PRESIGN_EXPIRES_SECONDS = 900
MAX_PHOTO_BYTES = 10 * 1024 * 1024
BUILD_FACE_TIMEOUT_SECONDS = 600
# Conservative Modal L4 estimate (~$0.80/hr); verify against live Modal pricing before billing.
MODAL_L4_CENTS_PER_HOUR = 80.0
BUILD_FACE_EST_COST_CENTS = round(
    (BUILD_FACE_TIMEOUT_SECONDS / 3600.0) * MODAL_L4_CENTS_PER_HOUR,
    2,
)
DEFAULT_MODAL_BUILD_FACE_FN = "parame-voice:build_face"
PUBLIC_AVATAR_CACHE_CONTROL = "public, max-age=60, s-maxage=60"

ALLOWED_IMAGE_CONTENT_TYPES: dict[str, str] = {
    "image/jpeg": "jpg",
    "image/png": "png",
    "image/webp": "webp",
}

_HANDLE_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,49}$")
_default_job_manager = JobManager()


def get_storage() -> R2Storage:
    return R2Storage()


def get_job_manager() -> JobManager:
    return _default_job_manager


def _validate_handle(handle: Any) -> str:
    if not isinstance(handle, str) or not handle.strip():
        raise ValueError("handle must be a non-empty string")
    clean = handle.strip().lower()
    _validate_segment(clean, "handle", allow_internal_slash=False)
    if not _HANDLE_RE.fullmatch(clean):
        raise ValueError("handle contains invalid characters")
    return clean


def _safe_public_url(storage: R2Storage, key: str | None) -> str | None:
    if not key:
        return None
    try:
        return storage.public_url(key)
    except (RuntimeError, ValueError):
        return None


class AvatarUploadRequest(BaseModel):
    handle: str
    content_type: str
    content_length: int | None = None

    @field_validator("handle", mode="before")
    @classmethod
    def _check_handle(cls, value: Any) -> str:
        return _validate_handle(value)

    @field_validator("content_type", mode="before")
    @classmethod
    def _check_content_type(cls, value: Any) -> str:
        if not isinstance(value, str):
            raise ValueError("content_type must be a string")
        normalized = value.strip().lower()
        if normalized not in ALLOWED_IMAGE_CONTENT_TYPES:
            raise ValueError("content_type must be image/jpeg, image/png, or image/webp")
        return normalized

    @field_validator("content_length", mode="before")
    @classmethod
    def _check_content_length(cls, value: Any) -> int | None:
        if value is None:
            return None
        if isinstance(value, bool) or not isinstance(value, int):
            raise ValueError("content_length must be an integer")
        if value <= 0 or value > MAX_PHOTO_BYTES:
            raise ValueError(f"content_length must be between 1 and {MAX_PHOTO_BYTES} bytes")
        return value


class AvatarBuildRequest(BaseModel):
    handle: str
    photo_key: str

    @field_validator("handle", mode="before")
    @classmethod
    def _check_handle(cls, value: Any) -> str:
        return _validate_handle(value)

    @field_validator("photo_key", mode="before")
    @classmethod
    def _check_photo_key(cls, value: Any) -> str:
        return _validate_key(value)

    @model_validator(mode="after")
    def _check_photo_prefix(self) -> "AvatarBuildRequest":
        expected_prefix = f"avatars/{self.handle}/"
        if not self.photo_key.startswith(expected_prefix):
            raise ValueError(f"photo_key must reside under {expected_prefix}")
        return self


async def _mark_avatar_failed(db: AsyncSession, avatar_id: uuid.UUID) -> None:
    try:
        await db.execute(
            text("UPDATE avatars SET status = 'failed' WHERE id = :avatar_id"),
            {"avatar_id": avatar_id},
        )
        await db.commit()
    except Exception:
        logger.warning("Failed to mark avatar_id=%s as failed", avatar_id, exc_info=True)
        await db.rollback()


@router.post("/uploads")
async def create_avatar_upload(
    req: AvatarUploadRequest,
    user: ClerkUser = Depends(require_clerk_user),
    db: AsyncSession = Depends(get_db),
    storage: R2Storage = Depends(get_storage),
):
    """Generate a presigned PUT URL in parame-private for a frontal avatar photo."""
    await require_persona_owner(db, req.handle, user)
    ext = ALLOWED_IMAGE_CONTENT_TYPES[req.content_type]
    photo_key = f"avatars/{req.handle}/uploads/{uuid.uuid4().hex}.{ext}"

    try:
        upload_url = await asyncio.to_thread(
            storage.presign_put,
            "private",
            photo_key,
            req.content_type,
            PRESIGN_EXPIRES_SECONDS,
        )
    except RuntimeError as exc:
        logger.warning("R2 presign_put unavailable: %s", exc)
        raise HTTPException(status_code=503, detail="Storage service unavailable") from exc
    except ClientError as exc:
        logger.exception("R2 presign_put failed for key=%s", photo_key)
        raise HTTPException(status_code=502, detail="Failed to presign upload URL") from exc

    return {
        "photo_key": photo_key,
        "upload_url": upload_url,
        "expires_s": PRESIGN_EXPIRES_SECONDS,
        "max_bytes": MAX_PHOTO_BYTES,
    }


@router.post("/build")
async def trigger_avatar_build(
    req: AvatarBuildRequest,
    user: ClerkUser = Depends(require_clerk_user),
    db: AsyncSession = Depends(get_db),
    storage: R2Storage = Depends(get_storage),
    manager: JobManager = Depends(get_job_manager),
):
    """Validate uploaded photo, check GPU budget, create versioned avatar row, and spawn build_face."""
    persona = await require_persona_owner(db, req.handle, user)

    try:
        obj_meta = await asyncio.to_thread(storage.head_object, "private", req.photo_key)
    except RuntimeError as exc:
        logger.warning("R2 head_object unavailable: %s", exc)
        raise HTTPException(status_code=503, detail="Storage service unavailable") from exc
    except ClientError as exc:
        logger.exception("R2 head_object failed for key=%s", req.photo_key)
        raise HTTPException(status_code=502, detail="Failed to verify uploaded photo") from exc

    if obj_meta is None:
        raise HTTPException(status_code=422, detail="Uploaded photo object not found in storage.")

    content_length = obj_meta.get("ContentLength")
    if (
        isinstance(content_length, bool)
        or not isinstance(content_length, int)
        or content_length <= 0
    ):
        raise HTTPException(status_code=422, detail="Uploaded photo size is invalid or missing.")
    if content_length > MAX_PHOTO_BYTES:
        raise HTTPException(
            status_code=422,
            detail=f"Uploaded photo exceeds maximum size of {MAX_PHOTO_BYTES} bytes (10 MB).",
        )

    reported_ct = obj_meta.get("ContentType")
    if isinstance(reported_ct, str) and reported_ct.strip():
        normalized_ct = reported_ct.split(";", 1)[0].strip().lower()
        if normalized_ct not in ALLOWED_IMAGE_CONTENT_TYPES:
            raise HTTPException(
                status_code=422,
                detail="Uploaded photo content type must be image/jpeg, image/png, or image/webp.",
            )

    allowed, _pct = await budget.allow(db, "modal", BUILD_FACE_EST_COST_CENTS)
    if not allowed:
        raise HTTPException(
            status_code=402,
            detail="Monthly GPU budget limit reached; avatar build not started.",
        )

    await db.execute(
        text(
            """
            SELECT id
            FROM personas
            WHERE id = :persona_id
            FOR UPDATE
            """
        ),
        {"persona_id": persona.id},
    )

    ver_result = await db.execute(
        text(
            """
            SELECT COALESCE(MAX(version), 0) AS max_version
            FROM avatars
            WHERE persona_id = :persona_id
            """
        ),
        {"persona_id": persona.id},
    )
    ver_row = ver_result.fetchone()
    next_version = int(ver_row.max_version if ver_row and ver_row.max_version else 0) + 1

    avatar_id = uuid.uuid4()
    r2_key = f"avatars/{req.handle}/v{next_version}/head.zip"

    try:
        await db.execute(
            text(
                """
                INSERT INTO avatars (id, persona_id, kind, r2_key, version, status, metrics)
                VALUES (:id, :persona_id, 'splat', :r2_key, :version, 'queued', CAST(:metrics AS jsonb))
                """
            ),
            {
                "id": avatar_id,
                "persona_id": persona.id,
                "r2_key": r2_key,
                "version": next_version,
                "metrics": json.dumps({}),
            },
        )
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise HTTPException(
            status_code=409,
            detail="An avatar build is already starting for this persona; please retry.",
        ) from exc

    webhook_base_url = (
        os.environ.get("BACKEND_PUBLIC_URL", "").strip()
        or os.environ.get("API_BASE_URL", "").strip()
        or None
    )
    modal_fn_ref = (
        os.environ.get("MODAL_BUILD_FACE_FN", "").strip() or DEFAULT_MODAL_BUILD_FACE_FN
    )

    payload = {
        "avatar_id": str(avatar_id),
        "handle": req.handle,
        "photo_key": req.photo_key,
        "version": next_version,
        "webhook_base_url": webhook_base_url,
    }

    try:
        job_id = await manager.spawn(db, persona.id, "build_face", payload, modal_fn_ref)
    except JobDispatchError:
        logger.warning("Failed to dispatch build_face job for handle=%s", req.handle)
        await _mark_avatar_failed(db, avatar_id)
        raise HTTPException(
            status_code=503,
            detail="Avatar build dispatch failed.",
        ) from None

    return {
        "job_id": job_id,
        "avatar_id": str(avatar_id),
        "version": next_version,
    }


@router.post("/{avatar_id}/publish")
async def publish_avatar(
    avatar_id: uuid.UUID,
    user: ClerkUser = Depends(require_clerk_user),
    db: AsyncSession = Depends(get_db),
):
    """Publish (or roll back to) any ready avatar version owned by the caller."""
    result = await db.execute(
        text(
            """
            SELECT a.id, a.persona_id, a.status, a.version, a.kind,
                   p.clerk_user_id, p.handle
            FROM avatars a
            JOIN personas p ON p.id = a.persona_id
            WHERE a.id = :avatar_id
            LIMIT 1
            """
        ),
        {"avatar_id": avatar_id},
    )
    row = result.fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="Avatar not found")
    if not row.clerk_user_id or row.clerk_user_id != user.sub:
        raise HTTPException(status_code=403, detail="Not authorized to modify this persona")
    if row.status != "ready":
        raise HTTPException(status_code=409, detail="Only ready avatars can be published")

    await db.execute(
        text(
            """
            UPDATE personas
            SET active_avatar_id = :avatar_id
            WHERE id = :persona_id
            """
        ),
        {"avatar_id": row.id, "persona_id": row.persona_id},
    )
    await db.commit()
    clean_published_handle = str(row.handle).lower().strip()
    public_cache.invalidate_where(
        lambda k: isinstance(k, tuple) and len(k) >= 3 and k[0] == "avatar_public" and k[2] == clean_published_handle
    )

    return {
        "avatar_id": str(row.id),
        "handle": str(row.handle),
        "version": int(row.version),
        "kind": str(row.kind),
        "status": str(row.status),
    }


@router.get("/{handle}/versions")
async def list_avatar_versions(
    handle: str,
    user: ClerkUser = Depends(require_clerk_user),
    db: AsyncSession = Depends(get_db),
    storage: R2Storage = Depends(get_storage),
):
    """Return all avatar versions for the authenticated persona owner with resolved public URLs."""
    try:
        clean_handle = _validate_handle(handle)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    persona = await require_persona_owner(db, clean_handle, user)
    active_avatar_id = getattr(persona, "active_avatar_id", None)
    active_id_str = str(active_avatar_id) if active_avatar_id is not None else None

    result = await db.execute(
        text(
            """
            SELECT id, kind, r2_key, iris_key, preview_key, version, status, metrics, created_at
            FROM avatars
            WHERE persona_id = :persona_id
            ORDER BY version DESC
            """
        ),
        {"persona_id": persona.id},
    )
    rows = result.fetchall()

    versions: list[dict[str, Any]] = []
    for row in rows:
        row_id = str(row.id)
        is_ready = row.status == "ready"
        raw_metrics = getattr(row, "metrics", None)
        metrics = raw_metrics if isinstance(raw_metrics, dict) else {}
        created_at = getattr(row, "created_at", None)
        versions.append(
            {
                "id": row_id,
                "version": int(row.version),
                "kind": str(row.kind),
                "status": str(row.status),
                "is_active": active_id_str is not None and row_id == active_id_str,
                "url": _safe_public_url(storage, row.r2_key) if is_ready else None,
                "iris_url": _safe_public_url(storage, row.iris_key) if is_ready else None,
                "preview_url": _safe_public_url(storage, row.preview_key) if is_ready else None,
                "metrics": metrics,
                "created_at": created_at.isoformat() if hasattr(created_at, "isoformat") else None,
            }
        )

    return {
        "handle": clean_handle,
        "active_avatar_id": active_id_str,
        "fallback_glb_url": getattr(persona, "avatar_glb_url", None),
        "versions": versions,
    }


@router.get("/{handle}")
async def get_public_avatar(
    handle: str,
    db: AsyncSession = Depends(get_db),
    storage: R2Storage = Depends(get_storage),
):
    """Return the public active avatar metadata, fallback GLB URL, and version count."""
    try:
        clean_handle = _validate_handle(handle)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    bind_id = bind_cache_key(db)
    cache_key = ("avatar_public", bind_id, clean_handle) if bind_id is not None else None
    if cache_key is not None:
        hit, cached = public_cache.get(cache_key)
        if hit:
            return JSONResponse(
                status_code=200,
                content=cached,
                headers={"Cache-Control": PUBLIC_AVATAR_CACHE_CONTROL},
            )

    persona_result = await db.execute(
        text(
            """
            SELECT id, handle, is_public, avatar_glb_url, active_avatar_id
            FROM personas
            WHERE handle = :handle
            LIMIT 1
            """
        ),
        {"handle": clean_handle},
    )
    persona = persona_result.fetchone()
    if persona is None or getattr(persona, "is_public", True) is False:
        raise HTTPException(status_code=404, detail="Persona not found")

    count_result = await db.execute(
        text(
            """
            SELECT COUNT(*) AS versions_count
            FROM avatars
            WHERE persona_id = :persona_id
            """
        ),
        {"persona_id": persona.id},
    )
    count_row = count_result.fetchone()
    versions_count = int(count_row.versions_count if count_row and count_row.versions_count else 0)

    active_payload: dict[str, Any] | None = None
    active_avatar_id = getattr(persona, "active_avatar_id", None)
    if active_avatar_id is not None:
        active_result = await db.execute(
            text(
                """
                SELECT id, kind, r2_key, iris_key, preview_key, version, status
                FROM avatars
                WHERE id = :avatar_id
                  AND persona_id = :persona_id
                LIMIT 1
                """
            ),
            {"avatar_id": active_avatar_id, "persona_id": persona.id},
        )
        active_row = active_result.fetchone()
        if active_row is not None and active_row.status == "ready":
            active_payload = {
                "id": str(active_row.id),
                "kind": str(active_row.kind),
                "url": _safe_public_url(storage, active_row.r2_key),
                "iris_url": _safe_public_url(storage, active_row.iris_key),
                "preview_url": _safe_public_url(storage, active_row.preview_key),
                "version": int(active_row.version),
            }

    payload = {
        "active": active_payload,
        "fallback_glb_url": getattr(persona, "avatar_glb_url", None),
        "versions_count": versions_count,
    }
    if cache_key is not None:
        public_cache.set(cache_key, payload, ttl_s=60.0)

    return JSONResponse(
        status_code=200,
        content=payload,
        headers={"Cache-Control": PUBLIC_AVATAR_CACHE_CONTROL},
    )
