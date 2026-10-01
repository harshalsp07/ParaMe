use serde::Deserialize;
#[cfg(target_arch = "wasm32")]
use wasm_bindgen::prelude::*;

/// Number of Oculus visemes matching `@met4citizen/headaudio` and `TalkingHead`.
pub const VISEME_COUNT: usize = 15;

/// Canonical Oculus viseme order matching `@met4citizen/headaudio` / `TalkingHead`.
pub const VISEME_NAMES: [&str; VISEME_COUNT] = [
    "sil", "PP", "FF", "TH", "DD", "kk", "CH", "SS", "nn", "RR", "aa", "E", "ih", "oh", "ou",
];

/// Number of Apple ARKit facial blendshapes.
pub const ARKIT_COUNT: usize = 52;

/// Canonical Apple ARKit 52 blendshape names in alphabetical order.
pub const ARKIT_NAMES: [&str; ARKIT_COUNT] = [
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
];

const MAX_CROSSFADE_HALF_MS: f64 = 25.0;
const BOUNDARY_EPS_MS: f64 = 1e-6;

/// Returns the canonical index of an Oculus viseme name.
pub fn viseme_index(name: &str) -> Option<usize> {
    VISEME_NAMES.iter().position(|&candidate| candidate == name)
}

/// Resolves canonical Oculus viseme names plus legacy uppercase vowel aliases
/// (`"I"`, `"O"`, `"U"`) emitted by older Piper backends.
fn phoneme_viseme_index(name: &str) -> Option<usize> {
    viseme_index(name).or_else(|| match name {
        "I" => viseme_index("ih"),
        "O" => viseme_index("oh"),
        "U" => viseme_index("ou"),
        _ => None,
    })
}

/// Returns the canonical Apple index of an ARKit blendshape name.
pub fn arkit_index(name: &str) -> Option<usize> {
    ARKIT_NAMES.binary_search(&name).ok()
}

#[derive(Debug, Clone, Copy)]
struct PhonemeEvent {
    t_ms: f64,
    dur_ms: f64,
    viseme: usize,
}

impl PhonemeEvent {
    #[inline]
    fn end_ms(self) -> f64 {
        self.t_ms + self.dur_ms
    }
}

#[derive(Deserialize)]
struct RawPhonemeEvent {
    t_ms: f64,
    dur_ms: f64,
    viseme: String,
}

#[derive(Deserialize)]
struct RawArkitPayload {
    fps: f64,
    names: Vec<String>,
    frames: Vec<Vec<f64>>,
}

#[inline]
fn clamp_unit_f64(value: f64) -> f32 {
    if value.is_nan() || value <= 0.0 {
        0.0
    } else if value >= 1.0 {
        1.0
    } else {
        value as f32
    }
}

#[inline]
fn clamp_unit_f32(value: f32) -> f32 {
    if value.is_nan() || value <= 0.0 {
        0.0
    } else if value >= 1.0 {
        1.0
    } else {
        value
    }
}

#[inline]
fn crossfade_half_ms(left_dur_ms: f64, right_dur_ms: f64) -> f64 {
    (left_dur_ms.min(right_dur_ms) * 0.25).min(MAX_CROSSFADE_HALF_MS)
}

#[inline]
fn catmull_rom(p0: f32, p1: f32, p2: f32, p3: f32, t: f32) -> f32 {
    let t2 = t * t;
    let t3 = t2 * t;
    0.5 * ((2.0 * p1)
        + (-p0 + p2) * t
        + (2.0 * p0 - 5.0 * p1 + 4.0 * p2 - p3) * t2
        + (-p0 + 3.0 * p1 - 3.0 * p2 + p3) * t3)
}

/// Deterministic timeline mixer for Piper phoneme alignments and LAM ARKit-52 frames.
#[cfg_attr(target_arch = "wasm32", wasm_bindgen)]
#[derive(Debug, Default)]
pub struct ExpressionTimeline {
    phonemes: Vec<PhonemeEvent>,
    phonemes_end_ms: f64,
    phonemes_have_overlap: bool,
    arkit_fps: f64,
    arkit_frames: Vec<[f32; ARKIT_COUNT]>,
}

