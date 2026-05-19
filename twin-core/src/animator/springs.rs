/// Exact analytical critically damped spring for scalar animation channels.
///
/// Unconditionally stable for any non-negative `dt_s` without sub-stepping or allocations.
#[derive(Debug, Clone, Copy, Default)]
pub(crate) struct Spring1D {
    pub value: f32,
    pub velocity: f32,
}

impl Spring1D {
    #[inline]
    pub(crate) fn reset(&mut self, value: f32) {
        self.value = if value.is_finite() { value } else { 0.0 };
        self.velocity = 0.0;
    }

    #[inline]
    pub(crate) fn step(&mut self, target: f32, omega: f32, dt_s: f32) -> f32 {
        let tgt = if target.is_finite() { target } else { 0.0 };
        if !self.value.is_finite() || !self.velocity.is_finite() {
            self.value = tgt;
            self.velocity = 0.0;
            return self.value;
        }
        if dt_s <= 0.0 || !dt_s.is_finite() || omega <= 0.0 || !omega.is_finite() {
            return self.value;
        }

        let x = self.value - tgt;
        let v = self.velocity;
        let exp = (-omega * dt_s).exp();
        let temp = (v + omega * x) * dt_s;
        let next_value = tgt + (x + temp) * exp;
        let next_velocity = (v - omega * temp) * exp;

        if next_value.is_finite() && next_velocity.is_finite() {
            self.value = next_value;
            self.velocity = next_velocity;
        } else {
            self.value = tgt;
            self.velocity = 0.0;
        }
        self.value
    }
}

/// Deterministic `SplitMix64` PRNG (zero external dependencies, never zero-stuck).
#[derive(Debug, Clone, Copy)]
pub(crate) struct SeededRng {
    state: u64,
}

impl SeededRng {
    #[inline]
    pub(crate) fn new(seed: u32) -> Self {
        let mut rng = Self {
            state: (seed as u64).wrapping_add(0x9E37_79B9_7F4A_7C15),
        };
        // Warm up once so adjacent seeds decorrelate immediately.
        let _ = rng.next_u64();
        rng
    }

    #[inline]
    pub(crate) fn next_u64(&mut self) -> u64 {
        self.state = self.state.wrapping_add(0x9E37_79B9_7F4A_7C15);
        let mut z = self.state;
        z = (z ^ (z >> 30)).wrapping_mul(0xBF58_476D_1CE4_E5B9);
        z = (z ^ (z >> 27)).wrapping_mul(0x94D0_49BB_1331_11EB);
        z ^ (z >> 31)
    }

    /// Returns a uniform float in `[0.0, 1.0)`.
    #[inline]
    pub(crate) fn next_f32(&mut self) -> f32 {
        let bits = (self.next_u64() >> 40) as u32;
        bits as f32 * (1.0 / (1u32 << 24) as f32)
    }

    /// Returns a uniform float in `[min, max)`.
    #[inline]
    pub(crate) fn range_f32(&mut self, min: f32, max: f32) -> f32 {
        min + (max - min) * self.next_f32()
    }
}

#[inline]
fn hash_grad_1d(i: i32, seed_offset: u32) -> f32 {
    let mut x = (i as u32).wrapping_add(seed_offset.wrapping_mul(0x9E37_79B9));
    x ^= x >> 16;
    x = x.wrapping_mul(0x7FEB_352D);
    x ^= x >> 15;
    x = x.wrapping_mul(0x846C_A68B);
    x ^= x >> 16;
    // Map to gradient in [-1.0, 1.0].
    (x as f32 / (u32::MAX as f32)) * 2.0 - 1.0
}

#[inline]
fn fade(t: f32) -> f32 {
    t * t * t * (t * (t * 6.0 - 15.0) + 10.0)
}

/// Deterministic 1D Perlin gradient noise returning values roughly in `[-1.0, 1.0]`.
#[inline]
pub(crate) fn perlin_1d(x: f32, seed_offset: u32) -> f32 {
    if !x.is_finite() {
        return 0.0;
    }
    let wrapped = x.rem_euclid(10_000.0);
    let i0 = wrapped.floor() as i32;
    let f = wrapped - i0 as f32;
    let g0 = hash_grad_1d(i0, seed_offset);
    let g1 = hash_grad_1d(i0 + 1, seed_offset);
    let n0 = g0 * f;
    let n1 = g1 * (f - 1.0);
    let u = fade(f);
    (n0 + (n1 - n0) * u) * 2.0
}

/// Converts intrinsic Euler angles `(pitch, yaw, roll)` in radians (Y-X-Z order)
/// to a normalized quaternion `(x, y, z, w)`.
#[inline]
pub(crate) fn euler_to_quat(pitch: f32, yaw: f32, roll: f32) -> [f32; 4] {
    let p = if pitch.is_finite() { pitch * 0.5 } else { 0.0 };
    let y = if yaw.is_finite() { yaw * 0.5 } else { 0.0 };
    let r = if roll.is_finite() { roll * 0.5 } else { 0.0 };

    let (sp, cp) = p.sin_cos();
    let (sy, cy) = y.sin_cos();
    let (sr, cr) = r.sin_cos();

    // q = q_yaw(Y) * q_pitch(X) * q_roll(Z)
    let x = cy * sp * cr + sy * cp * sr;
    let yq = sy * cp * cr - cy * sp * sr;
    let z = cy * cp * sr - sy * sp * cr;
    let w = cy * cp * cr + sy * sp * sr;

    let norm_sq = x * x + yq * yq + z * z + w * w;
    if !norm_sq.is_finite() || norm_sq < 1e-12 {
        return [0.0, 0.0, 0.0, 1.0];
    }
    let inv = 1.0 / norm_sq.sqrt();
    [x * inv, yq * inv, z * inv, w * inv]
}

#[inline]
pub(crate) fn clamp_unit(value: f32) -> f32 {
    if value.is_nan() || value <= 0.0 {
        0.0
    } else if value >= 1.0 {
        1.0
    } else {
        value
    }
}

#[inline]
pub(crate) fn clamp_range(value: f32, min: f32, max: f32) -> f32 {
    if value.is_nan() {
        0.0
    } else if value < min {
        min
    } else if value > max {
        max
    } else {
        value
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn spring_converges_without_overshoot_or_nan() {
        let mut s = Spring1D::default();
        for _ in 0..60 {
            let v = s.step(1.0, 20.0, 1.0 / 60.0);
            assert!(v.is_finite());
            assert!(v >= 0.0 && v <= 1.001, "unexpected overshoot: {v}");
        }
        assert!((s.value - 1.0).abs() < 1e-4);

        // Large clamped dt remains finite and matches the exact analytical solution:
        // for omega*dt = 3.0 from rest, x(t) = target * (1 - (1 + 3) * exp(-3)).
        let mut large = Spring1D::default();
        let v = large.step(0.8, 30.0, 0.1);
        let expected = 0.8 * (1.0 - 4.0 * (-3.0f32).exp());
        assert!(v.is_finite() && (v - expected).abs() < 1e-5, "got {v}, expected {expected}");
    }

    #[test]
    fn euler_to_quat_is_unit_length() {
        assert_eq!(euler_to_quat(0.0, 0.0, 0.0), [0.0, 0.0, 0.0, 1.0]);
        let q = euler_to_quat(0.25, -0.4, 0.15);
        let norm = (q[0] * q[0] + q[1] * q[1] + q[2] * q[2] + q[3] * q[3]).sqrt();
        assert!((norm - 1.0).abs() < 1e-5);
    }
}
