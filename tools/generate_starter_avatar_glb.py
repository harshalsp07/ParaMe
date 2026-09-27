#!/usr/bin/env python3
"""Generate a clean-room, self-hosted neutral ARKit-52 starter GLB bust.

Outputs a valid glTF 2.0 binary (.glb) with:
- Sculpted head, ears, neck, and shoulders (Y-up, meter scale matching ParaMe stage)
- Warm matte studio PBR material + UV coordinates
- All 52 canonical Apple ARKit morph targets (exact order matching twin-core::ARKIT_NAMES)
Zero third-party assets or external dependencies (stdlib only).
"""

from __future__ import annotations

import json
import math
import struct
from pathlib import Path

ARKIT_NAMES: tuple[str, ...] = (
    "browDownLeft",
    "browDownRight",
    "browInnerUp",
    "browOuterUpLeft",
    "browOuterUpRight",
    "cheekPuff",
    "cheekSquintLeft",
    "cheekSquintRight",
    "eyeBlinkLeft",
    "eyeBlinkRight",
    "eyeLookDownLeft",
    "eyeLookDownRight",
    "eyeLookInLeft",
    "eyeLookInRight",
    "eyeLookOutLeft",
    "eyeLookOutRight",
    "eyeLookUpLeft",
    "eyeLookUpRight",
    "eyeSquintLeft",
    "eyeSquintRight",
    "eyeWideLeft",
    "eyeWideRight",
    "jawForward",
    "jawLeft",
    "jawOpen",
    "jawRight",
    "mouthClose",
    "mouthDimpleLeft",
    "mouthDimpleRight",
    "mouthFrownLeft",
    "mouthFrownRight",
    "mouthFunnel",
    "mouthLeft",
    "mouthLowerDownLeft",
    "mouthLowerDownRight",
    "mouthPressLeft",
    "mouthPressRight",
    "mouthPucker",
    "mouthRight",
    "mouthRollLower",
    "mouthRollUpper",
    "mouthShrugLower",
    "mouthShrugUpper",
    "mouthSmileLeft",
    "mouthSmileRight",
    "mouthStretchLeft",
    "mouthStretchRight",
    "mouthUpperUpLeft",
    "mouthUpperUpRight",
    "noseSneerLeft",
    "noseSneerRight",
    "tongueOut",
)


def _gauss(d: float, sigma: float) -> float:
    return math.exp(-(d * d) / (2.0 * sigma * sigma))


def _dist2(x: float, y: float, cx: float, cy: float) -> float:
    return math.sqrt((x - cx) ** 2 + (y - cy) ** 2)


