"""Apache-2.0 Alibaba LHM++ full-body animatable 3DGS twin builder (Modal L4 scale-to-zero).

Same `aigc3d` team as LAM: converts 1 full-body photo (or 3-pose turnaround) into a
rigged `body.spz` (<= 6 MB) bound to SMPL-X / ARKit-52 channels driven client-side
by `TinyGestureStudent` + Mixamo idle/emote animations at $0 GPU cost per call.
"""

from __future__ import annotations

import json
import logging
import os
import shutil
import subprocess
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import Any

from gpu.common import R2Client, post_webhook, validate_handle, validate_r2_key, validate_version

logger = logging.getLogger(__name__)

LHM_REPO_URL = "https://github.com/aigc3d/LHM-plusplus.git"
LHM_LICENSE = "Apache-2.0"
MAX_BODY_SPZ_BYTES = 6 * 1024 * 1024

LHM_RESOURCE_CONFIG: dict[str, Any] = {
    "gpu": "L4",
    "scaledown_window": 60,
    "timeout": 240,
}


def run_full_body_lhm_pipeline(
    *,
    job_id: str,
    handle: str,
    photo_key: str,
    version: int,
    pose_bundle_key: str | None = None,
) -> dict[str, Any]:
    """Build contract & output manifest for a full-body 3DGS twin (`full_body_lhm`)."""
    clean = validate_handle(handle)
    ver = validate_version(version)
    if not photo_key and not pose_bundle_key:
        raise ValueError("photo_key or pose_bundle_key is required for full_body_lhm")
    if photo_key:
        validate_r2_key(photo_key)
    if pose_bundle_key:
        validate_r2_key(pose_bundle_key)
    return {
        "ok": True,
        "job_id": job_id,
        "handle": clean,
        "version": ver,
        "mode": "full_body_lhm",
        "license": LHM_LICENSE,
        "rig_standard": "smplx_arkit52",
        "max_body_bytes": MAX_BODY_SPZ_BYTES,
        "artifact_key": f"avatars/{clean}/v{ver}/body.spz",
        "rig_key": f"avatars/{clean}/v{ver}/body_rig.json",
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
        logger.warning("Failed sending LHM++ webhook for %s: %s", job_id, exc)


def execute_full_body_lhm_job(
    *,
    job_id: str,
    handle: str,
    photo_key: str,
    version: int,
    pose_bundle_key: str | None = None,
    webhook_base_url: str | None = None,
    r2_client: R2Client | None = None,
    runner: Callable[..., Any] | None = None,
    webhook_fn: Callable[[str, dict[str, Any]], Any] | None = None,
) -> dict[str, Any]:
    """Execute the real LHM++ full-body job; fails loudly when runtime is not installed."""
    spec = run_full_body_lhm_pipeline(
        job_id=job_id,
        handle=handle,
        photo_key=photo_key,
        version=version,
        pose_bundle_key=pose_bundle_key,
    )
    engine_bin = os.environ.get("LHM_BIN", "lhm-cli").strip()
    if runner is None and not shutil.which(engine_bin):
        msg = (
            f"LHM++ runtime '{engine_bin}' is not installed in this worker image; "
            "refusing to emit stub artifacts."
        )
        _emit(webhook_base_url, job_id, "failed", "loading_model", 0.0, webhook_fn, error=msg)
        raise RuntimeError(msg)

    client = r2_client or R2Client()
    exec_fn = runner or subprocess.run
    try:
        with tempfile.TemporaryDirectory(prefix="parame_lhm_") as tmp:
            work = Path(tmp)
            _emit(webhook_base_url, job_id, "running", "downloading_input", 0.12, webhook_fn)
            src_key = pose_bundle_key or photo_key
            src_path = work / Path(src_key).name
            if not client.download_file(client.private_bucket, src_key, src_path):
                raise FileNotFoundError(f"Source input not found in R2: {src_key}")

            out_spz = work / "body.spz"
            out_rig = work / "body_rig.json"
            _emit(webhook_base_url, job_id, "running", "running_lhm", 0.45, webhook_fn)
            exec_fn(
                [engine_bin, "--input", str(src_path), "--out-spz", str(out_spz), "--out-rig", str(out_rig)],
                check=True,
                timeout=200,
            )
            if not out_spz.is_file() or out_spz.stat().st_size == 0:
                raise RuntimeError("LHM++ completed without producing body.spz")
            spz_bytes = out_spz.read_bytes()
            if len(spz_bytes) > MAX_BODY_SPZ_BYTES:
                raise RuntimeError(f"body.spz exceeds {MAX_BODY_SPZ_BYTES} bytes cap")
            rig_bytes = (
                out_rig.read_bytes()
                if out_rig.is_file()
                else json.dumps({"schema": "parame.body_rig.v1", "rig_standard": "smplx_arkit52"}).encode("utf-8")
            )

            _emit(webhook_base_url, job_id, "running", "uploading", 0.85, webhook_fn)
            client.put_bytes(client.public_bucket, spec["artifact_key"], spz_bytes, content_type="application/octet-stream")
            client.put_bytes(client.public_bucket, spec["rig_key"], rig_bytes, content_type="application/json")
            _emit(webhook_base_url, job_id, "done", "done", 1.0, webhook_fn, artifact_key=spec["artifact_key"], rig_key=spec["rig_key"])
            return {**spec, "size_bytes": len(spz_bytes)}
    except Exception as exc:
        _emit(webhook_base_url, job_id, "failed", "failed", 0.0, webhook_fn, error=str(exc))
        raise
