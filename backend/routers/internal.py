"""Authenticated internal agent API routes and public latency metrics."""

from __future__ import annotations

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

from db.session import get_db
from services.brain import TwinBrain

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/internal", tags=["Internal"])
public_metrics_router = APIRouter(prefix="/api/metrics", tags=["Metrics"])

MIN_PUBLIC_METRIC_SAMPLES = 10


def get_brain() -> TwinBrain:
    return TwinBrain()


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


class InternalLogRequest(BaseModel):
    persona_id: uuid.UUID
    channel: str = "voice"
    session_id: str
    sender_type: Literal["user", "persona", "human_takeover"]
    message_text: str
    is_audio: bool = False
    audio_url: str | None = None


class InternalLatencyRequest(BaseModel):
    persona_id: uuid.UUID
    tier: str | None = None
    e2e_ms: float | None = None
    stt_ms: float | None = None
    llm_ttft_ms: float | None = None
    tts_ttfb_ms: float | None = None


@router.post("/brain/stream", dependencies=[Depends(require_internal_secret)])
async def internal_brain_stream(
    req: InternalBrainRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
    brain: TwinBrain = Depends(get_brain),
):
    result = await db.execute(
        text(
            """
            SELECT id, handle, display_name, bio, system_prompt, traits, is_public
            FROM personas
            WHERE handle = :handle
            LIMIT 1
            """
        ),
        {"handle": req.persona_handle.lower().strip()},
    )
    persona = result.fetchone()
    if not persona:
        raise HTTPException(status_code=404, detail="Persona not found")

    session_id = req.session_id or str(uuid.uuid4())

    async def _ndjson_generator():
        brain_stream = brain.respond(
            db,
            persona,
            req.history,
            req.message,
            req.channel,
            session_id,
        )
        try:
            # Disconnect cancellation during a slow brain_stream.__anext__() relies
            # on ASGI cancellation; we also check explicitly at each yield boundary.
            async for event in brain_stream:
                if await request.is_disconnected():
                    break
                yield json.dumps(event.to_dict()) + "\n"
        except Exception:
            logger.exception("NDJSON brain stream error for session %s", session_id)
            await db.rollback()
            yield json.dumps({"type": "error", "detail": "Brain stream failed."}) + "\n"
        finally:
            await _maybe_aclose(brain_stream)

    return StreamingResponse(
        _ndjson_generator(),
        media_type="application/x-ndjson",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        },
    )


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
                llm_ttft_ms,
                tts_ttfb_ms
            )
            VALUES (
                :persona_id,
                :tier,
                :e2e_ms,
                :stt_ms,
                :llm_ttft_ms,
                :tts_ttfb_ms
            )
            RETURNING id
            """
        ),
        {
            "persona_id": req.persona_id,
            "tier": req.tier,
            "e2e_ms": req.e2e_ms,
            "stt_ms": req.stt_ms,
            "llm_ttft_ms": req.llm_ttft_ms,
            "tts_ttfb_ms": req.tts_ttfb_ms,
        },
    )
    row = result.fetchone()
    await db.commit()
    return {"status": "recorded", "id": int(row.id) if row is not None else None}


@public_metrics_router.get("/public")
async def get_public_metrics(db: AsyncSession = Depends(get_db)):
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
        return {"sample_count": sample_count, "p50_ms": None, "p95_ms": None}
    return {
        "sample_count": sample_count,
        "p50_ms": round(float(row.p50_ms), 1),
        "p95_ms": round(float(row.p95_ms), 1),
    }
