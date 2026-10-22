"""Privacy Center, C2PA deletion receipts, API keys, room backdrops, GDPR export & account deletion."""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import uuid
from datetime import datetime, timezone
from typing import Any, Literal
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, Header, HTTPException, Query
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from db.session import get_db
from db.tenant import set_tenant_local
from services.auth import ClerkUser, require_clerk_user, require_persona_owner
from services.billing_providers import get_entitlements
from services.memory_os import resolve_persona_tenant_id
from services.ttl_cache import public_cache

router = APIRouter(prefix="/api/privacy", tags=["Privacy & Platform"])

_ALLOWED_SCOPES = frozenset({"read:twin", "chat:twin", "voice:tts", "avatars:write", "rooms:write"})


def _hash_key(raw: str) -> str:
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _safe_iso(val: Any) -> str | None:
    return val.isoformat() if hasattr(val, "isoformat") else (str(val) if val else None)


class DeletionReceiptCreate(BaseModel):
    handle: str = Field(..., min_length=1, max_length=50)
    job_id: str | None = Field(default=None, max_length=120)
    asset_prefix: str = Field(..., min_length=1, max_length=240)
    deleted_count: int = Field(..., ge=0, le=100_000)


class ApiKeyCreate(BaseModel):
    label: str = Field(..., min_length=1, max_length=80)
    scopes: list[str] = Field(default_factory=lambda: ["read:twin", "chat:twin"])

    @field_validator("scopes")
    @classmethod
    def _validate_scopes(cls, value: list[str]) -> list[str]:
        cleaned = [s.strip() for s in value if s.strip()]
        if not cleaned:
            raise ValueError("At least one scope is required")
        invalid = [s for s in cleaned if s not in _ALLOWED_SCOPES]
        if invalid:
            raise ValueError(f"Unsupported scopes: {', '.join(invalid)}")
        return sorted(set(cleaned))


class RoomBackdropCreate(BaseModel):
    handle: str = Field(..., min_length=1, max_length=50)
    name: str = Field(..., min_length=1, max_length=80)
    format: Literal["sog", "spz"]
    asset_url: str = Field(..., min_length=1, max_length=512)
    storage_key: str = Field(..., min_length=1, max_length=256)
    size_bytes: int = Field(default=0, ge=0, le=100 * 1024 * 1024)
    set_active: bool = False

    @field_validator("asset_url")
    @classmethod
    def _validate_url(cls, v: str) -> str:
        parts = urlsplit(v.strip())
        if parts.scheme not in ("http", "https") or not parts.netloc:
            raise ValueError("asset_url must be http or https")
        return v.strip()


class AccountDeleteRequest(BaseModel):
    handle: str = Field(..., min_length=1, max_length=50)
    confirm_phrase: str = Field(..., min_length=1, max_length=80)


@router.get("/receipts")
async def list_deletion_receipts(
    handle: str = Query(..., min_length=1, max_length=50),
    user: ClerkUser = Depends(require_clerk_user),
    db: AsyncSession = Depends(get_db),
):
    """List timestamped SHA-256 receipts proving ephemeral raw-frame deletion."""
    persona = await require_persona_owner(db, handle.strip().lower(), user)
    tenant_id = getattr(persona, "tenant_id", None) or await resolve_persona_tenant_id(db, persona.id)
    if tenant_id:
        await set_tenant_local(db, tenant_id)
    res = await db.execute(
        text(
            """
            SELECT id, job_id, asset_prefix, deleted_count, receipt_sha256, verified_by, deleted_at
            FROM raw_frame_deletion_receipts
            WHERE persona_id = :pid
            ORDER BY deleted_at DESC
            LIMIT 50
            """
        ),
        {"pid": persona.id},
    )
    items = [
        {
            "id": str(r.id),
            "job_id": getattr(r, "job_id", None),
            "asset_prefix": str(r.asset_prefix),
            "deleted_count": int(r.deleted_count or 0),
            "receipt_sha256": str(r.receipt_sha256),
            "verified_by": str(getattr(r, "verified_by", "ephemeral_purge_worker")),
            "deleted_at": _safe_iso(getattr(r, "deleted_at", None)),
        }
        for r in res.fetchall()
    ]
    return {"handle": handle.strip().lower(), "receipts": items}


