//! Fast edge-aware guided filter (He et al.) refining coarse MediaPipe Selfie Segmentation
//! masks against full-resolution RGB edges to eliminate wispy-hair halos.

use serde::{Deserialize, Serialize};

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
pub struct MaskStats {
    pub width: usize,
    pub height: usize,
    pub soft_edge_pixels: usize,
    pub foreground_fraction: f32,
}

fn box_blur_f32(src: &[f32], width: usize, height: usize, radius: usize) -> Vec<f32> {
    if radius == 0 || width == 0 || height == 0 {
        return src.to_vec();
    }
    let mut horiz = vec![0.0f32; width * height];
    let mut out = vec![0.0f32; width * height];

    for y in 0..height {
        let row = y * width;
        for x in 0..width {
            let x0 = x.saturating_sub(radius);
            let x1 = (x + radius).min(width - 1);
            let mut sum = 0.0f32;
            for xi in x0..=x1 {
                sum += src[row + xi];
            }
            horiz[row + x] = sum / (x1 - x0 + 1) as f32;
        }
    }

    for y in 0..height {
        let y0 = y.saturating_sub(radius);
        let y1 = (y + radius).min(height - 1);
        for x in 0..width {
            let mut sum = 0.0f32;
            for yi in y0..=y1 {
                sum += horiz[yi * width + x];
            }
            out[y * width + x] = sum / (y1 - y0 + 1) as f32;
        }
    }
    out
}

/// Refines a coarse `[0..=255]` alpha mask using grayscale luminance derived from `rgb`.
/// Preserves smooth semi-transparent gradients around fine hair boundaries.
pub fn guided_filter_alpha(
    rgb: &[u8],
    rough_mask: &[u8],
    width: usize,
    height: usize,
    radius: usize,
    eps: f32,
) -> (Vec<u8>, MaskStats) {
    let Some(n) = width.checked_mul(height) else {
        return (
            Vec::new(),
            MaskStats {
                width,
                height,
                soft_edge_pixels: 0,
                foreground_fraction: 0.0,
            },
        );
    };
    let Some(rgb_len) = n.checked_mul(3) else {
        return (
            Vec::new(),
            MaskStats {
                width,
                height,
                soft_edge_pixels: 0,
                foreground_fraction: 0.0,
            },
        );
    };
    if n == 0 || rgb.len() < rgb_len || rough_mask.len() < n {
        return (
            Vec::new(),
            MaskStats {
                width,
                height,
                soft_edge_pixels: 0,
                foreground_fraction: 0.0,
            },
        );
    }
    let radius = radius.min(64);

    let guide: Vec<f32> = (0..n)
        .map(|i| {
            (0.2126 * rgb[i * 3] as f32
                + 0.7152 * rgb[i * 3 + 1] as f32
                + 0.0722 * rgb[i * 3 + 2] as f32)
                / 255.0
        })
        .collect();
    let p: Vec<f32> = rough_mask.iter().take(n).map(|&v| v as f32 / 255.0).collect();

    let mean_i = box_blur_f32(&guide, width, height, radius);
    let mean_p = box_blur_f32(&p, width, height, radius);
    let ii: Vec<f32> = guide.iter().map(|&v| v * v).collect();
    let ip: Vec<f32> = guide.iter().zip(&p).map(|(&a, &b)| a * b).collect();
    let mean_ii = box_blur_f32(&ii, width, height, radius);
    let mean_ip = box_blur_f32(&ip, width, height, radius);

    let safe_eps = if eps.is_finite() { eps.max(1e-6) } else { 1e-4 };
    let mut a = vec![0.0f32; n];
    let mut b = vec![0.0f32; n];
    for i in 0..n {
        let var_i = (mean_ii[i] - mean_i[i] * mean_i[i]).max(0.0);
        let cov_ip = mean_ip[i] - mean_i[i] * mean_p[i];
        a[i] = cov_ip / (var_i + safe_eps);
        b[i] = mean_p[i] - a[i] * mean_i[i];
    }

    let mean_a = box_blur_f32(&a, width, height, radius);
    let mean_b = box_blur_f32(&b, width, height, radius);

    let mut out = Vec::with_capacity(n);
    let mut soft_edge = 0usize;
    let mut fg_sum = 0.0f64;
    for i in 0..n {
        let q = (mean_a[i] * guide[i] + mean_b[i]).clamp(0.0, 1.0);
        let byte = (q * 255.0).round() as u8;
        if byte > 10 && byte < 245 {
            soft_edge += 1;
        }
        fg_sum += q as f64;
        out.push(byte);
    }

    (
        out,
        MaskStats {
            width,
            height,
            soft_edge_pixels: soft_edge,
            foreground_fraction: (fg_sum / n as f64) as f32,
        },
    )
}
