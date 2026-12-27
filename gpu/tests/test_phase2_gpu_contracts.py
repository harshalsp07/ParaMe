"""Contract tests for Phase 2 GPU pipelines: Chatterbox async, HRAvatar relight, and LHM++ full body."""

from __future__ import annotations

import pytest


def test_chatterbox_pack_specs_and_exaggeration_bounds():
    from gpu.speak_chatterbox import (
        CHATTERBOX_LICENSE,
        CHATTERBOX_RESOURCE_CONFIG,
        build_expressive_pack_specs,
        validate_exaggeration,
    )

    assert CHATTERBOX_LICENSE == "MIT"
    assert CHATTERBOX_RESOURCE_CONFIG["scaledown_window"] == 45
    specs = build_expressive_pack_specs("harshal", version=2)
    assert len(specs) == 12
    assert any(s.text == "[laugh]" for s in specs)
    assert all(s.r2_key.startswith("fillers/harshal/v2/") for s in specs)
    assert validate_exaggeration(0.65) == 0.65
    with pytest.raises(ValueError):
        validate_exaggeration(2.0)


def test_hravatar_and_lhm_pipelines_produce_valid_manifests():
    from gpu.build_face_relight import run_hravatar_relight_pipeline
    from gpu.build_full_body import MAX_BODY_SPZ_BYTES, run_full_body_lhm_pipeline

    relight = run_hravatar_relight_pipeline(
        job_id="j1",
        handle="harshal",
        photo_key="avatars/harshal/uploads/f.jpg",
        version=3,
        bundle_key="avatars/harshal/bundles/b.zip",
    )
    assert relight["ok"] is True
    assert relight["mode"] == "hravatar_relight"
    assert relight["relight_sh"]["coeff_count"] == 9
    assert relight["relight_sh_key"].endswith("relight_sh.json")

    body = run_full_body_lhm_pipeline(
        job_id="j2",
        handle="harshal",
        photo_key="avatars/harshal/uploads/body.jpg",
        version=4,
    )
    assert body["ok"] is True
    assert body["mode"] == "full_body_lhm"
    assert body["max_body_bytes"] == MAX_BODY_SPZ_BYTES
    assert body["artifact_key"].endswith("body.spz")
