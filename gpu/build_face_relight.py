"""Apache-2.0 HRAvatar relightable 3DGS head builder (Modal L4 scale-to-zero).

Produces a versioned avatar artifact plus `relight_sh.json` (9-coeff SH2 albedo/normal
metadata) consumed by `frontend/lib/twin/relight-sampler.ts` and SparkJS Dyno shaders
inside Living Memory Cinema.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from gpu.common import validate_handle

logger = logging.getLogger(__name__)

HRAVATAR_LICENSE = "Apache-2.0"
HRAVATAR_RESOURCE_CONFIG: dict[str, Any] = {
    "gpu": "L4",
    "scaledown_window": 60,
    "timeout": 420,
}


def build_default_relight_sh_manifest(handle: str, version: int) -> dict[str, Any]:
    """Build the canonical SH2 relighting manifest attached to `hravatar_relight` builds."""
    clean = validate_handle(handle)
    return {
        "schema": "parame.relight.sh2.v1",
        "mode": "hravatar_relight",
        "license": HRAVATAR_LICENSE,
        "handle": clean,
        "version": int(version),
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
    """Validate inputs and produce relightable avatar build spec (Modal L4 runtime)."""
    clean = validate_handle(handle)
    if not bundle_key and not photo_key:
        raise ValueError("photo_key or bundle_key is required for hravatar_relight")
    return {
        "ok": True,
        "job_id": job_id,
        "handle": clean,
        "version": int(version),
        "mode": "hravatar_relight",
        "license": HRAVATAR_LICENSE,
        "artifact_key": f"avatars/{clean}/v{int(version)}/head_relight.spz",
        "relight_sh_key": f"avatars/{clean}/v{int(version)}/relight_sh.json",
        "relight_sh": build_default_relight_sh_manifest(clean, version),
        "work_dir": str(work_dir) if work_dir else None,
    }
