"""Hermetic contract & pipeline tests for Task 13 (`gpu/build_face.py`).

Runs purely in Python inside `backend/.venv` without Modal, GPU, Pillow, or network access.
"""

from __future__ import annotations

import json
import re
import struct
import sys
import zipfile
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from botocore.exceptions import ClientError

REPO_ROOT = Path(__file__).resolve().parents[2]
BACKEND_DIR = REPO_ROOT / "backend"
for path_entry in (str(REPO_ROOT), str(BACKEND_DIR)):
    if path_entry not in sys.path:
        sys.path.insert(0, path_entry)

HEX40_RE = re.compile(r"^[0-9a-f]{40}$")
SEMVER_RE = re.compile(r"^\d+\.\d+\.\d+$")
SIX_MIB = 6 * 1024 * 1024
IMMUTABLE_CACHE_CONTROL = "public, max-age=31536000, immutable"


def _make_fake_png() -> bytes:
    """Minimal valid PNG signature + IHDR bytes for magic-byte photo validation tests."""
    return b"\x89PNG\r\n\x1a\n" + b"\x00\x00\x00\rIHDR" + b"\x00" * 16


def _make_fake_webp(width: int = 512, height: int = 640) -> bytes:
    """Minimal valid RIFF/WEBP container using a VP8X extended header with exact dimensions."""
    payload_size = 10  # flags(4) + width-1(3) + height-1(3)
    w_bytes = (width - 1).to_bytes(3, "little")
    h_bytes = (height - 1).to_bytes(3, "little")
    vp8x = b"VP8X" + struct.pack("<I", payload_size) + b"\x00\x00\x00\x00" + w_bytes + h_bytes
    riff_size = 4 + len(vp8x)
    return b"RIFF" + struct.pack("<I", riff_size) + b"WEBP" + vp8x


def _make_ply_bytes(vertex_count: int, payload_bytes: int = 64) -> bytes:
    """Build a minimal binary PLY header + filler payload for splat counting and zip sizing."""
    header = (
        "ply\n"
        "format binary_little_endian 1.0\n"
        f"element vertex {vertex_count}\n"
        "property float x\n"
        "end_header\n"
    ).encode("ascii")
    return header + (b"\x01" * payload_bytes)


def _make_incompressible_bytes(length: int) -> bytes:
    """Deterministic pseudo-random bytes that stay large under ZIP_DEFLATED."""
    out = bytearray(length)
    state = 0x12345678
    for i in range(length):
        state = (1103515245 * state + 12345) & 0x7FFFFFFF
        out[i] = (state >> 16) & 0xFF
    return bytes(out)


def _write_lam_zip(
    path: Path,
    *,
    vertex_count: int = 18500,
    extra_uncompressible_bytes: int = 0,
    member_name: str = "offset.ply",
) -> int:
    path.parent.mkdir(parents=True, exist_ok=True)
    header = (
        "ply\n"
        "format binary_little_endian 1.0\n"
        f"element vertex {vertex_count}\n"
        "property float x\n"
        "end_header\n"
    ).encode("ascii")
    body = _make_incompressible_bytes(extra_uncompressible_bytes) if extra_uncompressible_bytes else b"\x00" * 64
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(member_name, header + body)
        zf.writestr("skin.glb", b"glTF-skin")
        zf.writestr("animation.glb", b"glTF-anim")
    return path.stat().st_size


def _make_fake_r2(objects: dict[tuple[str, str], bytes] | None = None):
    store = dict(objects or {})
    put_calls: list[dict[str, Any]] = []

    class _Body:
        def __init__(self, data: bytes) -> None:
            self._data = data

        def read(self) -> bytes:
            return self._data

        def close(self) -> None:
            return None

    class _FakeS3:
        def get_object(self, Bucket: str, Key: str) -> dict[str, Any]:
            if (Bucket, Key) not in store:
                raise ClientError(
                    {"Error": {"Code": "NoSuchKey"}, "ResponseMetadata": {"HTTPStatusCode": 404}},
                    "GetObject",
                )
            return {"Body": _Body(store[(Bucket, Key)])}

        def put_object(self, **kwargs: Any) -> dict[str, Any]:
            store[(kwargs["Bucket"], kwargs["Key"])] = kwargs["Body"]
            put_calls.append(dict(kwargs))
            return {"ETag": "fake"}

    return _FakeS3(), store, put_calls


def _ready_weights(tmp_path: Path) -> Path:
    weights_dir = tmp_path / "weights"
    assets_dir = weights_dir / "lam" / "assets"
    model_dir = weights_dir / "lam" / "lam-20k" / "step_045500"
    assets_dir.mkdir(parents=True, exist_ok=True)
    model_dir.mkdir(parents=True, exist_ok=True)
    (assets_dir / ".ready").write_text("ok", encoding="utf-8")
    (model_dir / "model.safetensors").write_bytes(b"fake-weights")
    return weights_dir


