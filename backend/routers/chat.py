"""Twin chat routes powered by unified streaming TwinBrain (SSE + JSON)."""

from __future__ import annotations

import asyncio
import base64
import inspect
import json
import logging
import math
import re
import uuid
from collections.abc import Awaitable, Callable
from types import SimpleNamespace
from typing import Any

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from db.session import AsyncSessionLocal, get_db
from db.tenant import set_tenant_local
from routers.songs import (
    VISITOR_COOKIE_MAX_AGE_S,
    VISITOR_COOKIE_NAME,
    _is_production,
    issue_visitor_cookie,
    verify_visitor_cookie,
)
from services.auth import require_clerk_user, require_persona_owner
from services.brain import (
    DoneEvent,
    FAST_WEB_EMBED_DEADLINE_S,
    FlywheelOfferEvent,
    MemoryEvent,
    MetaEvent,
    MoodEvent,
    SAFE_ABORT_MESSAGE,
    SentenceEvent,
    TokenEvent,
    TwinBrain,
    TwinBrainError,
    UnansweredFlagEvent,
    detect_prompt_injection,
)
from services.memory_extractor import enqueue_memory_extraction
from services.memory_os import load_identity_context_block, resolve_persona_tenant_id
from services.rag import is_trivial_utterance
from services.redis_cache import shared_redis
from services.tts import TTSRouter, Tier, VoiceModelSnapshot
from services.ttl_cache import bind_cache_key, public_cache
from services.turn_ledger import (
    delete_visitor_sessions,
    load_session_messages,
    load_session_state,
    schedule_compaction_task,
    upsert_session_turn_count,
)
from services.env import extract_client_ip
from services.turnstile import verify_turnstile_token

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/twin", tags=["Twin Chat"])

TtsHookFn = Callable[[str, Any], Awaitable[dict[str, Any]]]


_TRAIT_KEY_RE = re.compile(r"^[a-zA-Z0-9_]{1,40}$")
MAX_DRAFT_TRAITS = 16
MAX_DRAFT_SYSTEM_PROMPT_CHARS = 4000


class ChatRequest(BaseModel):
    persona_handle: str
    message: str = Field(..., min_length=1)
    channel: str = "web"
    session_id: str | None = None
    history: list[dict[str, str]] = Field(default_factory=list)
    speak: bool = False
    draft_personality: dict[str, float] | None = None
    draft_system_prompt: str | None = Field(
        default=None,
        max_length=MAX_DRAFT_SYSTEM_PROMPT_CHARS,
    )

    @field_validator("draft_personality", mode="before")
    @classmethod
    def _validate_draft_personality(cls, value: Any) -> dict[str, float] | None:
        if value is None:
            return None
        if not isinstance(value, dict):
            raise ValueError("draft_personality must be an object mapping trait names to numbers")
        if len(value) > MAX_DRAFT_TRAITS:
            raise ValueError(f"draft_personality cannot contain more than {MAX_DRAFT_TRAITS} traits")
        validated: dict[str, float] = {}
        for raw_key, raw_val in value.items():
            if not isinstance(raw_key, str) or not _TRAIT_KEY_RE.fullmatch(raw_key):
                raise ValueError(
                    "draft_personality keys must be 1-40 alphanumeric or underscore characters"
                )
            if isinstance(raw_val, bool) or not isinstance(raw_val, (int, float)):
                raise ValueError(f"draft_personality[{raw_key!r}] must be a number between 0.0 and 1.0")
            try:
                num = float(raw_val)
            except (OverflowError, ValueError, TypeError) as exc:
                raise ValueError(
                    f"draft_personality[{raw_key!r}] must be a finite number between 0.0 and 1.0"
                ) from exc
            if not math.isfinite(num) or num < 0.0 or num > 1.0:
                raise ValueError(f"draft_personality[{raw_key!r}] must be finite and within [0.0, 1.0]")
            validated[raw_key] = num
        return validated


class ChatResponse(BaseModel):
    reply: str
    memories: list[dict[str, Any]] = Field(default_factory=list)
    mood: str = "neutral"
    session_id: str


