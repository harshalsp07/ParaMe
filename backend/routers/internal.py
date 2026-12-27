"""Authenticated internal agent API routes and public latency metrics."""

from __future__ import annotations

import hashlib
import hmac
import inspect
import json
import logging
import os
import uuid
from typing import Any, Literal

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from db.session import AsyncSessionLocal, get_db
from services import budget
from services.redis_cache import shared_redis
from services.ttl_cache import bind_cache_key, public_cache
from services.auth import ClerkUser, require_clerk_user
from services.brain import FAST_VOICE_EMBED_DEADLINE_S, TwinBrain, UnansweredFlagEvent
from services.memory_os import (
    load_identity_context_block,
    recall_memories,
    resolve_persona_tenant_id,
)
from services.rag import MemoryHit, is_trivial_utterance
from services.turn_ledger import (
    load_session_state,
    sanitize_untrusted_summary,
    upsert_session_turn_count,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/internal", tags=["Internal"])
public_metrics_router = APIRouter(prefix="/api/metrics", tags=["Metrics"])

MIN_PUBLIC_METRIC_SAMPLES = 10


def get_brain() -> TwinBrain:
    return TwinBrain()


def get_session_factory():
    return AsyncSessionLocal


def require_internal_secret(
    x_internal_secret: str | None = Header(default=None, alias="X-Internal-Secret"),
) -> None:
    expected = os.environ.get("INTERNAL_API_SECRET", "").strip()
    if not expected:
        raise HTTPException(
            status_code=503,
            detail="INTERNAL_API_SECRET not configured",
        )
    if not x_internal_secret or not hmac.compare_digest(
        x_internal_secret.encode("utf-8"),
        expected.encode("utf-8"),
    ):
        raise HTTPException(status_code=401, detail="Invalid internal secret")


async def _maybe_aclose(stream: Any) -> None:
    aclose = getattr(stream, "aclose", None)
    if callable(aclose):
        result = aclose()
        if inspect.isawaitable(result):
            await result


class InternalBrainRequest(BaseModel):
    persona_handle: str
    message: str = Field(..., min_length=1)
    history: list[dict[str, str]] = Field(default_factory=list)
    channel: str = "voice"
    session_id: str | None = None
    tools: list[dict[str, Any]] = Field(default_factory=list)
    tool_results: list[dict[str, Any]] = Field(default_factory=list)
    length_mode: Literal["auto", "snappy", "natural", "deep_dive"] = "auto"
    privacy_tier: Literal["public", "private_owner"] = "public"
    rolling_summary: str | None = None
    tenant_id: str | None = None
    visitor_id: str | None = None
    as_of: str | None = None


class InternalLogRequest(BaseModel):
    persona_id: uuid.UUID
    channel: str = "voice"
    session_id: str
    sender_type: Literal["user", "persona", "human_takeover"]
    message_text: str
    is_audio: bool = False
    audio_url: str | None = None
    visitor_id: str | None = None


class InternalLatencyRequest(BaseModel):
    persona_id: uuid.UUID
    tier: str | None = None
    e2e_ms: float | None = None
    stt_ms: float | None = None
    rag_ms: float | None = None
    llm_ttft_ms: float | None = None
    tts_ttfb_ms: float | None = None
    stt_provider: str | None = None


class InternalMemoryRecallRequest(BaseModel):
    persona_id: uuid.UUID
    query: str = Field(..., min_length=1, max_length=1000)
    limit: int = Field(default=4, ge=1, le=10)


class InternalPrefetchRequest(BaseModel):
    persona_handle: str = Field(..., min_length=1, max_length=64)
    session_id: str = Field(..., min_length=1, max_length=120)
    partial_transcript: str = Field(..., min_length=1, max_length=600)
    visitor_id: str | None = None


PREFETCH_TTL_S = 8
MAX_PREFETCH_BYTES = 8192


def _serialize_memory_hit(hit: Any) -> dict[str, Any]:
    if isinstance(hit, dict):
        return {
            "id": str(hit.get("id", "")),
            "narrative_text": str(hit.get("narrative_text") or hit.get("caption") or "")[:600],
            "media_url": hit.get("media_url") or hit.get("image_url"),
            "captured_at": hit.get("captured_at") or hit.get("date"),
            "score": float(hit.get("score") or 0.0),
            "memory_type": str(hit.get("memory_type") or "world_fact"),
        }
    return {
        "id": str(getattr(hit, "id", "")),
        "narrative_text": str(getattr(hit, "narrative_text", "") or "")[:600],
        "media_url": getattr(hit, "media_url", None),
        "captured_at": getattr(hit, "captured_at", None),
        "score": float(getattr(hit, "score", 0.0) or 0.0),
        "memory_type": str(getattr(hit, "memory_type", "world_fact") or "world_fact"),
    }


def _deserialize_memory_hit(raw: dict[str, Any]) -> MemoryHit:
    return MemoryHit(
        id=str(raw.get("id", "")),
        narrative_text=str(raw.get("narrative_text", "")),
        source_type=str(raw.get("source_type") or "memory"),
        media_url=raw.get("media_url"),
        metadata=raw.get("metadata") if isinstance(raw.get("metadata"), dict) else {},
        captured_at=raw.get("captured_at"),
        score=float(raw.get("score") or 0.0),
        memory_type=str(raw.get("memory_type") or "world_fact"),
    )


def _prefetch_cache_key(session_id: str, message: str) -> str:
    clean_session = (session_id or "").strip()[:64]
    clean_msg = " ".join((message or "").strip().split()).lower()
    sha16 = hashlib.sha256(clean_msg.encode("utf-8")).hexdigest()[:16]
    return f"prefetch:{clean_session}:{sha16}"


@router.post("/brain/prefetch", dependencies=[Depends(require_internal_secret)])
async def internal_brain_prefetch(
    req: InternalPrefetchRequest,
    db: AsyncSession = Depends(get_db),
):
    """Speculatively prefetch RAG memories, identity block, and Style DNA into Redis (8s TTL)."""
    clean_handle = req.persona_handle.strip().lower()
    clean_partial = " ".join(req.partial_transcript.strip().split())
    cache_key = _prefetch_cache_key(req.session_id, clean_partial)

    res = await db.execute(
        text(
            """
            SELECT id, handle, tenant_id, display_name, style_dna
            FROM personas
            WHERE LOWER(handle) = :handle
            LIMIT 1
            """
        ),
        {"handle": clean_handle},
    )
    persona = res.fetchone()
    if persona is None:
        raise HTTPException(status_code=404, detail="Persona not found")

    recalled = await recall_memories(
        db,
        str(getattr(persona, "id")),
        clean_partial,
        limit=4,
        visitor_id=req.visitor_id,
    )
    raw_hits = recalled.get("hits", []) if isinstance(recalled, dict) else (recalled or [])
    id_block = await load_identity_context_block(
        db,
        str(getattr(persona, "id")),
        include_owner_only=False,
    )
    identity_text = (
        str(id_block.get("text") or "")
        if isinstance(id_block, dict)
        else str(id_block or "")
    )
    raw_style = getattr(persona, "style_dna", None)
    payload: dict[str, Any] = {
        "persona_handle": clean_handle,
        "persona_id": str(getattr(persona, "id")),
        "memories": [_serialize_memory_hit(h) for h in list(raw_hits)[:4]],
        "identity_block": identity_text[:2400],
        "style_dna": raw_style if isinstance(raw_style, dict) else {},
    }
    encoded = json.dumps(payload, default=str)
    if len(encoded.encode("utf-8")) > MAX_PREFETCH_BYTES:
        payload["identity_block"] = payload["identity_block"][:800]
        payload["memories"] = payload["memories"][:2]

    await shared_redis.set_json(cache_key, payload, ttl_s=PREFETCH_TTL_S)
    return {
        "cached": True,
        "cache_key": cache_key,
        "ttl_s": PREFETCH_TTL_S,
        "memory_count": len(payload["memories"]),
    }


async def _persist_unanswered_flag(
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
        logger.debug("Non-fatal unanswered_questions persist skipped", exc_info=True)


@router.post("/brain/stream", dependencies=[Depends(require_internal_secret)])
async def internal_brain_stream(
    req: InternalBrainRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
    brain: TwinBrain = Depends(get_brain),
    session_factory=Depends(get_session_factory),
):
    clean_handle = req.persona_handle.lower().strip()
    bind_id = bind_cache_key(db)
    cache_key = ("internal_persona", bind_id, clean_handle) if bind_id is not None else None
    persona = None
    if cache_key is not None:
        hit, cached = public_cache.get(cache_key)
        if hit:
            persona = cached

    if persona is None:
        result = await db.execute(
            text(
                """
                SELECT id, handle, display_name, bio, system_prompt, traits, is_public
                FROM personas
                WHERE handle = :handle
                LIMIT 1
                """
            ),
            {"handle": clean_handle},
        )
        persona = result.fetchone()
        if not persona:
            raise HTTPException(status_code=404, detail="Persona not found")
        if cache_key is not None:
            public_cache.set(cache_key, persona, ttl_s=30.0)

    if await shared_redis.is_kill_switch_active(str(persona.id)):
        raise HTTPException(status_code=403, detail="PERSONA_FROZEN")

    session_id = req.session_id or str(uuid.uuid4())
    takeover_lease = await shared_redis.get_json(f"takeover_lease:{session_id}")
    if isinstance(takeover_lease, dict) and takeover_lease.get("owner") == "human":
        raise HTTPException(status_code=409, detail="HUMAN_TAKEOVER_ACTIVE")

    async def _ndjson_generator():
        brain_stream: Any = None
        try:
            # Consume speculative Redis prefetch cache when available (eliminates duplicate RAG/identity lookup).
            identity_block_text = ""
            resolved_summary = sanitize_untrusted_summary(req.rolling_summary)
            prefetched: Any = None
            if not req.as_of:
                try:
                    prefetched = await shared_redis.get_json(_prefetch_cache_key(session_id, req.message))
                except Exception:
                    prefetched = None

            if isinstance(prefetched, dict) and prefetched.get("persona_id") == str(persona.id):
                memories = [
                    _deserialize_memory_hit(m)
                    for m in (prefetched.get("memories") or [])
                    if isinstance(m, dict)
                ]
                rag_ms = 0.0
                identity_block_text = str(prefetched.get("identity_block") or "")
            else:
                from datetime import datetime as _dt

                parsed_as_of = None
                if req.as_of:
                    try:
                        parsed_as_of = _dt.fromisoformat(req.as_of.replace("Z", "+00:00"))
                    except ValueError:
                        parsed_as_of = None
                async with session_factory() as rag_db:
                    try:
                        if parsed_as_of is not None:
                            recalled_as_of = await recall_memories(
                                rag_db,
                                str(persona.id),
                                req.message,
                                limit=4,
                                visitor_id=req.visitor_id,
                                as_of=parsed_as_of,
                            )
                            memories = list(recalled_as_of.get("hits", [])) if isinstance(recalled_as_of, dict) else []
                            rag_ms = 0.0
                        else:
                            memories, rag_ms = await brain.retrieve_memories(
                                rag_db,
                                str(persona.id),
                                req.message,
                                limit=4,
                                visitor_id=req.visitor_id,
                                embed_timeout_s=FAST_VOICE_EMBED_DEADLINE_S,
                            )
                        try:
                            id_block = await load_identity_context_block(
                                rag_db,
                                str(persona.id),
                                include_owner_only=False,
                            )
                            identity_block_text = str(id_block.get("text") or "")
                        except Exception:
                            logger.debug("Non-fatal identity block load skipped in internal stream", exc_info=True)
                        if req.visitor_id:
                            try:
                                sess_state = await load_session_state(
                                    rag_db,
                                    str(persona.id),
                                    req.visitor_id,
                                    session_id,
                                )
                                if sess_state and sess_state.get("rolling_summary"):
                                    resolved_summary = str(sess_state["rolling_summary"])
                            except Exception:
                                logger.debug("Non-fatal internal TurnLedger load skipped", exc_info=True)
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
                tools=req.tools or None,
                tool_results=req.tool_results or None,
                length_mode=req.length_mode,
                privacy_tier=req.privacy_tier,
                rolling_summary=resolved_summary or None,
                identity_block_text=identity_block_text or None,
                visitor_id=req.visitor_id,
            )
            # Disconnect cancellation during a slow brain_stream.__anext__() relies
            # on ASGI cancellation; we also check explicitly at each yield boundary.
            async for event in brain_stream:
                if await request.is_disconnected():
                    break
                if isinstance(event, UnansweredFlagEvent):
                    await _persist_unanswered_flag(
                        session_factory,
                        persona.id,
                        event.question,
                        event.max_rag_score,
                    )
                yield json.dumps(event.to_dict()) + "\n"
        except Exception:
            logger.exception("NDJSON brain stream error for session %s", session_id)
            yield json.dumps({"type": "error", "detail": "Brain stream failed."}) + "\n"
        finally:
            if brain_stream is not None:
                await _maybe_aclose(brain_stream)

    return StreamingResponse(
        _ndjson_generator(),
        media_type="application/x-ndjson",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        },
    )