def _make_fake_lam_runner(
    *,
    vertex_count: int = 18500,
    extra_bytes: int = 0,
    write_iris: bool = True,
    iris_content: str = '{"left_eye": [0.1, 0.2], "right_eye": [0.3, 0.4]}',
    write_preview: bool = True,
    preview_bytes: bytes | None = None,
):
    def _runner(
        _aligned_photo: Path,
        out_dir: Path,
        _model_dir: Path,
        _assets_dir: Path,
    ) -> dict[str, Path]:
        out_dir.mkdir(parents=True, exist_ok=True)
        zip_path = out_dir / "head.zip"
        _write_lam_zip(
            zip_path,
            vertex_count=vertex_count,
            extra_uncompressible_bytes=extra_bytes,
        )
        artifacts: dict[str, Path] = {"zip_path": zip_path}
        if write_iris:
            iris_path = out_dir / "iris_occlusion.json"
            iris_path.write_text(iris_content, encoding="utf-8")
            artifacts["iris_path"] = iris_path
        if write_preview:
            preview_path = out_dir / "preview.webp"
            preview_path.write_bytes(preview_bytes if preview_bytes is not None else _make_fake_webp(512, 640))
            artifacts["preview_path"] = preview_path
        return artifacts

    return _runner


def _default_photo_validator(_src: Path, dst: Path) -> dict[str, Any]:
    dst.parent.mkdir(parents=True, exist_ok=True)
    dst.write_bytes(_make_fake_png())
    return {"width": 1024, "height": 1024, "format": "png"}


def test_build_face_runs_splat_transform_only_when_over_6mb(tmp_path):
    from gpu.build_face import AssetBudgetExceededError, run_build_face_pipeline
    from gpu.common import R2Client

    photo_key = "avatars/harshal/uploads/front.png"
    weights_dir = _ready_weights(tmp_path)

    # 1. Under 6 MiB: splat-transform MUST NOT run.
    s3_small, store_small, _ = _make_fake_r2({("parame-private", photo_key): _make_fake_png()})
    small_cmds: list[list[str]] = []

    res_small = run_build_face_pipeline(
        job_id="job-small",
        handle="harshal",
        photo_key=photo_key,
        version=1,
        webhook_base_url="https://api.example.test",
        r2=R2Client(client=s3_small),
        photo_validator=_default_photo_validator,
        lam_runner=_make_fake_lam_runner(vertex_count=18500, extra_bytes=2048),
        runner=lambda cmd, _cwd: small_cmds.append(list(cmd)),
        webhook_fn=lambda _url, _body: None,
        weights_dir=weights_dir,
        workdir=tmp_path / "work-small",
    )
    assert small_cmds == []
    assert res_small["pruned"] is False
    assert res_small["n_splats"] == 18500
    assert res_small["bytes"] == res_small["raw_bytes"]
    assert res_small["bytes"] <= SIX_MIB
    assert ("parame-public", "avatars/harshal/v1/head.zip") in store_small

    # 2. Exactly 6 MiB: splat-transform MUST NOT run (strictly > 6 MiB).
    exact_zip = tmp_path / "exact.zip"
    exact_size = _write_lam_zip(exact_zip, vertex_count=12000, extra_uncompressible_bytes=SIX_MIB - 4096)
    pad = SIX_MIB - exact_size
    assert pad > 0
    exact_bytes = exact_zip.read_bytes()
    exact_bytes = exact_bytes + (b"\x00" * pad)
    assert len(exact_bytes) == SIX_MIB

    def _exact_lam(_photo: Path, out_dir: Path, _m: Path, _a: Path) -> dict[str, Path]:
        out_dir.mkdir(parents=True, exist_ok=True)
        z = out_dir / "head.zip"
        z.write_bytes(exact_bytes)
        iris = out_dir / "iris_occlusion.json"
        iris.write_text('{"left_eye": 0.1}', encoding="utf-8")
        prev = out_dir / "preview.webp"
        prev.write_bytes(_make_fake_webp(512, 640))
        return {"zip_path": z, "iris_path": iris, "preview_path": prev}

    s3_exact, _, _ = _make_fake_r2({("parame-private", photo_key): _make_fake_png()})
    exact_cmds: list[list[str]] = []
    res_exact = run_build_face_pipeline(
        job_id="job-exact",
        handle="harshal",
        photo_key=photo_key,
        version=2,
        r2=R2Client(client=s3_exact),
        photo_validator=_default_photo_validator,
        lam_runner=_exact_lam,
        runner=lambda cmd, _cwd: exact_cmds.append(list(cmd)),
        webhook_fn=lambda _url, _body: None,
        weights_dir=weights_dir,
        workdir=tmp_path / "work-exact",
    )
    assert exact_cmds == []
    assert res_exact["pruned"] is False
    assert res_exact["bytes"] == SIX_MIB

    # 3. Over 6 MiB: splat-transform runs with real v3.13.1 flags and updates n_splats from pruned PLY.
    s3_big, store_big, _ = _make_fake_r2({("parame-private", photo_key): _make_fake_png()})
    big_cmds: list[list[str]] = []

    def _shrinking_runner(cmd: Any, _cwd: Path | None) -> None:
        cmd_list = list(cmd)
        big_cmds.append(cmd_list)
        out_ply = Path(cmd_list[-1])
        out_ply.write_bytes(_make_ply_bytes(vertex_count=9400, payload_bytes=256))

    res_big = run_build_face_pipeline(
        job_id="job-big",
        handle="harshal",
        photo_key=photo_key,
        version=3,
        webhook_base_url="https://api.example.test",
        r2=R2Client(client=s3_big),
        photo_validator=_default_photo_validator,
        lam_runner=_make_fake_lam_runner(vertex_count=50000, extra_bytes=SIX_MIB + 65536),
        runner=_shrinking_runner,
        webhook_fn=lambda _url, _body: None,
        weights_dir=weights_dir,
        workdir=tmp_path / "work-big",
    )
    assert len(big_cmds) == 1
    assert big_cmds[0][0] == "splat-transform"
    assert big_cmds[0][1].endswith("offset.ply")
    assert big_cmds[0][2:-1] == ["-N", "-H", "1", "-V", "opacity,gte,0.05"]
    assert big_cmds[0][-1].endswith("pruned_p1.ply")
    assert res_big["pruned"] is True
    assert res_big["raw_bytes"] > SIX_MIB
    assert res_big["bytes"] <= SIX_MIB
    assert res_big["n_splats"] == 9400
    assert ("parame-public", "avatars/harshal/v3/head.zip") in store_big

    # 4. Still over 6 MiB after all pruning passes -> AssetBudgetExceededError + failure webhook, no upload.
    s3_over, _, put_calls_over = _make_fake_r2({("parame-private", photo_key): _make_fake_png()})
    over_cmds: list[list[str]] = []
    over_hooks: list[tuple[str, dict[str, Any]]] = []
    huge_payload = _make_incompressible_bytes(SIX_MIB + 65536)

    def _still_huge_runner(cmd: Any, _cwd: Path | None) -> None:
        cmd_list = list(cmd)
        over_cmds.append(cmd_list)
        Path(cmd_list[-1]).write_bytes(_make_ply_bytes(vertex_count=40000, payload_bytes=0) + huge_payload)

    with pytest.raises(AssetBudgetExceededError, match="head_zip_over_budget"):
        run_build_face_pipeline(
            job_id="job-over",
            handle="harshal",
            photo_key=photo_key,
            version=4,
            webhook_base_url="https://api.example.test",
            r2=R2Client(client=s3_over),
            photo_validator=_default_photo_validator,
            lam_runner=_make_fake_lam_runner(vertex_count=50000, extra_bytes=SIX_MIB + 65536),
            runner=_still_huge_runner,
            webhook_fn=lambda url, body: over_hooks.append((url, body)),
            weights_dir=weights_dir,
            workdir=tmp_path / "work-over",
        )
    assert len(over_cmds) == 3
    assert [c[0] for c in over_cmds] == ["splat-transform"] * 3
    assert all(c[1].endswith("offset.ply") for c in over_cmds)
    assert [c[2:-1] for c in over_cmds] == [
        ["-N", "-H", "1", "-V", "opacity,gte,0.05"],
        ["-N", "-H", "0", "-V", "opacity,gte,0.10"],
        ["-N", "-H", "0", "-V", "opacity,gte,0.15", "-d", "70%"],
    ]
    assert [Path(c[-1]).name for c in over_cmds] == ["pruned_p1.ply", "pruned_p2.ply", "pruned_p3.ply"]
    assert put_calls_over == []
    assert over_hooks[-1][0] == "https://api.example.test/internal/jobs/job-over/complete"
    assert over_hooks[-1][1]["status"] == "failed"
    assert over_hooks[-1][1]["error"] == "head_zip_over_budget"


