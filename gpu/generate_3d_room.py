"""1-Photo-to-3DGS room & diorama worker: Apple SHARP (<1s) and One2Scene (360°).

Outputs compact `.spz` (<= 6 MB) consumed directly by SparkJS and Living Memory Cinema.
"""

from __future__ import annotations

from typing import Any, Literal

from gpu.common import validate_handle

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
    clean = validate_handle(handle)
    if not photo_key.strip():
        raise ValueError("photo_key is required")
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