def _build_bust_mesh(rings: int = 34, segs: int = 44):
    """Return `(positions, normals, uvs, indices)` for a smooth Y-up head+neck bust."""
    positions: list[tuple[float, float, float]] = []
    uvs: list[tuple[float, float]] = []
    indices: list[int] = []

    # Head centered near y = 1.65 (matching TalkingHead/LAM stage framing ~1.66 target Y).
    head_y = 1.65
    for r in range(rings + 1):
        v = r / rings  # 0 = crown, 1 = collarbone base
        if v <= 0.78:
            # Head ellipsoid (crown -> chin)
            t = v / 0.78
            phi = t * math.pi  # 0 -> pi
            sin_p = math.sin(phi)
            cos_p = math.cos(phi)
            base_ry = 0.125
            base_rx = 0.095
            base_rz = 0.108
            # Taper jawline slightly below cheeks
            if t > 0.55:
                jaw = (t - 0.55) / 0.45
                base_rx *= 1.0 - 0.24 * jaw
            y_local = cos_p * base_ry
            rad_x = sin_p * base_rx
            rad_z = sin_p * base_rz
        else:
            # Neck cylinder flaring gently into shoulders
            nt = (v - 0.78) / 0.22
            y_local = -0.122 - nt * 0.14
            flare = 1.0 + (nt * nt) * 1.45
            rad_x = 0.048 * flare
            rad_z = 0.045 * (1.0 + nt * 0.55)

        for s in range(segs + 1):
            u = s / segs
            theta = u * 2.0 * math.pi  # 0 -> +Z face center when offset by -pi/2
            ang = theta - math.pi * 0.5
            x = math.cos(ang) * rad_x
            z = math.sin(ang) * rad_z
            y = head_y + y_local

            # Sculpt gentle facial landmarks on the front hemisphere (+Z)
            if v <= 0.78 and z > 0.01:
                # Nose ridge
                nose = _gauss(_dist2(x, y_local, 0.0, -0.012), 0.018) * (
                    1.0 if y_local < 0.025 and y_local > -0.045 else 0.35
                )
                z += 0.024 * nose
                # Brow ridge
                brow = _gauss(abs(y_local - 0.036), 0.012) * _gauss(abs(x), 0.055)
                z += 0.008 * brow
                # Recessed eye sockets
                eye_l = _gauss(_dist2(x, y_local, 0.032, 0.016), 0.014)
                eye_r = _gauss(_dist2(x, y_local, -0.032, 0.016), 0.014)
                z -= 0.010 * (eye_l + eye_r)
                # Subtle lip contour
                lip = _gauss(_dist2(x, y_local, 0.0, -0.058), 0.022)
                z += 0.008 * lip * _gauss(abs(x), 0.032)

            positions.append((x, y, z))
            # Planar front-friendly UV for easy portrait projection if textured later
            uv_u = max(0.0, min(1.0, 0.5 + x / 0.24))
            uv_v = max(0.0, min(1.0, 0.5 - y_local / 0.30))
            uvs.append((uv_u, uv_v))

    stride = segs + 1
    for r in range(rings):
        for s in range(segs):
            a = r * stride + s
            b = a + 1
            c = a + stride
            d = c + 1
            indices.extend((a, b, c))
            indices.extend((b, d, c))

    # Compute smooth outward vertex normals
    nx = [0.0] * len(positions)
    ny = [0.0] * len(positions)
    nz = [0.0] * len(positions)
    for i in range(0, len(indices), 3):
        ia, ib, ic = indices[i], indices[i + 1], indices[i + 2]
        ax, ay, az = positions[ia]
        bx, by, bz = positions[ib]
        cx, cy, cz = positions[ic]
        ux, uy, uz = bx - ax, by - ay, bz - az
        vx, vy, vz = cx - ax, cy - ay, cz - az
        fnx = uy * vz - uz * vy
        fny = uz * vx - ux * vz
        fnz = ux * vy - uy * vx
        for idx in (ia, ib, ic):
            nx[idx] += fnx
            ny[idx] += fny
            nz[idx] += fnz

    # Weld normals across the s=0 / s=segs wrap seam so no vertical shading line appears
    for r in range(rings + 1):
        i0 = r * stride
        i1 = r * stride + segs
        sx = nx[i0] + nx[i1]
        sy = ny[i0] + ny[i1]
        sz = nz[i0] + nz[i1]
        nx[i0] = nx[i1] = sx
        ny[i0] = ny[i1] = sy
        nz[i0] = nz[i1] = sz

    # Average crown pole normal (r=0) so the top of the head shades smoothly
    if rings >= 1:
        px = sum(nx[s] for s in range(segs))
        py = sum(ny[s] for s in range(segs))
        pz = sum(nz[s] for s in range(segs))
        for s in range(segs + 1):
            nx[s] = px
            ny[s] = py
            nz[s] = pz

    normals: list[tuple[float, float, float]] = []
    for i in range(len(positions)):
        mag = math.sqrt(nx[i] ** 2 + ny[i] ** 2 + nz[i] ** 2) or 1.0
        normals.append((nx[i] / mag, ny[i] / mag, nz[i] / mag))

    return positions, normals, uvs, indices


