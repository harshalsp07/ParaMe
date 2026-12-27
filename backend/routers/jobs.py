"""Public/owner job status, SSE event relay, and HMAC-verified Modal webhooks."""

from __future__ import annotations

import asyncio
import json
import logging
import math
import os
import time
import uuid
from typing import Any, Literal, TypeVar

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field, ValidationError, field_validator
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from db.session import AsyncSessionLocal, get_db
from services import budget
from services.auth import ClerkUser, require_clerk_user, require_persona_owner
from services.credits import settle_job_credits
from services.jobs import (
    PUBLIC_JOB_ERROR,
    JobManager,
    serialize_job,
    terminal_event_for_job,
    verify_signature,
)
from services.ttl_cache import public_cache

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/jobs", tags=["Jobs"])
internal_router = APIRouter(prefix="/internal/jobs", tags=["Internal Jobs"])

SSE_POLL_INTERVAL_SECONDS = 1.0
SSE_HEARTBEAT_INTERVAL_SECONDS = 15.0
PUBLIC_JOB_TYPES = frozenset({"sing"})
_SING_PROGRESS_STAGES = frozenset(
    {"composing", "separating", "converting", "mixing", "animating"}
)
_VOICE_MODEL_TIERS = frozenset({"t1_ref", "t2_piper", "rvc", "seed_vc_ref"})
_AVATAR_KINDS = frozenset({"splat", "glb"})
_BUILD_FACE_METRIC_KEYS = (
    "n_splats",
    "bytes",
    "raw_bytes",
    "pruned",
    "build_s",
    "est_cost_cents",
    "preview_size",
)


def _as_dict(value: Any) -> dict[str, Any]:
    if isinstance(value, dict):
        return value
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
            if isinstance(parsed, dict):
                return parsed
        except ValueError:
            return {}
    return {}


def _parse_optional_uuid(value: Any, label: str) -> uuid.UUID | None:
    if value is None or value == "":
        return None
    if isinstance(value, uuid.UUID):
        return value
    try:
        return uuid.UUID(str(value))
    except (ValueError, TypeError):
        logger.warning("Ignoring invalid UUID for %s in job payload", label)
        return None


async def _persist_job_progress(
    db: AsyncSession,
    job: dict[str, Any],
    stage: str,
) -> None:
    job_type = job.get("type")
    persona_id = job.get("persona_id")
    if persona_id is None:
        return
    payload = _as_dict(job.get("payload"))

    if job_type == "build_face":
        avatar_id = _parse_optional_uuid(payload.get("avatar_id"), "avatar_id")
        if avatar_id is not None:
            await db.execute(
                text(
                    """
                    UPDATE avatars
                    SET status = 'building'
                    WHERE id = :avatar_id
                      AND persona_id = :persona_id
                      AND status IN ('queued', 'building')
                    """
                ),
                {"avatar_id": avatar_id, "persona_id": persona_id},
            )
    elif job_type == "sing" and stage in _SING_PROGRESS_STAGES:
        song_id = _parse_optional_uuid(payload.get("song_id"), "song_id")
        if song_id is not None:
            await db.execute(
                text(
                    """
                    UPDATE songs
                    SET status = :stage
                    WHERE id = :song_id
                      AND persona_id = :persona_id
                      AND status NOT IN ('ready', 'failed')
                    """
                ),
                {"song_id": song_id, "persona_id": persona_id, "stage": stage},
            )


