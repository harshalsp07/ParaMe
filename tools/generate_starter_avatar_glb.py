#!/usr/bin/env python3
"""Generate a clean-room, self-hosted neutral ARKit-52 starter GLB bust.

Outputs a valid glTF 2.0 binary (.glb) with:
- Sculpted head, neck, and shoulders (Y-up, meter scale matching ParaMe stage)
- Clean cylindrical UV unwrap (front face centered at u=0.5, no back-of-head mirror)
- Embedded procedural 512x512 PNG studio baseColorTexture (stdlib zlib/struct only)
- Real skeleton skin with Root, Neck, Head, EyeL, EyeR joints + smooth WEIGHTS_0
- All 52 canonical Apple ARKit morph targets (exact order matching twin-core::ARKIT_NAMES)
Zero third-party assets or external dependencies (stdlib only).
"""

from __future__ import annotations

import json
import math
import struct
import zlib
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

HEAD_Y = 1.65


def _gauss(d: float, sigma: float) -> float:
    return math.exp(-(d * d) / (2.0 * sigma * sigma))


def _dist2(x: float, y: float, cx: float, cy: float) -> float:
    return math.sqrt((x - cx) ** 2 + (y - cy) ** 2)


def _clamp01(v: float) -> float:
    if v <= 0.0:
        return 0.0
    if v >= 1.0:
        return 1.0
    return v


def _smoothstep(edge0: float, edge1: float, x: float) -> float:
    t = _clamp01((x - edge0) / (edge1 - edge0))
    return t * t * (3.0 - 2.0 * t)


def _lerp(a: float, b: float, t: float) -> float:
    return a + (b - a) * t


def _lerp_rgb(
    c0: tuple[float, float, float],
    c1: tuple[float, float, float],
    t: float,
) -> tuple[float, float, float]:
    t = _clamp01(t)
    return (
        c0[0] + (c1[0] - c0[0]) * t,
        c0[1] + (c1[1] - c0[1]) * t,
        c0[2] + (c1[2] - c0[2]) * t,
    )


def _profile_from_v(v: float) -> tuple[float, float, float]:
    """Return `(y_local, rad_x, rad_z)` for longitudinal parameter `v` in [0, 1]."""
    if v <= 0.78:
        t = v / 0.78
        phi = t * math.pi
        sin_p = math.sin(phi)
        cos_p = math.cos(phi)
        base_ry = 0.125
        base_rx = 0.095
        base_rz = 0.108
        if t > 0.55:
            jaw = (t - 0.55) / 0.45
            base_rx *= 1.0 - 0.24 * jaw
        return cos_p * base_ry, sin_p * base_rx, sin_p * base_rz

    nt = (v - 0.78) / 0.22
    y_local = -0.122 - nt * 0.14
    flare = 1.0 + (nt * nt) * 1.45
    return y_local, 0.048 * flare, 0.045 * (1.0 + nt * 0.55)


