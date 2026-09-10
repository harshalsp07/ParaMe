"""Owner-authenticated EU AI Act Art. 50 consent challenge & verification routes."""

from __future__ import annotations

import hmac
import os

from fastapi import APIRouter, Depends, Header, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from db.session import get_db
from db.tenant import set_tenant_local
from services.auth import ClerkUser, require_clerk_user, require_persona_owner
from services.consent import (
    compute_consent_hash,
    issue_consent_challenge,
    verify_consent_score,
)
from services.memory_os import resolve_persona_tenant_id
from services.redis_cache import shared_redis

router = APIRouter(prefix="/api/consent", tags=["Consent"])


class ChallengeRequest(BaseModel):
    persona_handle: str


class VerifyRequest(BaseModel):
    persona_handle: str
    nonce: str
    audio_sha256: str = Field(..., min_length=64, max_length=64, pattern=r"^[0-9a-fA-F]{64}$")
    cosine_score: float = Field(..., ge=-1.0, le=1.0)


def _require_consent_verifier_secret(x_internal_secret: str | None) -> None:
    """Reject client-forged cosine_score; only trusted verification workers may write consent."""
    expected = os.environ.get("INTERNAL_API_SECRET", "").strip()
    if not expected:
        raise HTTPException(status_code=503, detail="INTERNAL_API_SECRET not configured")
    if not x_internal_secret or not hmac.compare_digest(
        x_internal_secret.strip().encode("utf-8"),
        expected.encode("utf-8"),
    ):
        raise HTTPException(
            status_code=401,
            detail="Biometric consent score must be submitted by a verified internal worker.",
        )


@router.get("/status")
async def get_consent_status(
    handle: str = Query(..., min_length=1, max_length=50),
    user: ClerkUser = Depends(require_clerk_user),
    db: AsyncSession = Depends(get_db),
):
    """Return owner's biometric consent verification state and latest ledger hash."""
    persona = await require_persona_owner(db, handle.strip().lower(), user)
    tenant_id = getattr(persona, "tenant_id", None)
    if tenant_id:
        await set_tenant_local(db, tenant_id)
    verified_at = getattr(persona, "consent_verified_at", None)
    latest_ledger = None
    res = await db.execute(
        text(
            """
            SELECT ledger_hash, cosine_score, verified_at
            FROM consent_ledger
            WHERE persona_id = :pid
            ORDER BY verified_at DESC
            LIMIT 1
            """
        ),
        {"pid": persona.id},
    )
    row = res.fetchone()
    if row is not None:
        ts = getattr(row, "verified_at", None) or getattr(row, "created_at", None)
        ts_iso = ts.isoformat() if hasattr(ts, "isoformat") else None
        latest_ledger = {
            "ledger_hash": str(row.ledger_hash),
            "cosine_score": float(row.cosine_score),
            "verified_at": ts_iso,
            "created_at": ts_iso,
        }
    return {
        "verified": verified_at is not None or latest_ledger is not None,
        "consent_verified_at": verified_at.isoformat() if hasattr(verified_at, "isoformat") else None,
        "latest_ledger": latest_ledger,
    }


@router.post("/challenge")
async def create_consent_challenge(
    req: ChallengeRequest,
    user: ClerkUser = Depends(require_clerk_user),
    db: AsyncSession = Depends(get_db),
):
    persona = await require_persona_owner(db, req.persona_handle, user)
    return await issue_consent_challenge(str(persona.id))


@router.post("/verify")
async def verify_consent(
    req: VerifyRequest,
    x_internal_secret: str | None = Header(default=None, alias="X-Internal-Secret"),
    user: ClerkUser = Depends(require_clerk_user),
    db: AsyncSession = Depends(get_db),
):
    _require_consent_verifier_secret(x_internal_secret)
    persona = await require_persona_owner(db, req.persona_handle, user)
    pid = str(persona.id)
    stored = await shared_redis.get_json(f"consent_nonce:{pid}")
    if not isinstance(stored, dict) or stored.get("nonce") != req.nonce.strip().upper():
        raise HTTPException(status_code=400, detail="Invalid or expired consent challenge")

    verify_consent_score(req.cosine_score)
    audio_sha = req.audio_sha256.lower()
    ledger_hash = compute_consent_hash(pid, req.nonce.strip().upper(), audio_sha, req.cosine_score)
    tenant_id = getattr(persona, "tenant_id", None) or await resolve_persona_tenant_id(db, pid)
    await set_tenant_local(db, tenant_id)

    await db.execute(
        text(
            """
            INSERT INTO consent_ledger (persona_id, tenant_id, challenge_nonce, audio_sha256, cosine_score, ledger_hash)
            VALUES (:pid, :tid, :nonce, :audio_sha, :score, :hash)
            """
        ),
        {
            "pid": persona.id,
            "tid": tenant_id,
            "nonce": req.nonce.strip().upper(),
            "audio_sha": audio_sha,
            "score": req.cosine_score,
            "hash": ledger_hash,
        },
    )
    await db.execute(
        text("UPDATE personas SET consent_verified_at = NOW(), updated_at = NOW() WHERE id = :pid"),
        {"pid": persona.id},
    )
    await db.commit()
    await shared_redis.delete(f"consent_nonce:{pid}")
    return {"status": "verified", "ledger_hash": ledger_hash}