async def _persist_job_completion(
    db: AsyncSession,
    job: dict[str, Any],
    *,
    status: Literal["completed", "failed"],
    result: dict[str, Any] | None,
) -> None:
    job_type = job.get("type")
    persona_id = job.get("persona_id")
    if persona_id is None:
        return
    payload = _as_dict(job.get("payload"))
    res = result if isinstance(result, dict) else {}

    if job_type == "build_face":
        avatar_id = _parse_optional_uuid(payload.get("avatar_id"), "avatar_id")
        if avatar_id is None:
            return
        if status == "failed":
            await db.execute(
                text(
                    """
                    UPDATE avatars
                    SET status = 'failed'
                    WHERE id = :avatar_id
                      AND persona_id = :persona_id
                      AND status NOT IN ('ready', 'failed')
                    """
                ),
                {"avatar_id": avatar_id, "persona_id": persona_id},
            )
            return

        kind = res.get("kind") or "splat"
        if kind not in _AVATAR_KINDS:
            raise ValueError(f"Unsupported avatar kind: {kind!r}")
        raw_metrics = res.get("metrics")
        if isinstance(raw_metrics, dict):
            metrics = raw_metrics
        else:
            metrics = {k: res[k] for k in _BUILD_FACE_METRIC_KEYS if k in res}
        await db.execute(
            text(
                """
                UPDATE avatars
                SET status = 'ready',
                    kind = :kind,
                    r2_key = COALESCE(:r2_key, r2_key),
                    iris_key = :iris_key,
                    preview_key = :preview_key,
                    metrics = CAST(:metrics AS jsonb)
                WHERE id = :avatar_id
                  AND persona_id = :persona_id
                """
            ),
            {
                "avatar_id": avatar_id,
                "persona_id": persona_id,
                "kind": kind,
                "r2_key": res.get("r2_key"),
                "iris_key": res.get("iris_key"),
                "preview_key": res.get("preview_key"),
                "metrics": json.dumps(metrics),
            },
        )
    elif job_type == "sing":
        song_id = _parse_optional_uuid(payload.get("song_id"), "song_id")
        if song_id is None:
            return
        if status == "failed":
            await db.execute(
                text(
                    """
                    UPDATE songs
                    SET status = 'failed'
                    WHERE id = :song_id
                      AND persona_id = :persona_id
                      AND status NOT IN ('ready', 'failed')
                    """
                ),
                {"song_id": song_id, "persona_id": persona_id},
            )
            return

        lyric_timings = res.get("lyric_timings")
        if not isinstance(lyric_timings, list):
            lyric_timings = []
        raw_duration = res.get("duration_s")
        duration_s: float | None = None
        if (
            raw_duration is not None
            and not isinstance(raw_duration, bool)
            and isinstance(raw_duration, (int, float))
            and math.isfinite(float(raw_duration))
        ):
            duration_s = float(raw_duration)
        await db.execute(
            text(
                """
                UPDATE songs
                SET status = 'ready',
                    mix_key = :mix_key,
                    vocals_key = :vocals_key,
                    expressions_key = :expressions_key,
                    lyric_timings = CAST(:lyric_timings AS jsonb),
                    duration_s = COALESCE(:duration_s, duration_s),
                    provider = COALESCE(provider, 'modal_acestep')
                WHERE id = :song_id
                  AND persona_id = :persona_id
                """
            ),
            {
                "song_id": song_id,
                "persona_id": persona_id,
                "mix_key": res.get("mix_key"),
                "vocals_key": res.get("vocals_key"),
                "expressions_key": res.get("expressions_key"),
                "lyric_timings": json.dumps(lyric_timings),
                "duration_s": duration_s,
            },
        )
    elif job_type == "train_voice" and status == "completed":
        raw_models = res.get("voice_models") or []
        if not isinstance(raw_models, list):
            raise ValueError("voice_models must be a list")
        default_version = res.get("version", payload.get("version"))
        for item in raw_models:
            if not isinstance(item, dict):
                raise ValueError("voice_models entry must be an object")
            tier = item.get("tier")
            if tier not in _VOICE_MODEL_TIERS:
                raise ValueError(f"Unsupported voice model tier: {tier!r}")
            provider = item.get("provider")
            r2_key = item.get("r2_key")
            version = item.get("version", default_version)
            if not isinstance(provider, str) or not provider.strip():
                raise ValueError("voice model provider must be a non-empty string")
            if not isinstance(r2_key, str) or not r2_key.strip():
                raise ValueError("voice model r2_key must be a non-empty string")
            if isinstance(version, bool) or not isinstance(version, int) or version < 1:
                raise ValueError("voice model version must be a positive integer")
            metrics = item.get("metrics") if isinstance(item.get("metrics"), dict) else {}
            await db.execute(
                text(
                    """
                    INSERT INTO voice_models (
                        id, persona_id, tier, provider, version, r2_key,
                        transcript, ref_id, status, metrics
                    )
                    VALUES (
                        :id, :persona_id, :tier, :provider, :version, :r2_key,
                        :transcript, :ref_id, :status, CAST(:metrics AS jsonb)
                    )
                    """
                ),
                {
                    "id": uuid.uuid4(),
                    "persona_id": persona_id,
                    "tier": tier,
                    "provider": provider.strip(),
                    "version": version,
                    "r2_key": r2_key.strip(),
                    "transcript": item.get("transcript"),
                    "ref_id": item.get("ref_id"),
                    "status": item.get("status") or "ready",
                    "metrics": json.dumps(metrics),
                },
            )

        consent_key = res.get("consent_embedding_key")
        if (
            isinstance(consent_key, str)
            and consent_key.strip()
            and res.get("consent_verified", True) is not False
        ):
            await db.execute(
                text(
                    """
                    UPDATE personas
                    SET consent_verified_at = NOW(),
                        consent_embedding_key = :consent_embedding_key
                    WHERE id = :persona_id
                    """
                ),
                {
                    "persona_id": persona_id,
                    "consent_embedding_key": consent_key.strip(),
                },
            )