impl ExpressionTimeline {
    /// Parses and validates a Piper phoneme alignment JSON array.
    ///
    /// On error, existing phoneme state is preserved untouched.
    pub fn load_phonemes_json_str(&mut self, json: &str) -> Result<(), String> {
        let raw_events: Vec<RawPhonemeEvent> =
            serde_json::from_str(json).map_err(|err| format!("invalid phonemes JSON: {err}"))?;

        let mut parsed = Vec::with_capacity(raw_events.len());
        for (idx, raw) in raw_events.into_iter().enumerate() {
            if !raw.t_ms.is_finite() || raw.t_ms < 0.0 {
                return Err(format!("phoneme[{idx}] has invalid t_ms: {}", raw.t_ms));
            }
            if !raw.dur_ms.is_finite() || raw.dur_ms <= 0.0 {
                return Err(format!("phoneme[{idx}] has invalid dur_ms: {}", raw.dur_ms));
            }
            let viseme = phoneme_viseme_index(&raw.viseme)
                .ok_or_else(|| format!("phoneme[{idx}] has unknown viseme: {}", raw.viseme))?;
            parsed.push(PhonemeEvent {
                t_ms: raw.t_ms,
                dur_ms: raw.dur_ms,
                viseme,
            });
        }

        parsed.sort_by(|a, b| a.t_ms.total_cmp(&b.t_ms));

        let mut end_ms = 0.0f64;
        let mut have_overlap = false;
        for (i, ev) in parsed.iter().enumerate() {
            if i > 0 && ev.t_ms < parsed[i - 1].end_ms() - BOUNDARY_EPS_MS {
                have_overlap = true;
            }
            end_ms = end_ms.max(ev.end_ms());
        }

        self.phonemes = parsed;
        self.phonemes_end_ms = end_ms;
        self.phonemes_have_overlap = have_overlap;
        Ok(())
    }

    /// Parses and validates a `LAM_Audio2Expression` ARKit frame payload, remapping
    /// `names` onto canonical Apple ARKit-52 indices and clamping weights to `[0.0, 1.0]`.
    ///
    /// On error, existing ARKit state is preserved untouched.
    pub fn load_arkit_frames_json_str(&mut self, json: &str) -> Result<(), String> {
        let raw: RawArkitPayload =
            serde_json::from_str(json).map_err(|err| format!("invalid ARKit JSON: {err}"))?;

        if !raw.fps.is_finite() || raw.fps <= 0.0 {
            return Err(format!("invalid ARKit fps: {}", raw.fps));
        }

        let mut seen = [false; ARKIT_COUNT];
        let mut remap = Vec::with_capacity(raw.names.len());
        for (col, name) in raw.names.iter().enumerate() {
            let canonical_idx = arkit_index(name)
                .ok_or_else(|| format!("names[{col}] is not a canonical ARKit name: {name}"))?;
            if seen[canonical_idx] {
                return Err(format!("duplicate ARKit name at names[{col}]: {name}"));
            }
            seen[canonical_idx] = true;
            remap.push(canonical_idx);
        }

        let expected_len = remap.len();
        let mut frames = Vec::with_capacity(raw.frames.len());
        for (row_idx, row) in raw.frames.into_iter().enumerate() {
            if row.len() != expected_len {
                return Err(format!(
                    "frames[{row_idx}] length {} does not match names length {expected_len}",
                    row.len()
                ));
            }
            let mut canonical = [0.0f32; ARKIT_COUNT];
            for (col, value) in row.into_iter().enumerate() {
                canonical[remap[col]] = clamp_unit_f64(value);
            }
            frames.push(canonical);
        }

        self.arkit_fps = raw.fps;
        self.arkit_frames = frames;
        Ok(())
    }
}