def _morph_delta(name: str, x: float, y: float, z: float) -> tuple[float, float, float]:
    """Compute clean anatomical delta for canonical ARKit shape `name` at local head coords."""
    if z <= 0.0:
        return (0.0, 0.0, 0.0)
    front_w = min(1.0, z / 0.06)

    is_l = name.endswith("Left")
    is_r = name.endswith("Right")
    side = 1.0 if is_l else (-1.0 if is_r else 0.0)
    side_mask = 1.0 if side == 0.0 else (1.0 if (x * side) > -0.005 else 0.0)
    if side_mask == 0.0:
        return (0.0, 0.0, 0.0)

    # Jaw & lower face weights
    jaw_w = _gauss(_dist2(x, y, 0.0, -0.095), 0.048) * front_w
    mouth_w = _gauss(_dist2(x, y, 0.0, -0.058), 0.032) * front_w
    corner_w = _gauss(_dist2(x, y, 0.030 * (side or 1.0), -0.058), 0.022) * front_w
    eye_w = _gauss(_dist2(x, y, 0.032 * (side or 1.0), 0.016), 0.018) * front_w
    brow_w = _gauss(_dist2(x, y, 0.032 * (side or 1.0), 0.042), 0.024) * front_w
    cheek_w = _gauss(_dist2(x, y, 0.048 * (side or 1.0), -0.022), 0.026) * front_w
    nose_w = _gauss(_dist2(x, y, 0.018 * (side or 1.0), -0.020), 0.018) * front_w

    if name == "jawOpen":
        return (0.0, -0.028 * jaw_w - 0.012 * mouth_w, -0.004 * jaw_w)
    if name == "jawForward":
        return (0.0, 0.0, 0.014 * jaw_w)
    if name in ("jawLeft", "jawRight"):
        return (0.012 * side * jaw_w, 0.0, 0.0)
    if name.startswith("eyeBlink"):
        return (0.0, -0.010 * eye_w * (1.0 if y > 0.012 else -0.35), 0.002 * eye_w)
    if name.startswith("eyeWide"):
        return (0.0, 0.008 * eye_w, 0.002 * eye_w)
    if name.startswith("eyeSquint"):
        return (0.0, 0.006 * eye_w * (1.0 if y < 0.016 else -0.4), 0.0)
    if name.startswith("eyeLook"):
        dy = 0.004 if "Up" in name else (-0.004 if "Down" in name else 0.0)
        dx = 0.004 * (-side if "In" in name else (side if "Out" in name else 0.0))
        return (dx * eye_w, dy * eye_w, 0.0)
    if name == "browInnerUp":
        inner = _gauss(_dist2(x, y, 0.0, 0.044), 0.028) * front_w
        return (0.0, 0.012 * inner, 0.001 * inner)
    if name.startswith("browOuterUp"):
        return (0.0, 0.011 * brow_w, 0.0)
    if name.startswith("browDown"):
        return (0.0, -0.010 * brow_w, 0.002 * brow_w)
    if name.startswith("mouthSmile"):
        return (0.007 * side * corner_w, 0.012 * corner_w, 0.003 * corner_w)
    if name.startswith("mouthFrown"):
        return (0.002 * side * corner_w, -0.010 * corner_w, 0.0)
    if name == "mouthPucker":
        return (-x * 0.25 * mouth_w, 0.0, 0.012 * mouth_w)
    if name == "mouthFunnel":
        return (-x * 0.14 * mouth_w, -0.004 * mouth_w, 0.010 * mouth_w)
    if name == "mouthClose":
        return (0.0, 0.008 * mouth_w, 0.0)
    if name in ("mouthLeft", "mouthRight"):
        return (0.010 * side * mouth_w, 0.0, 0.0)
    if name.startswith("mouthStretch"):
        return (0.009 * side * corner_w, 0.0, 0.0)
    if name.startswith("mouthUpperUp") or name.startswith("mouthShrugUpper"):
        return (0.0, 0.007 * mouth_w, 0.002 * mouth_w)
    if name.startswith("mouthLowerDown"):
        return (0.0, -0.009 * mouth_w, 0.0)
    if name.startswith("mouthShrugLower") or name.startswith("mouthRoll"):
        return (0.0, 0.004 * mouth_w, 0.003 * mouth_w)
    if name.startswith("mouthPress") or name.startswith("mouthDimple"):
        return (-0.003 * side * corner_w, 0.0, -0.003 * mouth_w)
    if name == "cheekPuff":
        return (0.010 * (1.0 if x >= 0 else -1.0) * cheek_w, 0.0, 0.012 * cheek_w)
    if name.startswith("cheekSquint"):
        return (0.0, 0.007 * cheek_w, 0.003 * cheek_w)
    if name.startswith("noseSneer"):
        return (0.0, 0.007 * nose_w, 0.002 * nose_w)
    if name == "tongueOut":
        return (0.0, -0.006 * mouth_w, 0.014 * mouth_w)
    return (0.0, 0.0, 0.0)


