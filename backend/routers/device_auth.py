"""Durable QR / 6-digit pairing & scoped device/API-key auth for ParaMe Capture.

Uses PostgreSQL tables (`device_pair_tickets`, `paired_devices`, `api_keys`) created in
migration 0010 so paired Android phones survive backend restarts. Unit tests may still
override `get_pair_store` with an in-memory `DevicePairStore`.
"""

from __future__ import annotations

import hashlib
import json
import os
import secrets
import time
import uuid
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any
from urllib.parse import quote, urlsplit

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from db.session import get_db
from db.tenant import set_tenant_local
from services.auth import ClerkUser, require_clerk_user, require_persona_owner
from services.env import extract_client_ip
from services.redis_cache import shared_redis

router = APIRouter(prefix="/api/device", tags=["Device Pairing"])

PAIR_CODE_TTL_SECONDS = 300
MAX_DEVICES_PER_USER = 10
MAX_PAIR_FAILURES_PER_WINDOW = 5


def _hash_secret(raw: str) -> str:
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _safe_iso(val: Any) -> str | float | None:
    if val is None:
        return None
    if hasattr(val, "timestamp"):
        return float(val.timestamp())
    if isinstance(val, (int, float)):
        return float(val)
    return str(val)


@dataclass
class _PairTicket:
    code_hash: str
    clerk_user_id: str
    handle: str
    expires_at: float
    used: bool = False


@dataclass
class _PairedDevice:
    device_id: str
    token_hash: str
    clerk_user_id: str
    handle: str
    device_name: str
    created_at: float = field(default_factory=time.time)
    revoked: bool = False


class DevicePairStore:
    """In-memory pairing store for unit tests and local override fixtures."""

    def __init__(self) -> None:
        self._tickets: dict[str, _PairTicket] = {}
        self._devices: dict[str, _PairedDevice] = {}
        self._failures: dict[str, deque[float]] = {}

    def _prune_expired(self) -> None:
        now = time.time()
        expired = [k for k, v in self._tickets.items() if v.expires_at <= now or v.used]
        for k in expired:
            self._tickets.pop(k, None)
        cutoff = now - PAIR_CODE_TTL_SECONDS
        stale_ips = []
        for client_key, bucket in self._failures.items():
            while bucket and bucket[0] <= cutoff:
                bucket.popleft()
            if not bucket:
                stale_ips.append(client_key)
        for client_key in stale_ips:
            self._failures.pop(client_key, None)

    def check_rate_limit(self, client_key: str) -> None:
        self._prune_expired()
        bucket = self._failures.get(client_key)
        if bucket and len(bucket) >= MAX_PAIR_FAILURES_PER_WINDOW:
            raise HTTPException(
                status_code=429,
                detail="Too many failed pairing attempts. Please wait 5 minutes and try again.",
            )

    def record_failure(self, client_key: str) -> None:
        self._failures.setdefault(client_key, deque()).append(time.time())

    def clear_failures(self, client_key: str) -> None:
        self._failures.pop(client_key, None)

    def create_ticket(self, clerk_user_id: str, handle: str) -> tuple[str, int]:
        self._prune_expired()
        code = f"{secrets.randbelow(1_000_000):06d}"
        code_hash = _hash_secret(code)
        self._tickets[code_hash] = _PairTicket(
            code_hash=code_hash,
            clerk_user_id=clerk_user_id,
            handle=handle,
            expires_at=time.time() + PAIR_CODE_TTL_SECONDS,
        )
        return code, PAIR_CODE_TTL_SECONDS

    def exchange(self, code: str, device_name: str, *, client_key: str = "default") -> dict[str, Any]:
        self.check_rate_limit(client_key)
        code_hash = _hash_secret(code.strip())
        now = time.time()
        ticket: _PairTicket | None = None
        for stored_hash, candidate in self._tickets.items():
            if secrets.compare_digest(stored_hash, code_hash):
                ticket = candidate
        if ticket is None or ticket.used or ticket.expires_at <= now:
            self.record_failure(client_key)
            raise HTTPException(status_code=401, detail="Invalid or expired pairing code.")
        ticket.used = True
        self.clear_failures(client_key)

        active_count = sum(
            1 for d in self._devices.values() if d.clerk_user_id == ticket.clerk_user_id and not d.revoked
        )
        if active_count >= MAX_DEVICES_PER_USER:
            raise HTTPException(status_code=429, detail="Maximum paired devices reached; revoke an older device.")

        device_id = str(uuid.uuid4())
        raw_token = f"pmc_{secrets.token_urlsafe(32)}"
        self._devices[device_id] = _PairedDevice(
            device_id=device_id,
            token_hash=_hash_secret(raw_token),
            clerk_user_id=ticket.clerk_user_id,
            handle=ticket.handle,
            device_name=device_name.strip()[:80] or "Android Device",
        )
        return {
            "device_id": device_id,
            "device_token": raw_token,
            "handle": ticket.handle,
            "device_name": self._devices[device_id].device_name,
        }

    def revoke(self, device_id: str, clerk_user_id: str) -> bool:
        device = self._devices.get(device_id)
        if device is None or device.clerk_user_id != clerk_user_id:
            return False
        device.revoked = True
        return True

    def list_for_owner(self, clerk_user_id: str) -> list[dict[str, Any]]:
        return [
            {
                "device_id": d.device_id,
                "handle": d.handle,
                "device_name": d.device_name,
                "created_at": d.created_at,
                "revoked": d.revoked,
            }
            for d in sorted(self._devices.values(), key=lambda x: x.created_at, reverse=True)
            if d.clerk_user_id == clerk_user_id
        ]

    def verify_token(self, raw_token: str) -> _PairedDevice | None:
        if not raw_token or not raw_token.startswith("pmc_"):
            return None
        digest = _hash_secret(raw_token)
        for device in self._devices.values():
            if not device.revoked and secrets.compare_digest(device.token_hash, digest):
                return device
        return None


