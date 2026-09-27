"""TDD tests for WP-5 pure-OSS iris occlusion metadata, SPZ compression helper, and build_face registration."""

from __future__ import annotations

import json
import struct
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from gpu.build_face import (
    export_pure_oss_metadata,
    generate_iris_occlusion_json,
    patch_skin_glb_positions,
)


def _make_minimal_skin_glb(verts: list[tuple[float, float, float]], morph_delta: tuple[float, float, float]) -> bytes:
    bin_buf = bytearray()
    for x, y, z in verts:
        bin_buf.extend(struct.pack("<fff", x, y, z))
    morph_offset = len(bin_buf)
    for _ in verts:
        bin_buf.extend(struct.pack("<fff", *morph_delta))
    gltf = {
        "asset": {"version": "2.0"},
        "buffers": [{"byteLength": len(bin_buf)}],
        "bufferViews": [
            {"buffer": 0, "byteOffset": 0, "byteLength": morph_offset},
            {"buffer": 0, "byteOffset": morph_offset, "byteLength": len(bin_buf) - morph_offset},
        ],
        "accessors": [
            {"bufferView": 0, "componentType": 5126, "count": len(verts), "type": "VEC3", "min": [0, 0, 0], "max": [1, 1, 1]},
            {"bufferView": 1, "componentType": 5126, "count": len(verts), "type": "VEC3"},
        ],
        "meshes": [
            {
                "primitives": [
                    {"attributes": {"POSITION": 0}, "targets": [{"POSITION": 1}]}
                ],
                "extras": {"targetNames": ["jawOpen"]},
            }
        ],
    }
    json_bytes = json.dumps(gltf).encode("utf-8")
    json_bytes += b" " * ((4 - len(json_bytes) % 4) % 4)
    bin_bytes = bytes(bin_buf) + (b"\x00" * ((4 - len(bin_buf) % 4) % 4))
    total = 12 + 8 + len(json_bytes) + 8 + len(bin_bytes)
    return (
        struct.pack("<III", 0x46546C67, 2, total)
        + struct.pack("<II", len(json_bytes), 0x4E4F534A)
        + json_bytes
        + struct.pack("<II", len(bin_bytes), 0x004E4942)
        + bin_bytes
    )


def test_patch_skin_glb_positions_preserves_morphs_and_sorts_vertex_order_by_y(tmp_path: Path):
    tmpl_verts = [(0.0, 1.7, 0.0), (0.1, 1.5, 0.0), (-0.1, 1.6, 0.0)]
    morph = (0.0, -0.02, 0.01)
    tmpl_path = tmp_path / "tmpl.glb"
    tmpl_path.write_bytes(_make_minimal_skin_glb(tmpl_verts, morph))

    # Shaped OBJ centered near y=0 with reversed Y order on vertex 0 and 2
    obj_path = tmp_path / "nature.obj"
    obj_path.write_text("v 0.0 -0.1 0.0\nv 0.1 0.2 0.0\nv -0.1 0.0 0.0\n", encoding="utf-8")

    out_glb = tmp_path / "skin.glb"
    out_vo = tmp_path / "vertex_order.json"
    info = patch_skin_glb_positions(tmpl_path, obj_path, out_glb, out_vo)
    assert info["vertex_count"] == 3
    assert info["morph_targets"] == 1

    raw = out_glb.read_bytes()
    magic, ver, total = struct.unpack_from("<III", raw, 0)
    assert magic == 0x46546C67 and ver == 2 and total == len(raw)
    jlen, _ = struct.unpack_from("<II", raw, 12)
    gltf = json.loads(raw[20 : 20 + jlen].decode("utf-8"))
    bstart = 20 + jlen + 8
    patched_pos = [struct.unpack_from("<fff", raw, bstart + i * 12) for i in range(3)]
    # Mean Y stayed anchored at template mean (1.6)
    assert abs(sum(v[1] for v in patched_pos) / 3.0 - 1.6) < 1e-5
    # Morph target deltas preserved bit-for-bit
    morph_bytes_start = bstart + 3 * 12
    assert struct.unpack_from("<fff", raw, morph_bytes_start) == tuple(
        struct.unpack("<f", struct.pack("<f", x))[0] for x in morph
    )
    assert gltf["accessors"][0]["min"][1] < gltf["accessors"][0]["max"][1]
    assert json.loads(out_vo.read_text(encoding="utf-8")) == [0, 2, 1]


def test_generate_iris_occlusion_json_selects_eyeball_sphere_indices():
    # Two Gaussians inside left eyeball sphere, one inside right, one far away.
    positions = [
        (-0.032, 0.030, 0.070),
        (-0.030, 0.031, 0.068),
        (0.032, 0.030, 0.070),
        (0.500, 0.500, 0.500),
    ]
    meta = generate_iris_occlusion_json(positions)
    assert meta["left_eye_indices"] == [0, 1]
    assert meta["right_eye_indices"] == [2]
    assert 3 not in meta["left_eye_indices"]
    assert 3 not in meta["right_eye_indices"]


def test_export_pure_oss_metadata_writes_iris_and_records_oss_pipeline(tmp_path: Path):
    out_dir = tmp_path / "oss_out"
    result = export_pure_oss_metadata(
        out_dir,
        positions=[(0.032, 0.030, 0.070), (-0.032, 0.030, 0.070)],
    )
    iris_path = out_dir / "iris_occlusion.json"
    assert iris_path.exists()
    parsed = json.loads(iris_path.read_text(encoding="utf-8"))
    assert parsed["left_eye_indices"] == [1]
    assert parsed["right_eye_indices"] == [0]
    assert result["exporter"] == "pure_oss_trimesh_pygltflib"
    assert result["requires_fbx_sdk"] is False