@router.post("/deletion-receipts", status_code=201)
async def record_deletion_receipt(
    req: DeletionReceiptCreate,
    x_internal_secret: str | None = Header(default=None, alias="X-Internal-Secret"),
    db: AsyncSession = Depends(get_db),
):
    """Record a verifiable SHA-256 receipt when an ephemeral GPU purge removes raw capture frames."""
    expected = os.environ.get("INTERNAL_API_SECRET", "").strip()
    if not expected:
        raise HTTPException(status_code=503, detail="INTERNAL_API_SECRET not configured")
    if not x_internal_secret or not hmac.compare_digest(x_internal_secret.strip(), expected):
        raise HTTPException(status_code=401, detail="Invalid internal secret")

    p_res = await db.execute(
        text("SELECT id, tenant_id FROM personas WHERE handle = :handle LIMIT 1"),
        {"handle": req.handle.strip().lower()},
    )
    persona = p_res.fetchone()
    if persona is None:
        raise HTTPException(status_code=404, detail="Persona not found")

    tenant_id = getattr(persona, "tenant_id", None) or await resolve_persona_tenant_id(db, persona.id)
    if tenant_id:
        await set_tenant_local(db, tenant_id)

    now_iso = datetime.now(timezone.utc).isoformat()
    digest_input = f"{persona.id}|{req.job_id or ''}|{req.asset_prefix}|{req.deleted_count}|{now_iso}"
    receipt_sha256 = hashlib.sha256(digest_input.encode("utf-8")).hexdigest()

    row = (
        await db.execute(
            text(
                """
                INSERT INTO raw_frame_deletion_receipts (
                    persona_id, tenant_id, job_id, asset_prefix, deleted_count, receipt_sha256
                )
                VALUES (:pid, :tid, :job_id, :prefix, :count, :sha)
                RETURNING id, deleted_at
                """
            ),
            {
                "pid": persona.id,
                "tid": str(tenant_id),
                "job_id": req.job_id,
                "prefix": req.asset_prefix,
                "count": req.deleted_count,
                "sha": receipt_sha256,
            },
        )
    ).fetchone()
    await db.commit()
    return {
        "id": str(row.id) if row is not None else None,
        "receipt_sha256": receipt_sha256,
        "deleted_count": req.deleted_count,
        "deleted_at": _safe_iso(getattr(row, "deleted_at", None)) if row is not None else now_iso,
    }


@router.get("/api-keys")
async def list_api_keys(
    user: ClerkUser = Depends(require_clerk_user),
    db: AsyncSession = Depends(get_db),
):
    res = await db.execute(
        text(
            """
            SELECT id, label, key_prefix, scopes, last_used_at, created_at
            FROM api_keys
            WHERE owner_user_id = :owner AND revoked_at IS NULL
            ORDER BY created_at DESC
            """
        ),
        {"owner": user.sub},
    )
    items = []
    for r in res.fetchall():
        raw_scopes = getattr(r, "scopes", [])
        scopes = list(raw_scopes) if isinstance(raw_scopes, (list, tuple)) else json.loads(raw_scopes or "[]")
        items.append(
            {
                "id": str(r.id),
                "label": str(r.label),
                "key_prefix": str(r.key_prefix),
                "scopes": scopes,
                "last_used_at": _safe_iso(getattr(r, "last_used_at", None)),
                "created_at": _safe_iso(getattr(r, "created_at", None)),
            }
        )
    return {"api_keys": items}