class MessageFeedbackRequest(BaseModel):
    persona_handle: str
    session_id: str | None = None
    verdict: str = Field(..., pattern="^(like_me|ai_slop)$")
    message_excerpt: str = Field(default="", max_length=600)
    note: str | None = Field(default=None, max_length=500)


def _resolve_visitor_cookie(request: Request) -> tuple[str, str | None]:
    cookies = getattr(request, "cookies", None) or {}
    existing = verify_visitor_cookie(cookies.get(VISITOR_COOKIE_NAME))
    if existing:
        return existing, None
    return issue_visitor_cookie()


def _set_visitor_cookie(response: Any, signed_cookie: str | None) -> None:
    if not signed_cookie or not hasattr(response, "set_cookie"):
        return
    response.set_cookie(
        key=VISITOR_COOKIE_NAME,
        value=signed_cookie,
        max_age=VISITOR_COOKIE_MAX_AGE_S,
        httponly=True,
        secure=_is_production(),
        samesite="lax",
        path="/",
    )


_default_tts_router = TTSRouter()


def get_brain() -> TwinBrain:
    return TwinBrain()


def get_tts_router() -> TTSRouter:
    return _default_tts_router


def get_tts_fn() -> TtsHookFn | None:
    """Optional injectable TTS override; None uses the default TTSRouter."""
    return None


def get_session_factory():
    return AsyncSessionLocal


def _format_sse(event_name: str, data: dict[str, Any]) -> str:
    return f"event: {event_name}\ndata: {json.dumps(data)}\n\n"


async def _maybe_aclose(stream: Any) -> None:
    aclose = getattr(stream, "aclose", None)
    if callable(aclose):
        result = aclose()
        if inspect.isawaitable(result):
            await result


