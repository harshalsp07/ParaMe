"""Async job manager, HMAC webhook signing, and in-process SSE fan-out hub."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import inspect
import json
import logging
import math
import uuid
from typing import Any, Awaitable, Callable

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

logger = logging.getLogger(__name__)

PUBLIC_JOB_ERROR = "Job failed."
MAX_SUBSCRIBER_QUEUE_SIZE = 64

SAFE_JOB_ERROR_HINTS: dict[str, str] = {
    "photo_not_found": "Uploaded portrait was not found in storage. Please re-upload and retry.",
    "invalid_photo": "Photo could not be validated as a clear frontal face. Use a bright, sharp portrait.",
    "invalid_preview": "Preview render failed validation on the GPU worker. Please retry with another portrait.",
    "invalid_iris_occlusion": "Eye occlusion metadata could not be validated. Please retry.",
    "head_zip_over_budget": "Generated 3D head exceeded the 6 MB browser budget after pruning. Try a cleaner background.",
    "fbx_sdk_missing": "3D rig exporter is misconfigured on GPU worker. Contact operator to redeploy pure-Blender build_face.",
    "build_face_failed": "3D Gaussian reconstruction failed on the GPU worker. Retry with a front-lit neutral photo.",
    "consent_mismatch": "Spoken consent voice did not match the speech recordings (similarity < 0.65).",
    "dispatch_failed": "GPU worker dispatch failed. Please retry in a moment.",
    "sing_failed": "Song generation failed on the GPU worker. Please try again.",
    "sing_compose_failed": "Song composition failed on the GPU worker. Please try a simpler prompt.",
    "sing_separate_failed": "Stem separation failed on the GPU worker. Please retry.",
    "sing_convert_failed": "Vocal timbre conversion failed on the GPU worker. Please retry.",
    "converter_model_missing": "No trained singing voice model found for this persona yet.",
    "sing_mix_failed": "Audio mixing failed on the GPU worker. Please retry.",
    "sing_animate_failed": "Lip-sync animation failed on the GPU worker. Please retry.",
    "sing_align_failed": "Lyric alignment failed on the GPU worker. Please retry.",
    "sing_upload_failed": "Song output upload to storage failed. Please retry.",
    "train_voice_failed": "Voice model training failed on the GPU worker. Review your takes and retry.",
    "unsupported_build_mode": "Requested cloud avatar build mode is not yet enabled on Modal.",
}

_ERROR_PATTERNS: tuple[tuple[str, str], ...] = (
    ("photo_not_found", "photo_not_found"),
    ("missing photo", "photo_not_found"),
    ("head_zip_over_budget", "head_zip_over_budget"),
    ("invalid_preview", "invalid_preview"),
    ("invalid_iris_occlusion", "invalid_iris_occlusion"),
    ("invalid_photo", "invalid_photo"),
    ("no frontal face", "invalid_photo"),
    ("no module named 'fbx'", "fbx_sdk_missing"),
    ("fbx_sdk_wheel_url", "fbx_sdk_missing"),
    ("fbx sdk", "fbx_sdk_missing"),
    ("fbx_sdk_missing", "fbx_sdk_missing"),
    ("unsupported build mode", "unsupported_build_mode"),
    ("consent_mismatch", "consent_mismatch"),
    ("modal spawn failed", "dispatch_failed"),
    ("modal function reference", "dispatch_failed"),
    ("modal sdk is not installed", "dispatch_failed"),
    ("failed to dispatch modal job", "dispatch_failed"),
    ("dispatch_failed", "dispatch_failed"),
    ("build_face_failed", "build_face_failed"),
    ("sing_compose_failed", "sing_compose_failed"),
    ("sing_separate_failed", "sing_separate_failed"),
    ("sing_convert_failed", "sing_convert_failed"),
    ("converter_model_missing", "converter_model_missing"),
    ("sing_mix_failed", "sing_mix_failed"),
    ("sing_animate_failed", "sing_animate_failed"),
    ("sing_align_failed", "sing_align_failed"),
    ("sing_upload_failed", "sing_upload_failed"),
    ("train_voice_failed", "train_voice_failed"),
    ("sing_failed", "sing_failed"),
)


def classify_safe_job_error(raw_error: str | None) -> tuple[str | None, str | None]:
    """Map raw job error text onto an allowlisted `(error_code, error_hint)` pair.

    Never echoes raw exception text, stack traces, secrets, or filesystem paths.
    """
    if not isinstance(raw_error, str):
        return (None, None)
    clean = raw_error.strip().lower()
    if not clean:
        return (None, None)
    if clean in SAFE_JOB_ERROR_HINTS:
        return (clean, SAFE_JOB_ERROR_HINTS[clean])
    for needle, code in _ERROR_PATTERNS:
        if needle in clean:
            return (code, SAFE_JOB_ERROR_HINTS[code])
    return (None, None)


ModalSpawnFn = Callable[[str | None, str, dict[str, Any]], Awaitable[str]]


class JobDispatchError(RuntimeError):
    """Raised when dispatching an async job to Modal fails."""


def sign_payload(secret: str, body: bytes) -> str:
    """Compute hex HMAC-SHA256 signature for a webhook request body."""
    return hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()


def verify_signature(secret: str, body: bytes, header_sig: str | None) -> bool:
    """Verify X-ParaMe-Signature accepting raw hex or 'sha256=<hex>' format."""
    if not secret or not header_sig:
        return False
    candidate = header_sig.strip()
    if candidate[:7].lower() == "sha256=":
        candidate = candidate[7:].strip()
    if not candidate:
        return False
    expected = sign_payload(secret, body)
    return hmac.compare_digest(
        candidate.lower().encode("utf-8"),
        expected.encode("utf-8"),
    )


def _parse_uuid(value: str | uuid.UUID) -> uuid.UUID:
    return value if isinstance(value, uuid.UUID) else uuid.UUID(str(value))


def _row_to_job_dict(row: Any) -> dict[str, Any]:
    mapping = getattr(row, "_mapping", None)
    if mapping is not None:
        return dict(mapping)
    return dict(vars(row))


def serialize_job(job: dict[str, Any]) -> dict[str, Any]:
    """Serialize a job record for public/owner API responses with redacted errors."""
    created_at = job.get("created_at")
    updated_at = job.get("updated_at")
    has_error = job.get("status") == "failed" or bool(job.get("error"))
    error_code, error_hint = classify_safe_job_error(job.get("error")) if has_error else (None, None)
    return {
        "id": str(job["id"]),
        "persona_id": str(job["persona_id"]) if job.get("persona_id") is not None else None,
        "type": job.get("type"),
        "status": job.get("status"),
        "progress": float(job.get("progress") or 0.0),
        "stage": job.get("stage"),
        "result": job.get("result"),
        "error": PUBLIC_JOB_ERROR if has_error else None,
        "error_code": error_code,
        "error_hint": error_hint,
        "created_at": created_at.isoformat() if hasattr(created_at, "isoformat") else created_at,
        "updated_at": updated_at.isoformat() if hasattr(updated_at, "isoformat") else updated_at,
    }


def terminal_event_for_job(job: dict[str, Any]) -> tuple[str, dict[str, Any]] | None:
    """Return ('done' | 'error', payload) when a job is in a terminal state."""
    status = job.get("status")
    job_id = str(job["id"])
    if status == "completed":
        return (
            "done",
            {
                "job_id": job_id,
                "status": "completed",
                "stage": job.get("stage") or "completed",
                "progress": 1.0,
                "result": job.get("result"),
            },
        )
    if status == "failed":
        error_code, error_hint = classify_safe_job_error(job.get("error"))
        return (
            "error",
            {
                "job_id": job_id,
                "status": "failed",
                "stage": job.get("stage") or "failed",
                "progress": float(job.get("progress") or 0.0),
                "error": PUBLIC_JOB_ERROR,
                "error_code": error_code,
                "error_hint": error_hint,
            },
        )
    return None


class JobEventHub:
    """In-process asyncio.Queue fan-out hub for live job SSE streams."""

    def __init__(self, max_queue_size: int = MAX_SUBSCRIBER_QUEUE_SIZE) -> None:
        self._max_queue_size = max_queue_size
        self._subscribers: dict[str, set[asyncio.Queue[dict[str, Any]]]] = {}

    def subscribe(self, job_id: str) -> asyncio.Queue[dict[str, Any]]:
        queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=self._max_queue_size)
        self._subscribers.setdefault(job_id, set()).add(queue)
        return queue

    def unsubscribe(self, job_id: str, queue: asyncio.Queue[dict[str, Any]]) -> None:
        subscribers = self._subscribers.get(job_id)
        if not subscribers:
            return
        subscribers.discard(queue)
        if not subscribers:
            del self._subscribers[job_id]

    def publish(self, job_id: str, event: str, data: dict[str, Any]) -> None:
        subscribers = self._subscribers.get(job_id)
        if not subscribers:
            return
        message = {"event": event, "data": data}
        for queue in list(subscribers):
            try:
                queue.put_nowait(message)
            except asyncio.QueueFull:
                try:
                    queue.get_nowait()
                except asyncio.QueueEmpty:
                    pass
                try:
                    queue.put_nowait(message)
                except asyncio.QueueFull:
                    pass


_MODAL_UNPACKED_KWARG_KEYS: dict[str, tuple[str, ...]] = {
    "build_face": (
        "handle",
        "photo_key",
        "version",
        "webhook_base_url",
        "mode",
        "bundle_key",
        "look_name",
    ),
    "sing": (
        "song_id",
        "handle",
        "lyrics",
        "style_tags",
        "duration_s",
        "rvc_key",
        "seed_vc_ref_key",
        "target_median_f0_hz",
        "webhook_base_url",
    ),
    "build_face_relight": (
        "handle",
        "photo_key",
        "version",
        "bundle_key",
        "webhook_base_url",
    ),
    "build_full_body": (
        "handle",
        "photo_key",
        "version",
        "pose_bundle_key",
        "webhook_base_url",
    ),
    "generate_3d_asset": (
        "handle",
        "asset_id",
        "kind",
        "prompt",
        "source_photo_key",
        "webhook_base_url",
    ),
    "generate_3d_room": (
        "handle",
        "room_id",
        "photo_key",
        "mode",
        "webhook_base_url",
    ),
}


_STUBBED_MODAL_FNS = frozenset(
    {
        "build_face_relight",
        "build_full_body",
        "generate_3d_asset",
        "generate_3d_room",
    }
)


def _build_modal_spawn_kwargs(
    fn_name: str,
    job_id: str,
    payload: dict[str, Any],
) -> dict[str, Any]:
    """Map job payload to Modal entrypoint kwargs without leaking extra metadata."""
    if fn_name in _STUBBED_MODAL_FNS:
        raise JobDispatchError(
            f"Modal function '{fn_name}' is stubbed and disabled until the worker is implemented."
        )
    allowed_keys = _MODAL_UNPACKED_KWARG_KEYS.get(fn_name)
    if allowed_keys is None:
        return {"job_id": job_id, "payload": payload}
    kwargs: dict[str, Any] = {"job_id": job_id}
    for key in allowed_keys:
        if key in payload:
            kwargs[key] = payload[key]
    return kwargs


async def _default_modal_spawn(
    modal_fn_ref: str | None,
    job_id: str,
    payload: dict[str, Any],
) -> str:
    if not modal_fn_ref or ":" not in modal_fn_ref:
        raise JobDispatchError("Modal function reference is not configured")
    app_name, fn_name = modal_fn_ref.split(":", 1)
    app_name = app_name.strip()
    fn_name = fn_name.strip()
    if not app_name or not fn_name:
        raise JobDispatchError("Modal function reference is invalid")
    if fn_name in _STUBBED_MODAL_FNS:
        raise JobDispatchError(
            f"Modal function '{fn_name}' is stubbed and disabled until the worker is implemented."
        )

    try:
        import modal  # type: ignore[import-not-found]
    except ImportError as exc:
        raise JobDispatchError("Modal SDK is not installed") from exc

    try:
        fn = modal.Function.from_name(app_name, fn_name)
        spawn_attr = fn.spawn
        aio_spawn = getattr(spawn_attr, "aio", None)
        spawn_kwargs = _build_modal_spawn_kwargs(fn_name, job_id, payload)
        if callable(aio_spawn):
            call = await aio_spawn(**spawn_kwargs)
        elif inspect.iscoroutinefunction(spawn_attr):
            call = await spawn_attr(**spawn_kwargs)
        else:
            call = await asyncio.to_thread(spawn_attr, **spawn_kwargs)
            if inspect.isawaitable(call):
                call = await call
        return str(getattr(call, "object_id", call))
    except JobDispatchError:
        raise
    except Exception as exc:
        logger.exception("Modal spawn failed for ref=%s job_id=%s", modal_fn_ref, job_id)
        raise JobDispatchError("Failed to dispatch Modal job") from exc


default_hub = JobEventHub()


class JobManager:
    """Persists async job lifecycle state and fans out live SSE events."""

    def __init__(
        self,
        hub: JobEventHub | None = None,
        modal_spawn_fn: ModalSpawnFn | None = None,
    ) -> None:
        self.hub = hub if hub is not None else default_hub
        self._modal_spawn_fn = modal_spawn_fn if modal_spawn_fn is not None else _default_modal_spawn

    async def get(self, db: AsyncSession, job_id: str | uuid.UUID) -> dict[str, Any] | None:
        parsed_id = _parse_uuid(job_id)
        result = await db.execute(
            text(
                """
                SELECT j.id, j.persona_id, j.type, j.status, j.progress, j.stage,
                       j.payload, j.result, j.error, j.modal_call_id,
                       j.created_at, j.updated_at, p.clerk_user_id
                FROM jobs j
                LEFT JOIN personas p ON p.id = j.persona_id
                WHERE j.id = :job_id
                LIMIT 1
                """
            ),
            {"job_id": parsed_id},
        )
        row = result.fetchone()
        return _row_to_job_dict(row) if row is not None else None

    async def spawn(
        self,
        db: AsyncSession,
        persona_id: str | uuid.UUID,
        job_type: str,
        payload: dict[str, Any] | None,
        modal_fn_ref: str | None,
    ) -> str:
        job_uuid = uuid.uuid4()
        persona_uuid = _parse_uuid(persona_id)
        job_payload = dict(payload or {})

        await db.execute(
            text(
                """
                INSERT INTO jobs (id, persona_id, type, status, progress, stage, payload)
                VALUES (:id, :persona_id, :type, :status, :progress, :stage, CAST(:payload AS jsonb))
                RETURNING id
                """
            ),
            {
                "id": job_uuid,
                "persona_id": persona_uuid,
                "type": job_type,
                "status": "queued",
                "progress": 0.0,
                "stage": "queued",
                "payload": json.dumps(job_payload),
            },
        )
        await db.commit()

        try:
            modal_call_id = await self._modal_spawn_fn(modal_fn_ref, str(job_uuid), job_payload)
        except Exception as exc:
            logger.exception("Failed to spawn job %s (%s)", job_uuid, job_type)
            await self.fail(db, job_uuid, str(exc))
            if isinstance(exc, JobDispatchError):
                raise
            raise JobDispatchError("Failed to dispatch Modal job") from exc

        await db.execute(
            text(
                """
                UPDATE jobs
                SET modal_call_id = :modal_call_id,
                    updated_at = NOW()
                WHERE id = :job_id
                RETURNING id
                """
            ),
            {
                "job_id": job_uuid,
                "modal_call_id": modal_call_id,
            },
        )
        await db.commit()
        return str(job_uuid)

    def publish_progress(self, job: dict[str, Any]) -> None:
        job_id = str(job["id"])
        stage = job.get("stage") or "running"
        progress = float(job.get("progress") or 0.0)
        self.hub.publish(job_id, "stage", {"job_id": job_id, "stage": stage})
        self.hub.publish(
            job_id,
            "progress",
            {
                "job_id": job_id,
                "status": "running",
                "stage": stage,
                "progress": progress,
                "result": job.get("result"),
            },
        )

    def publish_terminal(self, job: dict[str, Any]) -> None:
        terminal = terminal_event_for_job(job)
        if terminal is None:
            return
        event_name, event_data = terminal
        self.hub.publish(str(job["id"]), event_name, event_data)

    async def update_progress(
        self,
        db: AsyncSession,
        job_id: str | uuid.UUID,
        stage: str,
        progress: float,
        partial: dict[str, Any] | None = None,
        *,
        commit: bool = True,
        publish: bool = True,
    ) -> dict[str, Any] | None:
        if isinstance(progress, bool) or not math.isfinite(float(progress)):
            raise ValueError("progress must be a finite number")
        clamped = max(0.0, min(1.0, float(progress)))
        parsed_id = _parse_uuid(job_id)

        if partial is not None:
            result = await db.execute(
                text(
                    """
                    UPDATE jobs
                    SET status = 'running',
                        stage = :stage,
                        progress = :progress,
                        result = COALESCE(result, '{}'::jsonb) || CAST(:partial AS jsonb),
                        updated_at = NOW()
                    WHERE id = :job_id
                      AND status NOT IN ('completed', 'failed')
                    RETURNING id, persona_id, type, status, progress, stage,
                              payload, result, error, modal_call_id, created_at, updated_at
                    """
                ),
                {
                    "job_id": parsed_id,
                    "stage": stage,
                    "progress": clamped,
                    "partial": json.dumps(partial),
                },
            )
        else:
            result = await db.execute(
                text(
                    """
                    UPDATE jobs
                    SET status = 'running',
                        stage = :stage,
                        progress = :progress,
                        updated_at = NOW()
                    WHERE id = :job_id
                      AND status NOT IN ('completed', 'failed')
                    RETURNING id, persona_id, type, status, progress, stage,
                              payload, result, error, modal_call_id, created_at, updated_at
                    """
                ),
                {
                    "job_id": parsed_id,
                    "stage": stage,
                    "progress": clamped,
                },
            )

        row = result.fetchone()
        if row is None:
            return None
        if commit:
            await db.commit()
        job = _row_to_job_dict(row)
        if publish:
            self.publish_progress(job)
        return job

    async def complete(
        self,
        db: AsyncSession,
        job_id: str | uuid.UUID,
        result: dict[str, Any] | None = None,
        *,
        commit: bool = True,
        publish: bool = True,
    ) -> dict[str, Any] | None:
        parsed_id = _parse_uuid(job_id)
        db_result = await db.execute(
            text(
                """
                UPDATE jobs
                SET status = 'completed',
                    progress = 1.0,
                    stage = 'completed',
                    result = CAST(:result AS jsonb),
                    error = NULL,
                    updated_at = NOW()
                WHERE id = :job_id
                  AND status NOT IN ('completed', 'failed')
                RETURNING id, persona_id, type, status, progress, stage,
                          payload, result, error, modal_call_id, created_at, updated_at
                """
            ),
            {
                "job_id": parsed_id,
                "result": json.dumps(result if result is not None else {}),
            },
        )
        row = db_result.fetchone()
        if row is None:
            return None
        if commit:
            await db.commit()
        job = _row_to_job_dict(row)
        if publish:
            self.publish_terminal(job)
        return job

    async def fail(
        self,
        db: AsyncSession,
        job_id: str | uuid.UUID,
        error: str,
        *,
        commit: bool = True,
        publish: bool = True,
    ) -> dict[str, Any] | None:
        parsed_id = _parse_uuid(job_id)
        db_result = await db.execute(
            text(
                """
                UPDATE jobs
                SET status = 'failed',
                    stage = 'failed',
                    error = :error,
                    updated_at = NOW()
                WHERE id = :job_id
                  AND status NOT IN ('completed', 'failed')
                RETURNING id, persona_id, type, status, progress, stage,
                          payload, result, error, modal_call_id, created_at, updated_at
                """
            ),
            {
                "job_id": parsed_id,
                "error": error,
            },
        )
        row = db_result.fetchone()
        if row is None:
            return None
        if commit:
            await db.commit()
        job = _row_to_job_dict(row)
        if publish:
            self.publish_terminal(job)
        return job