@router.post("/memories/recall", dependencies=[Depends(require_internal_secret)])
async def internal_recall_memories(
    req: InternalMemoryRecallRequest,
    db: AsyncSession = Depends(get_db),
):
    """Fast live-voice recall endpoint querying public Memory OS v2 + 1-hop graph edges."""
    recalled = await recall_memories(
        db,
        str(req.persona_id),
        req.query.strip(),
        limit=req.limit,
        include_owner_only=False,
        expand_graph=True,
        check_sufficiency=True,
    )
    items = [
        {
            "id": h.id,
            "image_url": h.media_url,
            "caption": h.narrative_text,
            "narrative_text": h.narrative_text,
            "memory_type": h.memory_type,
            "date": h.captured_at,
            "score": h.score,
            "is_pinned": h.is_pinned,
        }
        for h in recalled["hits"]
    ]
    return {
        "memories": items,
        "count": len(items),
        "is_low_confidence": recalled["is_low_confidence"],
    }


@router.post("/logs", dependencies=[Depends(require_internal_secret)])
async def internal_insert_log(
    req: InternalLogRequest,
    db: AsyncSession = Depends(get_db),
):
    result = await db.execute(
        text(
            """
            INSERT INTO conversation_logs (
                persona_id,
                channel,
                session_id,
                sender_type,
                message_text,
                is_audio,
                audio_url
            )
            VALUES (
                :persona_id,
                :channel,
                :session_id,
                :sender_type,
                :message_text,
                :is_audio,
                :audio_url
            )
            RETURNING id
            """
        ),
        {
            "persona_id": req.persona_id,
            "channel": req.channel,
            "session_id": req.session_id,
            "sender_type": req.sender_type,
            "message_text": req.message_text,
            "is_audio": req.is_audio,
            "audio_url": req.audio_url,
        },
    )
    row = result.fetchone()
    await db.commit()
    if req.visitor_id and req.sender_type == "persona":
        try:
            await upsert_session_turn_count(
                db,
                persona_id=str(req.persona_id),
                visitor_id=req.visitor_id.strip()[:64],
                session_id=req.session_id,
                delta_turns=1,
            )
        except Exception:
            await db.rollback()
            logger.debug("Non-fatal voice TurnLedger update skipped", exc_info=True)
    return {"status": "logged", "id": str(row.id) if row is not None else None}