async def _fetch_public_persona(db: AsyncSession, handle: str) -> Any:
    clean_handle = handle.lower().strip()
    bind_id = bind_cache_key(db)
    cache_key = ("chat_persona", bind_id, clean_handle) if bind_id is not None else None
    if cache_key is not None:
        hit, cached = public_cache.get(cache_key)
        if hit:
            return cached

    result = await db.execute(
        text(
            """
            SELECT id, tenant_id, handle, display_name, bio, system_prompt, traits, style_dna, is_public,
                   active_voice_version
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


async def _persist_unanswered_chat_flag(
    session_factory: Any,
    persona_id: Any,
    question: str,
    max_rag_score: float,
) -> None:
    clean_q = (question or "").strip()
    if not clean_q or len(clean_q) < 4 or is_trivial_utterance(clean_q):
        return
    try:
        async with session_factory() as db:
            tenant_id = await resolve_persona_tenant_id(db, str(persona_id))
            await set_tenant_local(db, tenant_id)
            await db.execute(
                text(
                    """
                    INSERT INTO unanswered_questions (persona_id, tenant_id, question, max_rag_score, status)
                    VALUES (:pid, :tid, :q, :score, 'open')
                    ON CONFLICT (persona_id, LOWER(TRIM(question))) WHERE status = 'open'
                    DO UPDATE SET max_rag_score = LEAST(unanswered_questions.max_rag_score, EXCLUDED.max_rag_score)
                    """
                ),
                {
                    "pid": persona_id,
                    "tid": tenant_id,
                    "q": clean_q[:1000],
                    "score": float(max_rag_score),
                },
            )
            await db.commit()
    except Exception:
        logger.debug("Non-fatal unanswered_questions chat persist skipped", exc_info=True)


async def _is_owner_request(
    request: Request,
    db: AsyncSession,
    persona_handle: str,
) -> bool:
    headers = getattr(request, "headers", None)
    if headers is None:
        return False
    auth_header = (headers.get("authorization") or "").strip()
    if not auth_header.lower().startswith("bearer "):
        return False
    try:
        user = await require_clerk_user(auth_header)
        await require_persona_owner(db, persona_handle, user)
        return True
    except Exception:
        return False



@router.post("/chat/stream")
async def chat_stream(
    req: ChatRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
    brain: TwinBrain = Depends(get_brain),
    tts_fn: TtsHookFn | None = Depends(get_tts_fn),
    tts_router: TTSRouter = Depends(get_tts_router),
    session_factory=Depends(get_session_factory),
):
    if req.draft_personality is not None or req.draft_system_prompt is not None:
        raise HTTPException(
            status_code=400,
            detail="Draft overrides are only supported on POST /api/twin/chat.",
        )

    headers = getattr(request, "headers", None)
    turnstile_token = headers.get("X-Turnstile-Token") if headers is not None else None
    remote_ip = extract_client_ip(request)
    if not await verify_turnstile_token(turnstile_token, remote_ip=remote_ip):
        raise HTTPException(status_code=403, detail="Bot verification failed. Please retry.")

    persona = await _fetch_public_persona(db, req.persona_handle)
    persona_tenant_id = getattr(persona, "tenant_id", None)
    if await shared_redis.is_kill_switch_active(str(persona.id)):
        raise HTTPException(status_code=403, detail="PERSONA_FROZEN")
    is_owner_chat = await _is_owner_request(request, db, req.persona_handle)
    visitor_id, new_visitor_cookie = _resolve_visitor_cookie(request)
    session_id = req.session_id or str(uuid.uuid4())
    takeover_lease = await shared_redis.get_json(f"takeover_lease:{session_id}")
    if isinstance(takeover_lease, dict) and takeover_lease.get("owner") == "human":
        raise HTTPException(status_code=409, detail="HUMAN_TAKEOVER_ACTIVE")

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
        brain_stream: Any = None
        reply_parts: list[str] = []
        completed = False
        pending_tts: list[tuple[dict[str, Any], asyncio.Task[dict[str, Any]]]] = []

        async def _run_sentence_tts(sentence_text: str) -> dict[str, Any]:
            if tts_fn is not None:
                tts_meta = await tts_fn(sentence_text, persona)
                return tts_meta if isinstance(tts_meta, dict) else {}
            try:
                tts_res = await tts_router.synth(
                    None,
                    sentence_text,
                    persona,
                    locked_tier,
                    cache_ok=(locked_tier != "t3"),
                    voice_models=voice_snapshot,
                )
            except Exception as exc:
                logger.warning(
                    "SSE sentence TTS failed session=%s tier=%s: %s",
                    session_id,
                    locked_tier,
                    type(exc).__name__,
                )
                return {"tts_error": "Voice synthesis temporarily unavailable."}
            return {
                "audio_b64": base64.b64encode(tts_res.audio).decode("ascii"),
                "media_type": tts_res.media_type,
                "tier": tts_res.tier,
                "phonemes": tts_res.phonemes,
                "cached": tts_res.cached,
            }

        async def _drain_completed_tts(wait_all: bool = False) -> list[dict[str, Any]]:
            emitted_payloads: list[dict[str, Any]] = []
            while pending_tts and (wait_all or pending_tts[0][1].done()):
                base_payload, task = pending_tts.pop(0)
                if await request.is_disconnected():
                    task.cancel()
                    continue
                extra = await task
                if await request.is_disconnected():
                    continue
                base_payload.update(extra)
                emitted_payloads.append(base_payload)
            return emitted_payloads

        try:
            # Open a short-lived session for RAG, identity block, and server-owned
            # TurnLedger session state so no DB connection is held across slow LLM/TTS.
            # Check Redis hot caches in parallel with RAG retrieval where possible.
            identity_block_text = ""
            server_summary = ""
            session_turn_count = 0
            summarized_up_to = 0
            id_cache_key = f"parame:id_block:{persona.id}:{'owner' if is_owner_chat else 'public'}"
            sess_cache_key = f"parame:sess:{persona.id}:{visitor_id}:{session_id}"
            cached_id_block, cached_sess_state = await asyncio.gather(
                shared_redis.get_json(id_cache_key),
                shared_redis.get_json(sess_cache_key),
            )
            async with session_factory() as rag_db:
                try:
                    memories, rag_ms = await brain.retrieve_memories(
                        rag_db,
                        str(persona.id),
                        req.message,
                        limit=4,
                        include_owner_only=is_owner_chat,
                        visitor_id=visitor_id,
                        embed_timeout_s=FAST_WEB_EMBED_DEADLINE_S,
                    )
                    if isinstance(cached_id_block, dict) and "text" in cached_id_block:
                        identity_block_text = str(cached_id_block.get("text") or "")
                    else:
                        try:
                            id_block = await load_identity_context_block(
                                rag_db,
                                str(persona.id),
                                include_owner_only=is_owner_chat,
                            )
                            identity_block_text = str(id_block.get("text") or "")
                        except Exception:
                            logger.debug("Non-fatal identity block load skipped", exc_info=True)
                    if isinstance(cached_sess_state, dict) and cached_sess_state.get("session_id") == session_id:
                        server_summary = str(cached_sess_state.get("rolling_summary") or "")
                        session_turn_count = int(cached_sess_state.get("turn_count") or 0)
                        summarized_up_to = int(cached_sess_state.get("summarized_up_to_turn") or 0)
                    else:
                        try:
                            sess_state = await load_session_state(
                                rag_db,
                                str(persona.id),
                                visitor_id,
                                session_id,
                                tenant_id=str(persona_tenant_id) if persona_tenant_id else None,
                            )
                            if sess_state:
                                server_summary = str(sess_state.get("rolling_summary") or "")
                                session_turn_count = int(sess_state.get("turn_count") or 0)
                                summarized_up_to = int(sess_state.get("summarized_up_to_turn") or 0)
                        except Exception:
                            logger.debug("Non-fatal TurnLedger session load skipped", exc_info=True)
                except Exception:
                    await rag_db.rollback()
                    raise

            brain_stream = brain.respond(
                None,
                persona,
                req.history,
                req.message,
                req.channel,
                session_id,
                memories=memories,
                rag_ms=rag_ms,
                rolling_summary=server_summary or None,
                include_owner_only=is_owner_chat,
                identity_block_text=identity_block_text or None,
                visitor_id=visitor_id,
            )
            # Disconnect cancellation during a slow brain_stream.__anext__() relies
            # on ASGI cancellation; we also check explicitly at each yield boundary
            # and on both sides of optional TTS synthesis awaits.
            async for event in brain_stream:
                if await request.is_disconnected():
                    break

                if isinstance(event, MetaEvent):
                    yield _format_sse(
                        "meta",
                        {
                            "trace_id": event.trace_id,
                            "resolved_mode": event.resolved_mode,
                            "rag_ms": event.rag_ms,
                            "provider": event.provider,
                        },
                    )
                elif isinstance(event, MoodEvent):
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
                    if req.speak and (tts_fn is not None or locked_tier is not None):
                        if await request.is_disconnected():
                            break
                        # Start TTS immediately so sentence N+1 overlaps with N while preserving order.
                        task = asyncio.create_task(_run_sentence_tts(event.text))
                        pending_tts.append((payload, task))
                        for ready_payload in await _drain_completed_tts(wait_all=False):
                            yield _format_sse("sentence", ready_payload)
                    else:
                        yield _format_sse("sentence", payload)
                elif isinstance(event, UnansweredFlagEvent):
                    await _persist_unanswered_chat_flag(
                        session_factory,
                        persona.id,
                        event.question,
                        event.max_rag_score,
                    )
                elif isinstance(event, FlywheelOfferEvent):
                    yield _format_sse(
                        "flywheel_offer",
                        {
                            "question_draft": event.question_draft,
                            "prompt": event.prompt,
                        },
                    )
                elif isinstance(event, DoneEvent):
                    if pending_tts:
                        for ready_payload in await _drain_completed_tts(wait_all=True):
                            yield _format_sse("sentence", ready_payload)
                    completed = True
                    yield _format_sse(
                        "done",
                        {
                            "session_id": event.session_id,
                            "provider": event.provider,
                            "timings_ms": event.timings_ms,
                        },
                    )
                    final_reply = "".join(reply_parts).strip()
                    if is_owner_chat and req.message.strip():
                        try:
                            await enqueue_memory_extraction(
                                str(persona.id),
                                req.message.strip(),
                                source_trust="owner",
                            )
                        except Exception:
                            logger.debug("Owner memory extraction enqueue skipped", exc_info=True)
                    if final_reply:
                        async with session_factory() as log_db:
                            try:
                                await _log_conversation_message(
                                    log_db,
                                    persona_id=persona.id,
                                    channel=req.channel,
                                    session_id=session_id,
                                    sender_type="persona",
                                    message_text=final_reply,
                                )
                                updated_state = await upsert_session_turn_count(
                                    log_db,
                                    persona_id=str(persona.id),
                                    visitor_id=visitor_id,
                                    session_id=session_id,
                                    tenant_id=str(persona_tenant_id) if persona_tenant_id else None,
                                    delta_turns=1,
                                )
                                full_history = list(req.history) + [
                                    {"role": "user", "content": req.message},
                                    {"role": "assistant", "content": final_reply},
                                ]
                                schedule_compaction_task(
                                    session_factory=session_factory,
                                    persona_id=str(persona.id),
                                    visitor_id=visitor_id,
                                    session_id=session_id,
                                    tenant_id=str(persona_tenant_id) if persona_tenant_id else None,
                                    history=full_history,
                                    turn_count=int(updated_state.get("turn_count") or (session_turn_count + 1)),
                                    summarized_up_to_turn=int(updated_state.get("summarized_up_to_turn") or summarized_up_to),
                                    existing_summary=str(updated_state.get("rolling_summary") or server_summary),
                                )
                            except Exception:
                                await log_db.rollback()
                                logger.warning(
                                    "Non-fatal persona log persistence failed for session %s",
                                    session_id,
                                )
        except Exception:
            logger.exception("SSE chat stream error for session %s", session_id)
            if not completed:
                yield _format_sse(
                    "error",
                    {"detail": "Unable to generate a response right now."},
                )
        finally:
            for _payload, task in pending_tts:
                if not task.done():
                    task.cancel()
            if pending_tts:
                await asyncio.gather(*(t for _p, t in pending_tts), return_exceptions=True)
            if brain_stream is not None:
                await _maybe_aclose(brain_stream)

    response = StreamingResponse(
        _sse_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        },
    )
    _set_visitor_cookie(response, new_visitor_cookie)
    return response


@router.get("/session")
async def get_visitor_session(
    request: Request,
    persona_handle: str = Query(..., min_length=1),
    session_id: str | None = Query(default=None),
    db: AsyncSession = Depends(get_db),
):
    """Hydrate the signed anonymous visitor's latest thread across browser reloads."""
    persona = await _fetch_public_persona(db, persona_handle)
    persona_tenant_id = getattr(persona, "tenant_id", None)
    visitor_id, new_cookie = _resolve_visitor_cookie(request)
    state: dict[str, Any] | None = None
    messages: list[dict[str, Any]] = []
    try:
        state = await load_session_state(
            db,
            str(persona.id),
            visitor_id,
            session_id,
            tenant_id=str(persona_tenant_id) if persona_tenant_id else None,
        )
        if state and state.get("session_id"):
            messages = await load_session_messages(
                db,
                str(persona.id),
                str(state["session_id"]),
                limit=40,
            )
    except Exception:
        logger.debug("TurnLedger session hydrate skipped", exc_info=True)
    resp = JSONResponse(
        {
            "session_id": state["session_id"] if state else None,
            "turn_count": int(state.get("turn_count") or 0) if state else 0,
            "has_summary": bool(state and state.get("rolling_summary")),
            "messages": messages,
        }
    )
    _set_visitor_cookie(resp, new_cookie)
    return resp


@router.delete("/session")
async def delete_visitor_session(
    request: Request,
    persona_handle: str = Query(..., min_length=1),
    session_id: str | None = Query(default=None),
    forget: bool = Query(default=False),
    db: AsyncSession = Depends(get_db),
):
    """Reset the active thread or forget all visitor-scoped session data."""
    persona = await _fetch_public_persona(db, persona_handle)
    persona_tenant_id = getattr(persona, "tenant_id", None)
    cookies = getattr(request, "cookies", None) or {}
    visitor_id = verify_visitor_cookie(cookies.get(VISITOR_COOKIE_NAME))
    if not visitor_id:
        return {"status": "ok", "deleted_sessions": 0, "deleted_memories": 0}
    try:
        result = await delete_visitor_sessions(
            db,
            persona_id=str(persona.id),
            visitor_id=visitor_id,
            session_id=session_id,
            tenant_id=str(persona_tenant_id) if persona_tenant_id else None,
            forget_all=forget,
        )
    except Exception:
        await db.rollback()
        result = {"deleted_sessions": 0, "deleted_memories": 0}
    return {"status": "ok", **result}


@router.post("/feedback")
async def submit_message_feedback(
    req: MessageFeedbackRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    """Record quick thumbs-up/down voice-likeness ratings for creator tuning."""
    persona = await _fetch_public_persona(db, req.persona_handle)
    visitor_id, new_cookie = _resolve_visitor_cookie(request)
    try:
        tenant_id = getattr(persona, "tenant_id", None) or await resolve_persona_tenant_id(db, str(persona.id))
        await set_tenant_local(db, tenant_id)
        await db.execute(
            text(
                """
                INSERT INTO message_feedback (
                    persona_id, tenant_id, session_id, visitor_id, verdict, message_excerpt, note
                )
                VALUES (:pid, :tid, :sid, :vid, :verdict, :excerpt, :note)
                """
            ),
            {
                "pid": persona.id,
                "tid": tenant_id,
                "sid": req.session_id,
                "vid": visitor_id,
                "verdict": req.verdict,
                "excerpt": req.message_excerpt.strip()[:600],
                "note": (req.note or "").strip()[:500] or None,
            },
        )
        await db.commit()
    except Exception:
        await db.rollback()
        logger.debug("Non-fatal message feedback persist skipped", exc_info=True)
    resp = JSONResponse({"status": "recorded", "verdict": req.verdict})
    _set_visitor_cookie(resp, new_cookie)
    return resp


class PromoteFeedbackRequest(BaseModel):
    persona_handle: str
    question: str = Field(default="", max_length=140)


@router.get("/feedback")
async def list_message_feedback(
    persona_handle: str = Query(..., min_length=1),
    limit: int = Query(default=30, ge=1, le=100),
    authorization: str | None = Header(default=None),
    db: AsyncSession = Depends(get_db),
):
    """Owner-authenticated inbox of visitor voice-likeness feedback (like_me / ai_slop)."""
    user = await require_clerk_user(authorization)
    persona = await require_persona_owner(db, persona_handle, user)
    if getattr(persona, "tenant_id", None) is not None:
        await set_tenant_local(db, persona.tenant_id)
    res = await db.execute(
        text(
            """
            SELECT id, session_id, verdict, message_excerpt, note, created_at
            FROM message_feedback
            WHERE persona_id = :pid
            ORDER BY created_at DESC
            LIMIT :lim
            """
        ),
        {"pid": persona.id, "lim": limit},
    )
    rows = res.fetchall()
    counts_res = await db.execute(
        text(
            """
            SELECT verdict, COUNT(*) AS cnt
            FROM message_feedback
            WHERE persona_id = :pid
            GROUP BY verdict
            """
        ),
        {"pid": persona.id},
    )
    counts = {"like_me": 0, "ai_slop": 0}
    for r in counts_res.fetchall():
        v = str(getattr(r, "verdict", ""))
        if v in counts:
            counts[v] = int(getattr(r, "cnt", 0) or 0)
    return {
        "counts": counts,
        "items": [
            {
                "id": str(r.id),
                "session_id": getattr(r, "session_id", None),
                "verdict": str(r.verdict),
                "message_excerpt": str(r.message_excerpt or ""),
                "note": getattr(r, "note", None),
                "created_at": r.created_at.isoformat() if getattr(r, "created_at", None) else None,
            }
            for r in rows
        ],
    }


@router.post("/feedback/{feedback_id}/promote")
async def promote_feedback_exemplar(
    feedback_id: str,
    req: PromoteFeedbackRequest,
    authorization: str | None = Header(default=None),
    db: AsyncSession = Depends(get_db),
):
    """Promote a liked reply into personas.voice_config.style_exemplars (max 8 kept)."""
    user = await require_clerk_user(authorization)
    persona = await require_persona_owner(db, req.persona_handle, user)
    if getattr(persona, "tenant_id", None) is not None:
        await set_tenant_local(db, persona.tenant_id)
    try:
        fb_uuid = uuid.UUID(feedback_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Invalid feedback_id") from exc

    fb_res = await db.execute(
        text(
            """
            SELECT id, message_excerpt, verdict
            FROM message_feedback
            WHERE id = :fid AND persona_id = :pid
            LIMIT 1
            """
        ),
        {"fid": fb_uuid, "pid": persona.id},
    )
    fb = fb_res.fetchone()
    if fb is None:
        raise HTTPException(status_code=404, detail="Feedback entry not found")
    excerpt = str(fb.message_excerpt or "").strip()[:240]
    if not excerpt:
        raise HTTPException(status_code=400, detail="Feedback entry has no message excerpt")

    raw_vc = getattr(persona, "voice_config", None)
    if isinstance(raw_vc, str):
        try:
            voice_cfg = json.loads(raw_vc)
        except ValueError:
            voice_cfg = {}
    elif isinstance(raw_vc, dict):
        voice_cfg = dict(raw_vc)
    else:
        voice_cfg = {}

    exemplars = voice_cfg.get("style_exemplars")
    if not isinstance(exemplars, list):
        exemplars = []
    entry: dict[str, str] = {"a": excerpt}
    clean_q = req.question.strip()[:140]
    if clean_q:
        entry["q"] = clean_q
    deduped = [
        item for item in exemplars
        if not (isinstance(item, dict) and str(item.get("a") or "").strip() == excerpt)
    ]
    deduped.insert(0, entry)
    voice_cfg["style_exemplars"] = deduped[:8]

    await db.execute(
        text(
            """
            UPDATE personas
            SET voice_config = CAST(:vc AS jsonb),
                updated_at = NOW()
            WHERE id = :pid
            """
        ),
        {"vc": json.dumps(voice_cfg), "pid": persona.id},
    )
    await db.commit()
    clean_handle = req.persona_handle.lower().strip()
    public_cache.invalidate_where(
        lambda k: isinstance(k, tuple)
        and len(k) >= 3
        and k[0] in ("persona_public", "chat_persona", "internal_persona")
        and k[2] == clean_handle
    )
    return {"status": "promoted", "exemplar_count": len(voice_cfg["style_exemplars"]), "entry": entry}


@router.post("/chat", response_model=ChatResponse)
async def chat(
    req: ChatRequest,
    authorization: str | None = Header(default=None),
    db: AsyncSession = Depends(get_db),
    brain: TwinBrain = Depends(get_brain),
):
    is_draft_preview = (
        req.draft_personality is not None or req.draft_system_prompt is not None
    )
    if is_draft_preview:
        user = await require_clerk_user(authorization)
        base_persona = await require_persona_owner(db, req.persona_handle, user)
        existing_traits = getattr(base_persona, "traits", None)
        if isinstance(existing_traits, str):
            try:
                existing_traits = json.loads(existing_traits)
            except ValueError:
                existing_traits = {}
        merged_traits = dict(existing_traits) if isinstance(existing_traits, dict) else {}
        if req.draft_personality is not None:
            merged_traits.update(req.draft_personality)
        persona = SimpleNamespace(
            id=base_persona.id,
            handle=base_persona.handle,
            display_name=base_persona.display_name,
            bio=getattr(base_persona, "bio", ""),
            system_prompt=(
                req.draft_system_prompt
                if req.draft_system_prompt is not None
                else getattr(base_persona, "system_prompt", "")
            ),
            traits=merged_traits,
            is_public=getattr(base_persona, "is_public", True),
            active_voice_version=getattr(base_persona, "active_voice_version", 0),
        )
    else:
        persona = await _fetch_public_persona(db, req.persona_handle)
        if await shared_redis.is_kill_switch_active(str(persona.id)):
            raise HTTPException(status_code=403, detail="PERSONA_FROZEN")

    session_id = req.session_id or str(uuid.uuid4())

    if not is_draft_preview:
        if detect_prompt_injection(req.message):
            return ChatResponse(
                reply=SAFE_ABORT_MESSAGE,
                memories=[],
                mood="neutral",
                session_id=session_id,
            )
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
    if reply_text and not is_draft_preview:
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
