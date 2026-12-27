"""Apache-2.0 Alibaba LHM++ full-body animatable 3DGS twin builder (Modal L4 scale-to-zero).

Same `aigc3d` team as LAM: converts 1 full-body photo (or 3-pose turnaround) into a
rigged `body.spz` (<= 6 MB) bound to SMPL-X / ARKit-52 channels driven client-side
by `TinyGestureStudent` + Mixamo idle/emote animations at $0 GPU cost per call.
"""

from __future__ import annotations

from typing import Any

from gpu.common import validate_handle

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
    if not photo_key and not pose_bundle_key:
        raise ValueError("photo_key or pose_bundle_key is required for full_body_lhm")
    return {
        "ok": True,
        "job_id": job_id,
        "handle": clean,
        "version": int(version),
        "mode": "full_body_lhm",
        "license": LHM_LICENSE,
        "rig_standard": "smplx_arkit52",
        "max_body_bytes": MAX_BODY_SPZ_BYTES,
        "artifact_key": f"avatars/{clean}/v{int(version)}/body.spz",
        "rig_key": f"avatars/{clean}/v{int(version)}/body_rig.json",
    }
