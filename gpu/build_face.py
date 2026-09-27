"""Modal GPU 3D face build pipeline (`build_face`: `aigc3d/LAM` + `@playcanvas/splat-transform`).

Orchestrates pinned upstream open-source tools directly with zero custom binary format:
- `aigc3d/LAM` (Apache-2.0): single-image Gaussian head builder exporting native LAM `.zip`
  compatible with `aigc3d/LAM_WebRender` (`gaussian-splat-renderer-for-lam`)
- `@playcanvas/splat-transform` (MIT): CLI invoked only when raw exported zip > 6 MiB to prune
  NaN/low-opacity Gaussians and excess spherical harmonic bands before repacking

All heavy/cloud dependencies (`modal`, `huggingface_hub`, `PIL`) are imported lazily so
pure-Python orchestration and contract tests run cleanly without Modal, PyTorch, or GPU access.
"""

from __future__ import annotations

import json
import logging
import math
import os
import re
import shlex
import shutil
import stat
import struct
import subprocess
import tarfile
import tempfile
import time
import zipfile
from collections.abc import Callable, Sequence
from pathlib import Path, PurePosixPath
from typing import Any

from gpu.common import (
    WEIGHTS_MOUNT_PATH,
    R2Client,
    post_webhook,
    validate_handle,
    validate_r2_key,
    validate_version,
)

logger = logging.getLogger(__name__)

# Resolved directly via `git ls-remote https://github.com/aigc3d/LAM.git HEAD` on 2026-12-20.
LAM_REPO_URL = "https://github.com/aigc3d/LAM.git"
LAM_COMMIT_SHA = "339573649dd93df4cba8093a964e85a80d1b61f3"
LAM_LICENSE = "Apache-2.0"
LAM_HF_ASSETS_REPO = "3DAIGC/LAM-assets"
LAM_HF_MODEL_REPO = "3DAIGC/LAM-20K"
LAM_ASSETS_SENTINEL = ".ready"
LAM_MODEL_SENTINEL = "model.safetensors"
LAM_ROOT_DIR = "/opt/lam"
LAM_CONFIG_PATH = "configs/inference/lam-20k-8gpu.yaml"
LAM_OAC_TEMPLATE_DIR = "/opt/lam_oac_template"
LAM_TEMPLATE_SKIN_GLB_KEY = "avatars/_templates/lam_skin_template.glb"
LAM_BLENDER_BIN = "/usr/local/bin/blender"
LAM_BLENDER_VERSION = "4.0.2"
LAM_BLENDER_URL = f"https://download.blender.org/release/Blender4.0/blender-{LAM_BLENDER_VERSION}-linux-x64.tar.xz"
LAM_SAMPLE_OAC_URL = "https://virutalbuy-public.oss-cn-hangzhou.aliyuncs.com/share/aigc3d/data/LAM/sample_oac.tar"
NODE_MAJOR_VERSION = 22

# Resolved via `npm view @playcanvas/splat-transform` (`engines: { node: '>=22.0.0' }`)
# and `git ls-remote` tag v3.13.1^{} on 2026-12-20.
SPLAT_TRANSFORM_PACKAGE = "@playcanvas/splat-transform"
SPLAT_TRANSFORM_VERSION = "3.13.1"
SPLAT_TRANSFORM_REPO_URL = "https://github.com/playcanvas/splat-transform.git"
SPLAT_TRANSFORM_COMMIT_SHA = "6a750f9a468ec3560a86a37d137d4132f6167938"
SPLAT_TRANSFORM_LICENSE = "MIT"
SPLAT_TRANSFORM_BIN = "splat-transform"

BUILD_FACE_RESOURCE_CONFIG: dict[str, Any] = {
    "gpu": ["A10G", "L4"],
    "timeout": 600,
}

# Conservative Modal L4 estimate (~$0.80/hr); verify against live Modal pricing before billing.
MODAL_L4_CENTS_PER_HOUR = 80.0
MODAL_L4_CENTS_PER_SECOND = MODAL_L4_CENTS_PER_HOUR / 3600.0

MAX_HEAD_ZIP_BYTES = 6 * 1024 * 1024
MAX_PHOTO_BYTES = 10 * 1024 * 1024
MIN_FACE_SIDE_PX = 256
PREVIEW_WIDTH = 512
PREVIEW_HEIGHT = 640
IMMUTABLE_CACHE_CONTROL = "public, max-age=31536000, immutable"
SUBPROCESS_TIMEOUT_SECONDS = 480

# Progressive @playcanvas/splat-transform v3.13.1 pruning passes (-V opacity uses linear opacity).
_PRUNE_PASSES: tuple[tuple[str, ...], ...] = (
    ("-N", "-H", "1", "-V", "opacity,gte,0.05"),
    ("-N", "-H", "0", "-V", "opacity,gte,0.10"),
    ("-N", "-H", "0", "-V", "opacity,gte,0.15", "-d", "70%"),
)

_PLY_VERTEX_RE = re.compile(rb"^element vertex (\d+)\r?$", re.MULTILINE)
_PREVIEW_CANDIDATE_STEMS: tuple[str, ...] = ("preview", "front", "render")
_PREVIEW_CANDIDATE_EXTS: tuple[str, ...] = (".webp", ".png", ".jpg", ".jpeg")

