"""Public/owner job status, SSE event relay, and HMAC-verified Modal webhooks."""

from __future__ import annotations

import asyncio
import json
import logging
import math
import os
import uuid
from typing import Any, Literal, TypeVar

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field, ValidationError, field_validator
from sqlalchemy.ext.asyncio import AsyncSession

from db.session import AsyncSessionLocal, get_db
from services import budget
from services.auth import require_clerk_user
from services.jobs import (
    PUBLIC_JOB_ERROR,
    JobManager,
    serialize_job,
    terminal_event_for_job,
    verify_signature,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/jobs", tags=["Jobs"])
internal_router = APIRouter(prefix="/internal/jobs", tags=["Internal Jobs"])

SSE_POLL_INTERVAL_SECONDS = 1.0
PUBLIC_JOB_TYPES = frozenset({"sing"})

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
                    if polled_stage != last_stage:
                        last_stage = polled_stage
                        yield _format_sse(
                            "stage",
                            {"job_id": job_id_str, "stage": polled_stage or "running"},
                        )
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
                    continue

                event_name = msg["event"]
                event_data = msg["data"]
                if event_name == "stage":
                    last_stage = event_data.get("stage")
                elif event_name == "progress":
                    last_stage = event_data.get("stage", last_stage)
                    last_progress = float(event_data.get("progress", last_progress))
                yield _format_sse(event_name, event_data)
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
        if not duplicate and (req.units is not None or req.est_cost_cents is not None):
            await budget.record(
                db,
                req.provider,
                req.units or 0.0,
                req.est_cost_cents or 0.0,
                job_id=job_id,
                commit=False,
            )

        await db.commit()
    except ValueError as exc:
        await db.rollback()
        raise HTTPException(status_code=422, detail="Invalid usage values") from exc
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
        manager.publish_terminal(updated)

    final_job = updated if updated is not None else existing
    return {
        "job_id": str(job_id),
        "status": final_job.get("status"),
        "duplicate": duplicate,
    }