@router.post("/latency", dependencies=[Depends(require_internal_secret)])
async def internal_record_latency(
    req: InternalLatencyRequest,
    db: AsyncSession = Depends(get_db),
):
    result = await db.execute(
        text(
            """
            INSERT INTO latency_samples (
                persona_id,
                tier,
                e2e_ms,
                stt_ms,
                rag_ms,
                llm_ttft_ms,
                tts_ttfb_ms,
                stt_provider
            )
            VALUES (
                :persona_id,
                :tier,
                :e2e_ms,
                :stt_ms,
                :rag_ms,
                :llm_ttft_ms,
                :tts_ttfb_ms,
                :stt_provider
            )
            RETURNING id
            """
        ),
        {
            "persona_id": req.persona_id,
            "tier": req.tier,
            "e2e_ms": req.e2e_ms,
            "stt_ms": req.stt_ms,
            "rag_ms": req.rag_ms,
            "llm_ttft_ms": req.llm_ttft_ms,
            "tts_ttfb_ms": req.tts_ttfb_ms,
            "stt_provider": req.stt_provider,
        },
    )
    row = result.fetchone()
    await db.commit()
    logger.info(
        "latency persona=%s tier=%s stt_provider=%s e2e_ms=%s stt_ms=%s rag_ms=%s llm_ttft_ms=%s tts_ttfb_ms=%s",
        req.persona_id,
        req.tier,
        req.stt_provider,
        req.e2e_ms,
        req.stt_ms,
        req.rag_ms,
        req.llm_ttft_ms,
        req.tts_ttfb_ms,
    )
    public_cache.invalidate_where(
        lambda k: isinstance(k, tuple) and len(k) >= 1 and k[0] == "metrics_public"
    )
    return {"status": "recorded", "id": int(row.id) if row is not None else None}