_default_manager = JobManager()
_ModelT = TypeVar("_ModelT", bound=BaseModel)


def get_job_manager() -> JobManager:
    return _default_manager


def get_session_factory():
    return AsyncSessionLocal


def _format_sse(event: str, data: dict[str, Any]) -> str:
    return f"event: {event}\ndata: {json.dumps(data)}\n\n"


async def _authorize_job_access(
    job: dict[str, Any],
    authorization: str | None,
) -> None:
    if job.get("type") in PUBLIC_JOB_TYPES:
        return
    user = await require_clerk_user(authorization=authorization)
    if not job.get("clerk_user_id") or job["clerk_user_id"] != user.sub:
        raise HTTPException(status_code=403, detail="Not authorized to access this job")


async def _verify_webhook_and_parse(
    request: Request,
    model_cls: type[_ModelT],
) -> _ModelT:
    secret = os.environ.get("MODAL_WEBHOOK_SECRET", "").strip()
    if not secret:
        raise HTTPException(
            status_code=503,
            detail="MODAL_WEBHOOK_SECRET not configured",
        )
    raw_body = await request.body()
    signature = request.headers.get("X-ParaMe-Signature")
    if not verify_signature(secret, raw_body, signature):
        raise HTTPException(status_code=401, detail="Invalid webhook signature")

    try:
        return model_cls.model_validate_json(raw_body)
    except ValidationError as exc:
        raise HTTPException(status_code=422, detail="Invalid webhook payload") from exc


class JobProgressRequest(BaseModel):
    stage: str = Field(..., min_length=1)
    progress: float = Field(..., ge=0.0, le=1.0)
    partial: dict[str, Any] | None = None

    @field_validator("progress")
    @classmethod
    def _validate_finite_progress(cls, value: float) -> float:
        if not math.isfinite(value):
            raise ValueError("progress must be finite")
        return value


class JobCompleteRequest(BaseModel):
    status: Literal["completed", "failed"] = "completed"
    result: dict[str, Any] | None = None
    error: str | None = None
    provider: str = "modal"
    units: float | None = Field(default=None, ge=0.0)
    est_cost_cents: float | None = Field(default=None, ge=0.0)

    @field_validator("units", "est_cost_cents")
    @classmethod
    def _validate_finite_optional(cls, value: float | None) -> float | None:
        if value is not None and not math.isfinite(value):
            raise ValueError("value must be finite")
        return value


@router.get("/active")
async def list_active_jobs(
    handle: str = Query(..., min_length=1, max_length=50),
    user: ClerkUser = Depends(require_clerk_user),
    db: AsyncSession = Depends(get_db),
):
    """Return in-flight (queued or running) jobs for a persona owned by the caller."""
    persona = await require_persona_owner(db, handle.strip().lower(), user)
    result = await db.execute(
        text(
            """
            SELECT id, persona_id, type, status, progress, stage,
                   result, error, created_at, updated_at
            FROM jobs
            WHERE persona_id = :persona_id
              AND status IN ('queued', 'running')
            ORDER BY created_at DESC
            LIMIT 20
            """
        ),
        {"persona_id": persona.id},
    )
    rows = result.fetchall()
    jobs_out: list[dict[str, Any]] = []
    for row in rows:
        mapping = getattr(row, "_mapping", None)
        jobs_out.append(serialize_job(dict(mapping) if mapping is not None else dict(vars(row))))
    return {"jobs": jobs_out}


