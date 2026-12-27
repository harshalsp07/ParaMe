"""Public Songs API with caching, visitor rate limits, lyrics guardrails, and Lyria 4 option."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import inspect
import json
import logging
import math
import os
import re
import secrets
import uuid
from collections.abc import Awaitable, Callable
from datetime import datetime, timezone
from typing import Any, Literal

from botocore.exceptions import ClientError
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from google import genai
from google.genai import errors as genai_errors
from google.genai import types
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from db.session import get_db
from services import budget
from services.billing_providers import CREDIT_COSTS
from services.credits import (
    InsufficientCreditsError,
    commit_credits,
    refund_credits,
    reserve_for_tenant_job,
)
from services.dead_letter import record_dead_letter
from services.retry import async_retry_with_backoff
from services.telemetry import make_traceparent, telemetry
from services.auth import ClerkUser, require_clerk_user, require_persona_owner
from services.jobs import JobDispatchError, JobManager, classify_safe_job_error
from services.env import extract_client_ip, is_production
from services.redis_cache import shared_redis
from services.turnstile import verify_turnstile_token
from services.lyria_api import (
    LYRIA_EST_COST_CENTS,
    LyriaAPIError,
    LyriaGenerationResult,
    generate_lyria_song,
    is_lyria_enabled,
)
from services.storage import R2Storage, _validate_segment
from services.ttl_cache import bind_cache_key, public_cache

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/songs", tags=["Songs"])

DEFAULT_MUSIC_PROVIDER = "modal_acestep"
DEFAULT_MODAL_SING_FN = "parame-voice:sing"
MODAL_SING_EST_COST_CENTS = 8.0
DAILY_SONG_LIMIT = 3
MIN_DURATION_S = 20
MAX_DURATION_S = 90
DEFAULT_DURATION_S = 60
VISITOR_COOKIE_NAME = "parame_vid"
VISITOR_COOKIE_MAX_AGE_S = 60 * 60 * 24 * 365
STUDIO_CLOSED_MESSAGE = "Monthly GPU studio budget reached — try listening to the gallery!"
DEFAULT_LYRICS_MODEL = "gemini-3.5-flash-lite"
REFUSAL_MESSAGE = "Artist imitation and copyrighted lyrics are not allowed."

_HANDLE_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,49}$")
_VID_HEX_RE = re.compile(r"^[0-9a-f]{32}$")
_WHITESPACE_RE = re.compile(r"\s+")
_FENCE_RE = re.compile(r"^\s*```(?:json)?\s*(.*?)\s*```\s*$", re.DOTALL | re.IGNORECASE)

# Explicit artist-imitation and copyrighted-lyrics request patterns.
_DISALLOWED_PROMPT_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\bin\s+the\s+style\s+of\b", re.IGNORECASE),
    re.compile(r"\bsounds?\s+like\b", re.IGNORECASE),
    re.compile(r"\bsound[\s-]?alike\b", re.IGNORECASE),
    re.compile(r"\b(?:sing|sung|performed|written|composed|produced)\s+(?:by|as|like)\b", re.IGNORECASE),
    re.compile(r"\bas\s+if\s+(?:written|sung|performed)\s+by\b", re.IGNORECASE),
    re.compile(r"\b(?:imitat(?:e|es|ing|ion)|impersonat(?:e|es|ing|ion)|parody\s+of|rip\s*off\s+of)\b", re.IGNORECASE),
    re.compile(r"\b(?:cover|remake|remix|version)\s+of\b", re.IGNORECASE),
    re.compile(r"\b(?:copy|reproduce|recreate|quote|steal)\s+(?:the\s+)?lyrics\b", re.IGNORECASE),
    re.compile(r"\blyrics\s+(?:to|from|of|by)\b", re.IGNORECASE),
    re.compile(r"\b(?:same\s+melody|same\s+lyrics|exact\s+lyrics|verbatim\s+lyrics)\b", re.IGNORECASE),
    re.compile(r"\b(?:voice|vocals?)\s+of\b", re.IGNORECASE),
    re.compile(r"\btype\s+beat\b", re.IGNORECASE),
)

_LYRICS_SYSTEM_INSTRUCTION = (
    "You are an original songwriter for an AI digital twin.\n"
    "STRICT SAFETY RULES:\n"
    "1. Write 100% original song lyrics only, using [Verse] and [Chorus] section tags.\n"
    "2. Never use, name, reference, or imitate any real recording artist, band, songwriter, or celebrity.\n"
    "3. Never reproduce, paraphrase, or adapt copyrighted song lyrics.\n"
    "4. If the prompt asks to imitate a real artist, sound like a named musician, cover an existing song, "
    "or reproduce copyrighted lyrics, refuse by returning ONLY this JSON:\n"
    '   {"refused": true, "reason": "Artist imitation and copyrighted lyrics are not allowed."}\n'
    "5. Otherwise return ONLY valid JSON with no extra text:\n"
    '   {"refused": false, "title": "Short Original Title", "lyrics": "[Verse]\\n...\\n\\n[Chorus]\\n..."}'
)

_MIME_TO_EXT = {
    "audio/mp3": "mp3",
    "audio/mpeg": "mp3",
    "audio/wav": "wav",
    "audio/ogg": "ogg",
}

_EPHEMERAL_FALLBACK_SECRET = secrets.token_hex(32)
_default_job_manager = JobManager()

LyricsGeneratorFn = Callable[[str, str, str, int], Awaitable[dict[str, Any]]]
LyriaGeneratorFn = Callable[[str, int], Awaitable[LyriaGenerationResult]]


def get_storage() -> R2Storage:
    return R2Storage()


def get_job_manager() -> JobManager:
    return _default_job_manager


def _visitor_signing_secret() -> str:
    secret = (
        os.environ.get("VISITOR_COOKIE_SECRET", "").strip()
        or os.environ.get("PARAME_VISITOR_SECRET", "").strip()
        or os.environ.get("MODAL_WEBHOOK_SECRET", "").strip()
    )
    if secret:
        return secret
    return _EPHEMERAL_FALLBACK_SECRET


def _is_production() -> bool:
    return is_production(fail_closed=False)


def _sign_visitor_id(vid: str, secret: str) -> str:
    return hmac.new(secret.encode("utf-8"), vid.encode("utf-8"), hashlib.sha256).hexdigest()


def issue_visitor_cookie() -> tuple[str, str]:
    """Generate a random visitor ID and its HMAC-signed cookie value."""
    vid = uuid.uuid4().hex
    sig = _sign_visitor_id(vid, _visitor_signing_secret())
    return vid, f"{vid}.{sig}"


def verify_visitor_cookie(cookie_value: str | None) -> str | None:
    """Verify signed parame_vid cookie and return raw 32-hex visitor ID, or None."""
    if not cookie_value or "." not in cookie_value:
        return None
    vid, sig = cookie_value.split(".", 1)
    vid = vid.strip().lower()
    sig = sig.strip().lower()
    if not _VID_HEX_RE.fullmatch(vid) or len(sig) != 64:
        return None
    expected = _sign_visitor_id(vid, _visitor_signing_secret())
    if not hmac.compare_digest(sig.encode("utf-8"), expected.encode("utf-8")):
        return None
    return vid


def _hash_client_ip(request: Request) -> str:
    host = request.client.host if request.client and request.client.host else "unknown"
    salted = f"{_visitor_signing_secret()}:{host}"
    return hashlib.sha256(salted.encode("utf-8")).hexdigest()[:32]


def _attach_visitor_cookie(response: JSONResponse, signed_cookie: str | None) -> JSONResponse:
    if signed_cookie:
        response.set_cookie(
            key=VISITOR_COOKIE_NAME,
            value=signed_cookie,
            max_age=VISITOR_COOKIE_MAX_AGE_S,
            httponly=True,
            samesite="lax",
            secure=_is_production(),
            path="/",
        )
    return response


def _validate_handle(handle: str) -> str:
    if not isinstance(handle, str) or not handle.strip():
        raise ValueError("handle must be a non-empty string")
    clean = handle.strip().lower()
    _validate_segment(clean, "handle", allow_internal_slash=False)
    if not _HANDLE_RE.fullmatch(clean):
        raise ValueError("handle contains invalid characters")
    return clean


def _normalize_prompt_part(value: str) -> str:
    return _WHITESPACE_RE.sub(" ", value.strip().lower())


def _compute_prompt_hash(
    handle: str,
    mood: str,
    genre: str,
    topic: str,
    voice_version: int,
) -> str:
    canonical = (
        f"{handle}|{_normalize_prompt_part(mood)}|{_normalize_prompt_part(genre)}|"
        f"{_normalize_prompt_part(topic)}|{voice_version}"
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _check_prompt_safety(mood: str, genre: str, topic: str) -> None:
    combined = f"{mood}\n{genre}\n{topic}"
    for pattern in _DISALLOWED_PROMPT_PATTERNS:
        if pattern.search(combined):
            raise HTTPException(status_code=400, detail=REFUSAL_MESSAGE)


def _clamp_duration(value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError("duration_s must be a finite number")
    num = float(value)
    if not math.isfinite(num):
        raise ValueError("duration_s must be a finite number")
    return max(MIN_DURATION_S, min(MAX_DURATION_S, int(round(num))))


def _safe_public_url(storage: R2Storage, key: str | None) -> str | None:
    if not key:
        return None
    try:
        return storage.public_url(key)
    except (RuntimeError, ValueError):
        return None


def _row_to_dict(row: Any) -> dict[str, Any]:
    mapping = getattr(row, "_mapping", None)
    if mapping is not None:
        return dict(mapping)
    return dict(vars(row))


def _serialize_song(row: Any, storage: R2Storage) -> dict[str, Any]:
    data = row if isinstance(row, dict) else _row_to_dict(row)
    created_at = data.get("created_at")
    prompt = data.get("prompt")
    if isinstance(prompt, str):
        try:
            prompt = json.loads(prompt)
        except ValueError:
            prompt = {}
    lyric_timings = data.get("lyric_timings")
    if isinstance(lyric_timings, str):
        try:
            lyric_timings = json.loads(lyric_timings)
        except ValueError:
            lyric_timings = []

    return {
        "id": str(data["id"]),
        "persona_id": str(data["persona_id"]) if data.get("persona_id") is not None else None,
        "persona_handle": data.get("persona_handle"),
        "title": data.get("title"),
        "lyrics": data.get("lyrics"),
        "lyric_timings": lyric_timings if lyric_timings is not None else [],
        "prompt": prompt if isinstance(prompt, dict) else {},
        "mix_url": _safe_public_url(storage, data.get("mix_key")),
        "vocals_url": _safe_public_url(storage, data.get("vocals_key")),
        "expressions_url": _safe_public_url(storage, data.get("expressions_key")),
        "cover_url": _safe_public_url(storage, data.get("cover_key")),
        "duration_s": float(data["duration_s"]) if data.get("duration_s") is not None else None,
        "provider": data.get("provider"),
        "status": data.get("status"),
        "plays": int(data.get("plays") or 0),
        "created_at": created_at.isoformat() if hasattr(created_at, "isoformat") else created_at,
    }


def _parse_lyrics_json(raw_text: str) -> dict[str, Any]:
    cleaned = raw_text.strip()
    fence_match = _FENCE_RE.match(cleaned)
    if fence_match:
        cleaned = fence_match.group(1).strip()
    parsed = json.loads(cleaned)
    if not isinstance(parsed, dict):
        raise ValueError("Lyrics generator returned non-object JSON")
    return parsed


async def _maybe_aclose(obj: Any) -> None:
    if obj is None:
        return
    for method_name in ("aclose", "close"):
        closer = getattr(obj, method_name, None)
        if callable(closer):
            try:
                res = closer()
                if inspect.isawaitable(res):
                    await res
            except Exception:
                logger.debug("Error closing async resource", exc_info=True)
            return


async def _default_generate_lyrics(
    mood: str,
    genre: str,
    topic: str,
    duration_s: int,
) -> dict[str, Any]:
    approx_words = max(40, min(180, int(duration_s * 2)))
    prompt = (
        f"Mood: {mood}\n"
        f"Genre: {genre}\n"
        f"Topic: {topic}\n"
        f"Target duration: {duration_s} seconds (around {approx_words} words, max 90 seconds).\n"
        "Include [Verse] and [Chorus] tags. Return strictly JSON."
    )

    groq_key = os.environ.get("GROQ_API_KEY", "").strip()
    if groq_key:
        import groq

        groq_model = os.environ.get("GROQ_MODEL", "").strip() or "openai/gpt-oss-120b"
        gclient = groq.AsyncGroq(api_key=groq_key)
        try:
            g_resp = await asyncio.wait_for(
                gclient.chat.completions.create(
                    model=groq_model,
                    messages=[
                        {"role": "system", "content": _LYRICS_SYSTEM_INSTRUCTION},
                        {"role": "user", "content": prompt},
                    ],
                    temperature=0.8,
                    response_format={"type": "json_object"},
                ),
                timeout=10.0,
            )
            raw_text = (g_resp.choices[0].message.content or "") if g_resp.choices else ""
            if raw_text.strip():
                return _parse_lyrics_json(raw_text)
        except Exception as exc:
            logger.warning("Groq lyrics generation failed (%s); falling back to Gemini", type(exc).__name__)
        finally:
            await _maybe_aclose(gclient)

    api_key = (
        os.environ.get("GEMINI_API_KEY", "").strip()
        or os.environ.get("GOOGLE_API_KEY", "").strip()
    )
    if not api_key:
        raise HTTPException(
            status_code=503,
            detail="Lyrics generation service unavailable.",
        )

    model_name = os.environ.get("GEMINI_MODEL", "").strip() or DEFAULT_LYRICS_MODEL

    client = genai.Client(api_key=api_key)
    try:
        response = await client.aio.models.generate_content(
            model=model_name,
            contents=prompt,
            config=types.GenerateContentConfig(
                system_instruction=_LYRICS_SYSTEM_INSTRUCTION,
                temperature=0.8,
                response_mime_type="application/json",
            ),
        )
        raw_text = getattr(response, "text", None) or ""
        return _parse_lyrics_json(raw_text)
    except HTTPException:
        raise
    except genai_errors.APIError as exc:
        logger.warning("Gemini lyrics generation API error (code=%s)", getattr(exc, "code", None))
        raise HTTPException(
            status_code=503,
            detail="Lyrics generation service unavailable.",
        ) from exc
    except Exception as exc:
        logger.warning("Gemini lyrics generation failed: %s", type(exc).__name__)
        raise HTTPException(
            status_code=503,
            detail="Lyrics generation service unavailable.",
        ) from exc
    finally:
        await _maybe_aclose(getattr(client, "aio", None))


async def _default_generate_lyria(prompt: str, duration_s: int) -> LyriaGenerationResult:
    return await generate_lyria_song(prompt, duration_s=duration_s)


def get_lyrics_generator() -> LyricsGeneratorFn:
    return _default_generate_lyrics


def get_lyria_generator() -> LyriaGeneratorFn:
    return _default_generate_lyria


class CreateSongRequest(BaseModel):
    persona_handle: str
    mood: str = Field(..., min_length=1, max_length=60)
    genre: str = Field(..., min_length=1, max_length=60)
    topic: str = Field(..., min_length=1, max_length=280)
    duration_s: int = DEFAULT_DURATION_S

    @field_validator("persona_handle", mode="before")
    @classmethod
    def _check_handle(cls, value: Any) -> str:
        return _validate_handle(value)

    @field_validator("mood", "genre", "topic", mode="before")
    @classmethod
    def _strip_text(cls, value: Any) -> str:
        if not isinstance(value, str):
            raise ValueError("must be a string")
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("must not be blank")
        return cleaned

    @field_validator("duration_s", mode="before")
    @classmethod
    def _check_duration(cls, value: Any) -> int:
        if value is None:
            return DEFAULT_DURATION_S
        return _clamp_duration(value)


async def _fetch_cached_song(db: AsyncSession, prompt_hash: str) -> Any | None:
    result = await db.execute(
        text(
            """
            SELECT s.id, s.persona_id, p.handle AS persona_handle, s.prompt, s.title,
                   s.lyrics, s.lyric_timings, s.mix_key, s.vocals_key,
                   s.expressions_key, s.cover_key, s.duration_s, s.provider,
                   s.status, s.plays, s.created_at
            FROM songs s
            LEFT JOIN personas p ON p.id = s.persona_id
            WHERE s.prompt_hash = :prompt_hash
              AND s.status IS DISTINCT FROM 'failed'
            LIMIT 1
            """
        ),
        {"prompt_hash": prompt_hash},
    )
    return result.fetchone()


async def _count_visitor_songs_today(
    db: AsyncSession,
    *,
    verified_vid: str | None,
    ip_hash: str,
) -> int:
    now = datetime.now(timezone.utc)
    day_start = datetime(now.year, now.month, now.day, tzinfo=timezone.utc)
    if verified_vid is not None:
        result = await db.execute(
            text(
                """
                SELECT COUNT(*) AS cnt
                FROM songs
                WHERE (visitor_id = :vid_exact OR visitor_id LIKE :vid_suffix)
                  AND status IS DISTINCT FROM 'failed'
                  AND created_at >= :day_start
                """
            ),
            {
                "vid_exact": f"vid:{verified_vid}",
                "vid_suffix": f"%|vid:{verified_vid}",
                "day_start": day_start,
            },
        )
    else:
        result = await db.execute(
            text(
                """
                SELECT COUNT(*) AS cnt
                FROM songs
                WHERE visitor_id LIKE :ip_prefix
                  AND status IS DISTINCT FROM 'failed'
                  AND created_at >= :day_start
                """
            ),
            {
                "ip_prefix": f"ip:{ip_hash}|%",
                "day_start": day_start,
            },
        )
    row = result.fetchone()
    return int(row.cnt if row and row.cnt is not None else 0)


async def _lookup_active_voice_keys(
    db: AsyncSession,
    persona_id: Any,
    voice_version: int,
) -> dict[str, Any]:
    keys: dict[str, Any] = {
        "rvc_key": None,
        "seed_vc_ref_key": None,
        "target_median_f0_hz": None,
    }
    if voice_version <= 0:
        return keys

    result = await db.execute(
        text(
            """
            SELECT tier, r2_key, status, metrics
            FROM voice_models
            WHERE persona_id = :persona_id
              AND version = :version
              AND tier IN ('rvc', 'seed_vc_ref')
              AND (status IS NULL OR status IN ('ready', 'active'))
            """
        ),
        {"persona_id": persona_id, "version": voice_version},
    )
    for row in result.fetchall():
        tier = str(row.tier)
        metrics = row.metrics if isinstance(getattr(row, "metrics", None), dict) else {}
        if tier == "rvc" and getattr(row, "r2_key", None):
            keys["rvc_key"] = str(row.r2_key)
            for f0_field in ("median_f0_hz", "target_median_f0_hz"):
                raw_f0 = metrics.get(f0_field)
                if (
                    isinstance(raw_f0, (int, float))
                    and not isinstance(raw_f0, bool)
                    and math.isfinite(float(raw_f0))
                    and float(raw_f0) > 0
                ):
                    keys["target_median_f0_hz"] = float(raw_f0)
                    break
        elif tier == "seed_vc_ref" and getattr(row, "r2_key", None):
            keys["seed_vc_ref_key"] = str(row.r2_key)
    return keys


async def _mark_song_failed(db: AsyncSession, song_id: Any) -> None:
    try:
        await db.execute(
            text("UPDATE songs SET status = 'failed' WHERE id = :song_id"),
            {"song_id": song_id},
        )
        await db.commit()
    except Exception:
        logger.warning("Failed to mark song_id=%s as failed", song_id, exc_info=True)
        await db.rollback()


@router.post("")
async def create_song(
    req: CreateSongRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
    storage: R2Storage = Depends(get_storage),
    manager: JobManager = Depends(get_job_manager),
    lyrics_fn: LyricsGeneratorFn = Depends(get_lyrics_generator),
    lyria_fn: LyriaGeneratorFn = Depends(get_lyria_generator),
):
    """Create (or return cached) original AI song for a public persona."""
    expected_internal = os.environ.get("INTERNAL_API_SECRET", "").strip()
    provided_internal = (request.headers.get("X-Internal-Secret") or "").strip()
    is_internal_caller = bool(
        expected_internal
        and provided_internal
        and hmac.compare_digest(
            provided_internal.encode("utf-8"),
            expected_internal.encode("utf-8"),
        )
    )
    if not is_internal_caller:
        turnstile_token = request.headers.get("X-Turnstile-Token")
        remote_ip = extract_client_ip(request)
        if not await verify_turnstile_token(turnstile_token, remote_ip=remote_ip):
            raise HTTPException(status_code=403, detail="Bot verification failed. Please retry.")

    _check_prompt_safety(req.mood, req.genre, req.topic)

    persona_res = await db.execute(
        text(
            """
            SELECT id, handle, display_name, active_voice_version, is_public
            FROM personas
            WHERE handle = :handle
              AND COALESCE(is_public, true) IS TRUE
            LIMIT 1
            """
        ),
        {"handle": req.persona_handle},
    )
    persona = persona_res.fetchone()
    if persona is None:
        raise HTTPException(status_code=404, detail="Persona not found")
    if await shared_redis.is_kill_switch_active(str(persona.id)):
        raise HTTPException(status_code=403, detail="PERSONA_FROZEN")

    verified_vid = verify_visitor_cookie(request.cookies.get(VISITOR_COOKIE_NAME))
    ip_hash = _hash_client_ip(request)
    new_signed_cookie: str | None = None
    if verified_vid is not None:
        visitor_db_id = f"vid:{verified_vid}"
    else:
        fresh_vid, new_signed_cookie = issue_visitor_cookie()
        visitor_db_id = f"ip:{ip_hash}|vid:{fresh_vid}"

    voice_version = int(getattr(persona, "active_voice_version", 0) or 0)
    prompt_hash = _compute_prompt_hash(
        str(persona.handle),
        req.mood,
        req.genre,
        req.topic,
        voice_version,
    )

    cached_row = await _fetch_cached_song(db, prompt_hash)
    if cached_row is not None:
        return _attach_visitor_cookie(
            JSONResponse(
                status_code=200,
                content={"song": _serialize_song(cached_row, storage), "cached": True},
            ),
            new_signed_cookie,
        )

    songs_today = await _count_visitor_songs_today(
        db,
        verified_vid=verified_vid,
        ip_hash=ip_hash,
    )
    if songs_today >= DAILY_SONG_LIMIT:
        return _attach_visitor_cookie(
            JSONResponse(
                status_code=429,
                content={"detail": f"Daily limit reached: max {DAILY_SONG_LIMIT} new songs per day."},
            ),
            new_signed_cookie,
        )

    provider = os.environ.get("MUSIC_PROVIDER", DEFAULT_MUSIC_PROVIDER).strip() or DEFAULT_MUSIC_PROVIDER
    if provider == "lyria_api":
        if not is_lyria_enabled():
            raise HTTPException(status_code=503, detail="Google Lyria 4 API is disabled")
        budget_provider = "lyria"
        est_cost_cents = LYRIA_EST_COST_CENTS
    elif provider == DEFAULT_MUSIC_PROVIDER:
        budget_provider = "modal"
        est_cost_cents = MODAL_SING_EST_COST_CENTS
    else:
        raise HTTPException(status_code=503, detail="Unsupported music provider configured")

    allowed, _pct = await budget.allow(db, budget_provider, est_cost_cents)
    if not allowed:
        return _attach_visitor_cookie(
            JSONResponse(
                status_code=402,
                content={
                    "code": "STUDIO_CLOSED",
                    "message": STUDIO_CLOSED_MESSAGE,
                    "detail": STUDIO_CLOSED_MESSAGE,
                },
            ),
            new_signed_cookie,
        )

    lyrics_result = await lyrics_fn(req.mood, req.genre, req.topic, req.duration_s)
    if not isinstance(lyrics_result, dict):
        raise HTTPException(status_code=503, detail="Lyrics generation service unavailable.")
    if lyrics_result.get("refused"):
        raise HTTPException(status_code=400, detail=REFUSAL_MESSAGE)

    title = str(lyrics_result.get("title") or "").strip()[:120]
    lyrics = str(lyrics_result.get("lyrics") or "").strip()[:4000]
    if not title or not lyrics:
        raise HTTPException(status_code=503, detail="Lyrics generation returned empty output.")

    voice_keys = await _lookup_active_voice_keys(db, persona.id, voice_version)
    prompt_payload = {
        "mood": req.mood,
        "genre": req.genre,
        "topic": req.topic,
        "duration_s": req.duration_s,
        "voice_version": voice_version,
    }
    song_id = uuid.uuid4()

    insert_res = await db.execute(
        text(
            """
            INSERT INTO songs (
                id, persona_id, prompt, title, lyrics, lyric_timings,
                duration_s, provider, status, prompt_hash, visitor_id
            )
            VALUES (
                :id, :persona_id, CAST(:prompt AS jsonb), :title, :lyrics,
                CAST(:lyric_timings AS jsonb), :duration_s, :provider, :status,
                :prompt_hash, :visitor_id
            )
            ON CONFLICT (prompt_hash) DO UPDATE
                SET persona_id = EXCLUDED.persona_id,
                    prompt = EXCLUDED.prompt,
                    title = EXCLUDED.title,
                    lyrics = EXCLUDED.lyrics,
                    lyric_timings = EXCLUDED.lyric_timings,
                    mix_key = NULL,
                    vocals_key = NULL,
                    expressions_key = NULL,
                    cover_key = NULL,
                    duration_s = EXCLUDED.duration_s,
                    provider = EXCLUDED.provider,
                    status = EXCLUDED.status,
                    visitor_id = EXCLUDED.visitor_id,
                    created_at = NOW()
                WHERE songs.status = 'failed'
            RETURNING id, persona_id, prompt, title, lyrics, lyric_timings,
                      mix_key, vocals_key, expressions_key, cover_key,
                      duration_s, provider, status, plays, created_at
            """
        ),
        {
            "id": song_id,
            "persona_id": persona.id,
            "prompt": json.dumps(prompt_payload),
            "title": title,
            "lyrics": lyrics,
            "lyric_timings": json.dumps([]),
            "duration_s": float(req.duration_s),
            "provider": provider,
            "status": "queued",
            "prompt_hash": prompt_hash,
            "visitor_id": visitor_db_id,
        },
    )
    song_row = insert_res.fetchone()
    if song_row is None:
        # Concurrent request inserted a non-failed song with the same prompt_hash.
        await db.rollback()
        winner = await _fetch_cached_song(db, prompt_hash)
        if winner is None:
            raise HTTPException(status_code=409, detail="Concurrent song creation conflict.")
        return _attach_visitor_cookie(
            JSONResponse(
                status_code=200,
                content={"song": _serialize_song(winner, storage), "cached": True},
            ),
            new_signed_cookie,
        )

    song_dict = _row_to_dict(song_row)
    song_dict["persona_handle"] = str(persona.handle)
    active_song_id = song_dict["id"]

    tenant_id = getattr(persona, "tenant_id", None)
    credit_cost = int(CREDIT_COSTS.get("song_generate", 35))
    credit_ref_id = f"song_{active_song_id}"
    reserved_credits = 0
    if tenant_id is not None:
        try:
            reserved_credits = await reserve_for_tenant_job(
                db,
                tenant_id=tenant_id,
                credits=credit_cost,
                job_id=credit_ref_id,
                description=f"Song generation ({req.genre})",
            )
        except InsufficientCreditsError as exc:
            await db.rollback()
            return _attach_visitor_cookie(
                JSONResponse(
                    status_code=402,
                    content={"detail": str(exc)},
                ),
                new_signed_cookie,
            )

    await db.commit()

    async def _refund_song_credits(reason: str) -> None:
        if reserved_credits <= 0 or tenant_id is None:
            return

        async def _do_refund() -> None:
            try:
                await refund_credits(
                    db,
                    tenant_id=tenant_id,
                    credits=reserved_credits,
                    job_id=credit_ref_id,
                    reason=reason,
                )
                await db.commit()
            except Exception:
                await db.rollback()
                raise

        try:
            await async_retry_with_backoff(_do_refund, attempts=3, base_delay_s=0.05)
        except Exception as refund_exc:
            logger.exception(
                "Failed to refund song credits after retries for ref=%s: %s",
                credit_ref_id,
                type(refund_exc).__name__,
            )
            await record_dead_letter(
                db,
                kind="credit_refund",
                ref_id=credit_ref_id,
                payload={
                    "source": "songs",
                    "song_id": active_song_id,
                    "credits": reserved_credits,
                    "reason": reason,
                },
                last_error=refund_exc,
                tenant_id=str(tenant_id),
                attempts=3,
            )

    if provider == "lyria_api":
        lyria_prompt = (
            f"Genre: {req.genre}. Mood: {req.mood}. Topic: {req.topic}.\n"
            f"Title: {title}\n"
            f"Lyrics:\n{lyrics}"
        )
        try:
            lyria_res = await lyria_fn(lyria_prompt, req.duration_s)
        except (LyriaAPIError, Exception) as exc:
            logger.warning("Lyria generation failed for song_id=%s: %s", active_song_id, type(exc).__name__)
            await _refund_song_credits("Auto-refund after Lyria generation error")
            await _mark_song_failed(db, active_song_id)
            raise HTTPException(status_code=502, detail="Google Lyria 4 generation failed.") from None

        ext = _MIME_TO_EXT.get(lyria_res.mime_type.lower(), "mp3")
        mix_key = f"songs/{persona.handle}/{active_song_id}/mix.{ext}"
        try:
            await asyncio.to_thread(
                storage.put_bytes,
                "public",
                mix_key,
                lyria_res.audio_bytes,
                lyria_res.mime_type,
            )
        except (RuntimeError, ClientError) as exc:
            logger.warning("R2 upload failed for lyria song_id=%s: %s", active_song_id, type(exc).__name__)
            await _refund_song_credits("Auto-refund after Lyria storage upload error")
            await _mark_song_failed(db, active_song_id)
            raise HTTPException(status_code=503, detail="Storage service unavailable.") from None

        try:
            update_res = await db.execute(
                text(
                    """
                    UPDATE songs
                    SET mix_key = :mix_key,
                        status = 'ready',
                        duration_s = :duration_s
                    WHERE id = :song_id
                    RETURNING id, persona_id, prompt, title, lyrics, lyric_timings,
                              mix_key, vocals_key, expressions_key, cover_key,
                              duration_s, provider, status, plays, created_at
                    """
                ),
                {
                    "mix_key": mix_key,
                    "duration_s": float(req.duration_s),
                    "song_id": active_song_id,
                },
            )
            updated_row = update_res.fetchone()
            await budget.record(
                db,
                "lyria",
                1.0,
                LYRIA_EST_COST_CENTS,
                commit=False,
            )
            if reserved_credits > 0 and tenant_id is not None:
                await commit_credits(
                    db,
                    tenant_id=tenant_id,
                    job_id=credit_ref_id,
                    description=f"Song generated ({req.genre})",
                )
            await db.commit()
        except Exception as exc:
            await db.rollback()
            logger.exception("Failed to persist Lyria song_id=%s", active_song_id)
            await _refund_song_credits("Auto-refund after Lyria persistence error")
            raise HTTPException(status_code=500, detail="Failed to save generated song.") from exc

        final_dict = _row_to_dict(updated_row) if updated_row is not None else song_dict
        final_dict["persona_handle"] = str(persona.handle)
        return _attach_visitor_cookie(
            JSONResponse(
                status_code=200,
                content={"song": _serialize_song(final_dict, storage), "cached": False},
            ),
            new_signed_cookie,
        )

    webhook_base_url = (
        os.environ.get("BACKEND_PUBLIC_URL", "").strip()
        or os.environ.get("API_BASE_URL", "").strip()
        or None
    )
    modal_fn_ref = os.environ.get("MODAL_SING_FN", "").strip() or DEFAULT_MODAL_SING_FN
    traceparent, trace_req_id = make_traceparent()
    sing_payload: dict[str, Any] = {
        "song_id": str(active_song_id),
        "handle": str(persona.handle),
        "lyrics": lyrics,
        "style_tags": f"{req.genre}, {req.mood}",
        "duration_s": req.duration_s,
        "rvc_key": voice_keys["rvc_key"],
        "seed_vc_ref_key": voice_keys["seed_vc_ref_key"],
        "target_median_f0_hz": voice_keys["target_median_f0_hz"],
        "webhook_base_url": webhook_base_url,
    }
    telemetry.emit_log({
        "event": "job_trace_linked",
        "job_type": "sing",
        "handle": str(persona.handle),
        "song_id": str(active_song_id),
        "traceparent": traceparent,
        "request_id": trace_req_id,
    })
    if reserved_credits > 0 and tenant_id is not None:
        sing_payload["tenant_id"] = str(tenant_id)
        sing_payload["reserved_credits"] = reserved_credits
        sing_payload["credit_ref_id"] = credit_ref_id

    try:
        job_id = await manager.spawn(db, persona.id, "sing", sing_payload, modal_fn_ref)
    except JobDispatchError:
        logger.warning("Failed to dispatch sing job for song_id=%s", active_song_id)
        await _refund_song_credits("Auto-refund after song dispatch error")
        await _mark_song_failed(db, active_song_id)
        raise HTTPException(status_code=503, detail="Song generation dispatch failed.") from None

    return _attach_visitor_cookie(
        JSONResponse(
            status_code=200,
            content={
                "song": _serialize_song(song_dict, storage),
                "job_id": job_id,
                "cached": False,
            },
        ),
        new_signed_cookie,
    )


@router.get("")
async def list_songs(
    persona: str | None = Query(default=None),
    limit: int = Query(default=20, ge=1, le=50),
    sort: Literal["newest", "plays"] = Query(default="newest"),
    db: AsyncSession = Depends(get_db),
    storage: R2Storage = Depends(get_storage),
):
    """Public gallery of ready songs, optionally filtered by persona handle."""
    order_clause = (
        "ORDER BY s.plays DESC, s.created_at DESC"
        if sort == "plays"
        else "ORDER BY s.created_at DESC"
    )

    if persona is not None:
        try:
            clean_handle = _validate_handle(persona)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
    else:
        clean_handle = None

    bind_id = bind_cache_key(db)
    cache_key = (
        ("songs_public", bind_id, clean_handle or "*", limit, sort)
        if bind_id is not None
        else None
    )
    if cache_key is not None:
        hit, cached = public_cache.get(cache_key)
        if hit:
            return cached

    if clean_handle is not None:
        persona_res = await db.execute(
            text(
                """
                SELECT id, handle
                FROM personas
                WHERE handle = :handle
                  AND COALESCE(is_public, true) IS TRUE
                LIMIT 1
                """
            ),
            {"handle": clean_handle},
        )
        persona_row = persona_res.fetchone()
        if persona_row is None:
            raise HTTPException(status_code=404, detail="Persona not found")

        result = await db.execute(
            text(
                f"""
                SELECT s.id, s.persona_id, p.handle AS persona_handle, s.prompt, s.title,
                       s.lyrics, s.lyric_timings, s.mix_key, s.vocals_key,
                       s.expressions_key, s.cover_key, s.duration_s, s.provider,
                       s.status, s.plays, s.created_at
                FROM songs s
                JOIN personas p ON p.id = s.persona_id
                WHERE s.status = 'ready'
                  AND COALESCE(p.is_public, true) IS TRUE
                  AND s.persona_id = :persona_id
                {order_clause}
                LIMIT :limit
                """
            ),
            {"persona_id": persona_row.id, "limit": limit},
        )
    else:
        result = await db.execute(
            text(
                f"""
                SELECT s.id, s.persona_id, p.handle AS persona_handle, s.prompt, s.title,
                       s.lyrics, s.lyric_timings, s.mix_key, s.vocals_key,
                       s.expressions_key, s.cover_key, s.duration_s, s.provider,
                       s.status, s.plays, s.created_at
                FROM songs s
                JOIN personas p ON p.id = s.persona_id
                WHERE s.status = 'ready'
                  AND COALESCE(p.is_public, true) IS TRUE
                {order_clause}
                LIMIT :limit
                """
            ),
            {"limit": limit},
        )

    songs = [_serialize_song(row, storage) for row in result.fetchall()]
    payload = {"songs": songs, "count": len(songs)}
    if cache_key is not None:
        public_cache.set(cache_key, payload, ttl_s=30.0)
    return payload


@router.get("/mine")
async def list_my_songs(
    handle: str = Query(..., min_length=1, max_length=50),
    limit: int = Query(default=50, ge=1, le=100),
    user: ClerkUser = Depends(require_clerk_user),
    db: AsyncSession = Depends(get_db),
    storage: R2Storage = Depends(get_storage),
):
    """Owner-authenticated list of songs across all statuses (queued/running/ready/failed)."""
    try:
        clean_handle = _validate_handle(handle)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    persona = await require_persona_owner(db, clean_handle, user)
    result = await db.execute(
        text(
            """
            SELECT s.id, s.persona_id, p.handle AS persona_handle, s.prompt, s.title,
                   s.lyrics, s.lyric_timings, s.mix_key, s.vocals_key,
                   s.expressions_key, s.cover_key, s.duration_s, s.provider,
                   s.status, s.plays, s.created_at
            FROM songs s
            JOIN personas p ON p.id = s.persona_id
            WHERE s.persona_id = :persona_id
            ORDER BY s.created_at DESC
            LIMIT :limit
            """
        ),
        {"persona_id": persona.id, "limit": limit},
    )
    rows = result.fetchall()

    jobs_res = await db.execute(
        text(
            """
            SELECT id, status, stage, progress, error, payload, created_at
            FROM jobs
            WHERE persona_id = :persona_id
              AND type = 'sing'
            ORDER BY created_at DESC
            LIMIT 100
            """
        ),
        {"persona_id": persona.id},
    )
    latest_job_by_song: dict[str, Any] = {}
    for jrow in jobs_res.fetchall():
        raw_payload = getattr(jrow, "payload", None)
        if isinstance(raw_payload, str):
            try:
                raw_payload = json.loads(raw_payload)
            except ValueError:
                raw_payload = {}
        if not isinstance(raw_payload, dict):
            continue
        song_key = raw_payload.get("song_id")
        if isinstance(song_key, str) and song_key and song_key not in latest_job_by_song:
            latest_job_by_song[song_key] = jrow

    songs_out: list[dict[str, Any]] = []
    for row in rows:
        item = _serialize_song(row, storage)
        job = latest_job_by_song.get(item["id"])
        if job is not None:
            item["job_id"] = str(job.id)
            item["job_stage"] = getattr(job, "stage", None)
            raw_prog = getattr(job, "progress", None)
            item["job_progress"] = float(raw_prog) if isinstance(raw_prog, (int, float)) else None
            if item["status"] == "failed" or getattr(job, "status", None) == "failed":
                code, hint = classify_safe_job_error(getattr(job, "error", None))
                item["error_code"] = code
                item["error_hint"] = hint
        songs_out.append(item)

    return {"songs": songs_out, "count": len(songs_out)}


@router.get("/{song_id}")
async def get_song(
    song_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    storage: R2Storage = Depends(get_storage),
):
    """Fetch full song metadata, CDN URLs, and word/line lyric timings."""
    result = await db.execute(
        text(
            """
            SELECT s.id, s.persona_id, p.handle AS persona_handle, s.prompt, s.title,
                   s.lyrics, s.lyric_timings, s.mix_key, s.vocals_key,
                   s.expressions_key, s.cover_key, s.duration_s, s.provider,
                   s.status, s.plays, s.created_at
            FROM songs s
            JOIN personas p ON p.id = s.persona_id
            WHERE s.id = :song_id
              AND COALESCE(p.is_public, true) IS TRUE
            LIMIT 1
            """
        ),
        {"song_id": song_id},
    )
    row = result.fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="Song not found")
    return _serialize_song(row, storage)


@router.post("/{song_id}/play")
async def record_song_play(
    song_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
):
    """Atomically increment a song's play counter for a public persona."""
    result = await db.execute(
        text(
            """
            UPDATE songs s
            SET plays = COALESCE(s.plays, 0) + 1
            FROM personas p
            WHERE s.id = :song_id
              AND p.id = s.persona_id
              AND COALESCE(p.is_public, true) IS TRUE
            RETURNING s.id, s.plays
            """
        ),
        {"song_id": song_id},
    )
    row = result.fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="Song not found")
    await db.commit()
    return {"id": str(row.id), "plays": int(row.plays)}
