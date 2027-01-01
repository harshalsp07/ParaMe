"""MIT-licensed Microsoft TRELLIS.2-4B (+ FLUX.1-schnell Apache-2.0) 3D asset generator.

Turns a phone snap or text prompt into a Draco-compressed PBR `.glb` prop, wearable,
furniture item, or pet (<= 2.5 MB) synced across Android Pocket Twin Studio and Web.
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

TRELLIS_REPO_URL = "https://github.com/microsoft/TRELLIS.2"
TRELLIS_LICENSE = "MIT"
MAX_GLB_BYTES = int(2.5 * 1024 * 1024)
AssetKind = Literal["prop", "wearable", "furniture", "pet", "room_vignette"]

TRELLIS_RESOURCE_CONFIG: dict[str, Any] = {
    "gpu": "L4",
    "scaledown_window": 60,
    "timeout": 240,
}

# Zero-cost CC0 starter props (Quaternius / Kenney) bundled offline before GPU generation.
STARTER_CC0_PROPS: tuple[dict[str, str], ...] = (
    {"id": "cc0_glasses_round", "title": "Round Glasses", "kind": "wearable", "slot": "head_eyes", "license": "CC0"},
    {"id": "cc0_headphones_studio", "title": "Studio Headphones", "kind": "wearable", "slot": "head_top", "license": "CC0"},
    {"id": "cc0_mug_espresso", "title": "Ceramic Mug", "kind": "prop", "slot": "hand_right", "license": "CC0"},
    {"id": "cc0_cap_classic", "title": "Classic Cap", "kind": "wearable", "slot": "head_top", "license": "CC0"},
)


def run_generate_3d_asset(
    *,
    job_id: str,
    handle: str,
    asset_id: str,
    kind: AssetKind,
    prompt: str = "",
    source_photo_key: str | None = None,
) -> dict[str, Any]:
    """Validate inputs and return the 3D asset build manifest contract."""
    clean = validate_handle(handle)
    if not prompt.strip() and not source_photo_key:
        raise ValueError("Either prompt or source_photo_key is required")
    if source_photo_key:
        validate_r2_key(source_photo_key)
    return {
        "ok": True,
        "job_id": job_id,
        "asset_id": asset_id,
        "handle": clean,
        "kind": kind,
        "license": TRELLIS_LICENSE,
        "max_glb_bytes": MAX_GLB_BYTES,
        "glb_r2_key": f"assets3d/{clean}/{asset_id}.glb",
        "preview_png_key": f"assets3d/{clean}/{asset_id}.png",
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
        logger.warning("Failed sending TRELLIS.2 webhook for %s: %s", job_id, exc)


def execute_generate_3d_asset_job(
    *,
    job_id: str,
    handle: str,
    asset_id: str,
    kind: AssetKind,
    prompt: str = "",
    source_photo_key: str | None = None,
    webhook_base_url: str | None = None,
    r2_client: R2Client | None = None,
    runner: Callable[..., Any] | None = None,
    webhook_fn: Callable[[str, dict[str, Any]], Any] | None = None,
) -> dict[str, Any]:
    """Execute real TRELLIS.2 asset generation; fails loudly when runtime is absent."""
    spec = run_generate_3d_asset(
        job_id=job_id,
        handle=handle,
        asset_id=asset_id,
        kind=kind,
        prompt=prompt,
        source_photo_key=source_photo_key,
    )
    engine_bin = os.environ.get("TRELLIS_BIN", "trellis2-cli").strip()
    if runner is None and not shutil.which(engine_bin):
        msg = (
            f"TRELLIS.2 runtime '{engine_bin}' is not installed in this worker image; "
            "refusing to emit stub artifacts."
        )
        _emit(webhook_base_url, job_id, "failed", "loading_model", 0.0, webhook_fn, error=msg)
        raise RuntimeError(msg)

    client = r2_client or R2Client()
    exec_fn = runner or subprocess.run
    try:
        with tempfile.TemporaryDirectory(prefix="parame_trellis_") as tmp:
            work = Path(tmp)
            cmd = [engine_bin, "--kind", kind]
            if source_photo_key:
                _emit(webhook_base_url, job_id, "running", "downloading_input", 0.12, webhook_fn)
                src_path = work / Path(source_photo_key).name
                if not client.download_file(client.private_bucket, source_photo_key, src_path):
                    raise FileNotFoundError(f"Source input not found in R2: {source_photo_key}")
                cmd.extend(["--input-image", str(src_path)])
            if prompt.strip():
                cmd.extend(["--prompt", prompt.strip()])

            out_glb = work / f"{asset_id}.glb"
            out_png = work / f"{asset_id}.png"
            cmd.extend(["--out-glb", str(out_glb), "--out-preview", str(out_png)])
            _emit(webhook_base_url, job_id, "running", "generating_mesh", 0.45, webhook_fn)
            exec_fn(cmd, check=True, timeout=200)

            if not out_glb.is_file() or out_glb.stat().st_size == 0:
                raise RuntimeError("TRELLIS.2 completed without producing output .glb")
            glb_bytes = out_glb.read_bytes()
            if len(glb_bytes) > MAX_GLB_BYTES:
                raise RuntimeError(f"Generated GLB exceeds {MAX_GLB_BYTES} bytes cap")

            _emit(webhook_base_url, job_id, "running", "uploading", 0.85, webhook_fn)
            client.put_bytes(client.public_bucket, spec["glb_r2_key"], glb_bytes, content_type="model/gltf-binary")
            if out_png.is_file() and out_png.stat().st_size > 0:
                client.put_bytes(client.public_bucket, spec["preview_png_key"], out_png.read_bytes(), content_type="image/png")
            _emit(webhook_base_url, job_id, "done", "done", 1.0, webhook_fn, glb_r2_key=spec["glb_r2_key"])
            return {**spec, "size_bytes": len(glb_bytes)}
    except Exception as exc:
        _emit(webhook_base_url, job_id, "failed", "failed", 0.0, webhook_fn, error=str(exc))
        raise
