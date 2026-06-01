"""Twin chat routes powered by unified streaming TwinBrain (SSE + JSON)."""

from __future__ import annotations

import base64
import inspect
import json
import logging
import uuid
from collections.abc import Awaitable, Callable
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from db.session import get_db
from services.brain import (
    DoneEvent,
    MemoryEvent,
    MoodEvent,
    SentenceEvent,
    TokenEvent,
    TwinBrain,
    TwinBrainError,
)
from services.tts import TTSRouter, Tier, VoiceModelSnapshot

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/twin", tags=["Twin Chat"])

TtsHookFn = Callable[[str, Any], Awaitable[dict[str, Any]]]


class ChatRequest(BaseModel):
    persona_handle: str
    message: str = Field(..., min_length=1)
    channel: str = "web"
    session_id: str | None = None
    history: list[dict[str, str]] = Field(default_factory=list)
    speak: bool = False


class ChatResponse(BaseModel):
    reply: str
    memories: list[dict[str, Any]] = Field(default_factory=list)
    mood: str = "neutral"
    session_id: str


_default_tts_router = TTSRouter()


def get_brain() -> TwinBrain:
    return TwinBrain()


def get_tts_router() -> TTSRouter:
    return _default_tts_router


def get_tts_fn() -> TtsHookFn | None:
    """Optional injectable TTS override; None uses the default TTSRouter."""
    return None


def _format_sse(event_name: str, data: dict[str, Any]) -> str:
    return f"event: {event_name}\ndata: {json.dumps(data)}\n\n"


async def _maybe_aclose(stream: Any) -> None:
    aclose = getattr(stream, "aclose", None)
    if callable(aclose):
        result = aclose()
        if inspect.isawaitable(result):
            await result


async def _fetch_public_persona(db: AsyncSession, handle: str) -> Any:
    result = await db.execute(
        text(
            """
            SELECT id, handle, display_name, bio, system_prompt, traits, is_public,
                   active_voice_version
            FROM personas
            WHERE handle = :handle AND is_public = true
            LIMIT 1
            """
        ),
        {"handle": handle.lower().strip()},
    )
    persona = result.fetchone()
    if not persona or not getattr(persona, "is_public", True):
        raise HTTPException(status_code=404, detail="Persona not found")
    return persona


async def _log_conversation_message(
    db: AsyncSession,
    *,
    persona_id: Any,
    channel: str,
    session_id: str,
    sender_type: str,
    message_text: str,
) -> None:
    await db.execute(
        text(
            """
            INSERT INTO conversation_logs (
                persona_id,
                channel,
                session_id,
                sender_type,
                message_text
            )
            VALUES (
                :persona_id,
                :channel,
                :session_id,
                :sender_type,
                :message_text
            )
            """
        ),
        {
            "persona_id": persona_id,
            "channel": channel,
            "session_id": session_id,
            "sender_type": sender_type,
            "message_text": message_text,
        },
    )
    await db.commit()