#[cfg_attr(target_arch = "wasm32", wasm_bindgen)]
impl ExpressionTimeline {
    #[cfg_attr(target_arch = "wasm32", wasm_bindgen(constructor))]
    pub fn new() -> ExpressionTimeline {
        ExpressionTimeline::default()
    }

    #[cfg(target_arch = "wasm32")]
    pub fn load_phonemes_json(&mut self, json: &str) -> Result<(), JsValue> {
        self.load_phonemes_json_str(json)
            .map_err(|err| JsValue::from_str(&err))
    }

    #[cfg(target_arch = "wasm32")]
    pub fn load_arkit_frames_json(&mut self, json: &str) -> Result<(), JsValue> {
        self.load_arkit_frames_json_str(json)
            .map_err(|err| JsValue::from_str(&err))
    }

    /// Samples 15 Oculus viseme weights at `t_ms` with linear boundary cross-fades.
    /// Returns `false` (and zeroes `out_15`) outside the loaded timeline range.
    pub fn sample_visemes(&self, t_ms: f64, out_15: &mut [f32]) -> bool {
        out_15.fill(0.0);
        if out_15.len() < VISEME_COUNT
            || self.phonemes.is_empty()
            || !t_ms.is_finite()
            || t_ms < self.phonemes[0].t_ms
            || t_ms >= self.phonemes_end_ms
        {
            return false;
        }

        if self.phonemes_have_overlap {
            let mut count = 0usize;
            for ev in &self.phonemes {
                if t_ms >= ev.t_ms && t_ms < ev.end_ms() {
                    out_15[ev.viseme] += 1.0;
                    count += 1;
                }
            }
            if count == 0 {
                out_15[0] = 1.0;
            } else if count > 1 {
                let scale = 1.0 / count as f32;
                for weight in &mut out_15[..VISEME_COUNT] {
                    *weight = clamp_unit_f32(*weight * scale);
                }
            }
            return true;
        }

        let pos = self.phonemes.partition_point(|ev| ev.t_ms <= t_ms);
        if pos == 0 {
            return false;
        }
        let idx = pos - 1;
        let curr = self.phonemes[idx];

        if t_ms >= curr.end_ms() {
            // Inside a gap between events -> silence viseme.
            out_15[0] = 1.0;
            return true;
        }

        if idx > 0 {
            let prev = self.phonemes[idx - 1];
            if (curr.t_ms - prev.end_ms()).abs() <= BOUNDARY_EPS_MS {
                let half = crossfade_half_ms(prev.dur_ms, curr.dur_ms);
                if half > 0.0 && t_ms < curr.t_ms + half {
                    let w_curr = clamp_unit_f64(0.5 + 0.5 * ((t_ms - curr.t_ms) / half));
                    let w_prev = clamp_unit_f32(1.0 - w_curr);
                    out_15[curr.viseme] = clamp_unit_f32(out_15[curr.viseme] + w_curr);
                    out_15[prev.viseme] = clamp_unit_f32(out_15[prev.viseme] + w_prev);
                    return true;
                }
            }
        }

        if idx + 1 < self.phonemes.len() {
            let next = self.phonemes[idx + 1];
            if (next.t_ms - curr.end_ms()).abs() <= BOUNDARY_EPS_MS {
                let half = crossfade_half_ms(curr.dur_ms, next.dur_ms);
                if half > 0.0 && t_ms > curr.end_ms() - half {
                    let w_curr = clamp_unit_f64(0.5 + 0.5 * ((curr.end_ms() - t_ms) / half));
                    let w_next = clamp_unit_f32(1.0 - w_curr);
                    out_15[curr.viseme] = clamp_unit_f32(out_15[curr.viseme] + w_curr);
                    out_15[next.viseme] = clamp_unit_f32(out_15[next.viseme] + w_next);
                    return true;
                }
            }
        }

        out_15[curr.viseme] = 1.0;
        true
    }

