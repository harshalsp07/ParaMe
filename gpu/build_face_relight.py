"""Apache-2.0 HRAvatar relightable 3DGS head builder (Modal L4 scale-to-zero).

Produces a versioned avatar artifact plus `relight_sh.json` (9-coeff SH2 albedo/normal
metadata) consumed by `frontend/lib/twin/relight-sampler.ts` and SparkJS Dyno shaders
inside Living Memory Cinema.

`run_hravatar_relight_pipeline` returns the pure build manifest contract.
`execute_hravatar_relight_job` runs the real R2 download -> upstream HRAvatar CLI ->
artifact validation -> R2 upload -> HMAC webhook lifecycle, failing loudly if the
HRAvatar runtime is not installed in the container image.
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

HRAVATAR_LICENSE = "Apache-2.0"
MAX_RELIGHT_SPZ_BYTES = 8 * 1024 * 1024
HRAVATAR_RESOURCE_CONFIG: dict[str, Any] = {
    "gpu": "L4",
    "scaledown_window": 60,
    "timeout": 420,
}


def build_default_relight_sh_manifest(handle: str, version: int) -> dict[str, Any]:
    """Build the canonical SH2 relighting manifest attached to `hravatar_relight` builds."""
    clean = validate_handle(handle)
    ver = validate_version(version)
    return {
        "schema": "parame.relight.sh2.v1",
        "mode": "hravatar_relight",
        "license": HRAVATAR_LICENSE,
        "handle": clean,
        "version": ver,
        "sh_bands": 2,
        "coeff_count": 9,
        # Neutral studio L0+L1+L2 fallback coefficients overridden live by room HDRIs.
        "neutral_rgb_sh2": [
            [0.85, 0.84, 0.82],
            [0.12, 0.11, 0.10],
            [0.08, 0.08, 0.09],
            [-0.04, -0.04, -0.03],
            [0.0, 0.0, 0.0],
            [0.0, 0.0, 0.0],
            [0.0, 0.0, 0.0],
            [0.0, 0.0, 0.0],
            [0.0, 0.0, 0.0],
        ],
    }


def run_hravatar_relight_pipeline(
    *,
    job_id: str,
    handle: str,
    photo_key: str,
    version: int,
    bundle_key: str | None = None,
    work_dir: Path | None = None,
) -> dict[str, Any]:
    """Validate inputs and produce relightable avatar build spec (manifest contract)."""
    clean = validate_handle(handle)
    ver = validate_version(version)
    if not bundle_key and not photo_key:
        raise ValueError("photo_key or bundle_key is required for hravatar_relight")
    if photo_key:
        validate_r2_key(photo_key)
    if bundle_key:
        validate_r2_key(bundle_key)
    return {
        "ok": True,
        "job_id": job_id,
        "handle": clean,
        "version": ver,
        "mode": "hravatar_relight",
        "license": HRAVATAR_LICENSE,
        "artifact_key": f"avatars/{clean}/v{ver}/head_relight.spz",
        "relight_sh_key": f"avatars/{clean}/v{ver}/relight_sh.json",
        "relight_sh": build_default_relight_sh_manifest(clean, ver),
        "work_dir": str(work_dir) if work_dir else None,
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
    if status in ("done", "failed"):
        url = f"{base}/internal/jobs/{job_id}/complete"
        payload: dict[str, Any] = {"status": status, "stage": stage, "progress": progress, **extra}
    else:
        url = f"{base}/internal/jobs/{job_id}/progress"
        payload = {"stage": stage, "progress": progress, **extra}
    try:
        hook(url, payload)
    except Exception as exc:
        logger.warning("Failed sending HRAvatar webhook for %s: %s", job_id, exc)


def execute_hravatar_relight_job(
    *,
    job_id: str,
    handle: str,
    photo_key: str,
    version: int,
    bundle_key: str | None = None,
    webhook_base_url: str | None = None,
    r2_client: R2Client | None = None,
    runner: Callable[..., Any] | None = None,
    webhook_fn: Callable[[str, dict[str, Any]], Any] | None = None,
) -> dict[str, Any]:
    """Execute the real HRAvatar relight job; refuses to fake output when runtime is absent."""
    spec = run_hravatar_relight_pipeline(
        job_id=job_id,
        handle=handle,
        photo_key=photo_key,
        version=version,
        bundle_key=bundle_key,
    )
    engine_bin = os.environ.get("HRAVATAR_BIN", "hravatar-cli").strip()
    if runner is None and not shutil.which(engine_bin):
        msg = (
            f"HRAvatar runtime '{engine_bin}' is not installed in this worker image; "
            "refusing to emit stub artifacts."
        )
        _emit(webhook_base_url, job_id, "failed", "loading_model", 0.0, webhook_fn, error=msg)
        raise RuntimeError(msg)

    client = r2_client or R2Client()
    exec_fn = runner or subprocess.run
    try:
        with tempfile.TemporaryDirectory(prefix="parame_hravatar_") as tmp:
            work = Path(tmp)
            _emit(webhook_base_url, job_id, "running", "downloading_input", 0.1, webhook_fn)
            src_key = bundle_key or photo_key
            src_path = work / Path(src_key).name
            if not client.download_file(client.private_bucket, src_key, src_path):
                raise FileNotFoundError(f"Source input not found in R2: {src_key}")

            out_spz = work / "head_relight.spz"
            out_sh = work / "relight_sh.json"
            _emit(webhook_base_url, job_id, "running", "running_hravatar", 0.45, webhook_fn)
            exec_fn(
                [engine_bin, "--input", str(src_path), "--out-spz", str(out_spz), "--out-sh", str(out_sh)],
                check=True,
                timeout=360,
            )
            if not out_spz.is_file() or out_spz.stat().st_size == 0:
                raise RuntimeError("HRAvatar completed without producing head_relight.spz")
            spz_bytes = out_spz.read_bytes()
            if len(spz_bytes) > MAX_RELIGHT_SPZ_BYTES:
                raise RuntimeError(f"head_relight.spz exceeds {MAX_RELIGHT_SPZ_BYTES} bytes cap")
            sh_bytes = (
                out_sh.read_bytes()
                if out_sh.is_file()
                else json.dumps(spec["relight_sh"]).encode("utf-8")
            )

            _emit(webhook_base_url, job_id, "running", "uploading", 0.85, webhook_fn)
            client.put_bytes(client.public_bucket, spec["artifact_key"], spz_bytes, content_type="application/octet-stream")
            client.put_bytes(client.public_bucket, spec["relight_sh_key"], sh_bytes, content_type="application/json")
            _emit(
                webhook_base_url,
                job_id,
                "done",
                "done",
                1.0,
                webhook_fn,
                artifact_key=spec["artifact_key"],
                relight_sh_key=spec["relight_sh_key"],
            )
            return {**spec, "size_bytes": len(spz_bytes)}
    except Exception as exc:
        _emit(webhook_base_url, job_id, "failed", "failed", 0.0, webhook_fn, error=str(exc))
        raise