PIPELINE_STAGES: tuple[str, ...] = (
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

STAGE_PROGRESS: dict[str, float] = {
    "downloading_photo": 0.08,
    "validating_photo": 0.16,
    "loading_model": 0.26,
    "tracking_face": 0.40,
    "running_lam": 0.56,
    "exporting_mesh": 0.70,
    "optimizing_splats": 0.80,
    "rendering_preview": 0.88,
    "uploading": 0.94,
    "done": 1.00,
}

STAGE_MARKER_PREFIX = "PARAME_STAGE:"

RunnerFn = Callable[[Sequence[str], Path | None], Any]
WebhookFn = Callable[[str, dict[str, Any]], Any]
PhotoValidatorFn = Callable[[Path, Path], dict[str, Any]]
WeightsDownloaderFn = Callable[[Path, Path], None]
LamRunnerFn = Callable[[Path, Path, Path, Path], dict[str, Path]]
PreviewRendererFn = Callable[[Path, Path, Path, int, int], None]


class PhotoValidationError(ValueError):
    """Raised when the uploaded frontal photo is empty, oversized, corrupt, or unsupported."""


class AssetBudgetExceededError(RuntimeError):
    """Raised when exported head.zip still exceeds MAX_HEAD_ZIP_BYTES after pruning passes."""


def estimate_modal_l4_cost_cents(elapsed_s: float) -> float:
    """Estimate Modal L4 GPU cost in cents from wall-clock elapsed seconds."""
    if not math.isfinite(elapsed_s) or elapsed_s < 0.0:
        return 0.0
    return round(elapsed_s * MODAL_L4_CENTS_PER_SECOND, 4)


def avatar_asset_keys(handle: str, version: int) -> tuple[str, str, str]:
    """Return R2 public keys for `(head.zip, iris_occlusion.json, preview.webp)`."""
    clean_handle = validate_handle(handle)
    clean_version = validate_version(version)
    prefix = f"avatars/{clean_handle}/v{clean_version}"
    return (
        validate_r2_key(f"{prefix}/head.zip"),
        validate_r2_key(f"{prefix}/iris_occlusion.json"),
        validate_r2_key(f"{prefix}/preview.webp"),
    )


def validate_photo_key(handle: str, photo_key: str) -> str:
    """Validate `photo_key` is safe and scoped to `avatars/{handle}/` in private R2."""
    clean_handle = validate_handle(handle)
    clean_key = validate_r2_key(photo_key)
    expected_prefix = f"avatars/{clean_handle}/"
    if not clean_key.startswith(expected_prefix):
        raise ValueError(f"photo_key must reside under {expected_prefix}")
    return clean_key


def detect_image_format(data: bytes) -> str | None:
    """Detect JPEG, PNG, or WebP from leading magic bytes."""
    if data.startswith(b"\xff\xd8\xff"):
        return "jpeg"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    return None


def parse_webp_dimensions(data: bytes) -> tuple[int, int]:
    """Parse `(width, height)` from a RIFF/WEBP container (VP8X, VP8L, or VP8)."""
    if len(data) < 20 or data[:4] != b"RIFF" or data[8:12] != b"WEBP":
        raise ValueError("Preview file is not a valid WebP image")

    offset = 12
    total_len = len(data)
    while offset + 8 <= total_len:
        fourcc = data[offset : offset + 4]
        chunk_size = struct.unpack("<I", data[offset + 4 : offset + 8])[0]
        payload_start = offset + 8
        payload_end = payload_start + chunk_size
        if payload_end > total_len:
            raise ValueError("Truncated WebP chunk")
        payload = data[payload_start:payload_end]

        if fourcc == b"VP8X" and len(payload) >= 10:
            width = int.from_bytes(payload[4:7], "little") + 1
            height = int.from_bytes(payload[7:10], "little") + 1
            return (width, height)
        if fourcc == b"VP8L" and len(payload) >= 5 and payload[0] == 0x2F:
            b0, b1, b2, b3 = payload[1], payload[2], payload[3], payload[4]
            width = 1 + (b0 | ((b1 & 0x3F) << 8))
            height = 1 + ((b1 >> 6) | (b2 << 2) | ((b3 & 0x0F) << 10))
            return (width, height)
        if fourcc == b"VP8 " and len(payload) >= 10 and payload[3:6] == b"\x9d\x01\x2a":
            width = int.from_bytes(payload[6:8], "little") & 0x3FFF
            height = int.from_bytes(payload[8:10], "little") & 0x3FFF
            return (width, height)

        offset = payload_end + (chunk_size & 1)

    raise ValueError("WebP image does not contain a readable dimension header")


def _validate_zip_members(zf: zipfile.ZipFile) -> list[zipfile.ZipInfo]:
    """Reject traversal paths, absolute names, backslashes, NUL bytes, and symlinks."""
    infos = zf.infolist()
    for info in infos:
        name = info.filename
        if "\x00" in name or "\\" in name or name.startswith("/"):
            raise ValueError(f"Zip archive contains unsafe member path: {name!r}")
        pure = PurePosixPath(name)
        if pure.is_absolute() or ".." in pure.parts:
            raise ValueError(f"Zip archive contains unsafe member path: {name!r}")
        mode = info.external_attr >> 16
        if stat.S_ISLNK(mode):
            raise ValueError(f"Zip archive contains unsafe symlink member: {name!r}")
    return infos


def _find_primary_ply_info(infos: Sequence[zipfile.ZipInfo]) -> zipfile.ZipInfo | None:
    ply_infos = [
        info for info in infos if not info.is_dir() and info.filename.lower().endswith(".ply")
    ]
    if not ply_infos:
        return None
    for info in ply_infos:
        if PurePosixPath(info.filename).name == "offset.ply":
            return info
    return max(ply_infos, key=lambda info: info.file_size)


def count_zip_splats(zip_path: Path) -> int:
    """Read `element vertex <N>` from the primary `.ply` header inside a LAM `.zip`."""
    with zipfile.ZipFile(zip_path, "r") as zf:
        infos = _validate_zip_members(zf)
        ply_info = _find_primary_ply_info(infos)
        if ply_info is None:
            raise ValueError("head.zip does not contain a .ply splat file")
        with zf.open(ply_info, "r") as ply_fh:
            header_bytes = ply_fh.read(16384)
    header_end = header_bytes.find(b"end_header")
    if header_end == -1:
        raise ValueError(f"PLY member {ply_info.filename!r} is missing end_header")
    match = _PLY_VERTEX_RE.search(header_bytes[:header_end])
    if match is None:
        raise ValueError(f"PLY member {ply_info.filename!r} is missing element vertex count")
    count = int(match.group(1))
    if count <= 0:
        raise ValueError(f"PLY member {ply_info.filename!r} has non-positive vertex count")
    return count


def _default_runner(
    cmd: Sequence[str],
    cwd: Path | None = None,
    *,
    on_stdout_line: Callable[[str], None] | None = None,
) -> subprocess.CompletedProcess[str]:
    sub_env = {
        **os.environ,
        "PYTHONUTF8": "1",
        "LC_ALL": "C.UTF-8",
        "LANG": "C.UTF-8",
    }
    if on_stdout_line is None:
        proc = subprocess.run(
            list(cmd),
            cwd=str(cwd) if cwd is not None else None,
            env=sub_env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            check=False,
            timeout=SUBPROCESS_TIMEOUT_SECONDS,
        )
        if proc.returncode != 0:
            stderr_tail = (proc.stderr or "").strip()[-1000:]
            logger.error("Subprocess failed rc=%s cmd=%s stderr=%s", proc.returncode, cmd[0], stderr_tail)
            raise RuntimeError(
                f"Face build command failed: {cmd[0]} (exit {proc.returncode})"
                + (f": {stderr_tail}" if stderr_tail else "")
            )
        return proc

    proc_io = subprocess.Popen(
        list(cmd),
        cwd=str(cwd) if cwd is not None else None,
        env=sub_env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        bufsize=1,
    )
    stdout_lines: list[str] = []
    start = time.monotonic()
    assert proc_io.stdout is not None
    try:
        for line in proc_io.stdout:
            stdout_lines.append(line)
            on_stdout_line(line.rstrip("\r\n"))
            if (time.monotonic() - start) > SUBPROCESS_TIMEOUT_SECONDS:
                proc_io.kill()
                raise RuntimeError(f"Face build command timed out: {cmd[0]}")
        remaining = max(1.0, SUBPROCESS_TIMEOUT_SECONDS - (time.monotonic() - start))
        stderr_text = proc_io.stderr.read() if proc_io.stderr is not None else ""
        rc = proc_io.wait(timeout=remaining)
    except Exception:
        if proc_io.poll() is None:
            proc_io.kill()
        raise
    stdout_text = "".join(stdout_lines)
    if rc != 0:
        stderr_tail = stderr_text.strip()[-1000:]
        logger.error("Subprocess failed rc=%s cmd=%s stderr=%s", rc, cmd[0], stderr_tail)
        raise RuntimeError(
            f"Face build command failed: {cmd[0]} (exit {rc})"
            + (f": {stderr_tail}" if stderr_tail else "")
        )
    return subprocess.CompletedProcess(list(cmd), rc, stdout_text, stderr_text)


def _default_photo_validator(photo_path: Path, aligned_path: Path) -> dict[str, Any]:
    """Validate resolution/EXIF orientation, check frontal face via OpenCV if installed, and save PNG.

    Note: `aigc3d/LAM`'s `FlameTrackingSingleImage` performs the final 68-keypoint FLAME alignment.
    """
    from PIL import Image, ImageOps  # type: ignore[import-not-found]

    try:
        with Image.open(photo_path) as img:
            transposed = ImageOps.exif_transpose(img).convert("RGB")
            width, height = transposed.size
            if min(width, height) < MIN_FACE_SIDE_PX:
                raise PhotoValidationError(
                    f"Photo dimensions {width}x{height} are below minimum {MIN_FACE_SIDE_PX}px"
                )
            src_format = (img.format or "unknown").lower()
    except PhotoValidationError:
        raise
    except Exception as exc:
        raise PhotoValidationError("Uploaded photo could not be decoded") from exc

    face_detected: bool | None = None
    try:
        import cv2  # type: ignore[import-not-found]
        import numpy as np  # type: ignore[import-not-found]
    except ImportError:
        logger.warning("OpenCV not installed; skipping pre-LAM frontal face check")
    else:
        gray = cv2.cvtColor(np.asarray(transposed), cv2.COLOR_RGB2GRAY)
        cascade = cv2.CascadeClassifier(
            cv2.data.haarcascades + "haarcascade_frontalface_default.xml"
        )
        faces = cascade.detectMultiScale(gray, scaleFactor=1.1, minNeighbors=5, minSize=(80, 80))
        if len(faces) == 0:
            raise PhotoValidationError("No frontal face detected in uploaded photo")
        face_detected = True
        x, y, w, h = max(faces, key=lambda rect: int(rect[2]) * int(rect[3]))
        cx, cy = x + (w / 2.0), y + (h / 2.0)
        half = max(w, h) * 1.1
        left = max(0, int(round(cx - half)))
        top = max(0, int(round(cy - half)))
        right = min(width, int(round(cx + half)))
        bottom = min(height, int(round(cy + half)))
        if min(right - left, bottom - top) >= MIN_FACE_SIDE_PX:
            transposed = transposed.crop((left, top, right, bottom))
            width, height = transposed.size

    aligned_path.parent.mkdir(parents=True, exist_ok=True)
    transposed.save(aligned_path, format="PNG")
    return {"width": width, "height": height, "format": src_format, "face_detected": face_detected}


def _default_weights_downloader(assets_dir: Path, model_dir: Path) -> None:
    """Download `3DAIGC/LAM-assets` and `3DAIGC/LAM-20K` checkpoints onto the weights volume."""
    from huggingface_hub import hf_hub_download, snapshot_download  # type: ignore[import-not-found]

    if not (assets_dir / LAM_ASSETS_SENTINEL).exists():
        assets_dir.mkdir(parents=True, exist_ok=True)
        for tar_name in ("LAM_assets.tar", "thirdparty_models.tar"):
            archive = Path(hf_hub_download(repo_id=LAM_HF_ASSETS_REPO, filename=tar_name))
            with tarfile.open(archive, "r:*") as tf:
                tf.extractall(path=assets_dir, filter="data")
        (assets_dir / LAM_ASSETS_SENTINEL).write_text("ok\n", encoding="utf-8")

    if not (model_dir / LAM_MODEL_SENTINEL).exists():
        model_dir.mkdir(parents=True, exist_ok=True)
        snapshot_download(repo_id=LAM_HF_MODEL_REPO, local_dir=str(model_dir))


def ensure_lam_weights(
    weights_dir: Path,
    *,
    volume: Any | None = None,
    downloader: WeightsDownloaderFn | None = None,
) -> tuple[Path, Path]:
    """Ensure LAM assets & checkpoint exist on `parame-weights`; commit only on fresh download."""
    assets_dir = weights_dir / "lam" / "assets"
    model_dir = weights_dir / "lam" / "lam-20k" / "step_045500"
    assets_sentinel = assets_dir / LAM_ASSETS_SENTINEL
    model_sentinel = model_dir / LAM_MODEL_SENTINEL

    had_both = assets_sentinel.exists() and model_sentinel.exists()
    if had_both:
        return (assets_dir, model_dir)

    fetch = downloader if downloader is not None else _default_weights_downloader
    fetch(assets_dir, model_dir)
    if not (assets_sentinel.exists() and model_sentinel.exists()):
        raise RuntimeError(
            "LAM weights download finished without creating required sentinel files "
            f"({LAM_ASSETS_SENTINEL}, {LAM_MODEL_SENTINEL})"
        )
    if volume is not None and callable(getattr(volume, "commit", None)):
        volume.commit()
    return (assets_dir, model_dir)


def ensure_symlink(src: Path, dst: Path) -> None:
    """Ensure `dst` is a valid symlink pointing to `src`; fail loudly on real-path collisions."""
    if not src.exists():
        raise FileNotFoundError(f"Required asset source does not exist: {src}")
    if dst.is_symlink():
        if dst.resolve(strict=False) == src.resolve(strict=False) and dst.exists():
            return
        dst.unlink()
    elif dst.exists():
        raise RuntimeError(
            f"Refusing to overwrite existing non-symlink path {dst} when linking to {src}"
        )
    dst.parent.mkdir(parents=True, exist_ok=True)
    dst.symlink_to(src)


def select_preview_candidate(out_dir: Path) -> Path | None:
    """Select only canonical top-level preview image files, ignoring nested textures/debug dirs."""
    if not out_dir.exists():
        return None
    for stem in _PREVIEW_CANDIDATE_STEMS:
        for ext in _PREVIEW_CANDIDATE_EXTS:
            candidate = out_dir / f"{stem}{ext}"
            if candidate.is_file():
                return candidate
    return None


def patch_skin_glb_positions(
    template_glb_path: Path,
    shaped_obj_path: Path,
    output_glb_path: Path,
    vertex_order_path: Path,
) -> dict[str, Any]:
    """Patch a canonical glTF 2.0 `skin.glb` base `POSITION` buffer from `nature.obj`.

    Preserves all morph target deltas (ARKit blendshapes), skeleton joints, skin weights,
    and inverse bind matrices bit-for-bit, centers `nature.obj` onto the template head
    position (keeping FLAME Y-up alignment without dropping the head to y=0), updates
    accessor `min`/`max`, and writes `vertex_order.json` sorted ascending by Y (`v[1]`,
    matching upstream `tools/generateVertexIndices.py` after +90deg X rotation).
    """
    raw = template_glb_path.read_bytes()
    if len(raw) < 28:
        raise ValueError("Template GLB is truncated")
    magic, version, _total_len = struct.unpack_from("<III", raw, 0)
    if magic != 0x46546C67 or version != 2:
        raise ValueError("Template skin file is not a valid glTF 2.0 binary (.glb)")

    json_len, json_type = struct.unpack_from("<II", raw, 12)
    if json_type != 0x4E4F534A:
        raise ValueError("Template GLB missing JSON chunk")
    json_end = 20 + json_len
    gltf = json.loads(raw[20:json_end].decode("utf-8"))

    if json_end + 8 > len(raw):
        raise ValueError("Template GLB missing BIN chunk")
    bin_len, bin_type = struct.unpack_from("<II", raw, json_end)
    if bin_type != 0x004E4942:
        raise ValueError("Template GLB second chunk is not BIN")
    bin_start = json_end + 8
    bin_buf = bytearray(raw[bin_start : bin_start + bin_len])

    prim = gltf["meshes"][0]["primitives"][0]
    acc = gltf["accessors"][prim["attributes"]["POSITION"]]
    if acc.get("componentType") != 5126 or acc.get("type") != "VEC3":
        raise ValueError("Template GLB POSITION accessor must be float32 VEC3")
    expected_count = int(acc["count"])
    bv = gltf["bufferViews"][acc["bufferView"]]
    pos_offset = int(bv.get("byteOffset", 0)) + int(acc.get("byteOffset", 0))
    byte_stride = int(bv.get("byteStride", 12) or 12)

    shaped_verts: list[tuple[float, float, float]] = []
    with shaped_obj_path.open("r", encoding="utf-8", errors="ignore") as fh:
        for line in fh:
            if line.startswith("v "):
                parts = line.split()
                if len(parts) >= 4:
                    x, y, z = float(parts[1]), float(parts[2]), float(parts[3])
                    if not (math.isfinite(x) and math.isfinite(y) and math.isfinite(z)):
                        raise ValueError("Shaped OBJ mesh contains non-finite vertex coordinates")
                    shaped_verts.append((x, y, z))

    if len(shaped_verts) != expected_count:
        raise ValueError(
            f"Shaped OBJ vertex count {len(shaped_verts)} does not match template GLB {expected_count}"
        )

    tmpl_verts = [
        struct.unpack_from("<fff", bin_buf, pos_offset + i * byte_stride)
        for i in range(expected_count)
    ]
    tmpl_mean = [sum(v[c] for v in tmpl_verts) / expected_count for c in range(3)]
    shaped_mean = [sum(v[c] for v in shaped_verts) / expected_count for c in range(3)]
    shift = [tmpl_mean[c] - shaped_mean[c] for c in range(3)]

    new_verts: list[tuple[float, float, float]] = []
    for i, (sx, sy, sz) in enumerate(shaped_verts):
        nx, ny, nz = sx + shift[0], sy + shift[1], sz + shift[2]
        new_verts.append((nx, ny, nz))
        struct.pack_into("<fff", bin_buf, pos_offset + i * byte_stride, nx, ny, nz)

    acc["min"] = [float(min(v[c] for v in new_verts)) for c in range(3)]
    acc["max"] = [float(max(v[c] for v in new_verts)) for c in range(3)]

    json_bytes = json.dumps(gltf, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    json_pad = (4 - (len(json_bytes) % 4)) % 4
    json_bytes_padded = json_bytes + (b" " * json_pad)

    bin_pad = (4 - (len(bin_buf) % 4)) % 4
    bin_bytes_padded = bytes(bin_buf) + (b"\x00" * bin_pad)

    total_len = 12 + 8 + len(json_bytes_padded) + 8 + len(bin_bytes_padded)
    output_glb_path.parent.mkdir(parents=True, exist_ok=True)
    with output_glb_path.open("wb") as out_fh:
        out_fh.write(struct.pack("<III", 0x46546C67, 2, total_len))
        out_fh.write(struct.pack("<II", len(json_bytes_padded), 0x4E4F534A))
        out_fh.write(json_bytes_padded)
        out_fh.write(struct.pack("<II", len(bin_bytes_padded), 0x004E4942))
        out_fh.write(bin_bytes_padded)

    vertex_order = sorted(range(expected_count), key=lambda i: new_verts[i][1])
    vertex_order_path.parent.mkdir(parents=True, exist_ok=True)
    vertex_order_path.write_text(json.dumps(vertex_order), encoding="utf-8")

    return {
        "vertex_count": expected_count,
        "glb_bytes": total_len,
        "morph_targets": len(prim.get("targets", [])),
    }


def build_pure_blender_glb_script() -> str:
    """Return a headless Blender 4.0+ `bpy` script exporting `skin.glb` with zero Autodesk FBX SDK.

    Imports `template_file.fbx` via Blender's built-in importer, reads shaped FLAME vertices
    from `input_mesh` (`.obj`), applies vertex delta offsets to the Basis shape key and every
    ARKit blendshape key while preserving armature skin weights, writes `vertex_order.json`,
    and exports `skin.glb`.
    """
    return """
import json
import shutil
import sys
from pathlib import Path

import bpy
from mathutils import Vector
from mathutils.kdtree import KDTree

argv = sys.argv
if "--" not in argv:
    raise RuntimeError("Missing -- argument separator for Blender GLB exporter")
input_mesh_s, template_fbx_s, output_glb_s, vertex_order_out_s = argv[argv.index("--") + 1 : argv.index("--") + 5]
input_mesh = Path(input_mesh_s)
template_fbx = Path(template_fbx_s)
output_glb = Path(output_glb_s)
vertex_order_out = Path(vertex_order_out_s)


def _read_obj_vertices(obj_path: Path):
    verts = []
    with obj_path.open("r", encoding="utf-8", errors="ignore") as fh:
        for line in fh:
            if line.startswith("v "):
                parts = line.strip().split()
                if len(parts) >= 4:
                    verts.append(Vector((float(parts[1]), float(parts[2]), float(parts[3]))))
    return verts


bpy.ops.wm.read_factory_settings(use_empty=True)
bpy.ops.import_scene.fbx(filepath=str(template_fbx))

mesh_objs = [obj for obj in bpy.data.objects if obj.type == "MESH"]
if not mesh_objs:
    raise RuntimeError("template_file.fbx contained no mesh objects")

head_obj = max(
    mesh_objs,
    key=lambda o: (
        len(o.data.shape_keys.key_blocks) if (o.data.shape_keys and o.data.shape_keys.key_blocks) else 0,
        len(o.data.vertices),
    ),
)

shaped_verts = _read_obj_vertices(input_mesh)
if not shaped_verts:
    raise RuntimeError(f"Input mesh {input_mesh} contained no vertices")

mesh_data = head_obj.data
basis_blocks = mesh_data.shape_keys.key_blocks if (mesh_data.shape_keys and mesh_data.shape_keys.key_blocks) else None
if basis_blocks is not None and len(basis_blocks) > 0:
    basis_coords = [v.co.copy() for v in basis_blocks[0].data]
else:
    basis_coords = [v.co.copy() for v in mesh_data.vertices]

if len(shaped_verts) == len(basis_coords):
    deltas = [shaped_verts[i] - basis_coords[i] for i in range(len(basis_coords))]
    vertex_order = list(range(len(basis_coords)))
else:
    kd = KDTree(len(shaped_verts))
    for i, co in enumerate(shaped_verts):
        kd.insert(co, i)
    kd.balance()
    deltas = []
    vertex_order = []
    for base_co in basis_coords:
        co, idx, dist = kd.find(base_co)
        deltas.append((co - base_co) if dist < 0.05 else Vector((0.0, 0.0, 0.0)))
        vertex_order.append(int(idx))

if basis_blocks is not None and len(basis_blocks) > 0:
    for kb in basis_blocks:
        for i, delta in enumerate(deltas):
            kb.data[i].co = kb.data[i].co + delta
else:
    for i, delta in enumerate(deltas):
        mesh_data.vertices[i].co = mesh_data.vertices[i].co + delta

mesh_data.update()

# Write vertex_order.json sorted ascending by Z in Blender space (matching upstream tools/generateVertexIndices.py).
if basis_blocks is not None and len(basis_blocks) > 0:
    vertex_order = sorted(range(len(basis_blocks[0].data)), key=lambda i: float(basis_blocks[0].data[i].co.z))
else:
    vertex_order = sorted(range(len(mesh_data.vertices)), key=lambda i: float(mesh_data.vertices[i].co.z))

vertex_order_out.parent.mkdir(parents=True, exist_ok=True)
vertex_order_out.write_text(json.dumps(vertex_order), encoding="utf-8")

output_glb.parent.mkdir(parents=True, exist_ok=True)
bpy.ops.export_scene.gltf(
    filepath=str(output_glb),
    export_format="GLB",
    export_apply=False,
    export_morph=True,
    export_morph_normal=False,
    export_skins=True,
    export_texcoords=False,
    export_normals=False,
    export_colors=False,
    export_yup=True,
)
if not output_glb.is_file():
    raise RuntimeError("Blender GLB export completed without writing output file")
""".lstrip()


def build_lam_export_script() -> str:
    """Return the headless Python export wrapper mirroring `aigc3d/LAM` `app_lam.py` OAC export.

    Runs `FlameTrackingSingleImage` (with `detect_iris_landmarks=True`), `ModelLAM.infer_single_view`,
    writes `offset.ply`, converts shaped FLAME mesh to `skin.glb` via Autodesk FBX SDK when installed
    or pure Blender 4.0+ `bpy` fallback otherwise, copies `animation.glb` from `sample_oac`, packages
    `head.zip`, and saves the neutral first-frame render as `preview.png`.
    """
    return """
import os
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

for _extra_path in (os.getcwd(), "/opt/lam"):
    if _extra_path and _extra_path not in sys.path:
        sys.path.insert(0, _extra_path)

# SciPy >= 1.14 removed scipy.integrate.simps (renamed to simpson); LAM's landmark_detection imports simps.
import scipy.integrate as _scipy_integrate
if not hasattr(_scipy_integrate, "simps") and hasattr(_scipy_integrate, "simpson"):
    _scipy_integrate.simps = _scipy_integrate.simpson

# Python 3.11 removed inspect.getargspec and NumPy >= 1.24 removed scalar aliases used by chumpy (FLAME pickle).
import inspect as _inspect
if not hasattr(_inspect, "getargspec"):
    _inspect.getargspec = _inspect.getfullargspec

import numpy as np
import torch
from omegaconf import OmegaConf
from PIL import Image
from safetensors.torch import load_file

from lam.models import ModelLAM
from lam.runners.infer.head_utils import prepare_motion_seqs, preprocess_image
from tools.flame_tracking_single_image import FlameTrackingSingleImage

try:
    from tools.generateARKITGLBWithBlender import generate_glb
except Exception:
    generate_glb = None

config_path, model_dir, image_raw, out_dir_s, template_dir_s, blender_exec = sys.argv[1:7]
skip_glb_export = len(sys.argv) > 7 and sys.argv[7] == "--defer-glb"
out_dir = Path(out_dir_s)
template_dir = Path(template_dir_s)
out_dir.mkdir(parents=True, exist_ok=True)

print("PARAME_STAGE:loading_model", flush=True)
print(
    f"CUDA device={torch.cuda.get_device_name(0) if torch.cuda.is_available() else 'none'} "
    f"cap={torch.cuda.get_device_capability(0) if torch.cuda.is_available() else 'none'} "
    f"torch={torch.__version__}",
    flush=True,
)
cfg_train = OmegaConf.load(config_path)
cfg = OmegaConf.create({
    "source_size": cfg_train.dataset.source_image_res,
    "render_size": cfg_train.dataset.render_image.high,
    "model_name": model_dir,
})
cfg.merge_with(cfg_train)

model = ModelLAM(**cfg.model)
ckpt = load_file(os.path.join(model_dir, "model.safetensors"), device="cpu")
state_dict = model.state_dict()
for k, v in ckpt.items():
    if k in state_dict and state_dict[k].shape == v.shape:
        state_dict[k].copy_(v)
model.to("cuda").eval()

print("PARAME_STAGE:tracking_face", flush=True)
tracking_root = out_dir / "tracking"
flametracking = FlameTrackingSingleImage(
    output_dir=str(tracking_root),
    alignment_model_path="./model_zoo/flame_tracking_models/68_keypoints_model.pkl",
    vgghead_model_path="./model_zoo/flame_tracking_models/vgghead/vgg_heads_l.trcd",
    human_matting_path="./model_zoo/flame_tracking_models/matting/stylematte_synth.pt",
    facebox_model_path="./model_zoo/flame_tracking_models/FaceBoxesV2.pth",
    detect_iris_landmarks=True,
    args=cfg,
)
assert flametracking.preprocess(image_raw) == 0, "flametracking preprocess failed"
assert flametracking.optimize() == 0, "flametracking optimize failed"
rc, tracking_export_dir = flametracking.export()
assert rc == 0, "flametracking export failed"

print("PARAME_STAGE:running_lam", flush=True)
image_path = os.path.join(tracking_export_dir, "images/00000_00.png")
mask_path = os.path.join(tracking_export_dir, "fg_masks/00000_00.png")
image, _, _, shape_param = preprocess_image(
    image_path,
    mask_path=mask_path,
    intr=None,
    pad_ratio=0,
    bg_color=1.0,
    max_tgt_size=None,
    aspect_standard=1.0,
    enlarge_ratio=[1.0, 1.0],
    render_tgt_size=cfg.source_size,
    multiply=14,
    need_mask=True,
    get_shape_param=True,
)

motion_seqs_dir = os.environ.get(
    "LAM_MOTION_SEQ_DIR",
    "./assets/sample_motion/export/Look_In_My_Eyes/",
)
motion_seq = prepare_motion_seqs(
    motion_seqs_dir,
    None,
    save_root=str(out_dir / "motion_tmp"),
    fps=30,
    bg_color=1.0,
    aspect_standard=1.0,
    enlarge_ratio=[1.0, 1.0],
    render_image_res=cfg.render_size,
    multiply=16,
    need_mask=False,
    vis_motion=False,
    shape_param=shape_param,
    test_sample=False,
    cross_id=False,
    src_driven=["src", "driven"],
)
motion_seq["flame_params"]["betas"] = shape_param.unsqueeze(0)

inp_image = image.unsqueeze(0).to("cuda", torch.float32)
inp_c2ws = motion_seq["render_c2ws"].to("cuda")
inp_intrs = motion_seq["render_intrs"].to("cuda")
inp_bg = motion_seq["render_bg_colors"].to("cuda")
inp_flame = {k: v.to("cuda") for k, v in motion_seq["flame_params"].items()}

assert torch.isfinite(inp_image).all(), "Input image tensor contains NaN/Inf"
assert torch.isfinite(inp_c2ws).all(), "render_c2ws contains NaN/Inf"
assert torch.isfinite(inp_intrs).all(), "render_intrs contains NaN/Inf"
assert torch.isfinite(inp_flame["betas"]).all(), "flame betas contains NaN/Inf"

with torch.no_grad():
    res = model.infer_single_view(
        inp_image,
        None,
        None,
        render_c2ws=inp_c2ws,
        render_intrs=inp_intrs,
        render_bg_colors=inp_bg,
        flame_params=inp_flame,
    )

print("PARAME_STAGE:exporting_mesh", flush=True)
oac_dir = out_dir / "oac"
oac_dir.mkdir(parents=True, exist_ok=True)
saved_head_path = model.renderer.flame_model.save_shaped_mesh(
    shape_param.unsqueeze(0).cuda(),
    fd=str(oac_dir),
)
cano_gs = res["cano_gs_lst"][0]
cano_gs.save_ply(str(oac_dir / "offset.ply"), rgb2sh=False, offset2xyz=True)
shutil.copy(src=str(template_dir / "animation.glb"), dst=str(oac_dir / "animation.glb"))

if skip_glb_export:
    Path(out_dir / "_saved_head_path.txt").write_text(str(saved_head_path), encoding="utf-8")
else:
    used_fbx_exporter = False
    if generate_glb is not None:
        try:
            generate_glb(
                input_mesh=Path(saved_head_path),
                template_fbx=template_dir / "template_file.fbx",
                output_glb=oac_dir / "skin.glb",
                blender_exec=Path(blender_exec),
            )
            used_fbx_exporter = True
        except ImportError:
            used_fbx_exporter = False
        except Exception:
            used_fbx_exporter = False

    if not used_fbx_exporter:
        blender_script = out_dir / "_pure_blender_glb.py"
        if not blender_script.is_file():
            raise RuntimeError("Pure Blender fallback script is missing")
        proc = subprocess.run(
            [
                blender_exec,
                "--background",
                "--python",
                str(blender_script),
                "--",
                str(saved_head_path),
                str(template_dir / "template_file.fbx"),
                str(oac_dir / "skin.glb"),
                str(oac_dir / "vertex_order.json"),
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            check=False,
        )
        if proc.returncode != 0:
            raise RuntimeError(f"Pure Blender GLB export failed (rc={proc.returncode}): {proc.stderr[-500:]}")

    if saved_head_path and os.path.exists(saved_head_path):
        os.remove(saved_head_path)

    zip_path = out_dir / "head.zip"
    required_oac_files = ("offset.ply", "skin.glb", "animation.glb", "vertex_order.json")
    missing_oac = [name for name in required_oac_files if not (oac_dir / name).is_file()]
    if missing_oac:
        raise RuntimeError(f"LAM OAC export missing required files: {missing_oac}")
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        dir_info = zipfile.ZipInfo("head/")
        dir_info.external_attr = (0o040755 << 16) | 0x10
        zf.writestr(dir_info, b"")
        for item in sorted(oac_dir.rglob("*")):
            if item.is_file():
                zf.write(item, arcname=f"head/{item.relative_to(oac_dir).as_posix()}")

if "comp_rgb" in res:
    try:
        arr = res["comp_rgb"].detach().cpu().numpy()
        while arr.ndim > 3:
            arr = arr[0]
        if arr.ndim == 3 and arr.shape[0] in (3, 4) and arr.shape[-1] not in (3, 4):
            arr = np.transpose(arr, (1, 2, 0))
        if "comp_mask" in res:
            m = res["comp_mask"].detach().cpu().numpy()
            while m.ndim > 3:
                m = m[0]
            if m.ndim == 3 and m.shape[0] == 1 and m.shape[-1] != 1:
                m = np.transpose(m, (1, 2, 0))
            if m.shape[:2] == arr.shape[:2]:
                m = (m >= 0.5).astype(arr.dtype)
                arr = arr * m + (1.0 - m)
        frame = (np.clip(arr[..., :3], 0.0, 1.0) * 255).astype(np.uint8)
        Image.fromarray(frame).save(out_dir / "preview.png", format="PNG")
    except Exception as preview_exc:
        print(f"Preview frame save skipped: {preview_exc}", flush=True)
""".lstrip()


def _merge_symlink_dir(src: Path, dst: Path) -> None:
    """Link `src` to `dst`, merging child symlinks when `dst` is an existing real directory."""
    if not src.exists():
        raise FileNotFoundError(f"Required asset source does not exist: {src}")
    if dst.is_symlink() or not dst.exists():
        ensure_symlink(src, dst)
        return
    if not dst.is_dir():
        raise RuntimeError(
            f"Refusing to overwrite existing non-directory path {dst} when linking to {src}"
        )
    for child in sorted(src.iterdir()):
        if child.name == LAM_ASSETS_SENTINEL:
            continue
        target = dst / child.name
        if target.is_dir() and not target.is_symlink() and child.is_dir():
            _merge_symlink_dir(child, target)
        elif target.exists() and not target.is_symlink():
            # Preserve upstream files shipped directly inside the cloned repo.
            continue
        else:
            ensure_symlink(child, target)


def _default_lam_runner(
    aligned_photo: Path,
    out_dir: Path,
    model_dir: Path,
    assets_dir: Path,
    *,
    on_stage: Callable[[str], None] | None = None,
    template_skin_glb: Path | None = None,
) -> dict[str, Path]:
    """Run pinned `aigc3d/LAM` OAC export wrapper inside `/opt/lam` via subprocess."""
    out_dir.mkdir(parents=True, exist_ok=True)
    lam_root = Path(LAM_ROOT_DIR)
    # Extracted `LAM_assets.tar` / `thirdparty_models.tar` create `assets/` and/or `model_zoo/`
    # under `assets_dir`; merge symlinks cleanly when `/opt/lam/assets` already exists from git clone.
    nested_assets = assets_dir / "assets"
    _merge_symlink_dir(nested_assets if nested_assets.exists() else assets_dir, lam_root / "assets")
    nested_model_zoo = assets_dir / "model_zoo"
    if nested_model_zoo.exists():
        _merge_symlink_dir(nested_model_zoo, lam_root / "model_zoo")

    wrapper_path = out_dir / "_export_lam_oac.py"
    wrapper_path.write_text(build_lam_export_script(), encoding="utf-8")
    blender_fallback_path = out_dir / "_pure_blender_glb.py"
    blender_fallback_path.write_text(build_pure_blender_glb_script(), encoding="utf-8")

    def _handle_line(line: str) -> None:
        if on_stage is not None and line.startswith(STAGE_MARKER_PREFIX):
            stage_name = line[len(STAGE_MARKER_PREFIX):].strip()
            if stage_name in STAGE_PROGRESS:
                on_stage(stage_name)

    defer_glb = template_skin_glb is not None and template_skin_glb.is_file()
    cmd = [
        "python",
        str(wrapper_path),
        LAM_CONFIG_PATH,
        str(model_dir),
        str(aligned_photo),
        str(out_dir),
        LAM_OAC_TEMPLATE_DIR,
        LAM_BLENDER_BIN,
    ]
    if defer_glb:
        cmd.append("--defer-glb")

    _default_runner(
        cmd,
        cwd=lam_root,
        on_stdout_line=_handle_line if on_stage is not None else None,
    )

    zip_path = out_dir / "head.zip"
    if defer_glb:
        assert template_skin_glb is not None
        oac_dir = out_dir / "oac"
        saved_head_txt = out_dir / "_saved_head_path.txt"
        saved_head_path = (
            Path(saved_head_txt.read_text(encoding="utf-8").strip())
            if saved_head_txt.is_file()
            else oac_dir / "nature.obj"
        )
        patch_skin_glb_positions(
            template_skin_glb,
            saved_head_path,
            oac_dir / "skin.glb",
            oac_dir / "vertex_order.json",
        )
        if saved_head_path.is_file():
            saved_head_path.unlink()
        required_oac_files = ("offset.ply", "skin.glb", "animation.glb", "vertex_order.json")
        missing_oac = [name for name in required_oac_files if not (oac_dir / name).is_file()]
        if missing_oac:
            raise RuntimeError(f"LAM OAC export missing required files: {missing_oac}")
        with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
            dir_info = zipfile.ZipInfo("head/")
            dir_info.external_attr = (0o040755 << 16) | 0x10
            zf.writestr(dir_info, b"")
            for item in sorted(oac_dir.rglob("*")):
                if item.is_file():
                    zf.write(item, arcname=f"head/{item.relative_to(oac_dir).as_posix()}")

    if not zip_path.exists():
        raise RuntimeError("aigc3d/LAM OAC export wrapper finished without writing head.zip")

    iris_path = out_dir / "iris_occlusion.json"
    iris_exporter = os.environ.get("LAM_IRIS_OCCLUSION_EXPORTER", "").strip()
    if not iris_path.exists() and iris_exporter:
        _default_runner(
            [*shlex.split(iris_exporter), str(out_dir / "tracking"), str(iris_path)],
            cwd=lam_root,
        )
    elif not iris_path.exists():
        logger.warning(
            "Upstream aigc3d/LAM and LAM_WebRender do not emit iris_occlusion.json; "
            "configure LAM_IRIS_OCCLUSION_EXPORTER to generate it."
        )

    artifacts: dict[str, Path] = {"zip_path": zip_path}
    if iris_path.exists():
        artifacts["iris_path"] = iris_path
    preview_candidate = select_preview_candidate(out_dir)
    if preview_candidate is not None:
        artifacts["preview_path"] = preview_candidate
    return artifacts


def _repack_zip_replacing_member(
    infos: Sequence[zipfile.ZipInfo],
    src_root: Path,
    replaced_member: str,
    replacement_path: Path,
    out_zip_path: Path,
) -> int:
    out_zip_path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(out_zip_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as out_zf:
        for info in infos:
            if info.is_dir():
                continue
            target = replacement_path if info.filename == replaced_member else src_root / info.filename
            out_zf.write(target, arcname=info.filename)
    return out_zip_path.stat().st_size


def optimize_zip_if_oversized(
    raw_zip_path: Path,
    out_zip_path: Path,
    *,
    max_bytes: int = MAX_HEAD_ZIP_BYTES,
    runner: RunnerFn = _default_runner,
) -> dict[str, Any]:
    """Run `@playcanvas/splat-transform` only if `raw_zip_path` strictly exceeds `max_bytes`."""
    raw_bytes = raw_zip_path.stat().st_size
    if raw_bytes <= max_bytes:
        out_zip_path.parent.mkdir(parents=True, exist_ok=True)
        if raw_zip_path.resolve() != out_zip_path.resolve():
            shutil.copy2(raw_zip_path, out_zip_path)
        return {"pruned": False, "raw_bytes": raw_bytes, "bytes": raw_bytes, "passes": 0}

    with tempfile.TemporaryDirectory(prefix="parame-splat-opt-") as tmp_str:
        tmp_dir = Path(tmp_str)
        extract_dir = tmp_dir / "extracted"
        extract_dir.mkdir(parents=True, exist_ok=True)

        with zipfile.ZipFile(raw_zip_path, "r") as zf:
            infos = _validate_zip_members(zf)
            primary_ply = _find_primary_ply_info(infos)
            if primary_ply is None:
                raise RuntimeError("LAM zip archive contains no .ply file for splat-transform pruning")
            zf.extractall(extract_dir)

        src_ply = extract_dir / primary_ply.filename
        final_size = raw_bytes
        for pass_idx, flags in enumerate(_PRUNE_PASSES, start=1):
            pruned_ply = tmp_dir / f"pruned_p{pass_idx}.ply"
            # playcanvas/splat-transform CLI order: splat-transform input [ACTIONS] output
            cmd = [SPLAT_TRANSFORM_BIN, str(src_ply), *flags, str(pruned_ply)]
            runner(cmd, None)
            if not pruned_ply.exists():
                raise RuntimeError("splat-transform exited without writing pruned .ply output")
            final_size = _repack_zip_replacing_member(
                infos,
                extract_dir,
                primary_ply.filename,
                pruned_ply,
                out_zip_path,
            )
            if final_size <= max_bytes:
                return {
                    "pruned": True,
                    "raw_bytes": raw_bytes,
                    "bytes": final_size,
                    "passes": pass_idx,
                }

    raise AssetBudgetExceededError(
        f"head_zip_over_budget: pruned zip is {final_size} bytes (limit {max_bytes})"
    )


def _reject_json_constant(token: str) -> Any:
    raise ValueError(f"Non-finite JSON constant in iris_occlusion.json: {token}")


def validate_iris_occlusion(iris_path: Path) -> bytes:
    """Validate `iris_occlusion.json` exists, is a non-empty JSON object, and has finite numbers."""
    if not iris_path.exists():
        raise FileNotFoundError(f"Missing iris_occlusion.json at {iris_path}")
    raw = iris_path.read_bytes()
    if not raw.strip():
        raise ValueError("iris_occlusion.json is empty")
    parsed = json.loads(raw.decode("utf-8"), parse_constant=_reject_json_constant)
    if not isinstance(parsed, dict) or not parsed:
        raise ValueError("iris_occlusion.json must be a non-empty JSON object")
    return raw


def _default_preview_renderer(
    _head_zip_path: Path,
    source_image_path: Path,
    out_path: Path,
    width: int,
    height: int,
) -> None:
    """Fit source portrait/render image to exact `512x640` neutral studio WebP via Pillow."""
    from PIL import Image, ImageOps  # type: ignore[import-not-found]

    with Image.open(source_image_path) as img:
        fitted = ImageOps.fit(
            ImageOps.exif_transpose(img).convert("RGB"),
            (width, height),
            method=Image.Resampling.LANCZOS,
        )
        out_path.parent.mkdir(parents=True, exist_ok=True)
        fitted.save(out_path, format="WEBP", quality=88)


def _emit_webhook(
    webhook_fn: WebhookFn | None,
    webhook_base_url: str | None,
    path: str,
    body: dict[str, Any],
) -> None:
    if webhook_fn is None or not webhook_base_url:
        return
    webhook_fn(f"{webhook_base_url.rstrip('/')}{path}", body)


def run_build_face_pipeline(
    job_id: str,
    handle: str,
    photo_key: str,
    version: int,
    *,
    mode: str = "single_lam",
    bundle_key: str | None = None,
    webhook_base_url: str | None = None,
    r2: R2Client | None = None,
    photo_validator: PhotoValidatorFn | None = None,
    weights_downloader: WeightsDownloaderFn | None = None,
    lam_runner: LamRunnerFn | None = None,
    preview_renderer: PreviewRendererFn | None = None,
    runner: RunnerFn | None = None,
    webhook_fn: WebhookFn | None = None,
    volume: Any | None = None,
    workdir: Path | None = None,
    weights_dir: Path | None = None,
) -> dict[str, Any]:
    """Execute download -> validate -> LAM -> splat-transform guard -> preview -> upload -> webhook."""
    t_start = time.monotonic()

    clean_handle = validate_handle(handle)
    clean_version = validate_version(version)
    clean_photo_key = validate_photo_key(clean_handle, photo_key)
    head_zip_key, iris_key, preview_key = avatar_asset_keys(clean_handle, clean_version)
    if mode != "single_lam":
        raise ValueError(
            f"Unsupported build mode {mode!r}; only 'single_lam' is implemented in gpu/build_face.py"
        )
    if bundle_key is not None:
        validate_photo_key(clean_handle, bundle_key)

    resolved_webhook_url = (
        webhook_base_url.strip()
        if isinstance(webhook_base_url, str) and webhook_base_url.strip()
        else (
            os.environ.get("BACKEND_PUBLIC_URL", "").strip()
            or os.environ.get("API_BASE_URL", "").strip()
            or None
        )
    )

    storage = r2 if r2 is not None else R2Client()
    validate_photo = photo_validator if photo_validator is not None else _default_photo_validator
    run_lam = lam_runner if lam_runner is not None else _default_lam_runner
    render_preview = preview_renderer if preview_renderer is not None else _default_preview_renderer
    exec_runner = runner if runner is not None else _default_runner
    hook = webhook_fn if webhook_fn is not None else post_webhook
    resolved_weights_dir = Path(weights_dir) if weights_dir is not None else Path(WEIGHTS_MOUNT_PATH)

    def _report_stage(stage: str, partial: dict[str, Any] | None = None) -> None:
        body: dict[str, Any] = {"stage": stage, "progress": STAGE_PROGRESS[stage]}
        if partial is not None:
            body["partial"] = partial
        _emit_webhook(hook, resolved_webhook_url, f"/internal/jobs/{job_id}/progress", body)

    def _report_failure(error_code: str) -> None:
        elapsed_s = time.monotonic() - t_start
        _emit_webhook(
            hook,
            resolved_webhook_url,
            f"/internal/jobs/{job_id}/complete",
            {
                "status": "failed",
                "error": error_code,
                "provider": "modal",
                "units": round(elapsed_s, 3),
                "est_cost_cents": estimate_modal_l4_cost_cents(elapsed_s),
            },
        )

    owns_tmp = workdir is None
    root_dir = Path(workdir) if workdir is not None else Path(tempfile.mkdtemp(prefix="parame-face-"))
    root_dir.mkdir(parents=True, exist_ok=True)
    failure_code = "build_face_failed"

    try:
        # 1. Download frontal photo from parame-private
        _report_stage("downloading_photo")
        raw_photo_path = root_dir / "photo_raw"
        failure_code = "photo_not_found"
        if not storage.download_file(storage.private_bucket, clean_photo_key, raw_photo_path):
            raise FileNotFoundError(f"Missing photo in R2: {clean_photo_key}")

        # 2. Validate photo magic bytes, size limit, and crop/alignment
        _report_stage("validating_photo")
        failure_code = "invalid_photo"
        raw_photo_size = raw_photo_path.stat().st_size
        if raw_photo_size == 0 or raw_photo_size > MAX_PHOTO_BYTES:
            raise PhotoValidationError(f"Photo size {raw_photo_size} bytes outside (0, {MAX_PHOTO_BYTES}]")
        with raw_photo_path.open("rb") as fh:
            photo_fmt = detect_image_format(fh.read(16))
        if photo_fmt is None:
            raise PhotoValidationError("Uploaded photo is not a supported JPEG, PNG, or WebP image")

        aligned_photo_path = root_dir / "photo_aligned.png"
        photo_meta = validate_photo(raw_photo_path, aligned_photo_path)
        if not aligned_photo_path.exists():
            raise PhotoValidationError("Photo validation did not produce aligned image output")

        # 3. Ensure LAM weights (volume commit only on fresh download) and run inference
        _report_stage("running_lam", {"photo_width": photo_meta.get("width"), "photo_height": photo_meta.get("height")})
        failure_code = "build_face_failed"
        assets_dir, model_dir = ensure_lam_weights(
            resolved_weights_dir,
            volume=volume,
            downloader=weights_downloader,
        )
        lam_out_dir = root_dir / "lam_out"
        if lam_runner is None:
            template_skin_path = root_dir / "lam_skin_template.glb"
            has_template_skin = False
            try:
                has_template_skin = bool(
                    storage.download_file(
                        storage.public_bucket,
                        LAM_TEMPLATE_SKIN_GLB_KEY,
                        template_skin_path,
                    )
                ) and template_skin_path.is_file()
            except Exception as exc:
                logger.warning("Could not fetch canonical template skin.glb (%s)", exc)
            lam_artifacts = _default_lam_runner(
                aligned_photo_path,
                lam_out_dir,
                model_dir,
                assets_dir,
                on_stage=_report_stage,
                template_skin_glb=template_skin_path if has_template_skin else None,
            )
        else:
            lam_artifacts = run_lam(aligned_photo_path, lam_out_dir, model_dir, assets_dir)

        raw_zip_path = Path(lam_artifacts["zip_path"])
        if not raw_zip_path.exists():
            raise FileNotFoundError(f"Missing LAM output zip at {raw_zip_path}")

        iris_bytes: bytes | None = None
        iris_path_raw = lam_artifacts.get("iris_path")
        if iris_path_raw is not None and Path(iris_path_raw).exists():
            failure_code = "invalid_iris_occlusion"
            iris_bytes = validate_iris_occlusion(Path(iris_path_raw))

        # 4. Run @playcanvas/splat-transform ONLY when exported zip > 6 MiB
        _report_stage("optimizing_splats")
        failure_code = "head_zip_over_budget"
        final_zip_path = root_dir / "head.zip"
        try:
            opt_stats = optimize_zip_if_oversized(
                raw_zip_path,
                final_zip_path,
                max_bytes=MAX_HEAD_ZIP_BYTES,
                runner=exec_runner,
            )
        except AssetBudgetExceededError:
            raise
        except Exception:
            failure_code = "build_face_failed"
            raise

        failure_code = "build_face_failed"
        n_splats = count_zip_splats(final_zip_path)
        head_zip_bytes = final_zip_path.read_bytes()

        # 5. Render/validate 512x640 neutral studio preview.webp
        _report_stage("rendering_preview", {"n_splats": n_splats, "pruned": opt_stats["pruned"]})
        failure_code = "invalid_preview"
        preview_out_path = root_dir / "preview.webp"
        lam_preview_raw = lam_artifacts.get("preview_path")
        if lam_preview_raw is not None and Path(lam_preview_raw).exists():
            lam_preview_path = Path(lam_preview_raw)
            with lam_preview_path.open("rb") as fh:
                lam_preview_fmt = detect_image_format(fh.read(16))
            if lam_preview_fmt == "webp":
                cur_w, cur_h = parse_webp_dimensions(lam_preview_path.read_bytes())
                if (cur_w, cur_h) == (PREVIEW_WIDTH, PREVIEW_HEIGHT):
                    shutil.copy2(lam_preview_path, preview_out_path)
                else:
                    render_preview(final_zip_path, lam_preview_path, preview_out_path, PREVIEW_WIDTH, PREVIEW_HEIGHT)
            elif lam_preview_fmt in ("png", "jpeg"):
                render_preview(final_zip_path, lam_preview_path, preview_out_path, PREVIEW_WIDTH, PREVIEW_HEIGHT)
            else:
                raise ValueError("LAM preview artifact is not a supported image format")
        else:
            # Fallback to aligned portrait only when LAM did not emit a neutral studio render preview.
            render_preview(final_zip_path, aligned_photo_path, preview_out_path, PREVIEW_WIDTH, PREVIEW_HEIGHT)

        if not preview_out_path.exists():
            raise ValueError("Preview rendering did not produce preview.webp")
        preview_bytes = preview_out_path.read_bytes()
        width, height = parse_webp_dimensions(preview_bytes)
        if (width, height) != (PREVIEW_WIDTH, PREVIEW_HEIGHT):
            raise ValueError(
                f"preview.webp dimensions must be {PREVIEW_WIDTH}x{PREVIEW_HEIGHT}, got {width}x{height}"
            )

        # 6. Upload immutable versioned assets to parame-public
        _report_stage("uploading")
        failure_code = "build_face_failed"
        storage.put_bytes(
            storage.public_bucket,
            head_zip_key,
            head_zip_bytes,
            content_type="application/zip",
            cache_control=IMMUTABLE_CACHE_CONTROL,
        )
        uploaded_iris_key: str | None = None
        if iris_bytes is not None:
            storage.put_bytes(
                storage.public_bucket,
                iris_key,
                iris_bytes,
                content_type="application/json",
                cache_control=IMMUTABLE_CACHE_CONTROL,
            )
            uploaded_iris_key = iris_key
        storage.put_bytes(
            storage.public_bucket,
            preview_key,
            preview_bytes,
            content_type="image/webp",
            cache_control=IMMUTABLE_CACHE_CONTROL,
        )

        build_s = round(time.monotonic() - t_start, 3)
        est_cost_cents = estimate_modal_l4_cost_cents(build_s)
        result: dict[str, Any] = {
            "handle": clean_handle,
            "version": clean_version,
            "kind": "splat",
            "r2_key": head_zip_key,
            "iris_key": uploaded_iris_key,
            "preview_key": preview_key,
            "n_splats": n_splats,
            "bytes": opt_stats["bytes"],
            "raw_bytes": opt_stats["raw_bytes"],
            "pruned": opt_stats["pruned"],
            "build_s": build_s,
            "est_cost_cents": est_cost_cents,
            "preview_size": [PREVIEW_WIDTH, PREVIEW_HEIGHT],
        }

        # 7. Final progress + HMAC completion webhook
        _report_stage("done", {"version": clean_version, "n_splats": n_splats, "bytes": opt_stats["bytes"]})
        _emit_webhook(
            hook,
            resolved_webhook_url,
            f"/internal/jobs/{job_id}/complete",
            {
                "status": "completed",
                "provider": "modal",
                "units": build_s,
                "est_cost_cents": est_cost_cents,
                "result": result,
            },
        )
        return result
    except Exception:
        _report_failure(failure_code)
        raise
    finally:
        if owns_tmp:
            shutil.rmtree(root_dir, ignore_errors=True)


def build_face_image(modal_mod: Any, *, fbx_wheel_url: str | None = None, oss_mode: bool = False):
    """Build Modal L4 image with Node 22+, `@playcanvas/splat-transform`, Blender, FBX SDK, and LAM.

    Import-safe when `FBX_SDK_WHEEL_URL` is unset or non-HTTPS: defers validation into the image
    build `run_commands` shell guard so `gpu.app` and sibling Modal services still import cleanly,
    while the `build_face` image build itself fails loudly with an actionable error.
    """
    resolved_fbx_wheel = (
        fbx_wheel_url.strip()
        if isinstance(fbx_wheel_url, str) and fbx_wheel_url.strip()
        else os.environ.get("FBX_SDK_WHEEL_URL", "").strip()
    )
    quoted_fbx_wheel = shlex.quote(resolved_fbx_wheel)
    if oss_mode and not resolved_fbx_wheel.startswith("https://"):
        fbx_install_cmd = "pip install --no-cache-dir trimesh pygltflib patool boto3 httpx Pillow"
    else:
        fbx_install_cmd = (
            f"FBX_URL={quoted_fbx_wheel}; "
            'if [ -z "$FBX_URL" ] || [ "${FBX_URL#https://}" = "$FBX_URL" ]; then '
            'echo "ERROR: FBX_SDK_WHEEL_URL must be set to an authorized https:// Autodesk FBX SDK cp310 wheel URL '
            '(see aigc3d/LAM tools/AVATAR_EXPORT_GUIDE.md and gpu/THIRD_PARTY.md)." >&2; '
            "exit 1; "
            "fi; "
            'pip install --no-cache-dir "$FBX_URL" patool boto3 httpx Pillow'
        )

    return (
        modal_mod.Image.from_registry("nvidia/cuda:12.1.1-devel-ubuntu22.04", add_python="3.11")
        .env(
            {
                "CUDA_HOME": "/usr/local/cuda",
                "FORCE_CUDA": "1",
                # Support both Ampere A10G (sm_86) and Ada L4 (sm_89) GPUs natively.
                "TORCH_CUDA_ARCH_LIST": "8.6;8.9",
                "MAX_JOBS": "4",
                "DEBIAN_FRONTEND": "noninteractive",
                "PYTHONUTF8": "1",
                "LC_ALL": "C.UTF-8",
                "LANG": "C.UTF-8",
            }
        )
        .apt_install(
            "git",
            "ffmpeg",
            "build-essential",
            "cmake",
            "ninja-build",
            "xz-utils",
            "libgl1",
            "libglib2.0-0",
            "libx11-6",
            "libxrender1",
            "libxkbcommon0",
            "libxi6",
            "libsm6",
            "libxext6",
            "libgomp1",
            "wget",
            "curl",
            "ca-certificates",
            "gnupg",
            "unzip",
            "zip",
            "tar",
        )
        .run_commands(
            # @playcanvas/splat-transform@3.13.1 requires engines.node >= 22.0.0.
            f"curl -fsSL https://deb.nodesource.com/setup_{NODE_MAJOR_VERSION}.x | bash -",
            "apt-get install -y --no-install-recommends nodejs",
            f"node -e \"if (Number(process.versions.node.split('.')[0]) < {NODE_MAJOR_VERSION}) process.exit(1)\"",
            f"npm install -g {SPLAT_TRANSFORM_PACKAGE}@{SPLAT_TRANSFORM_VERSION}",
            # Blender >= 4.0.0 headless binary for LAM GLB export (tools/AVATAR_EXPORT_GUIDE.md).
            f"wget -q {LAM_BLENDER_URL} -O /tmp/blender.tar.xz",
            f"mkdir -p /opt/blender && tar -xf /tmp/blender.tar.xz --strip-components=1 -C /opt/blender && rm /tmp/blender.tar.xz",
            f"ln -sf /opt/blender/blender {LAM_BLENDER_BIN}",
            # OpenAvatarChat template assets kept outside /opt/lam/assets so volume symlink stays clean.
            f"wget -q {LAM_SAMPLE_OAC_URL} -O /tmp/sample_oac.tar",
            f"mkdir -p {LAM_OAC_TEMPLATE_DIR} && tar -xf /tmp/sample_oac.tar --strip-components=1 -C {LAM_OAC_TEMPLATE_DIR} && rm /tmp/sample_oac.tar",
            # Pinned Apache-2.0 aigc3d/LAM + scripts/install/install_cu121.sh dependencies.
            f"git clone {LAM_REPO_URL} {LAM_ROOT_DIR}",
            f"git -C {LAM_ROOT_DIR} checkout {LAM_COMMIT_SHA}",
            "pip install --no-cache-dir torch==2.3.0 torchvision==0.18.0 torchaudio==2.3.0 --index-url https://download.pytorch.org/whl/cu121",
            "pip install --no-cache-dir -U xformers==0.0.26.post1 --index-url https://download.pytorch.org/whl/cu121",
            # Upgrade LAM's self-contradictory cp310 pins (pandas 2.2.3 vs numpy 1.23.0 vs TF 2.12.0) for Python 3.11.
            f"sed -i 's/numpy==1.23.0/numpy==1.26.4/; s/tensorflow==2.12.0/tensorflow==2.15.1/' {LAM_ROOT_DIR}/requirements.txt",
            "pip install --no-cache-dir 'setuptools<70' wheel Cython numpy==1.26.4",
            # Force gcc/g++ because Modal's standalone add_python="3.11" defaults CXX to clang++.
            f"CC=gcc CXX=g++ CUDAHOSTCXX=g++ pip install --no-cache-dir --no-build-isolation -r {LAM_ROOT_DIR}/requirements.txt",
            f"CC=gcc CXX=g++ sh -c 'cd {LAM_ROOT_DIR}/external/landmark_detection/FaceBoxesV2/utils && sh make.sh'",
            # Restore torch==2.3.0+cu121 and its matching cu121/triton deps after unpinned packages upgrade torch.
            "pip install --no-cache-dir torch==2.3.0 triton==2.3.0 --index-url https://download.pytorch.org/whl/cu121",
            fbx_install_cmd,
        )
        .add_local_python_source("gpu")
    )


def generate_iris_occlusion_json(
    positions: Sequence[tuple[float, float, float]],
    *,
    left_center: tuple[float, float, float] = (-0.032, 0.030, 0.070),
    right_center: tuple[float, float, float] = (0.032, 0.030, 0.070),
    radius: float = 0.014,
) -> dict[str, Any]:
    """Identify FLAME eyeball sphere Gaussian indices for iris occlusion without FBX SDK."""
    r2 = radius * radius
    left_indices: list[int] = []
    right_indices: list[int] = []
    for idx, (x, y, z) in enumerate(positions):
        dl = (x - left_center[0]) ** 2 + (y - left_center[1]) ** 2 + (z - left_center[2]) ** 2
        if dl <= r2:
            left_indices.append(idx)
            continue
        dr = (x - right_center[0]) ** 2 + (y - right_center[1]) ** 2 + (z - right_center[2]) ** 2
        if dr <= r2:
            right_indices.append(idx)
    return {
        "left_eye_indices": left_indices,
        "right_eye_indices": right_indices,
        "left_center": list(left_center),
        "right_center": list(right_center),
        "radius": radius,
    }


def export_pure_oss_metadata(
    out_dir: Path,
    *,
    positions: Sequence[tuple[float, float, float]] = (),
) -> dict[str, Any]:
    """Write pure-OSS iris_occlusion.json and exporter metadata alongside LAM/SPZ outputs."""
    out_dir.mkdir(parents=True, exist_ok=True)
    iris_meta = generate_iris_occlusion_json(positions)
    iris_path = out_dir / "iris_occlusion.json"
    iris_path.write_text(json.dumps(iris_meta), encoding="utf-8")
    return {
        "exporter": "pure_oss_trimesh_pygltflib",
        "requires_fbx_sdk": False,
        "iris_occlusion_path": str(iris_path),
        "spz_target_max_bytes": 5 * 1024 * 1024,
    }


def register_build_face_fn(app: Any, modal_mod: Any, weights_volume: Any, secret: Any):
    """Register the `build_face` L4 Modal function on the given Modal App."""
    image = build_face_image(modal_mod)

    @app.function(
        image=image,
        volumes={WEIGHTS_MOUNT_PATH: weights_volume},
        secrets=[secret],
        **BUILD_FACE_RESOURCE_CONFIG,
    )
    def build_face(
        job_id: str,
        handle: str,
        photo_key: str,
        version: int,
        webhook_base_url: str | None = None,
    ) -> dict[str, Any]:
        return run_build_face_pipeline(
            job_id=job_id,
            handle=handle,
            photo_key=photo_key,
            version=version,
            webhook_base_url=webhook_base_url,
            volume=weights_volume,
        )

    return build_face
