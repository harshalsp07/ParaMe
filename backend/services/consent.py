"""EU AI Act Art. 50 biometric consent challenge, ECAPA-TDNN cosine gate, and immutable ledger."""

from __future__ import annotations

import hashlib
import secrets
from typing import Any

from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from services.redis_cache import UpstashRedisCache, shared_redis

CONSENT_COSINE_THRESHOLD = 0.65
CONSENT_CHALLENGE_TTL_S = 300


async def issue_consent_challenge(
    persona_id: str,
    *,
    redis_client: UpstashRedisCache | None = None,
) -> dict[str, Any]:
    cache = redis_client or shared_redis
    nonce = secrets.token_hex(4).upper()
    phrase = (
        f"I authorize ParaMe to create and operate my AI digital twin. "
        f"Verification code {nonce}."
    )
    payload = {"nonce": nonce, "phrase": phrase, "ttl_s": CONSENT_CHALLENGE_TTL_S}
    await cache.set_json(f"consent_nonce:{persona_id}", payload, ttl_s=CONSENT_CHALLENGE_TTL_S)
    return payload


def verify_consent_score(cosine_score: float) -> bool:
    if cosine_score < CONSENT_COSINE_THRESHOLD:
        raise HTTPException(status_code=403, detail="CONSENT_MISMATCH")
    return True


def compute_consent_hash(
    persona_id: str,
    nonce: str,
    audio_sha256: str,
    cosine_score: float,
) -> str:
    raw = f"{persona_id}|{nonce}|{audio_sha256}|{cosine_score:.6f}".encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


async def assert_consent_verified(db: AsyncSession, persona_id: Any) -> None:
    """Hard gate (403 CONSENT_REQUIRED) before build_face or voice cloning."""
    res = await db.execute(
        text("SELECT consent_verified_at FROM personas WHERE id = :pid LIMIT 1"),
        {"pid": persona_id},
    )
    row = res.fetchone()
    if row is None or getattr(row, "consent_verified_at", None) is None:
        raise HTTPException(status_code=403, detail="CONSENT_REQUIRED")
