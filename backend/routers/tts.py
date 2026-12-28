"""Text-to-speech synthesis and debounced voice warm-up routes."""

from __future__ import annotations

import logging
import os
import time
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import Response, StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from db.session import get_db
from services import budget, fish_api
from services.visemes import generate_viseme_track
from services.ttl_cache import bind_cache_key, public_cache
from services.tts import (
    DEFAULT_EDGE_VOICE,
    T1_EST_COST_CENTS,
    TTSError,
    TTSRouter,
    Tier,
    _active_t1_env_var,
    validate_tier,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/tts", tags=["Text-to-Speech"])
voice_router = APIRouter(prefix="/api/voice", tags=["Voice"])

WARM_DEBOUNCE_SECONDS = 60.0

_default_tts_router = TTSRouter()
_warm_state: dict[str, tuple[float, Tier]] = {}


def get_tts_router() -> TTSRouter:
    return _default_tts_router


def reset_warm_debounce() -> None:
    """Clear per-persona warm-up debounce timestamps (used by tests)."""
    _warm_state.clear()


class TTSRequest(BaseModel):
    text: str
    voice: str = DEFAULT_EDGE_VOICE
    persona_handle: str | None = None
    tier: Tier | None = None
    cache_ok: bool = True


class VoiceWarmRequest(BaseModel):
    persona_handle: str = Field(..., min_length=1)


class VoiceWarmResponse(BaseModel):
    tier: Tier
    warming: bool


async def _fetch_public_persona(db: AsyncSession, handle: str) -> Any:
    clean_handle = handle.lower().strip()
    bind_id = bind_cache_key(db)
    cache_key = ("tts_persona", bind_id, clean_handle) if bind_id is not None else None
    if cache_key is not None:
        hit, cached = public_cache.get(cache_key)
        if hit:
            return cached

    result = await db.execute(
        text(
            """
            SELECT id, handle, active_voice_version, is_public
            FROM personas
            WHERE handle = :handle AND is_public = true
            LIMIT 1
            """
        ),
        {"handle": clean_handle},
    )
    persona = result.fetchone()
    if not persona or not getattr(persona, "is_public", True):
        raise HTTPException(status_code=404, detail="Persona not found")
    if cache_key is not None:
        public_cache.set(cache_key, persona, ttl_s=30.0)
    return persona


@router.post("")
async def synthesize_speech(
    req: TTSRequest,
    db: AsyncSession = Depends(get_db),
    tts_router: TTSRouter = Depends(get_tts_router),
):
    clean_text = req.text.strip()
    if not clean_text:
        raise HTTPException(status_code=400, detail="Text is required")

    try:
        if req.persona_handle:
            persona = await _fetch_public_persona(db, req.persona_handle)
            hint = validate_tier(req.tier) if req.tier is not None else None
            resolved_tier = await tts_router.resolve_session_tier(db, persona, hint=hint)
            # Edge-TTS (t3) synthesizes in ~0.8s directly from the VM, whereas cross-region
            # R2 cache GET+PUT takes 2.5-4.2s; skip R2 caching for live t3 turns.
            result = await tts_router.synth(
                db,
                clean_text,
                persona,
                resolved_tier,
                cache_ok=(req.cache_ok and resolved_tier != "t3"),
                voice=req.voice,
            )
        else:
            if req.tier is not None and req.tier != "t3":
                raise HTTPException(
                    status_code=400,
                    detail="persona_handle is required for non-default TTS tiers",
                )
            result = await tts_router.synth_t3(clean_text, voice=req.voice)
    except HTTPException:
        raise
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except TTSError:
        raise HTTPException(status_code=502, detail="TTS synthesis failed") from None
    except Exception:
        logger.exception("Unexpected TTS synthesis failure")
        raise HTTPException(status_code=502, detail="TTS synthesis failed") from None

    return Response(
        content=result.audio,
        media_type=result.media_type,
        headers={
            "X-TTS-Tier": result.tier,
            "X-TTS-Cached": "true" if result.cached else "false",
        },
    )


@router.post("/stream")
async def synthesize_speech_stream(
    req: TTSRequest,
    db: AsyncSession = Depends(get_db),
    tts_router: TTSRouter = Depends(get_tts_router),
):
    """Stream TTS audio chunks as soon as the provider emits them (low TTFB)."""
    clean_text = req.text.strip()
    if not clean_text:
        raise HTTPException(status_code=400, detail="Text is required")

    try:
        if req.persona_handle:
            persona = await _fetch_public_persona(db, req.persona_handle)
            hint = validate_tier(req.tier) if req.tier is not None else None
            resolved_tier = await tts_router.resolve_session_tier(db, persona, hint=hint)
            media_type, used_tier, chunk_iter = await tts_router.synth_stream(
                db,
                clean_text,
                persona,
                resolved_tier,
                voice=req.voice,
                cache_ok=(req.cache_ok and resolved_tier != "t3"),
            )
        else:
            if req.tier is not None and req.tier != "t3":
                raise HTTPException(
                    status_code=400,
                    detail="persona_handle is required for non-default TTS tiers",
                )
            dummy_persona = {"handle": "default", "active_voice_version": 0}
            media_type, used_tier, chunk_iter = await tts_router.synth_stream(
                None,
                clean_text,
                dummy_persona,
                "t3",
                voice=req.voice,
                cache_ok=False,
            )
    except HTTPException:
        raise
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except TTSError:
        raise HTTPException(status_code=502, detail="TTS synthesis failed") from None
    except Exception:
        logger.exception("Unexpected TTS stream failure")
        raise HTTPException(status_code=502, detail="TTS synthesis failed") from None

    async def _body():
        try:
            async for chunk in chunk_iter:
                if chunk:
                    yield chunk
        except Exception:
            logger.exception("Error while streaming TTS chunks tier=%s", used_tier)

    return StreamingResponse(
        _body(),
        media_type=media_type,
        headers={
            "X-TTS-Tier": used_tier,
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        },
    )


class VisemeRequest(BaseModel):
    text: str = Field(..., min_length=1, max_length=2000)
    fps: int = Field(default=30, ge=10, le=60)
    duration_s: float | None = Field(default=None, gt=0.0, le=120.0)
    mood: str = Field(default="neutral", max_length=32)


@router.post("/visemes")
async def synthesize_viseme_track(req: VisemeRequest):
    """Return a deterministic 30 Hz ARKit-52 lip-sync track (zero-GPU fallback)."""
    return generate_viseme_track(
        req.text,
        fps=req.fps,
        duration_s=req.duration_s,
        mood=req.mood,
    )


@voice_router.post("/warm", response_model=VoiceWarmResponse)
async def warm_voice(
    req: VoiceWarmRequest,
    db: AsyncSession = Depends(get_db),
    tts_router: TTSRouter = Depends(get_tts_router),
):
    persona = await _fetch_public_persona(db, req.persona_handle)
    handle = str(getattr(persona, "handle", req.persona_handle)).strip().lower()

    now = time.monotonic()
    prev = _warm_state.get(handle)
    if prev is not None and (now - prev[0]) < WARM_DEBOUNCE_SECONDS:
        return VoiceWarmResponse(tier=prev[1], warming=False)

    active_ver = int(getattr(persona, "active_voice_version", 0) or 0)
    snapshot = await tts_router.load_voice_models(
        db,
        persona.id,
        active_voice_version=active_ver,
    )

    if fish_api.is_fish_api_enabled() and snapshot.fish_ref_id:
        return VoiceWarmResponse(tier="fish_api", warming=False)

    target_tier: Tier | None = None
    if snapshot.t1_ref_version is not None:
        allowed, _pct = await budget.allow(db, "modal", T1_EST_COST_CENTS)
        if allowed and os.environ.get(_active_t1_env_var(), "").strip():
            target_tier = "t1"
        elif snapshot.t2_piper_version is not None:
            use_kokoro = (
                os.environ.get("VOICE_T2_PROVIDER", "").strip().lower() == "kokoro"
                and bool(os.environ.get("MODAL_KOKORO_URL", "").strip())
            )
            t2_env = "MODAL_KOKORO_URL" if use_kokoro else "MODAL_PIPER_URL"
            if not os.environ.get(t2_env, "").strip():
                return VoiceWarmResponse(tier="t2", warming=False)
            target_tier = "t2"
    elif snapshot.t2_piper_version is not None:
        if not os.environ.get("MODAL_PIPER_URL", "").strip():
            return VoiceWarmResponse(tier="t2", warming=False)
        target_tier = "t2"

    if target_tier is None:
        return VoiceWarmResponse(tier="t3", warming=False)

    # Record debounce timestamp before the async warm POST to prevent thundering herds.
    _warm_state[handle] = (now, target_tier)
    warming = await tts_router.trigger_warm(target_tier)
    return VoiceWarmResponse(tier=target_tier, warming=warming)
