"""Short-lived QR / 6-digit pairing API for ParaMe Capture Android app.

Allows the mobile APK to pair cleanly with an authenticated web Clerk session
without embedding Clerk's web SDK. Raw pairing codes and device tokens are never
stored in plaintext (SHA-256 hashed in store; revocable anytime).

Note: single-VM in-memory store (paired devices and tickets reset on backend restart).
"""

from __future__ import annotations

import hashlib
import os
import secrets
import time
import uuid
from collections import deque
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import quote, urlsplit

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from pydantic import BaseModel, Field, field_validator
from sqlalchemy.ext.asyncio import AsyncSession

from db.session import get_db
from services.auth import ClerkUser, require_clerk_user, require_persona_owner

router = APIRouter(prefix="/api/device", tags=["Device Pairing"])

PAIR_CODE_TTL_SECONDS = 300
MAX_DEVICES_PER_USER = 10
MAX_PAIR_FAILURES_PER_WINDOW = 5


def _hash_secret(raw: str) -> str:
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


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
    """In-memory pairing store suitable for single-VM deployments and unit tests."""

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

    def _check_rate_limit(self, client_key: str) -> None:
        bucket = self._failures.get(client_key)
        if bucket and len(bucket) >= MAX_PAIR_FAILURES_PER_WINDOW:
            raise HTTPException(
                status_code=429,
                detail="Too many failed pairing attempts. Please wait 5 minutes and try again.",
            )

    def _record_failure(self, client_key: str) -> None:
        self._failures.setdefault(client_key, deque()).append(time.time())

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
        self._prune_expired()
        self._check_rate_limit(client_key)
        code_hash = _hash_secret(code.strip())
        now = time.time()
        ticket: _PairTicket | None = None
        for stored_hash, candidate in self._tickets.items():
            if secrets.compare_digest(stored_hash, code_hash):
                ticket = candidate
        if ticket is None or ticket.used or ticket.expires_at <= now:
            self._record_failure(client_key)
            raise HTTPException(status_code=401, detail="Invalid or expired pairing code.")
        ticket.used = True
        self._failures.pop(client_key, None)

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

    def verify_token(self, raw_token: str) -> _PairedDevice | None:
        if not raw_token or not raw_token.startswith("pmc_"):
            return None
        digest = _hash_secret(raw_token)
        for device in self._devices.values():
            if not device.revoked and secrets.compare_digest(device.token_hash, digest):
                return device
        return None


_default_store = DevicePairStore()


def get_pair_store() -> DevicePairStore:
    return _default_store


async def require_clerk_or_device(
    authorization: str | None = Header(default=None),
    store: DevicePairStore = Depends(get_pair_store),
) -> ClerkUser:
    """Authenticate either a Clerk JWT or a paired ParaMe Capture `pmc_` device token."""
    if not authorization:
        raise HTTPException(status_code=401, detail="Missing bearer authorization token.")
    parts = authorization.split(" ", 1)
    if len(parts) != 2 or parts[0].lower() != "bearer" or not parts[1].strip():
        raise HTTPException(status_code=401, detail="Missing bearer authorization token.")
    raw = parts[1].strip()
    if raw.startswith("pmc_"):
        device = store.verify_token(raw)
        if device is None:
            raise HTTPException(status_code=401, detail="Invalid or revoked device token.")
        return ClerkUser(sub=device.clerk_user_id, email=None)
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
    store: DevicePairStore = Depends(get_pair_store),
):
    """Create a 5-minute 6-digit pairing code and QR payload for the signed-in owner."""
    clean_handle = req.handle.strip().lower()
    await require_persona_owner(db, clean_handle, user)
    code, expires_s = store.create_ticket(user.sub, clean_handle)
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
    store: DevicePairStore = Depends(get_pair_store),
):
    """Exchange a valid 6-digit code for a scoped, revocable device bearer token."""
    client_key = request.client.host if request.client and request.client.host else "unknown"
    return store.exchange(req.code, req.device_name, client_key=client_key)


@router.delete("/{device_id}")
async def revoke_paired_device(
    device_id: str,
    user: ClerkUser = Depends(require_clerk_or_device),
    store: DevicePairStore = Depends(get_pair_store),
):
    """Revoke a previously paired device belonging to the authenticated user."""
    if not store.revoke(device_id, user.sub):
        raise HTTPException(status_code=404, detail="Paired device not found.")
    return {"device_id": device_id, "revoked": True}