    /// Samples 52 canonical Apple ARKit weights at `t_ms` using Catmull-Rom interpolation
    /// (linear for 2-frame clips), clamped to `[0.0, 1.0]`.
    /// Returns `false` (and zeroes `out_52`) outside the loaded timeline range.
    pub fn sample_arkit(&self, t_ms: f64, out_52: &mut [f32]) -> bool {
        out_52.fill(0.0);
        if out_52.len() < ARKIT_COUNT
            || self.arkit_frames.is_empty()
            || self.arkit_fps <= 0.0
            || !t_ms.is_finite()
            || t_ms < 0.0
        {
            return false;
        }

        let pos = (t_ms / 1000.0) * self.arkit_fps;
        let len = self.arkit_frames.len();
        if len == 1 {
            if pos >= 1.0 {
                return false;
            }
            out_52[..ARKIT_COUNT].copy_from_slice(&self.arkit_frames[0]);
            return true;
        }

        let last = len - 1;
        let max_pos = last as f64;
        if pos > max_pos {
            return false;
        }

        let i1 = pos.floor() as usize;
        if i1 >= last {
            out_52[..ARKIT_COUNT].copy_from_slice(&self.arkit_frames[last]);
            return true;
        }

        let i2 = i1 + 1;
        let u = clamp_unit_f64(pos - i1 as f64);

        if len == 2 {
            let f1 = &self.arkit_frames[i1];
            let f2 = &self.arkit_frames[i2];
            for ch in 0..ARKIT_COUNT {
                out_52[ch] = clamp_unit_f32(f1[ch] + (f2[ch] - f1[ch]) * u);
            }
            return true;
        }

        let i0 = i1.saturating_sub(1);
        let i3 = (i1 + 2).min(last);
        let f0 = &self.arkit_frames[i0];
        let f1 = &self.arkit_frames[i1];
        let f2 = &self.arkit_frames[i2];
        let f3 = &self.arkit_frames[i3];
        for ch in 0..ARKIT_COUNT {
            out_52[ch] = clamp_unit_f32(catmull_rom(f0[ch], f1[ch], f2[ch], f3[ch], u));
        }
        true
    }

    pub fn clear(&mut self) {
        self.phonemes.clear();
        self.phonemes_end_ms = 0.0;
        self.phonemes_have_overlap = false;
        self.arkit_fps = 0.0;
        self.arkit_frames.clear();
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn clamp_helpers_handle_nan_and_infinities() {
        assert_eq!(clamp_unit_f64(f64::NAN), 0.0);
        assert_eq!(clamp_unit_f64(f64::INFINITY), 1.0);
        assert_eq!(clamp_unit_f64(f64::NEG_INFINITY), 0.0);
        assert_eq!(clamp_unit_f64(-0.2), 0.0);
        assert_eq!(clamp_unit_f64(1.4), 1.0);
        assert_eq!(clamp_unit_f64(0.35), 0.35f32);

        assert_eq!(clamp_unit_f32(f32::NAN), 0.0);
        assert_eq!(clamp_unit_f32(f32::INFINITY), 1.0);
        assert_eq!(clamp_unit_f32(f32::NEG_INFINITY), 0.0);
        assert_eq!(clamp_unit_f32(-0.1), 0.0);
        assert_eq!(clamp_unit_f32(2.0), 1.0);
    }

    #[test]
    fn overlapping_phonemes_blend_evenly() {
        let mut tl = ExpressionTimeline::new();
        tl.load_phonemes_json_str(
            r#"[{"t_ms":0,"dur_ms":100,"viseme":"aa"},{"t_ms":50,"dur_ms":100,"viseme":"PP"}]"#,
        )
        .unwrap();
        let mut out = [0.0f32; VISEME_COUNT];
        assert!(tl.sample_visemes(75.0, &mut out));
        assert!((out[viseme_index("aa").unwrap()] - 0.5).abs() < 1e-4);
        assert!((out[viseme_index("PP").unwrap()] - 0.5).abs() < 1e-4);
    }
}