def test_upload_headers_are_immutable(tmp_path):
    from gpu.build_face import run_build_face_pipeline
    from gpu.common import R2Client

    photo_key = "avatars/harshal/uploads/front.png"
    s3, _store, put_calls = _make_fake_r2({("parame-private", photo_key): _make_fake_png()})
    r2 = R2Client(client=s3)

    run_build_face_pipeline(
        job_id="job-headers",
        handle="Harshal",
        photo_key=photo_key,
        version=2,
        r2=r2,
        photo_validator=_default_photo_validator,
        lam_runner=_make_fake_lam_runner(vertex_count=15000),
        runner=lambda _cmd, _cwd: pytest.fail("splat-transform must not run for small zip"),
        webhook_fn=lambda _url, _body: None,
        weights_dir=_ready_weights(tmp_path),
        workdir=tmp_path / "work-headers",
    )

    assert len(put_calls) == 3
    by_key = {call["Key"]: call for call in put_calls}
    assert set(by_key.keys()) == {
        "avatars/harshal/v2/head.zip",
        "avatars/harshal/v2/iris_occlusion.json",
        "avatars/harshal/v2/preview.webp",
    }
    for call in put_calls:
        assert call["Bucket"] == "parame-public"
        assert call["CacheControl"] == IMMUTABLE_CACHE_CONTROL

    assert by_key["avatars/harshal/v2/head.zip"]["ContentType"] == "application/zip"
    assert by_key["avatars/harshal/v2/iris_occlusion.json"]["ContentType"] == "application/json"
    assert by_key["avatars/harshal/v2/preview.webp"]["ContentType"] == "image/webp"

    # Backward compatibility: R2Client.put_bytes omits CacheControl when not specified.
    r2.put_bytes("parame-private", "voice/harshal/refs/test.txt", b"ok", content_type="text/plain")
    assert "CacheControl" not in put_calls[-1]