def _write_png_rgb(width: int, height: int, rgb_bytes: bytes) -> bytes:
    """Encode packed 8-bit RGB scanlines as a valid PNG image using stdlib zlib/struct."""
    stride = width * 3
    raw_rows = bytearray((stride + 1) * height)
    for y in range(height):
        src_off = y * stride
        dst_off = y * (stride + 1)
        raw_rows[dst_off] = 0  # filter type None
        raw_rows[dst_off + 1 : dst_off + 1 + stride] = rgb_bytes[src_off : src_off + stride]

    def _chunk(tag: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(tag + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", crc)

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    idat = zlib.compress(bytes(raw_rows), level=6)
    return b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", ihdr) + _chunk(b"IDAT", idat) + _chunk(b"IEND", b"")


def _build_studio_texture_png(width: int = 512, height: int = 512) -> bytes:
    """Generate a clean procedural studio bust texture aligned to cylindrical UVs."""
    skin_base = (212.0, 174.0, 142.0)
    skin_warm = (204.0, 148.0, 120.0)
    skin_shadow = (156.0, 118.0, 92.0)
    skin_hi = (232.0, 198.0, 168.0)
    hair_dark = (46.0, 35.0, 29.0)
    hair_hi = (72.0, 56.0, 46.0)
    brow_col = (56.0, 42.0, 34.0)
    sclera_col = (236.0, 231.0, 224.0)
    iris_outer = (54.0, 42.0, 31.0)
    iris_inner = (118.0, 84.0, 54.0)
    pupil_col = (18.0, 15.0, 13.0)
    lash_col = (34.0, 26.0, 22.0)
    lip_base = (176.0, 112.0, 98.0)
    lip_deep = (114.0, 62.0, 56.0)
    lip_hi = (206.0, 148.0, 132.0)
    collar_dark = (36.0, 35.0, 31.0)
    collar_rib = (50.0, 48.0, 43.0)
    collar_edge = (68.0, 65.0, 58.0)

    # Precompute column angles matching _build_bust_mesh: u=0.5 -> +Z front center
    col_cos = [0.0] * width
    col_sin = [0.0] * width
    col_knit = [0.0] * width
    for px in range(width):
        u = (px + 0.5) / width
        ang = u * 2.0 * math.pi - math.pi * 0.5
        col_cos[px] = math.cos(ang)
        col_sin[px] = math.sin(ang)
        col_knit[px] = 0.5 + 0.5 * math.sin(u * math.pi * 96.0)

    out = bytearray(width * height * 3)
    idx = 0
    for py in range(height):
        v = (py + 0.5) / height
        y_local, rad_x, rad_z = _profile_from_v(v)
        # Subtle vertical skin tone shift (slightly warmer midface, cooler neck shadow)
        neck_shade = _smoothstep(0.70, 0.86, v)
        forehead_hi = _gauss(y_local - 0.060, 0.032)
        crown_t = _smoothstep(0.18, 0.02, v)
        collar_mask = _smoothstep(0.875, 0.892, v)
        collar_seam = _gauss(v - 0.890, 0.007)
        knit_wave_y = 0.5 + 0.5 * math.sin(v * math.pi * 64.0)
        in_head = v <= 0.78

        for px in range(width):
            ca = col_cos[px]
            sa = col_sin[px]
            x = ca * rad_x
            z = sa * rad_z

            # Base warm studio skin gradient
            r, g, b = skin_base
            if neck_shade > 0.0:
                r, g, b = _lerp_rgb((r, g, b), skin_shadow, 0.28 * neck_shade)

            if in_head and z > 0.0:
                ax = abs(x)
                # Under-chin / jaw contour shadow
                chin_sh = _smoothstep(-0.082, -0.118, y_local) * _smoothstep(0.05, 0.0, ax)
                r, g, b = _lerp_rgb((r, g, b), skin_shadow, 0.24 * chin_sh)

                # Soft forehead & cheek-bone studio warmth
                front_fade = _smoothstep(0.005, 0.055, z)
                r, g, b = _lerp_rgb((r, g, b), skin_hi, 0.22 * forehead_hi * front_fade * _gauss(ax, 0.045))
                cheek_blush = _gauss(_dist2(ax, y_local, 0.048, -0.016), 0.024) * front_fade
                r, g, b = _lerp_rgb((r, g, b), skin_warm, 0.24 * cheek_blush)

                # Nose bridge highlight, side contour shadow, tip warmth, nostril shadow
                if -0.042 <= y_local <= 0.032 and ax < 0.032:
                    bridge_hi = _gauss(ax, 0.0055) * _gauss(y_local - 0.003, 0.019)
                    side_sh = _gauss(ax - 0.012, 0.0065) * _gauss(y_local + 0.002, 0.018)
                    under_nose = _gauss(ax, 0.012) * _gauss(y_local + 0.028, 0.006)
                    nostril_l = _gauss(_dist2(ax, y_local, 0.0085, -0.026), 0.0038)
                    r, g, b = _lerp_rgb((r, g, b), skin_hi, 0.26 * bridge_hi)
                    r, g, b = _lerp_rgb((r, g, b), skin_shadow, 0.22 * side_sh)
                    r, g, b = _lerp_rgb((r, g, b), skin_shadow, 0.34 * under_nose)
                    r, g, b = _lerp_rgb((r, g, b), (92.0, 62.0, 50.0), 0.52 * nostril_l)

                # Subtle eye-socket ambient occlusion aligned to (|x|=0.032, y_local=0.016)
                if -0.004 <= y_local <= 0.056 and 0.006 <= ax <= 0.068:
                    ex = ax - 0.032
                    ey = y_local - 0.016
                    socket_sh = _gauss(math.sqrt((ex / 0.018) ** 2 + (ey / 0.011) ** 2), 1.0)
                    r, g, b = _lerp_rgb((r, g, b), skin_shadow, 0.22 * socket_sh)

                    # Soft almond eye: sclera -> iris -> pupil -> catchlight -> lash rim
                    eye_ry = 0.0062 * max(0.25, 1.0 - (ex / 0.0135) ** 2)
                    eye_d = math.sqrt((ex / 0.0128) ** 2 + (ey / eye_ry) ** 2)
                    if eye_d < 1.35:
                        sclera_m = _smoothstep(1.06, 0.86, eye_d)
                        # Slight upper lid shadow on sclera
                        lid_sh = _smoothstep(0.001, 0.0055, ey)
                        sc = _lerp_rgb(sclera_col, (186.0, 174.0, 166.0), 0.38 * lid_sh)
                        r, g, b = _lerp_rgb((r, g, b), sc, sclera_m)

                        iris_r = math.sqrt(ex * ex + ey * ey)
                        if sclera_m > 0.02 and iris_r < 0.0065:
                            iris_m = _smoothstep(0.0059, 0.0047, iris_r)
                            ring_t = _smoothstep(0.0018, 0.0054, iris_r)
                            ir = _lerp_rgb(iris_inner, iris_outer, ring_t)
                            r, g, b = _lerp_rgb((r, g, b), ir, iris_m * sclera_m)
                            pupil_m = _smoothstep(0.0029, 0.0019, iris_r)
                            r, g, b = _lerp_rgb((r, g, b), pupil_col, pupil_m * sclera_m)
                            # Specular studio catchlight (upper-left offset)
                            catch_d = _dist2(x, y_local, 0.032 - 0.0018 if x > 0 else -0.032 - 0.0018, 0.016 + 0.0019)
                            catch_m = _smoothstep(0.0019, 0.0007, catch_d)
                            r, g, b = _lerp_rgb((r, g, b), (255.0, 252.0, 246.0), catch_m * sclera_m)

                        # Soft upper lash line
                        if ey >= -0.001:
                            lash_m = _gauss(eye_d - 1.0, 0.14)
                            r, g, b = _lerp_rgb((r, g, b), lash_col, 0.80 * lash_m)
                        else:
                            lower_lash_m = _gauss(eye_d - 1.02, 0.13)
                            r, g, b = _lerp_rgb((r, g, b), skin_shadow, 0.42 * lower_lash_m)

                    # Gentle arched eyebrow
                    brow_arch = 0.038 + 0.0045 * _gauss(ax - 0.035, 0.014) - 0.0025 * _smoothstep(0.044, 0.056, ax)
                    brow_m = (
                        _gauss(y_local - brow_arch, 0.0038)
                        * _smoothstep(0.055, 0.043, ax)
                        * _smoothstep(0.010, 0.018, ax)
                    )
                    r, g, b = _lerp_rgb((r, g, b), brow_col, 0.82 * brow_m)

                # Natural muted rose-terracotta lips aligned to (0, -0.058)
                if -0.078 <= y_local <= -0.040 and ax < 0.038:
                    mouth_w = 0.025
                    bow = 0.0028 * _gauss(ax - 0.006, 0.0045) - 0.0012 * _gauss(ax, 0.0035)
                    my = y_local + 0.058
                    upper_h = 0.0065 + bow
                    lower_h = 0.0085
                    lip_half_y = upper_h if my >= 0.0 else lower_h
                    lip_half_y *= max(0.2, 1.0 - (ax / mouth_w) ** 2)
                    lip_d = math.sqrt((ax / mouth_w) ** 2 + (my / lip_half_y) ** 2)
                    if lip_d < 1.35:
                        lip_m = _smoothstep(1.06, 0.72, lip_d)
                        r, g, b = _lerp_rgb((r, g, b), lip_base, 0.82 * lip_m)
                        # Lower lip gentle sheen
                        if my < 0.0:
                            sheen = _gauss(my + 0.0032, 0.0024) * _gauss(ax, 0.012)
                            r, g, b = _lerp_rgb((r, g, b), lip_hi, 0.35 * sheen * lip_m)
                        # Mouth parting line
                        crease = _gauss(my - 0.0004 * _gauss(ax, 0.012), 0.0013) * _smoothstep(1.0, 0.25, ax / mouth_w)
                        r, g, b = _lerp_rgb((r, g, b), lip_deep, 0.78 * crease)

            # Sculpted dark hairline & crown wrapping cleanly down back of head
            if in_head:
                # Front hairline curves across forehead; back drops low over occipital nape
                back_drop = _smoothstep(0.03, -0.04, z)
                hairline_y = (
                    0.068
                    - 0.018 * _smoothstep(0.038, 0.075, abs(x))
                    - 0.165 * back_drop
                )
                hair_m = _smoothstep(hairline_y - 0.012, hairline_y + 0.014, y_local)
                # Subtle strand highlight sheen across upper crown
                strand = 0.5 + 0.5 * math.sin(px * 0.45 + py * 0.08)
                hc = _lerp_rgb(hair_dark, hair_hi, 0.28 * strand + 0.25 * crown_t)
                r, g, b = _lerp_rgb((r, g, b), hc, hair_m)

            # Matte studio knit collar at base of neck/shoulders
            if collar_mask > 0.0:
                rib = col_knit[px] * 0.65 + knit_wave_y * 0.35
                knit_col = _lerp_rgb(collar_dark, collar_rib, rib)
                knit_col = _lerp_rgb(knit_col, collar_edge, 0.55 * collar_seam)
                r, g, b = _lerp_rgb((r, g, b), knit_col, collar_mask)

            out[idx] = int(max(0.0, min(255.0, round(r))))
            out[idx + 1] = int(max(0.0, min(255.0, round(g))))
            out[idx + 2] = int(max(0.0, min(255.0, round(b))))
            idx += 3

    return _write_png_rgb(width, height, bytes(out))


def _build_bust_mesh(rings: int = 34, segs: int = 44):
    """Return `(positions, normals, uvs, joints, weights, indices)` for a smooth Y-up head+neck bust."""
    positions: list[tuple[float, float, float]] = []
    uvs: list[tuple[float, float]] = []
    joints: list[tuple[int, int, int, int]] = []
    weights: list[tuple[float, float, float, float]] = []
    indices: list[int] = []

    for r in range(rings + 1):
        v = r / rings  # 0 = crown, 1 = collarbone base
        y_local, rad_x, rad_z = _profile_from_v(v)

        for s in range(segs + 1):
            u = s / segs  # 0 / 1 = back seam (-Z), 0.5 = front center (+Z)
            theta = u * 2.0 * math.pi
            ang = theta - math.pi * 0.5
            x = math.cos(ang) * rad_x
            z = math.sin(ang) * rad_z
            y = HEAD_Y + y_local

            # Sculpt gentle facial landmarks on the front hemisphere (+Z)
            if v <= 0.78 and z > 0.01:
                nose = _gauss(_dist2(x, y_local, 0.0, -0.012), 0.018) * (
                    1.0 if y_local < 0.025 and y_local > -0.045 else 0.35
                )
                z += 0.024 * nose
                brow = _gauss(abs(y_local - 0.036), 0.012) * _gauss(abs(x), 0.055)
                z += 0.008 * brow
                eye_l = _gauss(_dist2(x, y_local, 0.032, 0.016), 0.014)
                eye_r = _gauss(_dist2(x, y_local, -0.032, 0.016), 0.014)
                z -= 0.010 * (eye_l + eye_r)
                lip = _gauss(_dist2(x, y_local, 0.0, -0.058), 0.022)
                z += 0.008 * lip * _gauss(abs(x), 0.032)

            positions.append((x, y, z))
            # Cylindrical UV matching _build_studio_texture_png (zero back-of-head mirror)
            uvs.append((u, v))

            # Smooth skinning weights across Root (0), Neck (1), Head (2)
            t_head = _smoothstep(1.485, 1.560, y)
            t_neck_from_root = _smoothstep(1.388, 1.465, y)
            w_head = t_head
            w_neck = t_neck_from_root * (1.0 - t_head)
            w_root = max(0.0, 1.0 - w_head - w_neck)
            w_sum = w_root + w_neck + w_head or 1.0
            joints.append((0, 1, 2, 0))
            weights.append((w_root / w_sum, w_neck / w_sum, w_head / w_sum, 0.0))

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

    return positions, normals, uvs, joints, weights, indices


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


def _inverse_translation_mat4(tx: float, ty: float, tz: float) -> bytes:
    """Return column-major float32 inverse bind matrix for pure translation `(tx, ty, tz)`."""
    return struct.pack(
        "<16f",
        1.0, 0.0, 0.0, 0.0,
        0.0, 1.0, 0.0, 0.0,
        0.0, 0.0, 1.0, 0.0,
        -tx, -ty, -tz, 1.0,
    )


def generate_glb(out_path: Path) -> dict[str, int]:
    positions, normals, uvs, joints, weights, indices = _build_bust_mesh()
    png_bytes = _build_studio_texture_png(512, 512)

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

    # 0: Indices (uint16)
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

    # 1: Positions (float32 VEC3)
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

    # 2: Normals (float32 VEC3)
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

    # 3: UVs (float32 VEC2)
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

    # 4: JOINTS_0 (uint8 VEC4)
    joint_bytes = b"".join(struct.pack("<BBBB", *j) for j in joints)
    bv_joints = _append_chunk(joint_bytes, target=34962)
    acc_joints = len(accessors)
    accessors.append(
        {
            "bufferView": bv_joints,
            "componentType": 5121,
            "count": len(joints),
            "type": "VEC4",
        }
    )

    # 5: WEIGHTS_0 (float32 VEC4)
    weight_bytes = b"".join(struct.pack("<ffff", *w) for w in weights)
    bv_weights = _append_chunk(weight_bytes, target=34962)
    acc_weights = len(accessors)
    accessors.append(
        {
            "bufferView": bv_weights,
            "componentType": 5126,
            "count": len(weights),
            "type": "VEC4",
        }
    )

    # 6: inverseBindMatrices (5 joints: Root, Neck, Head, EyeL, EyeR)
    joint_world_positions = (
        (0.0, 1.388, 0.0),      # Root
        (0.0, 1.468, 0.0),      # Neck
        (0.0, 1.548, 0.0),      # Head
        (0.032, 1.666, 0.095),  # EyeL
        (-0.032, 1.666, 0.095), # EyeR
    )
    ibm_bytes = b"".join(_inverse_translation_mat4(*p) for p in joint_world_positions)
    bv_ibm = _append_chunk(ibm_bytes)
    acc_ibm = len(accessors)
    accessors.append(
        {
            "bufferView": bv_ibm,
            "componentType": 5126,
            "count": len(joint_world_positions),
            "type": "MAT4",
        }
    )

    # All 52 ARKit morph targets
    targets: list[dict[str, int]] = []
    for name in ARKIT_NAMES:
        deltas = [_morph_delta(name, x, y - HEAD_Y, z) for (x, y, z) in positions]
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

    # Embedded 512x512 studio texture PNG
    bv_img = _append_chunk(png_bytes)

    while len(buf) % 4 != 0:
        buf.append(0)

    gltf = {
        "asset": {"version": "2.0", "generator": "parame-starter-avatar-gen"},
        "scene": 0,
        "scenes": [{"nodes": [0, 1]}],
        "nodes": [
            {"name": "ParaMeStarterHead", "mesh": 0, "skin": 0},
            {"name": "Root", "translation": [0.0, 1.388, 0.0], "children": [2]},
            {"name": "Neck", "translation": [0.0, 0.08, 0.0], "children": [3]},
            {"name": "Head", "translation": [0.0, 0.08, 0.0], "children": [4, 5]},
            {"name": "EyeL", "translation": [0.032, 0.118, 0.095]},
            {"name": "EyeR", "translation": [-0.032, 0.118, 0.095]},
        ],
        "skins": [
            {
                "name": "ParaMeStarterRig",
                "skeleton": 1,
                "joints": [1, 2, 3, 4, 5],
                "inverseBindMatrices": acc_ibm,
            }
        ],
        "samplers": [
            {
                "magFilter": 9729,
                "minFilter": 9987,
                "wrapS": 10497,
                "wrapT": 33071,
            }
        ],
        "images": [
            {
                "bufferView": bv_img,
                "mimeType": "image/png",
                "name": "studio-base-color",
            }
        ],
        "textures": [
            {
                "sampler": 0,
                "source": 0,
            }
        ],
        "materials": [
            {
                "name": "StudioBust",
                "pbrMetallicRoughness": {
                    "baseColorTexture": {"index": 0},
                    "baseColorFactor": [1.0, 1.0, 1.0, 1.0],
                    "metallicFactor": 0.0,
                    "roughnessFactor": 0.78,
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
                        "attributes": {
                            "POSITION": 1,
                            "NORMAL": 2,
                            "TEXCOORD_0": 3,
                            "JOINTS_0": acc_joints,
                            "WEIGHTS_0": acc_weights,
                        },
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
        "skins": len(gltf["skins"]),
        "joints": len(gltf["skins"][0]["joints"]),
        "textures": len(gltf["textures"]),
        "images": len(gltf["images"]),
        "png_bytes": len(png_bytes),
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