_rate_limiter = DevicePairStore()


def get_pair_store() -> DevicePairStore | None:
    """Return None in production to use durable PostgreSQL tables; tests may override."""
    return None


async def _verify_api_key_db(
    db: AsyncSession,
    raw_key: str,
    required_scope: str | None = None,
) -> ClerkUser | None:
    if not raw_key or not raw_key.startswith("pmk_"):
        return None
    if not required_scope:
        # Fail-closed: endpoints that do not declare an explicit scope reject API keys.
        raise HTTPException(
            status_code=403,
            detail="API keys are not permitted on this endpoint.",
        )
    key_hash = _hash_secret(raw_key)
    res = await db.execute(
        text(
            """
            SELECT id, tenant_id, owner_user_id, scopes
            FROM resolve_active_api_key(:khash)
            """
        ),
        {"khash": key_hash},
    )
    row = res.fetchone()
    if row is None:
        return None
    raw_scopes = getattr(row, "scopes", [])
    scopes = list(raw_scopes) if isinstance(raw_scopes, (list, tuple)) else json.loads(raw_scopes or "[]")
    if required_scope and required_scope not in scopes:
        raise HTTPException(status_code=403, detail=f"API key missing required scope '{required_scope}'.")
    tenant_id = getattr(row, "tenant_id", None)
    if tenant_id is not None:
        await set_tenant_local(db, str(tenant_id))
    await db.execute(
        text("UPDATE api_keys SET last_used_at = NOW() WHERE id = :id"),
        {"id": row.id},
    )
    await db.commit()
    return ClerkUser(sub=str(row.owner_user_id), email=None)