def test_webhook_payload_contains_metrics_and_r2_keys(tmp_path):
    from gpu.build_face import run_build_face_pipeline
    from gpu.common import R2Client, post_webhook
    from routers.jobs import JobCompleteRequest
    from services.jobs import verify_signature

    secret = "build-face-webhook-secret"
    photo_key = "avatars/harshal/uploads/front.png"
    s3, _store, _ = _make_fake_r2({("parame-private", photo_key): _make_fake_png()})
    recorded: list[tuple[str, dict[str, Any]]] = []

    def _mock_handler(request: httpx.Request) -> httpx.Response:
        sig = request.headers.get("X-ParaMe-Signature")
        assert verify_signature(secret, request.content, sig) is True
        body = json.loads(request.content.decode("utf-8"))
        recorded.append((str(request.url), body))
        return httpx.Response(200, json={"ok": True})

    with httpx.Client(transport=httpx.MockTransport(_mock_handler)) as http_client:
        result = run_build_face_pipeline(
            job_id="job-metrics",
            handle="harshal",
            photo_key=photo_key,
            version=2,
            webhook_base_url="https://api.example.test",
            r2=R2Client(client=s3),
            photo_validator=_default_photo_validator,
            lam_runner=_make_fake_lam_runner(vertex_count=17321, extra_bytes=1024),
            runner=lambda _cmd, _cwd: None,
            webhook_fn=lambda url, body: post_webhook(url, body, secret=secret, client=http_client),
            weights_dir=_ready_weights(tmp_path),
            workdir=tmp_path / "work-metrics",
        )

    progress_events = [item for item in recorded if item[0].endswith("/progress")]
    complete_events = [item for item in recorded if item[0].endswith("/complete")]
    assert len(progress_events) >= 5
    progresses = [body["progress"] for _, body in progress_events]
    assert progresses == sorted(progresses)
    assert progresses[-1] == 1.0
    assert progress_events[-1][1]["stage"] == "done"

    assert len(complete_events) == 1
    complete_url, complete_body = complete_events[0]
    assert complete_url == "https://api.example.test/internal/jobs/job-metrics/complete"
    validated = JobCompleteRequest.model_validate(complete_body)
    assert validated.status == "completed"
    assert validated.provider == "modal"
    assert validated.units is not None and validated.units >= 0.0
    assert validated.est_cost_cents is not None and validated.est_cost_cents >= 0.0

    payload = validated.result
    assert payload is not None
    assert payload == result
    for required_key in ("n_splats", "bytes", "build_s", "est_cost_cents", "r2_key", "iris_key", "preview_key"):
        assert required_key in payload
    assert payload["kind"] == "splat"
    assert payload["handle"] == "harshal"
    assert payload["version"] == 2
    assert payload["n_splats"] == 17321
    assert payload["bytes"] > 0
    assert payload["build_s"] >= 0.0
    assert payload["est_cost_cents"] >= 0.0
    assert payload["r2_key"] == "avatars/harshal/v2/head.zip"
    assert payload["iris_key"] == "avatars/harshal/v2/iris_occlusion.json"
    assert payload["preview_key"] == "avatars/harshal/v2/preview.webp"
    assert payload["preview_size"] == [512, 640]


def test_path_traversal_and_invalid_inputs_rejected(tmp_path):
    from gpu.build_face import avatar_asset_keys, run_build_face_pipeline, validate_photo_key
    from gpu.common import R2Client

    s3, _, _ = _make_fake_r2()
    r2 = R2Client(client=s3)

    for bad_handle in ("../evil", "a/b", "a\\b", "has space", "", ".hidden"):
        with pytest.raises(ValueError):
            avatar_asset_keys(bad_handle, 1)
        with pytest.raises(ValueError):
            run_build_face_pipeline(
                job_id="j1",
                handle=bad_handle,
                photo_key="avatars/harshal/uploads/front.png",
                version=1,
                r2=r2,
            )

    for bad_version in (0, -1, True, False, "1"):
        with pytest.raises(ValueError):
            avatar_asset_keys("harshal", bad_version)  # type: ignore[arg-type]

    for bad_key in (
        "",
        "/avatars/harshal/uploads/front.png",
        "avatars/harshal/uploads/front.png/",
        "avatars/harshal/../other/front.png",
        "avatars/other/uploads/front.png",
        "voice/harshal/takes/consent.wav",
        "avatars/harshal/uploads\\front.png",
        "avatars/harshal/uploads/a b.png",
        "avatars/harshal/uploads/a\x00.png",
    ):
        with pytest.raises(ValueError):
            validate_photo_key("harshal", bad_key)


