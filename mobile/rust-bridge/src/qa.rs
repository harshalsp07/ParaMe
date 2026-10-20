//! On-device capture QA: Laplacian sharpness, Rec.709 exposure, L/R cheek symmetry,
//! glare detection, halo dome bin coverage, and studio mastery scorecard.

use serde::{Deserialize, Serialize};

#[derive(Debug, Clone, Copy)]
pub struct QaThresholds {
    pub max_angle_deg: f32,
    pub min_sharpness: f32,
    pub min_exposure: f32,
    pub max_exposure: f32,
    pub min_eye_openness: f32,
    pub min_symmetry_ratio: f32,
    pub max_glare_fraction: f32,
}

impl Default for QaThresholds {
    /// Matches ParaMe web thresholds (`frontend/lib/twin/face-qa.ts`).
    fn default() -> Self {
        Self {
            max_angle_deg: 10.0,
            min_sharpness: 80.0,
            min_exposure: 70.0,
            max_exposure: 210.0,
            min_eye_openness: 0.45,
            min_symmetry_ratio: 0.72,
            max_glare_fraction: 0.08,
        }
    }
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
pub struct FrameQaScore {
    pub ok: bool,
    pub sharpness: f32,
    pub exposure: f32,
    pub lr_symmetry_ratio: f32,
    pub glare_fraction: f32,
    pub eye_openness: f32,
    pub suggested_softbox_left_boost: f32,
    pub suggested_softbox_right_boost: f32,
    pub hint: String,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
pub struct HaloScorecard {
    pub total_bins: usize,
    pub locked_bins: usize,
    pub coverage_pct: f32,
    pub avg_sharpness: f32,
    pub avg_symmetry_pct: f32,
    pub grade: String,
}

#[inline]
fn luma(r: u8, g: u8, b: u8) -> f32 {
    0.2126 * r as f32 + 0.7152 * g as f32 + 0.0722 * b as f32
}

fn checked_rgb_len(width: usize, height: usize) -> Option<(usize, usize)> {
    let pixels = width.checked_mul(height)?;
    let bytes = pixels.checked_mul(3)?;
    Some((pixels, bytes))
}

pub fn compute_mean_luma(rgb: &[u8], width: usize, height: usize) -> f32 {
    let Some((pixels, bytes)) = checked_rgb_len(width, height) else {
        return 0.0;
    };
    if pixels == 0 || rgb.len() < bytes {
        return 0.0;
    }
    let sum: f64 = (0..pixels)
        .map(|i| luma(rgb[i * 3], rgb[i * 3 + 1], rgb[i * 3 + 2]) as f64)
        .sum();
    (sum / pixels as f64) as f32
}

pub fn compute_laplacian_variance(rgb: &[u8], width: usize, height: usize) -> f32 {
    let Some((pixels, bytes)) = checked_rgb_len(width, height) else {
        return 0.0;
    };
    if width < 3 || height < 3 || rgb.len() < bytes {
        return 0.0;
    }
    let gray: Vec<f32> = (0..pixels)
        .map(|i| luma(rgb[i * 3], rgb[i * 3 + 1], rgb[i * 3 + 2]))
        .collect();
    let mut mean = 0.0f64;
    let mut m2 = 0.0f64;
    let mut n = 0usize;
    for y in 1..height - 1 {
        let row = y * width;
        for x in 1..width - 1 {
            let lap = (gray[row - width + x]
                + gray[row + width + x]
                + gray[row + x - 1]
                + gray[row + x + 1]
                - 4.0 * gray[row + x]) as f64;
            n += 1;
            let delta = lap - mean;
            mean += delta / n as f64;
            m2 += delta * (lap - mean);
        }
    }
    if n < 2 {
        0.0
    } else {
        (m2 / n as f64) as f32
    }
}

/// Returns `(lr_symmetry_ratio, glare_fraction, left_boost, right_boost)`.
pub fn compute_lighting_symmetry(rgb: &[u8], width: usize, height: usize) -> (f32, f32, f32, f32) {
    let Some((total, bytes)) = checked_rgb_len(width, height) else {
        return (1.0, 0.0, 0.0, 0.0);
    };
    if width < 2 || height == 0 || rgb.len() < bytes {
        return (1.0, 0.0, 0.0, 0.0);
    }
    let mid = width / 2;
    let mut left_sum = 0.0f64;
    let mut right_sum = 0.0f64;
    let mut left_cnt = 0usize;
    let mut right_cnt = 0usize;
    let mut glare_cnt = 0usize;

    for y in 0..height {
        let row = y * width;
        for x in 0..width {
            let idx = (row + x) * 3;
            let yv = luma(rgb[idx], rgb[idx + 1], rgb[idx + 2]);
            if yv >= 245.0 {
                glare_cnt += 1;
            }
            if x < mid {
                left_sum += yv as f64;
                left_cnt += 1;
            } else {
                right_sum += yv as f64;
                right_cnt += 1;
            }
        }
    }

    let l_mean = if left_cnt > 0 { (left_sum / left_cnt as f64) as f32 } else { 0.0 };
    let r_mean = if right_cnt > 0 { (right_sum / right_cnt as f64) as f32 } else { 0.0 };
    let hi = l_mean.max(r_mean).max(1.0);
    let lo = l_mean.min(r_mean).max(0.0);
    let ratio = (lo / hi).clamp(0.0, 1.0);
    let glare = glare_cnt as f32 / total as f32;

    // Asymmetric adaptive screen softbox boost for the darker cheek side.
    let deficit = (1.0 - ratio).clamp(0.0, 1.0);
    let (left_boost, right_boost) = if l_mean < r_mean {
        (deficit, deficit * 0.25)
    } else if r_mean < l_mean {
        (deficit * 0.25, deficit)
    } else {
        (0.0, 0.0)
    };
    (ratio, glare, left_boost, right_boost)
}

pub fn score_frame_qa(
    rgb: &[u8],
    width: usize,
    height: usize,
    yaw_deg: f32,
    pitch_deg: f32,
    roll_deg: f32,
    eye_openness: f32,
    thresholds: QaThresholds,
) -> FrameQaScore {
    let sharpness = compute_laplacian_variance(rgb, width, height);
    let exposure = compute_mean_luma(rgb, width, height);
    let (lr_symmetry_ratio, glare_fraction, left_boost, right_boost) =
        compute_lighting_symmetry(rgb, width, height);

    let angles_finite = yaw_deg.is_finite() && pitch_deg.is_finite() && roll_deg.is_finite();
    let safe_eye = if eye_openness.is_finite() {
        eye_openness.clamp(0.0, 1.0)
    } else {
        0.0
    };

    let hint = if !angles_finite {
        "Center your face inside the halo"
    } else if yaw_deg.abs() >= thresholds.max_angle_deg {
        "Look straight ahead before locking"
    } else if pitch_deg.abs() >= thresholds.max_angle_deg {
        "Keep your chin level"
    } else if roll_deg.abs() >= thresholds.max_angle_deg {
        "Level your head side to side"
    } else if sharpness < thresholds.min_sharpness {
        "Hold steady — photo looks soft"
    } else if exposure < thresholds.min_exposure {
        "Too dim — face a window or enable softbox"
    } else if exposure > thresholds.max_exposure || glare_fraction > thresholds.max_glare_fraction {
        "Reduce harsh glare on skin or glasses"
    } else if lr_symmetry_ratio < thresholds.min_symmetry_ratio {
        "Evening out side lighting with softbox"
    } else if safe_eye < thresholds.min_eye_openness {
        "Keep both eyes open"
    } else {
        "Ready — lock this angle"
    };

    let ok = angles_finite
        && yaw_deg.abs() < thresholds.max_angle_deg
        && pitch_deg.abs() < thresholds.max_angle_deg
        && roll_deg.abs() < thresholds.max_angle_deg
        && sharpness >= thresholds.min_sharpness
        && exposure >= thresholds.min_exposure
        && exposure <= thresholds.max_exposure
        && glare_fraction <= thresholds.max_glare_fraction
        && lr_symmetry_ratio >= thresholds.min_symmetry_ratio
        && safe_eye >= thresholds.min_eye_openness;

    FrameQaScore {
        ok,
        sharpness,
        exposure,
        lr_symmetry_ratio,
        glare_fraction,
        eye_openness: safe_eye,
        suggested_softbox_left_boost: left_boost,
        suggested_softbox_right_boost: right_boost,
        hint: hint.to_string(),
    }
}

pub fn compute_coverage_scorecard(
    total_bins: usize,
    locked_sharpness: &[f32],
    locked_symmetry: &[f32],
) -> HaloScorecard {
    let locked_bins = locked_sharpness.len().min(total_bins);
    let coverage_pct = if total_bins > 0 {
        (locked_bins as f32 / total_bins as f32) * 100.0
    } else {
        0.0
    };
    let (sharp_sum, sharp_cnt) = locked_sharpness
        .iter()
        .copied()
        .filter(|v| v.is_finite())
        .fold((0.0f32, 0usize), |(s, c), v| (s + v, c + 1));
    let avg_sharpness = if sharp_cnt == 0 {
        0.0
    } else {
        sharp_sum / sharp_cnt as f32
    };
    let (sym_sum, sym_cnt) = locked_symmetry
        .iter()
        .copied()
        .filter(|v| v.is_finite())
        .fold((0.0f32, 0usize), |(s, c), v| (s + v.clamp(0.0, 1.0), c + 1));
    let avg_symmetry_pct = if sym_cnt == 0 {
        0.0
    } else {
        (sym_sum / sym_cnt as f32) * 100.0
    };

    let grade = if coverage_pct >= 99.0 && avg_sharpness >= 130.0 && avg_symmetry_pct >= 88.0 {
        "S+"
    } else if coverage_pct >= 85.0 && avg_sharpness >= 100.0 && avg_symmetry_pct >= 80.0 {
        "A"
    } else if coverage_pct >= 65.0 && avg_sharpness >= 80.0 {
        "B"
    } else {
        "C"
    };

    HaloScorecard {
        total_bins,
        locked_bins,
        coverage_pct,
        avg_sharpness,
        avg_symmetry_pct,
        grade: grade.to_string(),
    }
}