async def _verify_device_token_db(db: AsyncSession, raw_token: str) -> ClerkUser | None:
    if not raw_token or not raw_token.startswith("pmc_"):
        return None
    digest = _hash_secret(raw_token)
    res = await db.execute(
        text(
            """
            SELECT id, owner_user_id
            FROM paired_devices
            WHERE token_hash = :thash AND revoked_at IS NULL
            LIMIT 1
            """
        ),
        {"thash": digest},
    )
    row = res.fetchone()
    if row is None:
        return None
    await db.execute(
        text("UPDATE paired_devices SET last_seen_at = NOW() WHERE id = :id"),
        {"id": row.id},
    )
    await db.commit()
    return ClerkUser(sub=str(row.owner_user_id), email=None)


async def require_clerk_or_device(
    authorization: str | None = Header(default=None),
    db: AsyncSession = Depends(get_db),
    store: DevicePairStore | None = Depends(get_pair_store),
) -> ClerkUser:
    """Authenticate a Clerk/BetterAuth JWT or paired `pmc_` device token (blocks `pmk_` API keys)."""
    return await _authenticate_bearer(authorization, db, store, required_scope=None)


def require_clerk_or_device_scope(required_scope: str):
    """Dependency allowing JWT, paired `pmc_` device token, or a `pmk_` API key with `required_scope`."""

    async def _dep(
        authorization: str | None = Header(default=None),
        db: AsyncSession = Depends(get_db),
        store: DevicePairStore | None = Depends(get_pair_store),
    ) -> ClerkUser:
        return await _authenticate_bearer(authorization, db, store, required_scope=required_scope)

    return _dep


async def _authenticate_bearer(
    authorization: str | None,
    db: AsyncSession,
    store: DevicePairStore | None,
    *,
    required_scope: str | None,
) -> ClerkUser:
    if not authorization:
        raise HTTPException(status_code=401, detail="Missing bearer authorization token.")
    parts = authorization.split(" ", 1)
    if len(parts) != 2 or parts[0].lower() != "bearer" or not parts[1].strip():
        raise HTTPException(status_code=401, detail="Missing bearer authorization token.")
    raw = parts[1].strip()
    if raw.startswith("pmc_"):
        if store is not None:
            device = store.verify_token(raw)
            if device is None:
                raise HTTPException(status_code=401, detail="Invalid or revoked device token.")
            return ClerkUser(sub=device.clerk_user_id, email=None)
        user = await _verify_device_token_db(db, raw)
        if user is None:
            raise HTTPException(status_code=401, detail="Invalid or revoked device token.")
        return user
    if raw.startswith("pmk_"):
        user = await _verify_api_key_db(db, raw, required_scope=required_scope)
        if user is None:
            raise HTTPException(status_code=401, detail="Invalid or revoked API key.")
        return user
    return await require_clerk_user(authorization=authorization)


class PairInitRequest(BaseModel):
    handle: str = Field(..., min_length=1, max_length=50)
    api_url: str | None = Field(default=None, max_length=256)

    @field_validator("api_url")
    @classmethod
    def _validate_api_url(cls, value: str | None) -> str | None:
        if value is None or not value.strip():
            return None
        clean = value.strip()
        parts = urlsplit(clean)
        if parts.scheme not in ("http", "https") or not parts.netloc:
            raise ValueError("api_url must be a valid http or https URL")
        return clean


class PairExchangeRequest(BaseModel):
    code: str = Field(..., min_length=6, max_length=6, pattern=r"^\d{6}$")
    device_name: str = Field(default="ParaMe Capture Android", max_length=80)


