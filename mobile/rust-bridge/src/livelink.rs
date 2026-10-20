//! Wireless Live Link Face (61-channel UDP), VMC / VTube Studio OSC encoders,
//! neutral-face calibration, and 60 Hz `twin-core` puppet smoothing.

use twin_core::{Animator, ARKIT_COUNT, OUTPUT_COUNT};

/// Subtract resting-face bias captured via the one-tap "Zero neutral" button.
#[derive(Debug, Clone)]
pub struct NeutralCalibrator {
    offsets: [f32; ARKIT_COUNT],
    calibrated: bool,
}

impl Default for NeutralCalibrator {
    fn default() -> Self {
        Self {
            offsets: [0.0; ARKIT_COUNT],
            calibrated: false,
        }
    }
}

impl NeutralCalibrator {
    pub fn is_calibrated(&self) -> bool {
        self.calibrated
    }

    pub fn capture(&mut self, resting_52: &[f32]) {
        for (i, slot) in self.offsets.iter_mut().enumerate() {
            let v = resting_52.get(i).copied().unwrap_or(0.0);
            *slot = if v.is_finite() { v.clamp(0.0, 1.0) } else { 0.0 };
        }
        self.calibrated = true;
    }

    pub fn clear(&mut self) {
        self.offsets = [0.0; ARKIT_COUNT];
        self.calibrated = false;
    }

    pub fn apply(&self, raw_52: &[f32]) -> [f32; ARKIT_COUNT] {
        let mut out = [0.0f32; ARKIT_COUNT];
        for (i, slot) in out.iter_mut().enumerate() {
            let v = raw_52.get(i).copied().unwrap_or(0.0);
            let safe = if v.is_finite() { v } else { 0.0 };
            *slot = (safe - self.offsets[i]).clamp(0.0, 1.0);
        }
        out
    }
}

/// Wraps ParaMe's own deterministic 60 Hz `twin-core::Animator` for Android puppet smoothing.
pub struct PuppetSmoother {
    animator: Animator,
    calibrator: NeutralCalibrator,
}

impl PuppetSmoother {
    pub fn new(seed: u32) -> Self {
        Self {
            animator: Animator::new(seed),
            calibrator: NeutralCalibrator::default(),
        }
    }

    pub fn zero_neutral(&mut self, resting_52: &[f32]) {
        self.calibrator.capture(resting_52);
    }

    pub fn step(&mut self, now_ms: f64, mic_energy: f32, raw_arkit_52: &[f32]) -> [f32; OUTPUT_COUNT] {
        let calibrated = self.calibrator.apply(raw_arkit_52);
        let safe_energy = if mic_energy.is_finite() {
            mic_energy.clamp(0.0, 1.0)
        } else {
            0.0
        };
        self.animator.push_prosody(now_ms, safe_energy);
        self.animator.push_arkit_override(now_ms, &calibrated, 0.92);
        let mut out = [0.0f32; OUTPUT_COUNT];
        self.animator.tick(now_ms, &mut out);
        out
    }
}

/// Encodes an Unreal Engine Live Link Face UDP packet:
/// header (`version=6`, device ID, frame number, sub-frame, FPS `60/1`, blendshape count `61`)
/// followed by 61 big-endian IEEE-754 floats:
/// 52 ARKit blendshapes + head `(yaw, pitch, roll)` + left eye `(yaw, pitch, roll)` + right eye `(yaw, pitch, roll)`.
pub fn encode_livelink_udp_61(
    device_id: &str,
    frame_number: u32,
    arkit_52: &[f32],
    head_ypr: [f32; 3],
    eye_left_ypr: [f32; 3],
    eye_right_ypr: [f32; 3],
) -> Vec<u8> {
    let mut buf = Vec::with_capacity(64 + 61 * 4);
    buf.push(6); // protocol version
    let id_bytes = device_id.as_bytes();
    buf.extend_from_slice(&(id_bytes.len() as u32).to_be_bytes());
    buf.extend_from_slice(id_bytes);
    buf.extend_from_slice(&frame_number.to_be_bytes());
    buf.extend_from_slice(&0u32.to_be_bytes()); // subframe
    buf.extend_from_slice(&60u32.to_be_bytes()); // fps num
    buf.extend_from_slice(&1u32.to_be_bytes()); // fps denom
    buf.push(61u8); // blendshape count

    for i in 0..ARKIT_COUNT {
        let v = arkit_52.get(i).copied().unwrap_or(0.0);
        buf.extend_from_slice(&(if v.is_finite() { v.clamp(0.0, 1.0) } else { 0.0 }).to_be_bytes());
    }
    for v in head_ypr.into_iter().chain(eye_left_ypr).chain(eye_right_ypr) {
        buf.extend_from_slice(&(if v.is_finite() { v } else { 0.0 }).to_be_bytes());
    }
    buf
}

fn push_osc_string(buf: &mut Vec<u8>, s: &str) {
    buf.extend_from_slice(s.as_bytes());
    buf.push(0);
    while buf.len() % 4 != 0 {
        buf.push(0);
    }
}

/// Encodes a VMC / VTube Studio OSC `/VMC/Ext/Blend/Val` message (4-byte aligned).
pub fn encode_vmc_blend_val(name: &str, value: f32) -> Vec<u8> {
    let mut buf = Vec::with_capacity(48);
    push_osc_string(&mut buf, "/VMC/Ext/Blend/Val");
    push_osc_string(&mut buf, ",sf");
    push_osc_string(&mut buf, name);
    let safe = if value.is_finite() { value.clamp(0.0, 1.0) } else { 0.0 };
    buf.extend_from_slice(&safe.to_be_bytes());
    buf
}

/// Encodes a VMC OSC `/VMC/Ext/Blend/Apply` message committing the current frame's blendshapes.
pub fn encode_vmc_blend_apply() -> Vec<u8> {
    let mut buf = Vec::with_capacity(28);
    push_osc_string(&mut buf, "/VMC/Ext/Blend/Apply");
    push_osc_string(&mut buf, ",");
    buf
}

/// Encodes a VMC OSC `/VMC/Ext/Root/Pos` message (`name, pos(x,y,z), quat(x,y,z,w)`).
pub fn encode_vmc_root_pos(name: &str, pos: [f32; 3], quat_xyzw: [f32; 4]) -> Vec<u8> {
    let mut buf = Vec::with_capacity(80);
    push_osc_string(&mut buf, "/VMC/Ext/Root/Pos");
    push_osc_string(&mut buf, ",sfffffff");
    push_osc_string(&mut buf, name);
    for v in pos.into_iter().chain(quat_xyzw) {
        buf.extend_from_slice(&(if v.is_finite() { v } else { 0.0 }).to_be_bytes());
    }
    buf
}
