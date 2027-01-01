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


def test_execute_3d_and_avatar_jobs_refuse_missing_runtime_and_upload_real_outputs():
    from pathlib import Path
    from gpu.build_face_relight import execute_hravatar_relight_job
    from gpu.build_full_body import execute_full_body_lhm_job
    from gpu.generate_3d_asset import execute_generate_3d_asset_job
    from gpu.generate_3d_room import execute_generate_3d_room_job

    with pytest.raises(RuntimeError, match="not installed"):
        execute_hravatar_relight_job(job_id="j1", handle="harshal", photo_key="p/a.jpg", version=1)
    with pytest.raises(RuntimeError, match="not installed"):
        execute_full_body_lhm_job(job_id="j2", handle="harshal", photo_key="p/b.jpg", version=1)
    with pytest.raises(RuntimeError, match="not installed"):
        execute_generate_3d_asset_job(job_id="j3", handle="harshal", asset_id="a1", kind="prop", prompt="mug")
    with pytest.raises(RuntimeError, match="not installed"):
        execute_generate_3d_room_job(job_id="j4", handle="harshal", room_id="r1", photo_key="p/r.jpg")

    class _FakeR2:
        private_bucket = "priv"
        public_bucket = "pub"

        def __init__(self) -> None:
            self.uploads: list[tuple[str, str, int]] = []

        def download_file(self, bucket: str, key: str, dest: Path) -> bool:
            assert bucket == "priv"
            dest.write_bytes(b"src")
            return True

        def put_bytes(self, bucket: str, key: str, data: bytes, content_type: str = "") -> str:
            assert bucket == "pub"
            self.uploads.append((key, content_type, len(data)))
            return key

    events: list[tuple[str, dict]] = []

    def _fake_runner(cmd: list[str], check: bool = True, timeout: int = 60):
        assert check is True
        if "--out-spz" in cmd:
            Path(cmd[cmd.index("--out-spz") + 1]).write_bytes(b"SPZ!")
        if "--out-glb" in cmd:
            Path(cmd[cmd.index("--out-glb") + 1]).write_bytes(b"glTF")
        if "--out-preview" in cmd:
            Path(cmd[cmd.index("--out-preview") + 1]).write_bytes(b"PNG")

    r2 = _FakeR2()
    res = execute_generate_3d_room_job(
        job_id="jr",
        handle="harshal",
        room_id="r1",
        photo_key="photos/r.jpg",
        webhook_base_url="https://api.test",
        r2_client=r2,  # type: ignore[arg-type]
        runner=_fake_runner,
        webhook_fn=lambda url, body: events.append((url, body)),
    )
    assert res["size_bytes"] == 4
    assert any(k == "scenes/harshal/r1.spz" for k, _, _ in r2.uploads)
    assert events[-1][0] == "https://api.test/internal/jobs/jr/complete"
    assert events[-1][1]["status"] == "done"