def generate_glb(out_path: Path) -> dict[str, int]:
    positions, normals, uvs, indices = _build_bust_mesh()
    head_y = 1.65
    buf = bytearray()
    buffer_views: list[dict] = []
    accessors: list[dict] = []

    def _append_chunk(data: bytes, target: int | None = None) -> int:
        while len(buf) % 4 != 0:
            buf.append(0)
        offset = len(buf)
        buf.extend(data)
        bv: dict = {"buffer": 0, "byteOffset": offset, "byteLength": len(data)}
        if target is not None:
            bv["target"] = target
        buffer_views.append(bv)
        return len(buffer_views) - 1

    # Indices (uint16)
    idx_bytes = b"".join(struct.pack("<H", i) for i in indices)
    bv_idx = _append_chunk(idx_bytes, target=34963)
    accessors.append(
        {
            "bufferView": bv_idx,
            "componentType": 5123,
            "count": len(indices),
            "type": "SCALAR",
            "min": [min(indices)],
            "max": [max(indices)],
        }
    )

    # Positions (float32 VEC3)
    pos_bytes = b"".join(struct.pack("<fff", *p) for p in positions)
    bv_pos = _append_chunk(pos_bytes, target=34962)
    pos_min = [min(p[c] for p in positions) for c in range(3)]
    pos_max = [max(p[c] for p in positions) for c in range(3)]
    accessors.append(
        {
            "bufferView": bv_pos,
            "componentType": 5126,
            "count": len(positions),
            "type": "VEC3",
            "min": pos_min,
            "max": pos_max,
        }
    )

    # Normals (float32 VEC3)
    norm_bytes = b"".join(struct.pack("<fff", *n) for n in normals)
    bv_norm = _append_chunk(norm_bytes, target=34962)
    accessors.append(
        {
            "bufferView": bv_norm,
            "componentType": 5126,
            "count": len(normals),
            "type": "VEC3",
        }
    )

    # UVs (float32 VEC2)
    uv_bytes = b"".join(struct.pack("<ff", *uv) for uv in uvs)
    bv_uv = _append_chunk(uv_bytes, target=34962)
    accessors.append(
        {
            "bufferView": bv_uv,
            "componentType": 5126,
            "count": len(uvs),
            "type": "VEC2",
        }
    )

    # All 52 ARKit morph targets
    targets: list[dict[str, int]] = []
    for name in ARKIT_NAMES:
        deltas = [_morph_delta(name, x, y - head_y, z) for (x, y, z) in positions]
        dbytes = b"".join(struct.pack("<fff", *d) for d in deltas)
        bv_d = _append_chunk(dbytes, target=34962)
        dmin = [min(d[c] for d in deltas) for c in range(3)]
        dmax = [max(d[c] for d in deltas) for c in range(3)]
        acc_i = len(accessors)
        accessors.append(
            {
                "bufferView": bv_d,
                "componentType": 5126,
                "count": len(deltas),
                "type": "VEC3",
                "min": dmin,
                "max": dmax,
            }
        )
        targets.append({"POSITION": acc_i})

    while len(buf) % 4 != 0:
        buf.append(0)

    gltf = {
        "asset": {"version": "2.0", "generator": "parame-starter-avatar-gen"},
        "scene": 0,
        "scenes": [{"nodes": [0]}],
        "nodes": [{"name": "ParaMeStarterHead", "mesh": 0}],
        "materials": [
            {
                "name": "MatteClay",
                "pbrMetallicRoughness": {
                    "baseColorFactor": [0.784, 0.635, 0.478, 1.0],
                    "metallicFactor": 0.0,
                    "roughnessFactor": 0.82,
                },
            }
        ],
        "meshes": [
            {
                "name": "Head",
                "weights": [0.0] * len(ARKIT_NAMES),
                "extras": {"targetNames": list(ARKIT_NAMES)},
                "primitives": [
                    {
                        "attributes": {"POSITION": 1, "NORMAL": 2, "TEXCOORD_0": 3},
                        "indices": 0,
                        "material": 0,
                        "targets": targets,
                    }
                ],
            }
        ],
        "buffers": [{"byteLength": len(buf)}],
        "bufferViews": buffer_views,
        "accessors": accessors,
    }

    json_bytes = json.dumps(gltf, separators=(",", ":")).encode("utf-8")
    while len(json_bytes) % 4 != 0:
        json_bytes += b" "

    total_len = 12 + 8 + len(json_bytes) + 8 + len(buf)
    glb = (
        struct.pack("<III", 0x46546C67, 2, total_len)
        + struct.pack("<II", len(json_bytes), 0x4E4F534A)
        + json_bytes
        + struct.pack("<II", len(buf), 0x004E4942)
        + bytes(buf)
    )
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_bytes(glb)
    return {
        "vertices": len(positions),
        "triangles": len(indices) // 3,
        "morph_targets": len(targets),
        "bytes": len(glb),
    }


if __name__ == "__main__":
    import argparse

    default_dest = Path(__file__).resolve().parents[1] / "frontend" / "public" / "models" / "default-avatar.glb"
    parser = argparse.ArgumentParser(description="Generate neutral ARKit-52 starter GLB bust.")
    parser.add_argument("--out", type=Path, default=default_dest, help="Output .glb path")
    args = parser.parse_args()
    stats = generate_glb(args.out)
    print(f"Wrote {args.out}: {stats}")