@public_metrics_router.get("/public")
async def get_public_metrics(db: AsyncSession = Depends(get_db)):
    bind_id = bind_cache_key(db)
    cache_key = ("metrics_public", bind_id) if bind_id is not None else None
    if cache_key is not None:
        hit, cached = public_cache.get(cache_key)
        if hit:
            return cached

    result = await db.execute(
        text(
            """
            SELECT
                COUNT(e2e_ms) AS sample_count,
                percentile_cont(0.5) WITHIN GROUP (ORDER BY e2e_ms) AS p50_ms,
                percentile_cont(0.95) WITHIN GROUP (ORDER BY e2e_ms) AS p95_ms
            FROM latency_samples
            WHERE e2e_ms IS NOT NULL
              AND created_at >= NOW() - INTERVAL '30 days'
            """
        )
    )
    row = result.fetchone()
    sample_count = int(row.sample_count or 0) if row is not None else 0
    if sample_count < MIN_PUBLIC_METRIC_SAMPLES:
        payload = {"sample_count": sample_count, "p50_ms": None, "p95_ms": None}
    else:
        payload = {
            "sample_count": sample_count,
            "p50_ms": round(float(row.p50_ms), 1),
            "p95_ms": round(float(row.p95_ms), 1),
        }
    if cache_key is not None:
        public_cache.set(cache_key, payload, ttl_s=60.0)
    return payload