@router.get("/{job_id}")
async def get_job_status(
    job_id: uuid.UUID,
    authorization: str | None = Header(default=None),
    db: AsyncSession = Depends(get_db),
    manager: JobManager = Depends(get_job_manager),
):
    job = await manager.get(db, job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found")
    await _authorize_job_access(job, authorization)
    return serialize_job(job)


@router.get("/{job_id}/events")
async def stream_job_events(
    job_id: uuid.UUID,
    request: Request,
    authorization: str | None = Header(default=None),
    db: AsyncSession = Depends(get_db),
    manager: JobManager = Depends(get_job_manager),
    session_factory=Depends(get_session_factory),
):
    job = await manager.get(db, job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found")
    await _authorize_job_access(job, authorization)

    job_id_str = str(job_id)
    initial_terminal = terminal_event_for_job(job)

    async def _terminal_stream(event_name: str, event_data: dict[str, Any]):
        yield _format_sse(event_name, event_data)

    if initial_terminal is not None:
        return StreamingResponse(
            _terminal_stream(*initial_terminal),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "X-Accel-Buffering": "no",
            },
        )

    async def _read_job() -> dict[str, Any] | None:
        async with session_factory() as poll_db:
            return await manager.get(poll_db, job_id)

    async def _event_stream():
        queue = manager.hub.subscribe(job_id_str)
        last_stage = job.get("stage")
        last_progress = float(job.get("progress") or 0.0)
        try:
            # Close race window between initial SELECT and hub subscription using a
            # fresh short-lived session (FastAPI closes Depends(get_db) before streaming).
            latest = await _read_job()
            if latest is None:
                return
            terminal = terminal_event_for_job(latest)
            if terminal is not None:
                yield _format_sse(*terminal)
                return

            last_stage = latest.get("stage")
            last_progress = float(latest.get("progress") or 0.0)
            yield _format_sse(
                "progress",
                {
                    "job_id": job_id_str,
                    "status": latest.get("status") or "queued",
                    "stage": last_stage or "queued",
                    "progress": last_progress,
                    "result": latest.get("result"),
                },
            )
            last_emit_monotonic = time.monotonic()

            while True:
                if await request.is_disconnected():
                    break
                try:
                    msg = await asyncio.wait_for(
                        queue.get(),
                        timeout=SSE_POLL_INTERVAL_SECONDS,
                    )
                except asyncio.TimeoutError:
                    if await request.is_disconnected():
                        break
                    polled = await _read_job()
                    if polled is None:
                        break
                    terminal = terminal_event_for_job(polled)
                    if terminal is not None:
                        yield _format_sse(*terminal)
                        break
                    polled_stage = polled.get("stage")
                    polled_progress = float(polled.get("progress") or 0.0)
                    emitted = False
                    if polled_stage != last_stage:
                        last_stage = polled_stage
                        yield _format_sse(
                            "stage",
                            {"job_id": job_id_str, "stage": polled_stage or "running"},
                        )
                        emitted = True
                    if polled_progress != last_progress:
                        last_progress = polled_progress
                        yield _format_sse(
                            "progress",
                            {
                                "job_id": job_id_str,
                                "status": polled.get("status") or "running",
                                "stage": polled_stage or "running",
                                "progress": polled_progress,
                                "result": polled.get("result"),
                            },
                        )
                        emitted = True
                    if emitted:
                        last_emit_monotonic = time.monotonic()
                    elif (time.monotonic() - last_emit_monotonic) >= SSE_HEARTBEAT_INTERVAL_SECONDS:
                        yield ": keepalive\n\n"
                        last_emit_monotonic = time.monotonic()
                    continue

                event_name = msg["event"]
                event_data = msg["data"]
                if event_name == "stage":
                    last_stage = event_data.get("stage")
                elif event_name == "progress":
                    last_stage = event_data.get("stage", last_stage)
                    last_progress = float(event_data.get("progress", last_progress))
                yield _format_sse(event_name, event_data)
                last_emit_monotonic = time.monotonic()
                if event_name in ("done", "error"):
                    break
        finally:
            manager.hub.unsubscribe(job_id_str, queue)

    return StreamingResponse(
        _event_stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        },
    )