@router.post("/api-keys", status_code=201)
async def create_api_key(
    req: ApiKeyCreate,
    user: ClerkUser = Depends(require_clerk_user),
    db: AsyncSession = Depends(get_db),
):
    """Create a scoped SHA-256-hashed developer API key (raw secret shown once)."""
    t_res = await db.execute(
        text("SELECT id, plan_tier FROM tenants WHERE owner_user_id = :owner LIMIT 1"),
        {"owner": user.sub},
    )
    tenant = t_res.fetchone()
    if tenant is None:
        t_res = await db.execute(
            text(
                """
                INSERT INTO tenants (owner_user_id, plan_tier)
                VALUES (:owner, 'free')
                ON CONFLICT (owner_user_id) DO UPDATE SET updated_at = NOW()
                RETURNING id, plan_tier
                """
            ),
            {"owner": user.sub},
        )
        tenant = t_res.fetchone()
    tenant_id = str(tenant.id)
    entitlements = get_entitlements(getattr(tenant, "plan_tier", "free"))
    await set_tenant_local(db, tenant_id)

    existing_keys_res = await db.execute(
        text(
            """
            SELECT id
            FROM api_keys
            WHERE owner_user_id = :owner AND revoked_at IS NULL
            """
        ),
        {"owner": user.sub},
    )
    if len(existing_keys_res.fetchall()) >= entitlements["max_api_keys"]:
        raise HTTPException(
            status_code=402,
            detail=f"Your {entitlements['name']} plan allows up to {entitlements['max_api_keys']} active API key(s). Upgrade to create more.",
        )

    raw_key = f"pmk_{secrets.token_urlsafe(28)}"
    prefix = raw_key[:12]
    key_hash = _hash_key(raw_key)
    key_id = str(uuid.uuid4())

    await db.execute(
        text(
            """
            INSERT INTO api_keys (id, tenant_id, owner_user_id, label, key_prefix, key_hash, scopes)
            VALUES (:id, :tid, :owner, :label, :prefix, :khash, CAST(:scopes AS jsonb))
            """
        ),
        {
            "id": key_id,
            "tid": tenant_id,
            "owner": user.sub,
            "label": req.label.strip(),
            "prefix": prefix,
            "khash": key_hash,
            "scopes": json.dumps(req.scopes),
        },
    )
    await db.commit()
    return {
        "id": key_id,
        "label": req.label.strip(),
        "key_prefix": prefix,
        "scopes": req.scopes,
        "api_key": raw_key,
        "warning": "Store this key safely — it will never be shown again.",
    }


@router.delete("/api-keys/{key_id}")
async def revoke_api_key(
    key_id: str,
    user: ClerkUser = Depends(require_clerk_user),
    db: AsyncSession = Depends(get_db),
):
    res = await db.execute(
        text(
            """
            UPDATE api_keys
            SET revoked_at = NOW()
            WHERE id = :id AND owner_user_id = :owner AND revoked_at IS NULL
            RETURNING id
            """
        ),
        {"id": key_id, "owner": user.sub},
    )
    if res.fetchone() is None:
        raise HTTPException(status_code=404, detail="API key not found")
    await db.commit()
    return {"id": key_id, "revoked": True}


@router.get("/rooms")
async def list_room_backdrops(
    handle: str = Query(..., min_length=1, max_length=50),
    user: ClerkUser = Depends(require_clerk_user),
    db: AsyncSession = Depends(get_db),
):
    persona = await require_persona_owner(db, handle.strip().lower(), user)
    tenant_id = getattr(persona, "tenant_id", None) or await resolve_persona_tenant_id(db, persona.id)
    if tenant_id:
        await set_tenant_local(db, tenant_id)
    res = await db.execute(
        text(
            """
            SELECT id, name, format, asset_url, size_bytes, is_active, created_at
            FROM room_backdrops
            WHERE persona_id = :pid AND deleted_at IS NULL
            ORDER BY is_active DESC, created_at DESC
            """
        ),
        {"pid": persona.id},
    )
    rooms = [
        {
            "id": str(r.id),
            "name": str(r.name),
            "format": str(r.format),
            "asset_url": str(r.asset_url),
            "size_bytes": int(r.size_bytes or 0),
            "is_active": bool(r.is_active),
            "created_at": _safe_iso(getattr(r, "created_at", None)),
        }
        for r in res.fetchall()
    ]
    return {"handle": handle.strip().lower(), "rooms": rooms}