def test_non_image_missing_and_oversized_photo_fail_with_webhook(tmp_path):
    from gpu.build_face import MAX_PHOTO_BYTES, PhotoValidationError, run_build_face_pipeline
    from gpu.common import R2Client

    photo_key = "avatars/harshal/uploads/front.png"
    weights_dir = _ready_weights(tmp_path)

    # 1. Missing photo -> FileNotFoundError + photo_not_found webhook
    s3_miss, _, puts_miss = _make_fake_r2()
    hooks_miss: list[dict[str, Any]] = []
    with pytest.raises(FileNotFoundError):
        run_build_face_pipeline(
            job_id="j-miss",
            handle="harshal",
            photo_key=photo_key,
            version=1,
            webhook_base_url="https://api.example.test",
            r2=R2Client(client=s3_miss),
            webhook_fn=lambda _u, b: hooks_miss.append(b),
            weights_dir=weights_dir,
            workdir=tmp_path / "w-miss",
        )
    assert puts_miss == []
    assert hooks_miss[-1]["status"] == "failed"
    assert hooks_miss[-1]["error"] == "photo_not_found"

    # 2. Non-image bytes -> PhotoValidationError + invalid_photo webhook
    s3_bad, _, puts_bad = _make_fake_r2({("parame-private", photo_key): b"not-an-image-payload"})
    hooks_bad: list[dict[str, Any]] = []
    with pytest.raises(PhotoValidationError):
        run_build_face_pipeline(
            job_id="j-bad",
            handle="harshal",
            photo_key=photo_key,
            version=1,
            webhook_base_url="https://api.example.test",
            r2=R2Client(client=s3_bad),
            webhook_fn=lambda _u, b: hooks_bad.append(b),
            weights_dir=weights_dir,
            workdir=tmp_path / "w-bad",
        )
    assert puts_bad == []
    assert hooks_bad[-1]["status"] == "failed"
    assert hooks_bad[-1]["error"] == "invalid_photo"

    # 3. Oversized photo (> 10 MiB) -> PhotoValidationError + invalid_photo webhook
    s3_huge, _, puts_huge = _make_fake_r2(
        {("parame-private", photo_key): _make_fake_png() + (b"\x00" * (MAX_PHOTO_BYTES + 1))}
    )
    hooks_huge: list[dict[str, Any]] = []
    with pytest.raises(PhotoValidationError):
        run_build_face_pipeline(
            job_id="j-huge",
            handle="harshal",
            photo_key=photo_key,
            version=1,
            webhook_base_url="https://api.example.test",
            r2=R2Client(client=s3_huge),
            webhook_fn=lambda _u, b: hooks_huge.append(b),
            weights_dir=weights_dir,
            workdir=tmp_path / "w-huge",
        )
    assert puts_huge == []
    assert hooks_huge[-1]["status"] == "failed"
    assert hooks_huge[-1]["error"] == "invalid_photo"


def test_missing_or_invalid_iris_and_preview_fail_with_webhook(tmp_path):
    from gpu.build_face import run_build_face_pipeline
    from gpu.common import R2Client

    photo_key = "avatars/harshal/uploads/front.png"
    weights_dir = _ready_weights(tmp_path)

    # 1. Missing iris_occlusion.json is optional: succeeds with iris_key=None and skips R2 upload.
    s3_no_iris, _, puts_no_iris = _make_fake_r2({("parame-private", photo_key): _make_fake_png()})
    hooks_no_iris: list[dict[str, Any]] = []
    res_no_iris = run_build_face_pipeline(
        job_id="j-no-iris",
        handle="harshal",
        photo_key=photo_key,
        version=1,
        webhook_base_url="https://api.example.test",
        r2=R2Client(client=s3_no_iris),
        photo_validator=_default_photo_validator,
        lam_runner=_make_fake_lam_runner(write_iris=False),
        webhook_fn=lambda _u, b: hooks_no_iris.append(b),
        weights_dir=weights_dir,
        workdir=tmp_path / "w-no-iris",
    )
    uploaded_keys = {call["Key"] for call in puts_no_iris}
    assert uploaded_keys == {
        "avatars/harshal/v1/head.zip",
        "avatars/harshal/v1/preview.webp",
    }
    assert res_no_iris["iris_key"] is None
    assert hooks_no_iris[-1]["status"] == "completed"
    assert hooks_no_iris[-1]["result"]["iris_key"] is None

    # 2. Invalid iris_occlusion.json (NaN / empty dict)
    for idx, bad_json in enumerate(('{"left_eye": NaN}', "{}")):
        s3_bad_iris, _, puts_bad_iris = _make_fake_r2({("parame-private", photo_key): _make_fake_png()})
        hooks_bad_iris: list[dict[str, Any]] = []
        with pytest.raises(ValueError):
            run_build_face_pipeline(
                job_id=f"j-bad-iris-{idx}",
                handle="harshal",
                photo_key=photo_key,
                version=1,
                webhook_base_url="https://api.example.test",
                r2=R2Client(client=s3_bad_iris),
                photo_validator=_default_photo_validator,
                lam_runner=_make_fake_lam_runner(iris_content=bad_json),
                webhook_fn=lambda _u, b: hooks_bad_iris.append(b),
                weights_dir=weights_dir,
                workdir=tmp_path / f"w-bad-iris-{idx}",
            )
        assert puts_bad_iris == []
        assert hooks_bad_iris[-1]["status"] == "failed"
        assert hooks_bad_iris[-1]["error"] == "invalid_iris_occlusion"

    # 3. Valid non-512x640 WebP preview IS routed through preview_renderer to resize cleanly.
    s3_resize, store_resize, _ = _make_fake_r2({("parame-private", photo_key): _make_fake_png()})
    resize_calls: list[tuple[Path, int, int]] = []

    def _resize_preview(_zip: Path, src_img: Path, out_img: Path, w: int, h: int) -> None:
        resize_calls.append((src_img, w, h))
        out_img.write_bytes(_make_fake_webp(w, h))

    res_resized = run_build_face_pipeline(
        job_id="j-resize-prev",
        handle="harshal",
        photo_key=photo_key,
        version=2,
        webhook_base_url="https://api.example.test",
        r2=R2Client(client=s3_resize),
        photo_validator=_default_photo_validator,
        lam_runner=_make_fake_lam_runner(preview_bytes=_make_fake_webp(256, 256)),
        preview_renderer=_resize_preview,
        webhook_fn=lambda _u, _b: None,
        weights_dir=weights_dir,
        workdir=tmp_path / "w-resize-prev",
    )
    assert len(resize_calls) == 1
    assert resize_calls[0][1:] == (512, 640)
    assert res_resized["preview_size"] == [512, 640]
    assert ("parame-public", "avatars/harshal/v2/preview.webp") in store_resize

    # 4. Renderer leaving wrong dimensions (256x256) and corrupt non-WebP bytes both fail loudly.
    s3_still_wrong, _, puts_still_wrong = _make_fake_r2({("parame-private", photo_key): _make_fake_png()})
    hooks_still_wrong: list[dict[str, Any]] = []
    with pytest.raises(ValueError, match="512x640"):
        run_build_face_pipeline(
            job_id="j-bad-prev-dim",
            handle="harshal",
            photo_key=photo_key,
            version=1,
            webhook_base_url="https://api.example.test",
            r2=R2Client(client=s3_still_wrong),
            photo_validator=_default_photo_validator,
            lam_runner=_make_fake_lam_runner(preview_bytes=_make_fake_webp(256, 256)),
            preview_renderer=lambda _z, _s, out, _w, _h: out.write_bytes(_make_fake_webp(256, 256)),
            webhook_fn=lambda _u, b: hooks_still_wrong.append(b),
            weights_dir=weights_dir,
            workdir=tmp_path / "w-bad-prev-dim",
        )
    assert puts_still_wrong == []
    assert hooks_still_wrong[-1]["status"] == "failed"
    assert hooks_still_wrong[-1]["error"] == "invalid_preview"

    s3_corrupt, _, puts_corrupt = _make_fake_r2({("parame-private", photo_key): _make_fake_png()})
    hooks_corrupt: list[dict[str, Any]] = []
    with pytest.raises(ValueError):
        run_build_face_pipeline(
            job_id="j-bad-prev-corrupt",
            handle="harshal",
            photo_key=photo_key,
            version=1,
            webhook_base_url="https://api.example.test",
            r2=R2Client(client=s3_corrupt),
            photo_validator=_default_photo_validator,
            lam_runner=_make_fake_lam_runner(preview_bytes=b"not-a-webp"),
            preview_renderer=lambda *_args: pytest.fail("corrupt preview must fail before renderer"),
            webhook_fn=lambda _u, b: hooks_corrupt.append(b),
            weights_dir=weights_dir,
            workdir=tmp_path / "w-bad-prev-corrupt",
        )
    assert puts_corrupt == []
    assert hooks_corrupt[-1]["status"] == "failed"
    assert hooks_corrupt[-1]["error"] == "invalid_preview"