def _can_view_deployment_spend(user_sub: str) -> bool:
    """Allow deployment-wide Modal spend when ADMIN_USER_IDS / ADMIN_CLERK_USER_IDS is unset or includes user_sub."""
    raw = (
        os.environ.get("ADMIN_USER_IDS", "").strip()
        or os.environ.get("ADMIN_CLERK_USER_IDS", "").strip()
    )
    if not raw:
        return True
    allowed = {entry.strip() for entry in raw.split(",") if entry.strip()}
    return user_sub in allowed


@public_metrics_router.get("/budget")
async def get_budget_metrics(
    user: ClerkUser = Depends(require_clerk_user),
    db: AsyncSession = Depends(get_db),
):
    """Return monthly Modal budget usage and overview counts for the signed-in owner.

    Note: ``usage_ledger`` tracks the shared deployment-wide Modal budget cap (it has
    no ``persona_id`` column). In single-operator deployments (``ADMIN_CLERK_USER_IDS``
    unset), any persona owner sees ``scope="deployment_shared"``. When
    ``ADMIN_CLERK_USER_IDS`` is configured, non-admin creators receive ``None`` for
    spend/cap/pct with ``scope="restricted"`` while still receiving their own counts.
    """
    can_view_spend = _can_view_deployment_spend(user.sub)
    cap_cents = budget.get_budget_cap_cents() if can_view_spend else None
    persona_res = await db.execute(
        text("SELECT id, handle FROM personas WHERE clerk_user_id = :sub LIMIT 1"),
        {"sub": user.sub},
    )
    persona = persona_res.fetchone()

    if persona is None:
        return {
            "provider": "modal",
            "scope": "none",
            "spent_cents": 0.0 if can_view_spend else None,
            "cap_cents": round(float(cap_cents), 2) if cap_cents is not None else None,
            "pct": 0.0 if can_view_spend else None,
            "persona_handle": None,
            "counts": {"conversations": 0, "songs": 0, "memories": 0},
        }

    if can_view_spend and cap_cents is not None:
        spent_cents = await budget.monthly_spend_cents(db, provider="modal")
        spend_payload: dict[str, Any] = {
            "scope": "deployment_shared",
            "spent_cents": round(float(spent_cents), 2),
            "cap_cents": round(float(cap_cents), 2),
            "pct": round((spent_cents / cap_cents) * 100.0, 1) if cap_cents > 0 else 100.0,
        }
    else:
        spend_payload = {
            "scope": "restricted",
            "spent_cents": None,
            "cap_cents": None,
            "pct": None,
        }

    conv_res = await db.execute(
        text(
            "SELECT COUNT(DISTINCT session_id) AS cnt "
            "FROM conversation_logs WHERE persona_id = :persona_id"
        ),
        {"persona_id": persona.id},
    )
    conv_row = conv_res.fetchone()

    song_res = await db.execute(
        text("SELECT COUNT(*) AS cnt FROM songs WHERE persona_id = :persona_id"),
        {"persona_id": persona.id},
    )
    song_row = song_res.fetchone()

    mem_res = await db.execute(
        text(
            "SELECT COUNT(*) AS cnt "
            "FROM persona_memories WHERE persona_id = :persona_id"
        ),
        {"persona_id": persona.id},
    )
    mem_row = mem_res.fetchone()

    return {
        "provider": "modal",
        **spend_payload,
        "persona_handle": persona.handle,
        "counts": {
            "conversations": int(conv_row.cnt or 0) if conv_row is not None else 0,
            "songs": int(song_row.cnt or 0) if song_row is not None else 0,
            "memories": int(mem_row.cnt or 0) if mem_row is not None else 0,
        },
    }