@router.post("/rooms", status_code=201)
async def create_room_backdrop(
    req: RoomBackdropCreate,
    user: ClerkUser = Depends(require_clerk_user),
    db: AsyncSession = Depends(get_db),
):
    persona = await require_persona_owner(db, req.handle.strip().lower(), user)
    tenant_id = getattr(persona, "tenant_id", None) or await resolve_persona_tenant_id(db, persona.id)
    if tenant_id:
        await set_tenant_local(db, tenant_id)
    t_res = await db.execute(
        text("SELECT id, plan_tier FROM tenants WHERE owner_user_id = :owner LIMIT 1"),
        {"owner": user.sub},
    )
    t_row = t_res.fetchone()
    entitlements = get_entitlements(getattr(t_row, "plan_tier", "free") if t_row is not None else "free")
    existing_rooms = (
        await db.execute(
            text(
                """
                SELECT id
                FROM room_backdrops
                WHERE persona_id = :pid AND deleted_at IS NULL
                """
            ),
            {"pid": persona.id},
        )
    ).fetchall()
    if len(existing_rooms) >= entitlements["max_custom_rooms"]:
        raise HTTPException(
            status_code=402,
            detail=f"Your {entitlements['name']} plan allows up to {entitlements['max_custom_rooms']} custom room backdrop(s). Delete one or upgrade.",
        )
    if req.set_active:
        await db.execute(
            text("UPDATE room_backdrops SET is_active = FALSE WHERE persona_id = :pid"),
            {"pid": persona.id},
        )
    room_id = str(uuid.uuid4())
    await db.execute(
        text(
            """
            INSERT INTO room_backdrops (id, persona_id, tenant_id, name, format, asset_url, storage_key, size_bytes, is_active)
            VALUES (:id, :pid, :tid, :name, :fmt, :url, :skey, :sz, :active)
            """
        ),
        {
            "id": room_id,
            "pid": persona.id,
            "tid": str(tenant_id),
            "name": req.name.strip(),
            "fmt": req.format,
            "url": req.asset_url,
            "skey": req.storage_key,
            "sz": req.size_bytes,
            "active": req.set_active,
        },
    )
    await db.commit()
    clean_handle = req.handle.strip().lower()
    if req.set_active:
        public_cache.invalidate_where(
            lambda k: isinstance(k, tuple) and len(k) >= 3 and k[0] == "avatar_public" and k[2] == clean_handle
        )
    return {
        "id": room_id,
        "name": req.name.strip(),
        "format": req.format,
        "asset_url": req.asset_url,
        "is_active": req.set_active,
    }


@router.post("/rooms/{room_id}/activate")
async def activate_room_backdrop(
    room_id: str,
    handle: str = Query(..., min_length=1, max_length=50),
    user: ClerkUser = Depends(require_clerk_user),
    db: AsyncSession = Depends(get_db),
):
    """Switch the active .sog/.spz room backdrop shown behind the public /u/[handle] stage."""
    clean_handle = handle.strip().lower()
    persona = await require_persona_owner(db, clean_handle, user)
    tenant_id = getattr(persona, "tenant_id", None) or await resolve_persona_tenant_id(db, persona.id)
    if tenant_id:
        await set_tenant_local(db, tenant_id)
    exists = (
        await db.execute(
            text(
                """
                SELECT id, name, format, asset_url
                FROM room_backdrops
                WHERE id = :id AND persona_id = :pid AND deleted_at IS NULL
                LIMIT 1
                """
            ),
            {"id": room_id, "pid": persona.id},
        )
    ).fetchone()
    if exists is None:
        raise HTTPException(status_code=404, detail="Room backdrop not found")
    await db.execute(
        text("UPDATE room_backdrops SET is_active = FALSE WHERE persona_id = :pid"),
        {"pid": persona.id},
    )
    await db.execute(
        text("UPDATE room_backdrops SET is_active = TRUE WHERE id = :id AND persona_id = :pid"),
        {"id": room_id, "pid": persona.id},
    )
    await db.commit()
    public_cache.invalidate_where(
        lambda k: isinstance(k, tuple) and len(k) >= 3 and k[0] == "avatar_public" and k[2] == clean_handle
    )
    return {
        "id": str(exists.id),
        "name": str(exists.name),
        "format": str(exists.format),
        "asset_url": str(exists.asset_url),
        "is_active": True,
    }


@router.delete("/rooms/{room_id}")
async def delete_room_backdrop(
    room_id: str,
    handle: str = Query(..., min_length=1, max_length=50),
    user: ClerkUser = Depends(require_clerk_user),
    db: AsyncSession = Depends(get_db),
):
    persona = await require_persona_owner(db, handle.strip().lower(), user)
    tenant_id = getattr(persona, "tenant_id", None) or await resolve_persona_tenant_id(db, persona.id)
    if tenant_id:
        await set_tenant_local(db, tenant_id)
    res = await db.execute(
        text(
            """
            UPDATE room_backdrops
            SET deleted_at = NOW(), is_active = FALSE
            WHERE id = :id AND persona_id = :pid AND deleted_at IS NULL
            RETURNING id
            """
        ),
        {"id": room_id, "pid": persona.id},
    )
    if res.fetchone() is None:
        raise HTTPException(status_code=404, detail="Room backdrop not found")
    await db.commit()
    return {"id": room_id, "deleted": True}