def test_lam_weights_sentinel_and_volume_commit(tmp_path):
    from gpu.build_face import LAM_ASSETS_SENTINEL, LAM_MODEL_SENTINEL, ensure_lam_weights

    weights_dir = tmp_path / "weights"
    commits: list[str] = []
    downloads: list[tuple[Path, Path]] = []
    fake_volume = SimpleNamespace(commit=lambda: commits.append("committed"))

    def _download(assets_dir: Path, model_dir: Path) -> None:
        downloads.append((assets_dir, model_dir))
        assets_dir.mkdir(parents=True, exist_ok=True)
        model_dir.mkdir(parents=True, exist_ok=True)
        (assets_dir / LAM_ASSETS_SENTINEL).write_text("ok", encoding="utf-8")
        (model_dir / LAM_MODEL_SENTINEL).write_bytes(b"safetensors")

    # 1. Missing sentinels -> downloads and commits once
    ensure_lam_weights(weights_dir, volume=fake_volume, downloader=_download)
    assert len(downloads) == 1
    assert commits == ["committed"]

    # 2. Sentinels present -> skips download and commit
    ensure_lam_weights(weights_dir, volume=fake_volume, downloader=_download)
    assert len(downloads) == 1
    assert commits == ["committed"]

    # 3. Downloader missing sentinel -> raises RuntimeError without committing
    broken_weights = tmp_path / "broken-weights"
    with pytest.raises(RuntimeError, match="sentinel"):
        ensure_lam_weights(
            broken_weights,
            volume=fake_volume,
            downloader=lambda a, m: (a.mkdir(parents=True, exist_ok=True), m.mkdir(parents=True, exist_ok=True)),
        )
    assert commits == ["committed"]


def test_zip_slip_member_rejected(tmp_path):
    from gpu.build_face import count_zip_splats, optimize_zip_if_oversized

    evil_zip = tmp_path / "evil.zip"
    _write_lam_zip(
        evil_zip,
        vertex_count=100,
        extra_uncompressible_bytes=0,
        member_name="../../evil.ply",
    )
    with pytest.raises(ValueError, match="unsafe"):
        count_zip_splats(evil_zip)

    with pytest.raises(ValueError, match="unsafe"):
        optimize_zip_if_oversized(evil_zip, tmp_path / "out.zip", max_bytes=10)


