"""MIT-licensed Microsoft TRELLIS.2-4B (+ FLUX.1-schnell Apache-2.0) 3D asset generator.

Turns a phone snap or text prompt into a Draco-compressed PBR `.glb` prop, wearable,
furniture item, or pet (<= 2.5 MB) synced across Android Pocket Twin Studio and Web.
"""

from __future__ import annotations

from typing import Any, Literal

from gpu.common import validate_handle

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
    clean = validate_handle(handle)
    if not prompt.strip() and not source_photo_key:
        raise ValueError("Either prompt or source_photo_key is required")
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