@router.post("/pair/init")
async def init_device_pair(
    req: PairInitRequest,
    user: ClerkUser = Depends(require_clerk_user),
    db: AsyncSession = Depends(get_db),
    store: DevicePairStore | None = Depends(get_pair_store),
):
    """Create a 5-minute 6-digit pairing code and QR payload for the signed-in owner."""
    clean_handle = req.handle.strip().lower()
    await require_persona_owner(db, clean_handle, user)
    if store is not None:
        code, expires_s = store.create_ticket(user.sub, clean_handle)
    else:
        code = f"{secrets.randbelow(1_000_000):06d}"
        expires_s = PAIR_CODE_TTL_SECONDS
        expires_at = datetime.now(timezone.utc) + timedelta(seconds=expires_s)
        await db.execute(
            text(
                """
                UPDATE device_pair_tickets
                SET used_at = NOW()
                WHERE owner_user_id = :owner_user_id
                  AND used_at IS NULL
                """
            ),
            {"owner_user_id": user.sub},
        )
        await db.execute(
            text(
                """
                INSERT INTO device_pair_tickets (code_hash, owner_user_id, persona_handle, expires_at)
                VALUES (:code_hash, :owner_user_id, :persona_handle, :expires_at)
                ON CONFLICT (code_hash) DO UPDATE
                SET owner_user_id = EXCLUDED.owner_user_id,
                    persona_handle = EXCLUDED.persona_handle,
                    expires_at = EXCLUDED.expires_at,
                    used_at = NULL
                """
            ),
            {
                "code_hash": _hash_secret(code),
                "owner_user_id": user.sub,
                "persona_handle": clean_handle,
                "expires_at": expires_at,
            },
        )
        await db.commit()

    api_url = (
        (req.api_url or "").strip()
        or os.environ.get("BACKEND_PUBLIC_URL", "").strip()
        or os.environ.get("API_BASE_URL", "").strip()
    ).rstrip("/")
    qr_payload = (
        f"parame://pair?api={quote(api_url, safe='')}&handle={quote(clean_handle, safe='')}&code={code}"
        if api_url
        else f"parame://pair?handle={quote(clean_handle, safe='')}&code={code}"
    )
    return {
        "code": code,
        "handle": clean_handle,
        "api_url": api_url or None,
        "expires_s": expires_s,
        "qr_payload": qr_payload,
    }


@router.post("/pair/exchange")
async def exchange_device_pair(
    req: PairExchangeRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
    store: DevicePairStore | None = Depends(get_pair_store),
):
    """Exchange a valid 6-digit code for a durable, scoped, revocable device bearer token."""
    client_key = extract_client_ip(request)
    if store is not None:
        return store.exchange(req.code, req.device_name, client_key=client_key)

    rl_key = f"pair_fail:{client_key}"
    if shared_redis.enabled:
        fail_count = await shared_redis.get_counter(rl_key, window_s=PAIR_CODE_TTL_SECONDS)
        if fail_count >= MAX_PAIR_FAILURES_PER_WINDOW:
            raise HTTPException(
                status_code=429,
                detail="Too many failed pairing attempts. Please wait 5 minutes and try again.",
            )
    else:
        _rate_limiter.check_rate_limit(client_key)
    code_hash = _hash_secret(req.code.strip())
    res = await db.execute(
        text(
            """
            UPDATE device_pair_tickets
            SET used_at = NOW()
            WHERE code_hash = :code_hash
              AND used_at IS NULL
              AND expires_at > NOW()
            RETURNING owner_user_id, persona_handle
            """
        ),
        {"code_hash": code_hash},
    )
    ticket = res.fetchone()
    if ticket is None:
        if shared_redis.enabled:
            allowed = await shared_redis.incr_sliding_window(
                rl_key,
                limit=MAX_PAIR_FAILURES_PER_WINDOW,
                window_s=PAIR_CODE_TTL_SECONDS,
            )
            if not allowed:
                raise HTTPException(
                    status_code=429,
                    detail="Too many failed pairing attempts. Please wait 5 minutes and try again.",
                )
        else:
            _rate_limiter.record_failure(client_key)
        raise HTTPException(status_code=401, detail="Invalid or expired pairing code.")
    if shared_redis.enabled:
        await shared_redis.delete(rl_key)
    else:
        _rate_limiter.clear_failures(client_key)

    owner_user_id = str(ticket.owner_user_id)
    handle = str(ticket.persona_handle)
    cnt_res = await db.execute(
        text(
            """
            SELECT COUNT(*) AS cnt
            FROM paired_devices
            WHERE owner_user_id = :owner_user_id AND revoked_at IS NULL
            """
        ),
        {"owner_user_id": owner_user_id},
    )
    cnt_row = cnt_res.fetchone()
    if int(getattr(cnt_row, "cnt", 0) or 0) >= MAX_DEVICES_PER_USER:
        raise HTTPException(status_code=429, detail="Maximum paired devices reached; revoke an older device.")

    tenant_row = (
        await db.execute(
            text("SELECT id FROM tenants WHERE owner_user_id = :owner_user_id LIMIT 1"),
            {"owner_user_id": owner_user_id},
        )
    ).fetchone()
    tenant_id = str(tenant_row.id) if tenant_row is not None else None

    device_id = str(uuid.uuid4())
    raw_token = f"pmc_{secrets.token_urlsafe(32)}"
    clean_name = req.device_name.strip()[:80] or "Android Device"
    await db.execute(
        text(
            """
            INSERT INTO paired_devices (
                id, tenant_id, owner_user_id, persona_handle, token_hash, token_prefix, device_name
            )
            VALUES (
                :id, :tenant_id, :owner_user_id, :persona_handle, :token_hash, :token_prefix, :device_name
            )
            """
        ),
        {
            "id": device_id,
            "tenant_id": tenant_id,
            "owner_user_id": owner_user_id,
            "persona_handle": handle,
            "token_hash": _hash_secret(raw_token),
            "token_prefix": raw_token[:12],
            "device_name": clean_name,
        },
    )
    await db.commit()
    return {
        "device_id": device_id,
        "device_token": raw_token,
        "handle": handle,
        "device_name": clean_name,
    }


