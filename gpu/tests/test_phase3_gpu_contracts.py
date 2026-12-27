"""Contract tests for Phase 3 GPU workers: TRELLIS.2-4B and SHARP/One2Scene."""

from __future__ import annotations

import pytest


def test_trellis_and_room_gen_contracts():
    from gpu.generate_3d_asset import MAX_GLB_BYTES, STARTER_CC0_PROPS, run_generate_3d_asset
    from gpu.generate_3d_room import MAX_ROOM_SPZ_BYTES, run_generate_3d_room

    assert len(STARTER_CC0_PROPS) >= 4
    asset = run_generate_3d_asset(
        job_id="j1",
        handle="harshal",
        asset_id="a1",
        kind="wearable",
        prompt="matte black sunglasses",
    )
    assert asset["ok"] is True
    assert asset["max_glb_bytes"] == MAX_GLB_BYTES
    assert asset["glb_r2_key"].endswith(".glb")

    with pytest.raises(ValueError):
        run_generate_3d_asset(job_id="j2", handle="harshal", asset_id="a2", kind="prop")

    sharp = run_generate_3d_room(
        job_id="j3", handle="harshal", room_id="r1", photo_key="photos/p1.jpg", mode="sharp_diorama"
    )
    assert sharp["target_latency_s"] <= 3.0
    assert sharp["max_spz_bytes"] == MAX_ROOM_SPZ_BYTES
    assert sharp["spz_r2_key"].endswith(".spz")