@router.get("/export")
async def export_user_data(
    handle: str = Query(..., min_length=1, max_length=50),
    user: ClerkUser = Depends(require_clerk_user),
    db: AsyncSession = Depends(get_db),
):
    """Full GDPR-friendly JSON data export (never includes secret hashes or tokens)."""
    clean_handle = handle.strip().lower()
    persona = await require_persona_owner(db, clean_handle, user)
    tenant_id = getattr(persona, "tenant_id", None) or await resolve_persona_tenant_id(db, persona.id)
    if tenant_id:
        await set_tenant_local(db, tenant_id)

    memories_rows = (
        await db.execute(
            text(
                """
                SELECT id, narrative_text, source_type, memory_type, visibility, is_pinned, captured_at
                FROM persona_memories
                WHERE persona_id = :pid
                ORDER BY captured_at DESC
                LIMIT 5000
                """
            ),
            {"pid": persona.id},
        )
    ).fetchall()

    receipts_rows = (
        await db.execute(
            text(
                """
                SELECT id, job_id, asset_prefix, deleted_count, receipt_sha256, deleted_at
                FROM raw_frame_deletion_receipts
                WHERE persona_id = :pid
                ORDER BY deleted_at DESC
                LIMIT 200
                """
            ),
            {"pid": persona.id},
        )
    ).fetchall()

    return {
        "schema_version": "parame.gdpr_export.v1",
        "exported_at": datetime.now(timezone.utc).isoformat(),
        "owner_user_id": user.sub,
        "persona": {
            "id": str(persona.id),
            "handle": clean_handle,
            "display_name": getattr(persona, "display_name", clean_handle),
            "bio": getattr(persona, "bio", ""),
        },
        "memories": [
            {
                "id": str(r.id),
                "narrative_text": str(getattr(r, "narrative_text", "")),
                "source_type": str(getattr(r, "source_type", "manual")),
                "memory_type": str(getattr(r, "memory_type", "world_fact")),
                "visibility": str(getattr(r, "visibility", "public")),
                "is_pinned": bool(getattr(r, "is_pinned", False)),
                "captured_at": _safe_iso(getattr(r, "captured_at", None)),
            }
            for r in memories_rows
        ],
        "deletion_receipts": [
            {
                "id": str(r.id),
                "job_id": getattr(r, "job_id", None),
                "asset_prefix": str(r.asset_prefix),
                "deleted_count": int(r.deleted_count or 0),
                "receipt_sha256": str(r.receipt_sha256),
                "deleted_at": _safe_iso(getattr(r, "deleted_at", None)),
            }
            for r in receipts_rows
        ],
    }


@router.delete("/account")
async def delete_persona_account(
    req: AccountDeleteRequest,
    user: ClerkUser = Depends(require_clerk_user),
    db: AsyncSession = Depends(get_db),
):
    """Permanently delete a persona and cascade-wipe its memories, devices, and API keys."""
    clean_handle = req.handle.strip().lower()
    expected_phrase = f"DELETE {clean_handle}"
    if req.confirm_phrase.strip() != expected_phrase:
        raise HTTPException(
            status_code=400,
            detail=f"Confirmation phrase must exactly match '{expected_phrase}'.",
        )
    persona = await require_persona_owner(db, clean_handle, user)
    tenant_id = getattr(persona, "tenant_id", None) or await resolve_persona_tenant_id(db, persona.id)
    if tenant_id:
        await set_tenant_local(db, tenant_id)

    deleted_at = datetime.now(timezone.utc).isoformat()
    receipt_hash = hashlib.sha256(f"{persona.id}|{user.sub}|{deleted_at}".encode("utf-8")).hexdigest()

    await db.execute(
        text("UPDATE api_keys SET revoked_at = NOW() WHERE owner_user_id = :owner AND revoked_at IS NULL"),
        {"owner": user.sub},
    )
    await db.execute(
        text("UPDATE paired_devices SET revoked_at = NOW() WHERE owner_user_id = :owner AND revoked_at IS NULL"),
        {"owner": user.sub},
    )
    await db.execute(
        text("DELETE FROM personas WHERE id = :pid"),
        {"pid": persona.id},
    )
    await db.commit()
    return {
        "deleted": True,
        "handle": clean_handle,
        "receipt_sha256": receipt_hash,
        "deleted_at": deleted_at,
    }