@router.post("/chat/stream")
async def chat_stream(
    req: ChatRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
    brain: TwinBrain = Depends(get_brain),
    tts_fn: TtsHookFn | None = Depends(get_tts_fn),
    tts_router: TTSRouter = Depends(get_tts_router),
):
    persona = await _fetch_public_persona(db, req.persona_handle)
    session_id = req.session_id or str(uuid.uuid4())

    await _log_conversation_message(
        db,
        persona_id=persona.id,
        channel=req.channel,
        session_id=session_id,
        sender_type="user",
        message_text=req.message,
    )

    # Resolve tier and voice model snapshot once before streaming so the SSE
    # generator holds a single timbre and never hits a closed DB session for TTS.
    locked_tier: Tier | None = None
    voice_snapshot: VoiceModelSnapshot | None = None
    if req.speak and tts_fn is None:
        active_ver = int(getattr(persona, "active_voice_version", 0) or 0)
        voice_snapshot = await tts_router.load_voice_models(
            db,
            persona.id,
            active_voice_version=active_ver,
        )
        locked_tier = await tts_router.resolve_session_tier(
            db,
            persona,
            voice_models=voice_snapshot,
        )

    async def _sse_generator():
        brain_stream = brain.respond(
            db,
            persona,
            req.history,
            req.message,
            req.channel,
            session_id,
        )
        reply_parts: list[str] = []
        completed = False

        try:
            # Disconnect cancellation during a slow brain_stream.__anext__() relies
            # on ASGI cancellation; we also check explicitly at each yield boundary
            # and on both sides of optional TTS synthesis awaits.
            async for event in brain_stream:
                if await request.is_disconnected():
                    break

                if isinstance(event, MoodEvent):
                    yield _format_sse(
                        "mood",
                        {"mood": event.mood, "intensity": event.intensity},
                    )
                elif isinstance(event, MemoryEvent):
                    yield _format_sse(
                        "memory",
                        {
                            "id": event.id,
                            "image_url": event.image_url,
                            "caption": event.caption,
                            "date": event.date,
                        },
                    )
                elif isinstance(event, TokenEvent):
                    reply_parts.append(event.t)
                    yield _format_sse("token", {"t": event.t})
                elif isinstance(event, SentenceEvent):
                    payload: dict[str, Any] = {"i": event.i, "text": event.text}
                    if req.speak and tts_fn is not None:
                        if await request.is_disconnected():
                            break
                        tts_meta = await tts_fn(event.text, persona)
                        if await request.is_disconnected():
                            break
                        if isinstance(tts_meta, dict):
                            payload.update(tts_meta)
                    elif req.speak and locked_tier is not None:
                        if await request.is_disconnected():
                            break
                        try:
                            tts_res = await tts_router.synth(
                                None,
                                event.text,
                                persona,
                                locked_tier,
                                voice_models=voice_snapshot,
                            )
                        except Exception as exc:
                            logger.warning(
                                "SSE sentence TTS failed session=%s tier=%s: %s",
                                session_id,
                                locked_tier,
                                type(exc).__name__,
                            )
                        else:
                            if await request.is_disconnected():
                                break
                            payload.update(
                                {
                                    "audio_b64": base64.b64encode(tts_res.audio).decode("ascii"),
                                    "media_type": tts_res.media_type,
                                    "tier": tts_res.tier,
                                    "phonemes": tts_res.phonemes,
                                    "cached": tts_res.cached,
                                }
                            )
                    yield _format_sse("sentence", payload)
                elif isinstance(event, DoneEvent):
                    final_reply = "".join(reply_parts).strip()
                    if final_reply:
                        await _log_conversation_message(
                            db,
                            persona_id=persona.id,
                            channel=req.channel,
                            session_id=session_id,
                            sender_type="persona",
                            message_text=final_reply,
                        )
                    completed = True
                    yield _format_sse(
                        "done",
                        {
                            "session_id": event.session_id,
                            "provider": event.provider,
                            "timings_ms": event.timings_ms,
                        },
                    )
        except Exception:
            logger.exception("SSE chat stream error for session %s", session_id)
            await db.rollback()
            if not completed:
                yield _format_sse(
                    "error",
                    {"detail": "Unable to generate a response right now."},
                )
        finally:
            await _maybe_aclose(brain_stream)

    return StreamingResponse(
        _sse_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        },
    )


@router.post("/chat", response_model=ChatResponse)
async def chat(
    req: ChatRequest,
    db: AsyncSession = Depends(get_db),
    brain: TwinBrain = Depends(get_brain),
):
    persona = await _fetch_public_persona(db, req.persona_handle)
    session_id = req.session_id or str(uuid.uuid4())

    await _log_conversation_message(
        db,
        persona_id=persona.id,
        channel=req.channel,
        session_id=session_id,
        sender_type="user",
        message_text=req.message,
    )

    tokens: list[str] = []
    memories: list[dict[str, Any]] = []
    mood = "neutral"

    try:
        async for event in brain.respond(
            db,
            persona,
            req.history,
            req.message,
            req.channel,
            session_id,
        ):
            if isinstance(event, TokenEvent):
                tokens.append(event.t)
            elif isinstance(event, MoodEvent):
                mood = event.mood
            elif isinstance(event, MemoryEvent):
                memories.append(
                    {
                        "id": event.id,
                        "image_url": event.image_url,
                        "caption": event.caption,
                        "date": event.date,
                    }
                )
    except TwinBrainError as exc:
        logger.exception("TwinBrain error for session %s", session_id)
        raise HTTPException(
            status_code=503,
            detail="Unable to generate a response right now.",
        ) from exc

    reply_text = "".join(tokens).strip()
    if reply_text:
        await _log_conversation_message(
            db,
            persona_id=persona.id,
            channel=req.channel,
            session_id=session_id,
            sender_type="persona",
            message_text=reply_text,
        )

    return ChatResponse(
        reply=reply_text,
        memories=memories,
        mood=mood,
        session_id=session_id,
    )