@router.get("")
async def list_paired_devices(
    user: ClerkUser = Depends(require_clerk_user),
    db: AsyncSession = Depends(get_db),
    store: DevicePairStore | None = Depends(get_pair_store),
):
    """List paired Android Capture devices for the signed-in owner (zero secret/hash exposure)."""
    if store is not None:
        return {"devices": store.list_for_owner(user.sub)}
    res = await db.execute(
        text(
            """
            SELECT id, persona_handle, device_name, created_at, last_seen_at, revoked_at
            FROM paired_devices
            WHERE owner_user_id = :owner_user_id
            ORDER BY created_at DESC
            LIMIT 50
            """
        ),
        {"owner_user_id": user.sub},
    )
    devices = [
        {
            "device_id": str(r.id),
            "handle": str(r.persona_handle),
            "device_name": str(r.device_name),
            "created_at": _safe_iso(getattr(r, "created_at", None)),
            "last_seen_at": _safe_iso(getattr(r, "last_seen_at", None)),
            "revoked": getattr(r, "revoked_at", None) is not None,
        }
        for r in res.fetchall()
    ]
    return {"devices": devices}


@router.delete("/{device_id}")
async def revoke_paired_device(
    device_id: uuid.UUID,
    user: ClerkUser = Depends(require_clerk_or_device),
    db: AsyncSession = Depends(get_db),
    store: DevicePairStore | None = Depends(get_pair_store),
):
    """Revoke a previously paired device belonging to the authenticated user."""
    device_id_str = str(device_id)
    if store is not None:
        if not store.revoke(device_id_str, user.sub):
            raise HTTPException(status_code=404, detail="Paired device not found.")
        return {"device_id": device_id_str, "revoked": True}
    res = await db.execute(
        text(
            """
            UPDATE paired_devices
            SET revoked_at = NOW()
            WHERE id = :id AND owner_user_id = :owner_user_id AND revoked_at IS NULL
            RETURNING id
            """
        ),
        {"id": device_id_str, "owner_user_id": user.sub},
    )
    if res.fetchone() is None:
        raise HTTPException(status_code=404, detail="Paired device not found.")
    await db.commit()
    return {"device_id": device_id_str, "revoked": True}
