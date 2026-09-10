"""Clerk RS256 JWKS verification and persona ownership authorization."""

from __future__ import annotations

import asyncio
import json
import os
import time
from dataclasses import dataclass
from typing import Any
from weakref import WeakKeyDictionary

import httpx
import jwt
from fastapi import Header, HTTPException
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

JWKS_CACHE_TTL_SECONDS = 3600
JWKS_SUFFIX = "/.well-known/jwks.json"
BETTER_AUTH_JWKS_SUFFIX = "/api/auth/jwks"
SUPPORTED_JWT_ALGS = frozenset({"RS256", "EdDSA"})


@dataclass(frozen=True)
class ClerkUser:
    sub: str
    email: str | None = None


AuthUser = ClerkUser


_jwks_cache: dict[str, tuple[float, dict[str, Any]]] = {}
_loop_locks: WeakKeyDictionary[asyncio.AbstractEventLoop, asyncio.Lock] = WeakKeyDictionary()


def _get_lock() -> asyncio.Lock:
    loop = asyncio.get_running_loop()
    lock = _loop_locks.get(loop)
    if lock is None:
        lock = asyncio.Lock()
        _loop_locks[loop] = lock
    return lock


def clear_jwks_cache() -> None:
    """Clear the cached Clerk JWKS documents."""
    _jwks_cache.clear()


def _derive_issuer(jwks_url: str) -> str | None:
    stripped = jwks_url.rstrip("/")
    if stripped.endswith(JWKS_SUFFIX):
        return stripped[: -len(JWKS_SUFFIX)]
    if stripped.endswith(BETTER_AUTH_JWKS_SUFFIX):
        return stripped[: -len(BETTER_AUTH_JWKS_SUFFIX)]
    return None


def _extract_bearer_token(authorization: str | None) -> str:
    if not authorization:
        raise HTTPException(status_code=401, detail="Missing Authorization header")
    parts = authorization.split(" ")
    if len(parts) != 2 or parts[0].lower() != "bearer" or not parts[1].strip():
        raise HTTPException(status_code=401, detail="Invalid Authorization header")
    return parts[1].strip()


async def _get_jwks(jwks_url: str) -> dict[str, Any]:
    now = time.monotonic()
    cached = _jwks_cache.get(jwks_url)
    if cached and (now - cached[0]) < JWKS_CACHE_TTL_SECONDS:
        return cached[1]

    async with _get_lock():
        now = time.monotonic()
        cached = _jwks_cache.get(jwks_url)
        if cached and (now - cached[0]) < JWKS_CACHE_TTL_SECONDS:
            return cached[1]

        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                response = await client.get(jwks_url)
                response.raise_for_status()
                payload = response.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise HTTPException(
                status_code=503,
                detail="Unable to fetch JWKS for authentication",
            ) from exc

        keys = payload.get("keys") if isinstance(payload, dict) else None
        if not isinstance(keys, list) or not keys:
            raise HTTPException(
                status_code=503,
                detail="Invalid JWKS payload received from identity provider",
            )

        _jwks_cache[jwks_url] = (now, payload)
        return payload


def _select_jwk(jwks: dict[str, Any], kid: str | None, alg: str = "RS256") -> dict[str, Any]:
    expected_kty = "OKP" if alg == "EdDSA" else "RSA"
    matching_keys = [
        key for key in jwks.get("keys", []) if isinstance(key, dict) and key.get("kty") == expected_kty
    ]
    if kid is not None:
        for key in matching_keys:
            if key.get("kid") == kid:
                return key
        raise HTTPException(status_code=401, detail="Token signing key not found")
    if len(matching_keys) == 1:
        return matching_keys[0]
    raise HTTPException(status_code=401, detail="Token missing key identifier")


async def require_clerk_user(
    authorization: str | None = Header(default=None),
) -> ClerkUser:
    """FastAPI dependency that verifies a Bearer JWT (Better Auth or Clerk) via JWKS."""
    token = _extract_bearer_token(authorization)

    jwks_url = (
        os.environ.get("AUTH_JWKS_URL", "").strip()
        or os.environ.get("CLERK_JWKS_URL", "").strip()
    )
    if not jwks_url:
        raise HTTPException(
            status_code=503,
            detail="AUTH_JWKS_URL is not configured",
        )

    expected_issuer = (
        os.environ.get("AUTH_ISSUER", "").strip()
        or os.environ.get("CLERK_ISSUER", "").strip()
        or _derive_issuer(jwks_url)
    )
    if not expected_issuer:
        raise HTTPException(
            status_code=503,
            detail="AUTH_ISSUER must be configured for non-standard JWKS URL",
        )

    try:
        header = jwt.get_unverified_header(token)
    except jwt.PyJWTError as exc:
        raise HTTPException(status_code=401, detail="Invalid JWT header") from exc

    alg = header.get("alg")
    if alg not in SUPPORTED_JWT_ALGS:
        raise HTTPException(status_code=401, detail="Unsupported JWT algorithm")

    jwks = await _get_jwks(jwks_url)
    jwk_dict = _select_jwk(jwks, header.get("kid"), alg=alg)

    try:
        if alg == "EdDSA":
            public_key = jwt.algorithms.OKPAlgorithm.from_jwk(json.dumps(jwk_dict))
        else:
            public_key = jwt.algorithms.RSAAlgorithm.from_jwk(json.dumps(jwk_dict))
    except (jwt.PyJWTError, ValueError, TypeError, AttributeError) as exc:
        raise HTTPException(status_code=401, detail="Invalid signing key") from exc

    decode_kwargs: dict[str, Any] = {
        "algorithms": [alg],
        "issuer": expected_issuer,
        "options": {"require": ["exp", "sub", "iss"], "verify_aud": False},
    }

    try:
        claims = jwt.decode(token, public_key, **decode_kwargs)
    except jwt.PyJWTError as exc:
        raise HTTPException(status_code=401, detail="Invalid or expired token") from exc

    sub = claims.get("sub")
    if not isinstance(sub, str) or not sub.strip():
        raise HTTPException(status_code=401, detail="Token missing subject claim")

    email = claims.get("email")
    return ClerkUser(
        sub=sub.strip(),
        email=email if isinstance(email, str) else None,
    )


require_user = require_clerk_user


async def require_persona_owner(
    db: AsyncSession,
    handle: str,
    user: ClerkUser,
) -> Any:
    """Load persona by handle and verify the authenticated Clerk user owns it."""
    clean_handle = handle.lower().strip()
    query = text("""
        SELECT id, tenant_id, clerk_user_id, handle, display_name, bio, system_prompt,
               avatar_glb_url, avatar_provider, voice_provider, voice_config,
               traits, social_links, is_public, active_avatar_id,
               active_voice_version, consent_verified_at, consent_embedding_key
        FROM personas
        WHERE handle = :handle
        LIMIT 1
    """)
    result = await db.execute(query, {"handle": clean_handle})
    persona = result.fetchone()

    if not persona:
        raise HTTPException(status_code=404, detail="Persona not found")

    if not persona.clerk_user_id or persona.clerk_user_id != user.sub:
        raise HTTPException(status_code=403, detail="Not authorized to modify this persona")

    return persona