def test_ensure_symlink_and_select_preview_candidate(tmp_path):
    from gpu.build_face import ensure_symlink, select_preview_candidate

    src_a = tmp_path / "src_a"
    src_b = tmp_path / "src_b"
    src_a.mkdir()
    src_b.mkdir()
    link = tmp_path / "lam" / "assets"

    # 1. Missing source fails loudly
    with pytest.raises(FileNotFoundError):
        ensure_symlink(tmp_path / "missing", link)

    # 2. Fresh symlink creation and idempotent valid re-check
    ensure_symlink(src_a, link)
    assert link.is_symlink() and link.resolve() == src_a.resolve()
    ensure_symlink(src_a, link)
    assert link.is_symlink() and link.resolve() == src_a.resolve()

    # 3. Wrong-target symlink is replaced
    ensure_symlink(src_b, link)
    assert link.is_symlink() and link.resolve() == src_b.resolve()

    # 4. Broken symlink is unlinked and relinked (no FileExistsError)
    broken = tmp_path / "lam" / "broken_link"
    broken.symlink_to(tmp_path / "does_not_exist")
    ensure_symlink(src_a, broken)
    assert broken.is_symlink() and broken.resolve() == src_a.resolve()

    # 5. Real directory collision fails loudly instead of silently skipping or deleting
    real_dir = tmp_path / "lam" / "real_assets"
    real_dir.mkdir(parents=True)
    with pytest.raises(RuntimeError, match="non-symlink"):
        ensure_symlink(src_a, real_dir)

    # 6. select_preview_candidate ignores nested textures/debug/non-canonical files
    out_dir = tmp_path / "lam_out"
    (out_dir / "textures").mkdir(parents=True)
    (out_dir / "debug").mkdir(parents=True)
    (out_dir / "textures" / "albedo.png").write_bytes(_make_fake_png())
    (out_dir / "debug" / "preview.png").write_bytes(_make_fake_png())
    (out_dir / "intermediate_001.png").write_bytes(_make_fake_png())
    assert select_preview_candidate(out_dir) is None

    (out_dir / "render.png").write_bytes(_make_fake_png())
    assert select_preview_candidate(out_dir) == out_dir / "render.png"

    (out_dir / "front.webp").write_bytes(_make_fake_webp(512, 640))
    assert select_preview_candidate(out_dir) == out_dir / "front.webp"

    (out_dir / "preview.png").write_bytes(_make_fake_png())
    assert select_preview_candidate(out_dir) == out_dir / "preview.png"


