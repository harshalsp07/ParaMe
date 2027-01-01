"""1-Photo-to-3DGS room & diorama worker: Apple SHARP (<1s) and One2Scene (360°).

Outputs compact `.spz` (<= 6 MB) consumed directly by SparkJS and Living Memory Cinema.
"""

from __future__ import annotations

import logging
import os
import shutil
import subprocess
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import Any, Literal

from gpu.common import R2Client, post_webhook, validate_handle, validate_r2_key

logger = logging.getLogger(__name__)

RoomMode = Literal["sharp_diorama", "one2scene_360"]
MAX_ROOM_SPZ_BYTES = 6 * 1024 * 1024

ROOM_GEN_RESOURCE_CONFIG: dict[str, Any] = {
    "gpu": "L4",
    "scaledown_window": 60,
    "timeout": 180,
}


def run_generate_3d_room(
    *,
    job_id: str,
    handle: str,
    room_id: str,
    photo_key: str,
    mode: RoomMode = "sharp_diorama",
) -> dict[str, Any]:
    """Validate inputs and return the 3D room generation manifest contract."""
    clean = validate_handle(handle)
    if not photo_key.strip():
        raise ValueError("photo_key is required")
    validate_r2_key(photo_key)
    return {
        "ok": True,
        "job_id": job_id,
        "room_id": room_id,
        "handle": clean,
        "mode": mode,
        "target_latency_s": 3.0 if mode == "sharp_diorama" else 30.0,
        "max_spz_bytes": MAX_ROOM_SPZ_BYTES,
        "spz_r2_key": f"scenes/{clean}/{room_id}.spz",
        "preview_png_key": f"scenes/{clean}/{room_id}.png",
    }


def _emit(
    webhook_base_url: str | None,
    job_id: str,
    status: str,
    stage: str,
    progress: float,
    webhook_fn: Callable[[str, dict[str, Any]], Any] | None = None,
    **extra: Any,
) -> None:
    if not webhook_base_url:
        return
    hook = webhook_fn if webhook_fn is not None else post_webhook
    base = webhook_base_url.rstrip("/")
    url = f"{base}/internal/jobs/{job_id}/{'complete' if status in ('done', 'failed') else 'progress'}"
    payload: dict[str, Any] = (
        {"status": status, "stage": stage, "progress": progress, **extra}
        if status in ("done", "failed")
        else {"stage": stage, "progress": progress, **extra}
    )
    try:
        hook(url, payload)
    except Exception as exc:
        logger.warning("Failed sending 3D room webhook for %s: %s", job_id, exc)


def execute_generate_3d_room_job(
    *,
    job_id: str,
    handle: str,
    room_id: str,
    photo_key: str,
    mode: RoomMode = "sharp_diorama",
    webhook_base_url: str | None = None,
    r2_client: R2Client | None = None,
    runner: Callable[..., Any] | None = None,
    webhook_fn: Callable[[str, dict[str, Any]], Any] | None = None,
) -> dict[str, Any]:
    """Execute real SHARP / One2Scene room generation; fails loudly when runtime is absent."""
    spec = run_generate_3d_room(
        job_id=job_id,
        handle=handle,
        room_id=room_id,
        photo_key=photo_key,
        mode=mode,
    )
    env_key = "SHARP_BIN" if mode == "sharp_diorama" else "ONE2SCENE_BIN"
    default_bin = "sharp-cli" if mode == "sharp_diorama" else "one2scene-cli"
    engine_bin = os.environ.get(env_key, default_bin).strip()
    if runner is None and not shutil.which(engine_bin):
        msg = (
            f"Room generator runtime '{engine_bin}' ({mode}) is not installed in this worker image; "
            "refusing to emit stub artifacts."
        )
        _emit(webhook_base_url, job_id, "failed", "loading_model", 0.0, webhook_fn, error=msg)
        raise RuntimeError(msg)

    client = r2_client or R2Client()
    exec_fn = runner or subprocess.run
    try:
        with tempfile.TemporaryDirectory(prefix="parame_room3d_") as tmp:
            work = Path(tmp)
            _emit(webhook_base_url, job_id, "running", "downloading_input", 0.12, webhook_fn)
            src_path = work / Path(photo_key).name
            if not client.download_file(client.private_bucket, photo_key, src_path):
                raise FileNotFoundError(f"Source photo not found in R2: {photo_key}")

            out_spz = work / f"{room_id}.spz"
            out_png = work / f"{room_id}.png"
            _emit(webhook_base_url, job_id, "running", "generating_room", 0.45, webhook_fn)
            exec_fn(
                [engine_bin, "--input", str(src_path), "--out-spz", str(out_spz), "--out-preview", str(out_png)],
                check=True,
                timeout=150,
            )
            if not out_spz.is_file() or out_spz.stat().st_size == 0:
                raise RuntimeError("Room generator completed without producing output .spz")
            spz_bytes = out_spz.read_bytes()
            if len(spz_bytes) > MAX_ROOM_SPZ_BYTES:
                raise RuntimeError(f"Generated room .spz exceeds {MAX_ROOM_SPZ_BYTES} bytes cap")

            _emit(webhook_base_url, job_id, "running", "uploading", 0.85, webhook_fn)
            client.put_bytes(client.public_bucket, spec["spz_r2_key"], spz_bytes, content_type="application/octet-stream")
            if out_png.is_file() and out_png.stat().st_size > 0:
                client.put_bytes(client.public_bucket, spec["preview_png_key"], out_png.read_bytes(), content_type="image/png")
            _emit(webhook_base_url, job_id, "done", "done", 1.0, webhook_fn, spz_r2_key=spec["spz_r2_key"])
            return {**spec, "size_bytes": len(spz_bytes)}
    except Exception as exc:
        _emit(webhook_base_url, job_id, "failed", "failed", 0.0, webhook_fn, error=str(exc))
        raise