@internal_router.post("/{job_id}/progress")
async def internal_job_progress(
    job_id: uuid.UUID,
    request: Request,
    db: AsyncSession = Depends(get_db),
    manager: JobManager = Depends(get_job_manager),
):
    req = await _verify_webhook_and_parse(request, JobProgressRequest)
    existing = await manager.get(db, job_id)
    if existing is None:
        raise HTTPException(status_code=404, detail="Job not found")

    try:
        updated = await manager.update_progress(
            db,
            job_id,
            req.stage,
            req.progress,
            partial=req.partial,
            commit=False,
            publish=False,
        )
        if updated is None:
            return {
                "job_id": str(job_id),
                "status": existing.get("status"),
                "ignored": True,
            }
        await _persist_job_progress(db, updated, req.stage)
        await db.commit()
    except HTTPException:
        raise
    except Exception as exc:
        await db.rollback()
        logger.exception("Failed to update job progress for job_id=%s", job_id)
        raise HTTPException(
            status_code=500,
            detail="Failed to update job progress.",
        ) from exc

    manager.publish_progress(updated)
    return {
        "job_id": str(job_id),
        "status": updated["status"],
        "stage": updated["stage"],
        "progress": float(updated["progress"]),
    }


@internal_router.post("/{job_id}/complete")
async def internal_job_complete(
    job_id: uuid.UUID,
    request: Request,
    db: AsyncSession = Depends(get_db),
    manager: JobManager = Depends(get_job_manager),
):
    req = await _verify_webhook_and_parse(request, JobCompleteRequest)
    existing = await manager.get(db, job_id)
    if existing is None:
        raise HTTPException(status_code=404, detail="Job not found")

    already_terminal = existing.get("status") in ("completed", "failed")
    if req.status == "failed" and not already_terminal:
        logger.error(
            "Modal job failed: job_id=%s error=%s",
            job_id,
            req.error or "unknown error",
        )

    try:
        if req.status == "failed":
            updated = await manager.fail(
                db,
                job_id,
                req.error or PUBLIC_JOB_ERROR,
                commit=False,
                publish=False,
            )
        else:
            updated = await manager.complete(
                db,
                job_id,
                req.result,
                commit=False,
                publish=False,
            )

        duplicate = updated is None
        if not duplicate:
            await _persist_job_completion(
                db,
                updated,
                status=req.status,
                result=req.result,
            )
            if req.units is not None or req.est_cost_cents is not None:
                await budget.record(
                    db,
                    req.provider,
                    req.units or 0.0,
                    req.est_cost_cents or 0.0,
                    job_id=job_id,
                    commit=False,
                )
            job_payload = _as_dict(updated.get("payload"))
            reserved_credits = int(job_payload.get("reserved_credits") or 0)
            payload_tenant_id = job_payload.get("tenant_id")
            credit_ref_id = str(
                job_payload.get("credit_ref_id")
                or job_payload.get("avatar_id")
                or job_id
            )
            if reserved_credits > 0 and payload_tenant_id:
                await settle_job_credits(
                    db,
                    tenant_id=str(payload_tenant_id),
                    job_id=credit_ref_id,
                    status=req.status,
                    reserved_credits=reserved_credits,
                )

        await db.commit()
    except ValueError as exc:
        await db.rollback()
        raise HTTPException(status_code=422, detail="Invalid webhook completion values") from exc
    except HTTPException:
        raise
    except Exception as exc:
        await db.rollback()
        logger.exception("Failed to finalize job_id=%s", job_id)
        raise HTTPException(
            status_code=500,
            detail="Failed to finalize job.",
        ) from exc

    if updated is not None:
        if req.status == "completed":
            job_type = updated.get("type")
            payload_meta = _as_dict(updated.get("payload"))
            raw_handle = payload_meta.get("handle")
            clean_handle = raw_handle.strip().lower() if isinstance(raw_handle, str) and raw_handle.strip() else None
            if job_type == "sing":
                public_cache.invalidate_where(
                    lambda k: isinstance(k, tuple) and len(k) >= 1 and k[0] == "songs_public"
                )
            elif job_type == "build_face":
                public_cache.invalidate_where(
                    lambda k: isinstance(k, tuple)
                    and len(k) >= 3
                    and k[0] == "avatar_public"
                    and (clean_handle is None or k[2] == clean_handle)
                )
        manager.publish_terminal(updated)

    final_job = updated if updated is not None else existing
    return {
        "job_id": str(job_id),
        "status": final_job.get("status"),
        "duplicate": duplicate,
    }