def test_app_registration_and_pinned_upstream_metadata(monkeypatch):
    from gpu import app as gpu_app
    from gpu.build_face import (
        BUILD_FACE_RESOURCE_CONFIG,
        LAM_COMMIT_SHA,
        LAM_LICENSE,
        LAM_REPO_URL,
        SPLAT_TRANSFORM_COMMIT_SHA,
        SPLAT_TRANSFORM_LICENSE,
        SPLAT_TRANSFORM_PACKAGE,
        SPLAT_TRANSFORM_VERSION,
        build_face_image,
        build_lam_export_script,
        register_build_face_fn,
    )

    assert gpu_app.BUILD_FACE_CONFIG == {"gpu": ["A10G", "L4"], "timeout": 600}
    assert BUILD_FACE_RESOURCE_CONFIG == {"gpu": ["A10G", "L4"], "timeout": 600}
    assert LAM_REPO_URL == "https://github.com/aigc3d/LAM.git"
    assert HEX40_RE.match(LAM_COMMIT_SHA)
    assert LAM_LICENSE == "Apache-2.0"
    assert SPLAT_TRANSFORM_PACKAGE == "@playcanvas/splat-transform"
    assert SEMVER_RE.match(SPLAT_TRANSFORM_VERSION)
    assert HEX40_RE.match(SPLAT_TRANSFORM_COMMIT_SHA)
    assert SPLAT_TRANSFORM_LICENSE == "MIT"

    # Export wrapper must compile cleanly and reference OAC export steps (never fake iris JSON).
    wrapper_src = build_lam_export_script()
    compile(wrapper_src, "_export_lam_oac.py", "exec")
    assert "generate_glb" in wrapper_src
    assert "offset.ply" in wrapper_src
    assert "head.zip" in wrapper_src
    assert "iris_occlusion.json" not in wrapper_src

    third_party = (REPO_ROOT / "gpu" / "THIRD_PARTY.md").read_text(encoding="utf-8")
    assert "aigc3d/LAM" in third_party
    assert LAM_COMMIT_SHA in third_party
    assert "Apache-2.0" in third_party
    assert "@playcanvas/splat-transform" in third_party
    assert SPLAT_TRANSFORM_VERSION in third_party
    assert SPLAT_TRANSFORM_COMMIT_SHA in third_party
    assert "MIT" in third_party

    # Verify lazy registration + pinned Node 22 / CUDA 12.1 LAM / Blender / FBX guard.
    captured_decorator: dict[str, Any] = {}
    captured_commands: list[str] = []

    class _FakeImage:
        def apt_install(self, *_args: Any) -> _FakeImage:
            return self

        def env(self, _vars: dict[str, str]) -> _FakeImage:
            captured_commands.append(f"ENV:{sorted(_vars.items())}")
            return self

        def run_commands(self, *args: str) -> _FakeImage:
            captured_commands.extend(args)
            return self

        def add_local_python_source(self, *_args: Any) -> _FakeImage:
            return self

    class _FakeModal:
        class Image:
            @staticmethod
            def debian_slim(**_kwargs: Any) -> _FakeImage:
                return _FakeImage()

            @staticmethod
            def from_registry(*_args: Any, **_kwargs: Any) -> _FakeImage:
                return _FakeImage()

    class _FakeApp:
        def function(self, **kwargs: Any):
            captured_decorator.update(kwargs)
            return lambda fn: fn

    import subprocess

    # Import/registration safety: unset or non-HTTPS FBX_SDK_WHEEL_URL must NOT crash registration,
    # while the generated image-build shell command MUST fail loudly with an actionable error.
    fake_vol = object()
    fake_sec = object()
    monkeypatch.delenv("FBX_SDK_WHEEL_URL", raising=False)
    fn_unset = register_build_face_fn(_FakeApp(), _FakeModal(), fake_vol, fake_sec)
    assert callable(fn_unset)
    unset_fbx_cmd = captured_commands[-1]
    unset_proc = subprocess.run(["sh", "-c", unset_fbx_cmd], capture_output=True, text=True, check=False)
    assert unset_proc.returncode != 0
    assert "FBX_SDK_WHEEL_URL" in unset_proc.stderr

    captured_commands.clear()
    build_face_image(_FakeModal(), fbx_wheel_url="http://insecure.example.test/fbx.whl")
    http_fbx_cmd = captured_commands[-1]
    http_proc = subprocess.run(["sh", "-c", http_fbx_cmd], capture_output=True, text=True, check=False)
    assert http_proc.returncode != 0
    assert "FBX_SDK_WHEEL_URL" in http_proc.stderr

    captured_commands.clear()
    monkeypatch.setenv("FBX_SDK_WHEEL_URL", "https://example.test/fbx-2020.3.4-cp310.whl")
    fn = register_build_face_fn(_FakeApp(), _FakeModal(), fake_vol, fake_sec)
    assert callable(fn)
    assert captured_decorator["gpu"] == ["A10G", "L4"]
    assert captured_decorator["timeout"] == 600
    assert captured_decorator["volumes"] == {"/weights": fake_vol}
    assert captured_decorator["secrets"] == [fake_sec]

    joined_cmds = "\n".join(captured_commands)
    assert "deb.nodesource.com/setup_22.x" in joined_cmds
    assert f"{SPLAT_TRANSFORM_PACKAGE}@{SPLAT_TRANSFORM_VERSION}" in joined_cmds
    assert "blender-4.0.2-linux-x64.tar.xz" in joined_cmds
    assert "torch==2.3.0" in joined_cmds
    assert "xformers==0.0.26.post1" in joined_cmds
    assert "requirements.txt" in joined_cmds
    assert "FaceBoxesV2/utils && sh make.sh" in joined_cmds
    assert "/opt/lam_oac_template" in joined_cmds
    assert "https://example.test/fbx-2020.3.4-cp310.whl" in joined_cmds


def test_pure_blender_glb_fallback_and_granular_stages():
    from gpu.build_face import (
        PIPELINE_STAGES,
        STAGE_PROGRESS,
        build_lam_export_script,
        build_pure_blender_glb_script,
    )

    blender_src = build_pure_blender_glb_script()
    compile(blender_src, "_pure_blender_glb.py", "exec")
    assert "import_scene.fbx" in blender_src
    assert "export_scene.gltf" in blender_src
    assert "export_morph=True" in blender_src
    assert "vertex_order.json" in blender_src
    assert "KDTree" in blender_src

    lam_src = build_lam_export_script()
    compile(lam_src, "_export_lam_oac.py", "exec")
    assert "_pure_blender_glb.py" in lam_src
    assert "except ImportError:" in lam_src
    assert "PARAME_STAGE:loading_model" in lam_src
    assert "PARAME_STAGE:tracking_face" in lam_src
    assert "PARAME_STAGE:running_lam" in lam_src
    assert "PARAME_STAGE:exporting_mesh" in lam_src

    expected_order = (
        "downloading_photo",
        "validating_photo",
        "loading_model",
        "tracking_face",
        "running_lam",
        "exporting_mesh",
        "optimizing_splats",
        "rendering_preview",
        "uploading",
        "done",
    )
    assert PIPELINE_STAGES == expected_order
    progress_vals = [STAGE_PROGRESS[stage] for stage in PIPELINE_STAGES]
    assert progress_vals == sorted(progress_vals)
    assert progress_vals[-1] == 1.0


def test_build_face_rejects_unimplemented_wp5_modes():
    from gpu.build_face import run_build_face_pipeline

    for bad_mode in ("flashavatar_mv", "hravatar_relight", "da3_fast"):
        with pytest.raises(ValueError, match="Unsupported build mode"):
            run_build_face_pipeline(
                job_id="job-mode",
                handle="harshal",
                photo_key="avatars/harshal/uploads/front.png",
                version=1,
                mode=bad_mode,
            )
