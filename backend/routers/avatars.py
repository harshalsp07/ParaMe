"""Avatars API for presigned photo uploads, build triggers, versioning, and rollback."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import uuid
from pathlib import Path
from typing import Any, Literal

from botocore.exceptions import ClientError
from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from fastapi.responses import JSONResponse
from pydantic import BaseModel, field_validator, model_validator
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from db.session import get_db
from db.tenant import set_tenant_local
from services import budget
from services.billing_providers import CREDIT_COSTS, get_entitlements
from services.credits import (
    InsufficientCreditsError,
    refund_credits,
    reserve_for_tenant_job,
)
from routers.device_auth import require_clerk_or_device_scope
from services.auth import ClerkUser, require_persona_owner
from services.jobs import JobDispatchError, JobManager, classify_safe_job_error
from services.telemetry import make_traceparent, telemetry
from services.storage import R2Storage, _validate_key, _validate_segment
from services.ttl_cache import bind_cache_key, public_cache

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/avatars", tags=["Avatars"])

PRESIGN_EXPIRES_SECONDS = 900
MAX_PHOTO_BYTES = 10 * 1024 * 1024
MAX_BUNDLE_BYTES = 150 * 1024 * 1024
MAX_GLB_BYTES = 25 * 1024 * 1024
MAX_SCENE_SPLAT_BYTES = 25 * 1024 * 1024
ALLOWED_BUILD_MODES = ("single_lam", "hravatar_relight", "full_body_lhm")
MODAL_FN_BY_MODE: dict[str, str] = {
    "single_lam": "parame-voice:build_face",
    "hravatar_relight": "parame-voice:build_face_relight",
    "full_body_lhm": "parame-voice:build_full_body",
}
ALLOWED_SCENE_EXTENSIONS: dict[str, str] = {
    ".sog": "application/octet-stream",
    ".spz": "application/octet-stream",
}
BUILD_FACE_TIMEOUT_SECONDS = 600
# Conservative Modal L4 estimate (~$0.80/hr); verify against live Modal pricing before billing.
MODAL_L4_CENTS_PER_HOUR = 80.0
BUILD_FACE_EST_COST_CENTS = round(
    (BUILD_FACE_TIMEOUT_SECONDS / 3600.0) * MODAL_L4_CENTS_PER_HOUR,
    2,
)
DEFAULT_MODAL_BUILD_FACE_FN = "parame-voice:build_face"
PUBLIC_AVATAR_CACHE_CONTROL = "public, max-age=60, s-maxage=60, stale-while-revalidate=300"

ALLOWED_IMAGE_CONTENT_TYPES: dict[str, str] = {
    "image/jpeg": "jpg",
    "image/png": "png",
    "image/webp": "webp",
}


def _detect_image_mime(data: bytes) -> tuple[str, str] | None:
    if data.startswith(b"\xff\xd8\xff"):
        return ("image/jpeg", "jpg")
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return ("image/png", "png")
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return ("image/webp", "webp")
    return None


def _validate_scene_splat_bytes(data: bytes, ext: str) -> None:
    if len(data) < 4:
        raise HTTPException(status_code=422, detail="Scene splat file is truncated or corrupt.")
    head = data[:16]
    if ext == ".spz":
        # SPZ v2-v4 is gzip-compressed (1f 8b) or raw NGSP/PSPZ magic.
        if not (head.startswith(b"\x1f\x8b") or head.startswith(b"NGSP") or head.startswith(b"PSPZ")):
            raise HTTPException(status_code=422, detail="Invalid .spz binary header.")
    elif ext == ".sog":
        # SOG bundles are ZIP archives (PK\x03\x04) or PlayCanvas JSON metadata ({).
        if not (head.startswith(b"PK\x03\x04") or head.lstrip().startswith(b"{")):
            raise HTTPException(status_code=422, detail="Invalid .sog bundle header.")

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
    mode: Literal["single_lam", "hravatar_relight", "full_body_lhm"] = "single_lam"
    bundle_key: str | None = None
    look_name: str | None = None
    c2pa_sha256: str | None = None

    @field_validator("handle", mode="before")
    @classmethod
    def _check_handle(cls, value: Any) -> str:
        return _validate_handle(value)

    @field_validator("photo_key", mode="before")
    @classmethod
    def _check_photo_key(cls, value: Any) -> str:
        return _validate_key(value)

    @field_validator("bundle_key", mode="before")
    @classmethod
    def _check_bundle_key(cls, value: Any) -> str | None:
        if value is None:
            return None
        return _validate_key(value)

    @field_validator("look_name", mode="before")
    @classmethod
    def _check_look_name(cls, value: Any) -> str | None:
        if value is None:
            return None
        clean = str(value).strip()
        return clean[:60] if clean else None

    @field_validator("c2pa_sha256", mode="before")
    @classmethod
    def _check_c2pa_sha(cls, value: Any) -> str | None:
        if value is None or not str(value).strip():
            return None
        clean = str(value).strip().lower()
        if not re.fullmatch(r"[0-9a-f]{64}", clean):
            raise ValueError("c2pa_sha256 must be a 64-char hex SHA-256 digest")
        return clean

    @model_validator(mode="after")
    def _check_photo_prefix(self) -> "AvatarBuildRequest":
        expected_prefix = f"avatars/{self.handle}/"
        if not self.photo_key.startswith(expected_prefix):
            raise ValueError(f"photo_key must reside under {expected_prefix}")
        if self.bundle_key is not None and not self.bundle_key.startswith(expected_prefix):
            raise ValueError(f"bundle_key must reside under {expected_prefix}")
        if self.mode == "hravatar_relight" and not self.bundle_key:
            raise ValueError("mode=hravatar_relight requires bundle_key")
        return self


class AvatarBundleUploadRequest(BaseModel):
    handle: str
    content_length: int | None = None

    @field_validator("handle", mode="before")
    @classmethod
    def _check_handle(cls, value: Any) -> str:
        return _validate_handle(value)

    @field_validator("content_length", mode="before")
    @classmethod
    def _check_content_length(cls, value: Any) -> int | None:
        if value is None:
            return None
        if isinstance(value, bool) or not isinstance(value, int):
            raise ValueError("content_length must be an integer")
        if value <= 0 or value > MAX_BUNDLE_BYTES:
            raise ValueError(f"content_length must be between 1 and {MAX_BUNDLE_BYTES} bytes")
        return value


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


class AvatarLookUpdateRequest(BaseModel):
    look_name: str | None = None
    c2pa_sha256: str | None = None

    @field_validator("look_name", mode="before")
    @classmethod
    def _clean_name(cls, value: Any) -> str | None:
        if value is None:
            return None
        clean = str(value).strip()
        if not clean:
            raise ValueError("look_name cannot be empty")
        return clean[:60]

    @field_validator("c2pa_sha256", mode="before")
    @classmethod
    def _clean_sha(cls, value: Any) -> str | None:
        if value is None or not str(value).strip():
            return None
        clean = str(value).strip().lower()
        if not re.fullmatch(r"[0-9a-f]{64}", clean):
            raise ValueError("c2pa_sha256 must be a 64-char hex SHA-256 digest")
        return clean


@router.get("/modes")
async def list_avatar_build_modes():
    """Return honest capability status and credit cost for every cloud avatar pipeline."""
    return {
        "modes": [
            {
                "id": "single_lam",
                "label": "Single-Photo LAM Head",
                "license": "Apache-2.0",
                "enabled": True,
                "credits": CREDIT_COSTS["avatar_single_lam"],
                "requires_bundle": False,
            },
            {
                "id": "hravatar_relight",
                "label": "HRAvatar Relightable 3DGS",
                "license": "Apache-2.0",
                "enabled": False,
                "credits": CREDIT_COSTS["avatar_hravatar_relight"],
                "requires_bundle": True,
                "status": "coming_soon",
            },
            {
                "id": "full_body_lhm",
                "label": "LHM++ Full-Body 3DGS Twin",
                "license": "Apache-2.0",
                "enabled": False,
                "credits": CREDIT_COSTS["avatar_full_body_lhm"],
                "requires_bundle": False,
                "status": "coming_soon",
            },
        ]
    }


@router.post("/uploads")
async def create_avatar_upload(
    req: AvatarUploadRequest,
    user: ClerkUser = Depends(require_clerk_or_device_scope("avatars:write")),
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


@router.post("/uploads/direct")
async def upload_avatar_direct(
    handle: str = Form(...),
    file: UploadFile = File(...),
    user: ClerkUser = Depends(require_clerk_or_device_scope("avatars:write")),
    db: AsyncSession = Depends(get_db),
    storage: R2Storage = Depends(get_storage),
):
    """Server-proxied avatar upload fallback when browser-to-R2 presigned PUT is blocked by CORS."""
    try:
        clean_handle = _validate_handle(handle)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    await require_persona_owner(db, clean_handle, user)

    data = await file.read(MAX_PHOTO_BYTES + 1)
    if not data:
        raise HTTPException(status_code=422, detail="Uploaded photo is empty.")
    if len(data) > MAX_PHOTO_BYTES:
        raise HTTPException(
            status_code=422,
            detail=f"Uploaded photo exceeds maximum size of {MAX_PHOTO_BYTES} bytes (10 MB).",
        )

    detected = _detect_image_mime(data[:16])
    if detected is None:
        raise HTTPException(
            status_code=422,
            detail="Uploaded photo must be a valid JPEG, PNG, or WebP image.",
        )
    content_type, ext = detected
    photo_key = f"avatars/{clean_handle}/uploads/{uuid.uuid4().hex}.{ext}"

    try:
        await asyncio.to_thread(
            storage.put_bytes,
            "private",
            photo_key,
            data,
            content_type,
        )
    except RuntimeError as exc:
        logger.warning("R2 put_bytes unavailable: %s", exc)
        raise HTTPException(status_code=503, detail="Storage service unavailable") from exc
    except ClientError as exc:
        logger.exception("R2 put_bytes failed for key=%s", photo_key)
        raise HTTPException(status_code=502, detail="Failed to upload photo to storage") from exc

    return {
        "photo_key": photo_key,
        "bytes": len(data),
        "content_type": content_type,
    }


@router.post("/uploads/bundle")
async def create_bundle_upload(
    req: AvatarBundleUploadRequest,
    user: ClerkUser = Depends(require_clerk_or_device_scope("avatars:write")),
    db: AsyncSession = Depends(get_db),
    storage: R2Storage = Depends(get_storage),
):
    """Presign an ephemeral multi-view capture_bundle.zip PUT in parame-private."""
    await require_persona_owner(db, req.handle, user)
    bundle_key = f"avatars/{req.handle}/bundles/{uuid.uuid4().hex}.zip"
    try:
        upload_url = await asyncio.to_thread(
            storage.presign_put,
            "private",
            bundle_key,
            "application/zip",
            PRESIGN_EXPIRES_SECONDS,
        )
    except RuntimeError as exc:
        logger.warning("R2 presign_put unavailable: %s", exc)
        raise HTTPException(status_code=503, detail="Storage service unavailable") from exc
    except ClientError as exc:
        logger.exception("R2 presign_put failed for bundle_key=%s", bundle_key)
        raise HTTPException(status_code=502, detail="Failed to presign bundle upload URL") from exc

    return {
        "bundle_key": bundle_key,
        "upload_url": upload_url,
        "expires_s": PRESIGN_EXPIRES_SECONDS,
        "max_bytes": MAX_BUNDLE_BYTES,
        "ephemeral_ttl_hours": 24,
    }


@router.post("/upload-glb")
async def upload_local_glb(
    handle: str = Form(...),
    file: UploadFile = File(...),
    user: ClerkUser = Depends(require_clerk_or_device_scope("avatars:write")),
    db: AsyncSession = Depends(get_db),
    storage: R2Storage = Depends(get_storage),
):
    """Upload a self-hosted ARKit-52 GLB (from browser builder or ParaMe Capture APK)."""
    try:
        clean_handle = _validate_handle(handle)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    persona = await require_persona_owner(db, clean_handle, user)
    data = await file.read(MAX_GLB_BYTES + 1)
    if not data or len(data) < 20:
        raise HTTPException(status_code=422, detail="Uploaded GLB is empty or truncated.")
    if len(data) > MAX_GLB_BYTES:
        raise HTTPException(status_code=422, detail="Uploaded GLB exceeds 25 MB limit.")
    # glTF 2.0 binary magic header: 'glTF' (0x46546C67) little-endian + version 2
    if data[:4] != b"glTF" or int.from_bytes(data[4:8], "little") != 2:
        raise HTTPException(status_code=422, detail="Uploaded file is not a valid glTF 2.0 binary (.glb).")

    glb_key = f"avatars/{clean_handle}/fallback/{uuid.uuid4().hex}.glb"
    try:
        await asyncio.to_thread(
            storage.put_bytes,
            "public",
            glb_key,
            data,
            "model/gltf-binary",
            "public, max-age=31536000, immutable",
        )
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail="Storage service unavailable") from exc
    except ClientError as exc:
        raise HTTPException(status_code=502, detail="Failed to upload GLB") from exc

    public_url = _safe_public_url(storage, glb_key)
    if public_url:
        await db.execute(
            text(
                """
                UPDATE personas
                SET avatar_glb_url = :url, avatar_provider = 'parame_local'
                WHERE id = :persona_id
                """
            ),
            {"url": public_url, "persona_id": persona.id},
        )
        await db.commit()
        public_cache.invalidate_where(
            lambda k: isinstance(k, tuple) and len(k) >= 3 and k[0] == "avatar_public" and k[2] == clean_handle
        )

    return {
        "glb_key": glb_key,
        "avatar_glb_url": public_url,
        "bytes": len(data),
        "avatar_provider": "parame_local",
    }


@router.post("/scenes/upload")
async def upload_scene_splat(
    handle: str = Form(...),
    file: UploadFile = File(...),
    user: ClerkUser = Depends(require_clerk_or_device_scope("rooms:write")),
    db: AsyncSession = Depends(get_db),
    storage: R2Storage = Depends(get_storage),
):
    """Upload a scanned room backdrop (.sog or .spz) for TwinSceneConfig.splatUrl."""
    try:
        clean_handle = _validate_handle(handle)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    persona = await require_persona_owner(db, clean_handle, user)
    fname = (file.filename or "").lower()
    ext = next((candidate for candidate in ALLOWED_SCENE_EXTENSIONS if fname.endswith(candidate)), None)
    if ext is None:
        raise HTTPException(status_code=422, detail="Scene splat must be a .sog or .spz file.")

    data = await file.read(MAX_SCENE_SPLAT_BYTES + 1)
    if not data:
        raise HTTPException(status_code=422, detail="Uploaded scene splat is empty.")
    if len(data) > MAX_SCENE_SPLAT_BYTES:
        raise HTTPException(status_code=422, detail="Scene splat exceeds 25 MB limit.")
    _validate_scene_splat_bytes(data, ext)

    scene_key = f"scenes/{clean_handle}/{uuid.uuid4().hex}{ext}"
    try:
        await asyncio.to_thread(
            storage.put_bytes,
            "public",
            scene_key,
            data,
            ALLOWED_SCENE_EXTENSIONS[ext],
            "public, max-age=31536000, immutable",
        )
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail="Storage service unavailable") from exc
    except ClientError as exc:
        raise HTTPException(status_code=502, detail="Failed to upload scene splat") from exc

    splat_url = _safe_public_url(storage, scene_key)
    room_id: str | None = None
    tenant_id = getattr(persona, "tenant_id", None)
    if tenant_id is not None:
        await set_tenant_local(db, tenant_id)
        room_id = str(uuid.uuid4())
        room_name = (Path(file.filename or scene_key).stem.strip() or "Custom Room")[:80]
        await db.execute(
            text(
                """
                INSERT INTO room_backdrops (id, persona_id, tenant_id, name, format, asset_url, storage_key, size_bytes, is_active)
                VALUES (:id, :pid, :tid, :name, :fmt, :url, :skey, :sz, FALSE)
                """
            ),
            {
                "id": room_id,
                "pid": persona.id,
                "tid": str(tenant_id),
                "name": room_name,
                "fmt": ext.lstrip("."),
                "url": splat_url or scene_key,
                "skey": scene_key,
                "sz": len(data),
            },
        )
        await db.commit()

    return {
        "room_id": room_id,
        "scene_key": scene_key,
        "splat_url": splat_url,
        "bytes": len(data),
        "format": ext.lstrip("."),
    }


@router.post("/build")
async def trigger_avatar_build(
    req: AvatarBuildRequest,
    user: ClerkUser = Depends(require_clerk_or_device_scope("avatars:write")),
    db: AsyncSession = Depends(get_db),
    storage: R2Storage = Depends(get_storage),
    manager: JobManager = Depends(get_job_manager),
):
    """Validate uploaded photo, check GPU budget, create versioned avatar row, and spawn Modal worker."""
    persona = await require_persona_owner(db, req.handle, user)
    if req.mode in ("hravatar_relight", "full_body_lhm"):
        raise HTTPException(
            status_code=501,
            detail=(
                f"Avatar build mode '{req.mode}' is coming soon and not yet enabled. "
                "No credits were charged."
            ),
        )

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
    initial_metrics: dict[str, Any] = {"mode": req.mode}
    if req.look_name:
        initial_metrics["look_name"] = req.look_name
    if req.c2pa_sha256:
        initial_metrics["c2pa_sha256"] = req.c2pa_sha256

    tenant_id = getattr(persona, "tenant_id", None)
    credit_cost = int(CREDIT_COSTS.get(f"avatar_{req.mode}", CREDIT_COSTS["avatar_single_lam"]))
    credit_ref_id = str(avatar_id)
    reserved_credits = 0
    if tenant_id is not None:
        try:
            reserved_credits = await reserve_for_tenant_job(
                db,
                tenant_id=tenant_id,
                credits=credit_cost,
                job_id=credit_ref_id,
                description=f"Cloud avatar build ({req.mode} v{next_version})",
            )
        except InsufficientCreditsError as exc:
            await db.rollback()
            raise HTTPException(status_code=402, detail=str(exc)) from exc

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
                "metrics": json.dumps(initial_metrics),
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
    default_fn = MODAL_FN_BY_MODE.get(req.mode, DEFAULT_MODAL_BUILD_FACE_FN)
    modal_fn_ref = (
        os.environ.get(f"MODAL_BUILD_{req.mode.upper()}_FN", "").strip()
        or (os.environ.get("MODAL_BUILD_FACE_FN", "").strip() if req.mode == "single_lam" else "")
        or default_fn
    )

    traceparent, trace_req_id = make_traceparent()
    payload: dict[str, Any] = {
        "avatar_id": str(avatar_id),
        "handle": req.handle,
        "photo_key": req.photo_key,
        "mode": req.mode,
        "bundle_key": req.bundle_key,
        "look_name": req.look_name,
        "c2pa_sha256": req.c2pa_sha256,
        "version": next_version,
        "webhook_base_url": webhook_base_url,
    }
    telemetry.emit_log({
        "event": "job_trace_linked",
        "job_type": "build_face",
        "handle": req.handle,
        "avatar_id": str(avatar_id),
        "traceparent": traceparent,
        "request_id": trace_req_id,
    })
    if reserved_credits > 0 and tenant_id is not None:
        payload["tenant_id"] = str(tenant_id)
        payload["reserved_credits"] = reserved_credits
        payload["credit_ref_id"] = credit_ref_id

    try:
        job_id = await manager.spawn(db, persona.id, "build_face", payload, modal_fn_ref)
    except JobDispatchError:
        logger.warning("Failed to dispatch build_face job for handle=%s", req.handle)
        if reserved_credits > 0 and tenant_id is not None:
            await refund_credits(
                db,
                tenant_id=tenant_id,
                credits=reserved_credits,
                job_id=str(avatar_id),
                reason="Auto-refund after avatar build dispatch error",
            )
            await db.commit()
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
    user: ClerkUser = Depends(require_clerk_or_device_scope("avatars:write")),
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


@router.patch("/{avatar_id}/look")
async def update_avatar_look_metadata(
    avatar_id: uuid.UUID,
    req: AvatarLookUpdateRequest,
    user: ClerkUser = Depends(require_clerk_or_device_scope("avatars:write")),
    db: AsyncSession = Depends(get_db),
):
    """Rename a Digital Twin Closet Look or attach its hardware-attested C2PA SHA-256 hash."""
    res = await db.execute(
        text(
            """
            SELECT a.id, a.persona_id, a.metrics, p.clerk_user_id, p.handle
            FROM avatars a
            JOIN personas p ON p.id = a.persona_id
            WHERE a.id = :avatar_id
            LIMIT 1
            """
        ),
        {"avatar_id": avatar_id},
    )
    row = res.fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="Avatar not found")
    if not row.clerk_user_id or row.clerk_user_id != user.sub:
        raise HTTPException(status_code=403, detail="Not authorized to modify this persona")

    raw_metrics = getattr(row, "metrics", None)
    metrics = dict(raw_metrics) if isinstance(raw_metrics, dict) else {}
    if req.look_name is not None:
        metrics["look_name"] = req.look_name
    if req.c2pa_sha256 is not None:
        metrics["c2pa_sha256"] = req.c2pa_sha256

    await db.execute(
        text("UPDATE avatars SET metrics = CAST(:metrics AS jsonb) WHERE id = :avatar_id"),
        {"avatar_id": avatar_id, "metrics": json.dumps(metrics)},
    )
    await db.commit()
    clean_h = str(row.handle).lower().strip()
    public_cache.invalidate_where(
        lambda k: isinstance(k, tuple) and len(k) >= 3 and k[0] == "avatar_public" and k[2] == clean_h
    )
    return {"avatar_id": str(avatar_id), "look_name": metrics.get("look_name"), "c2pa_sha256": metrics.get("c2pa_sha256")}


@router.get("/{handle}/versions")
async def list_avatar_versions(
    handle: str,
    user: ClerkUser = Depends(require_clerk_or_device_scope("read:twin")),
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

    jobs_res = await db.execute(
        text(
            """
            SELECT id, status, stage, progress, error, payload, created_at
            FROM jobs
            WHERE persona_id = :persona_id
              AND type = 'build_face'
            ORDER BY created_at DESC
            LIMIT 50
            """
        ),
        {"persona_id": persona.id},
    )
    latest_job_by_avatar: dict[str, Any] = {}
    for jrow in jobs_res.fetchall():
        raw_payload = getattr(jrow, "payload", None)
        if isinstance(raw_payload, str):
            try:
                raw_payload = json.loads(raw_payload)
            except ValueError:
                raw_payload = {}
        if not isinstance(raw_payload, dict):
            continue
        av_key = raw_payload.get("avatar_id")
        if isinstance(av_key, str) and av_key and av_key not in latest_job_by_avatar:
            latest_job_by_avatar[av_key] = jrow

    versions: list[dict[str, Any]] = []
    for row in rows:
        row_id = str(row.id)
        is_ready = row.status == "ready"
        raw_metrics = getattr(row, "metrics", None)
        metrics = raw_metrics if isinstance(raw_metrics, dict) else {}
        created_at = getattr(row, "created_at", None)
        job = latest_job_by_avatar.get(row_id)
        error_code: str | None = None
        error_hint: str | None = None
        job_id_str: str | None = None
        job_stage: str | None = None
        job_progress: float | None = None
        if job is not None:
            job_id_str = str(job.id)
            job_stage = getattr(job, "stage", None)
            raw_prog = getattr(job, "progress", None)
            job_progress = float(raw_prog) if isinstance(raw_prog, (int, float)) else None
            if row.status == "failed" or getattr(job, "status", None) == "failed":
                error_code, error_hint = classify_safe_job_error(getattr(job, "error", None))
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
                "look_name": metrics.get("look_name"),
                "c2pa_sha256": metrics.get("c2pa_sha256"),
                "metrics": metrics,
                "job_id": job_id_str,
                "job_stage": job_stage,
                "job_progress": job_progress,
                "error_code": error_code,
                "error_hint": error_hint,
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
                SELECT id, kind, r2_key, iris_key, preview_key, version, status, metrics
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
            raw_m = getattr(active_row, "metrics", None)
            active_m = raw_m if isinstance(raw_m, dict) else {}
            active_payload = {
                "id": str(active_row.id),
                "kind": str(active_row.kind),
                "url": _safe_public_url(storage, active_row.r2_key),
                "iris_url": _safe_public_url(storage, active_row.iris_key),
                "preview_url": _safe_public_url(storage, active_row.preview_key),
                "version": int(active_row.version),
                "look_name": active_m.get("look_name"),
                "c2pa_sha256": active_m.get("c2pa_sha256"),
            }

    active_room: dict[str, Any] | None = None
    try:
        room_res = await db.execute(
            text(
                """
                SELECT id, name, format, asset_url
                FROM room_backdrops
                WHERE persona_id = :persona_id AND is_active = TRUE AND deleted_at IS NULL
                LIMIT 1
                """
            ),
            {"persona_id": persona.id},
        )
        room_row = room_res.fetchone()
        if room_row is not None:
            active_room = {
                "id": str(room_row.id),
                "name": str(room_row.name),
                "format": str(room_row.format),
                "splat_url": str(room_row.asset_url),
            }
    except Exception as exc:
        logger.warning(
            "Failed to load active room backdrop for handle=%s: %s",
            clean_handle,
            type(exc).__name__,
        )
        active_room = None

    payload = {
        "active": active_payload,
        "active_room_backdrop": active_room,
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
