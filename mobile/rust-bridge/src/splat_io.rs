//! Gaussian splat pruning, IMU gravity auto-leveling, and compact `.splat` export.

use serde::{Deserialize, Serialize};

#[derive(Debug, Clone, Copy, Serialize, Deserialize, PartialEq)]
pub struct GaussianRecord {
    pub pos: [f32; 3],
    pub scale: [f32; 3],
    pub quat_xyzw: [f32; 4],
    pub rgba: [u8; 4],
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
pub struct SplatPruneStats {
    pub input_count: usize,
    pub output_count: usize,
    pub removed_non_finite: usize,
    pub removed_low_opacity: usize,
}

fn normalize3(v: [f32; 3]) -> [f32; 3] {
    let mag = (v[0] * v[0] + v[1] * v[1] + v[2] * v[2]).sqrt();
    if mag < 1e-8 || !mag.is_finite() {
        [0.0, 1.0, 0.0]
    } else {
        [v[0] / mag, v[1] / mag, v[2] / mag]
    }
}

fn cross(a: [f32; 3], b: [f32; 3]) -> [f32; 3] {
    [
        a[1] * b[2] - a[2] * b[1],
        a[2] * b[0] - a[0] * b[2],
        a[0] * b[1] - a[1] * b[0],
    ]
}

fn dot(a: [f32; 3], b: [f32; 3]) -> f32 {
    a[0] * b[0] + a[1] * b[1] + a[2] * b[2]
}

fn quat_rotate(q: [f32; 4], v: [f32; 3]) -> [f32; 3] {
    let u = [q[0], q[1], q[2]];
    let s = q[3];
    let uv = cross(u, v);
    let uuv = cross(u, uv);
    [
        v[0] + 2.0 * (s * uv[0] + uuv[0]),
        v[1] + 2.0 * (s * uv[1] + uuv[1]),
        v[2] + 2.0 * (s * uv[2] + uuv[2]),
    ]
}

/// Computes the minimal rotation quaternion mapping `from_up` onto canonical `[0, 1, 0]`.
pub fn quat_align_to_y_up(from_up: [f32; 3]) -> [f32; 4] {
    let f = normalize3(from_up);
    let t = [0.0f32, 1.0, 0.0];
    let d = dot(f, t).clamp(-1.0, 1.0);
    if d > 0.9999 {
        return [0.0, 0.0, 0.0, 1.0];
    }
    if d < -0.9999 {
        // 180-degree rotation around X axis.
        return [1.0, 0.0, 0.0, 0.0];
    }
    let c = cross(f, t);
    let q = [c[0], c[1], c[2], 1.0 + d];
    let mag = (q[0] * q[0] + q[1] * q[1] + q[2] * q[2] + q[3] * q[3]).sqrt();
    [q[0] / mag, q[1] / mag, q[2] / mag, q[3] / mag]
}

fn quat_mul(a: [f32; 4], b: [f32; 4]) -> [f32; 4] {
    let q = [
        a[3] * b[0] + a[0] * b[3] + a[1] * b[2] - a[2] * b[1],
        a[3] * b[1] - a[0] * b[2] + a[1] * b[3] + a[2] * b[0],
        a[3] * b[2] + a[0] * b[1] - a[1] * b[0] + a[2] * b[3],
        a[3] * b[3] - a[0] * b[0] - a[1] * b[1] - a[2] * b[2],
    ];
    let mag = (q[0] * q[0] + q[1] * q[1] + q[2] * q[2] + q[3] * q[3]).sqrt();
    if mag < 1e-8 || !mag.is_finite() {
        [0.0, 0.0, 0.0, 1.0]
    } else {
        [q[0] / mag, q[1] / mag, q[2] / mag, q[3] / mag]
    }
}

/// Auto-levels Gaussian positions and orientations in place using the recorded IMU up-vector.
pub fn level_positions_with_gravity(points: &mut [GaussianRecord], imu_up: [f32; 3]) -> [f32; 4] {
    let q = quat_align_to_y_up(imu_up);
    for p in points.iter_mut() {
        p.pos = quat_rotate(q, p.pos);
        p.quat_xyzw = quat_mul(q, p.quat_xyzw);
    }
    q
}

/// Removes non-finite splats and Gaussians below linear `min_opacity` (in `[0.0, 1.0]`).
pub fn prune_gaussians(
    points: &[GaussianRecord],
    min_opacity: f32,
) -> (Vec<GaussianRecord>, SplatPruneStats) {
    let min_alpha = (min_opacity.clamp(0.0, 1.0) * 255.0).round() as u8;
    let mut out = Vec::with_capacity(points.len());
    let mut removed_non_finite = 0usize;
    let mut removed_low_opacity = 0usize;

    for &g in points {
        let finite = g.pos.iter().all(|v| v.is_finite())
            && g.scale.iter().all(|v| v.is_finite() && *v >= 0.0)
            && g.quat_xyzw.iter().all(|v| v.is_finite());
        if !finite {
            removed_non_finite += 1;
            continue;
        }
        if g.rgba[3] < min_alpha {
            removed_low_opacity += 1;
            continue;
        }
        out.push(g);
    }

    let stats = SplatPruneStats {
        input_count: points.len(),
        output_count: out.len(),
        removed_non_finite,
        removed_low_opacity,
    };
    (out, stats)
}

/// Encodes Gaussians into the standard 32-byte `.splat` binary layout
/// (`pos: 3×f32`, `scale: 3×f32`, `rgba: 4×u8`, `rot: 4×u8`).
pub fn convert_gaussians_to_splat_bytes(points: &[GaussianRecord]) -> Vec<u8> {
    let mut buf = Vec::with_capacity(points.len() * 32);
    for g in points {
        for v in g.pos {
            buf.extend_from_slice(&v.to_le_bytes());
        }
        for v in g.scale {
            buf.extend_from_slice(&v.to_le_bytes());
        }
        buf.extend_from_slice(&g.rgba);
        // Canonical wxyz packed to [0..=255] matching antimatter15/splat convention
        let mag = (g.quat_xyzw[0].powi(2)
            + g.quat_xyzw[1].powi(2)
            + g.quat_xyzw[2].powi(2)
            + g.quat_xyzw[3].powi(2))
        .sqrt()
        .max(1e-8);
        let rot = [g.quat_xyzw[3], g.quat_xyzw[0], g.quat_xyzw[1], g.quat_xyzw[2]];
        for c in rot {
            let byte = ((c / mag) * 128.0 + 128.0).clamp(0.0, 255.0).round() as u8;
            buf.push(byte);
        }
    }
    buf
}

/// Encodes Gaussians as a standard ASCII 3DGS `.ply` readable by Blender, MeshLab, and SuperSplat.
pub fn convert_gaussians_to_ply_bytes(points: &[GaussianRecord]) -> Vec<u8> {
    const SH_C0: f32 = 0.28209479;
    let mut out = String::with_capacity(512 + points.len() * 140);
    out.push_str("ply\nformat ascii 1.0\n");
    out.push_str(&format!("element vertex {}\n", points.len()));
    out.push_str(
        "property float x\nproperty float y\nproperty float z\n\
         property uchar red\nproperty uchar green\nproperty uchar blue\nproperty uchar alpha\n\
         property float f_dc_0\nproperty float f_dc_1\nproperty float f_dc_2\n\
         property float opacity\n\
         property float scale_0\nproperty float scale_1\nproperty float scale_2\n\
         property float rot_0\nproperty float rot_1\nproperty float rot_2\nproperty float rot_3\n\
         end_header\n",
    );
    for g in points {
        let r = g.rgba[0];
        let gr = g.rgba[1];
        let b = g.rgba[2];
        let a = g.rgba[3];
        let dc0 = ((r as f32 / 255.0) - 0.5) / SH_C0;
        let dc1 = ((gr as f32 / 255.0) - 0.5) / SH_C0;
        let dc2 = ((b as f32 / 255.0) - 0.5) / SH_C0;
        let lin_a = (a as f32 / 255.0).clamp(1e-4, 0.9999);
        let logit_op = (lin_a / (1.0 - lin_a)).ln();
        let sx = g.scale[0].max(1e-5).ln();
        let sy = g.scale[1].max(1e-5).ln();
        let sz = g.scale[2].max(1e-5).ln();
        out.push_str(&format!(
            "{:.5} {:.5} {:.5} {} {} {} {} {:.4} {:.4} {:.4} {:.4} {:.4} {:.4} {:.4} {:.4} {:.4} {:.4} {:.4}\n",
            g.pos[0], g.pos[1], g.pos[2],
            r, gr, b, a,
            dc0, dc1, dc2, logit_op,
            sx, sy, sz,
            g.quat_xyzw[3], g.quat_xyzw[0], g.quat_xyzw[1], g.quat_xyzw[2],
        ));
    }
    out.into_bytes()
}
