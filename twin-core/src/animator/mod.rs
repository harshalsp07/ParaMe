mod arkit;
mod springs;

use std::f32::consts::PI;

#[cfg(target_arch = "wasm32")]
use wasm_bindgen::prelude::*;

use crate::timeline::{ARKIT_COUNT, VISEME_COUNT};

use arkit::{accumulate_eye_look, accumulate_mood, accumulate_visemes, Mood, ShapeMap};
use springs::{clamp_range, clamp_unit, euler_to_quat, perlin_1d, SeededRng, Spring1D};

/// Total floats emitted by `Animator::tick`:
/// `[0..52]` Apple ARKit blendshapes, `[52..56]` head quaternion `(x,y,z,w)`,
/// `[56..58]` `eyeL(yaw,pitch)`, `[58..60]` `eyeR(yaw,pitch)`.
pub const OUTPUT_COUNT: usize = 60;

const MAX_DT_S: f32 = 0.1;
const SINGING_JAW_SCALE: f32 = 1.35;

const BLINK_CLOSE_S: f32 = 0.065;
const BLINK_HOLD_S: f32 = 0.035;
const BLINK_OPEN_S: f32 = 0.080;
const BLINK_TOTAL_S: f32 = BLINK_CLOSE_S + BLINK_HOLD_S + BLINK_OPEN_S;
const BLINK_HARD_CEILING_S: f32 = 6.2;

const MAX_GAZE_YAW_RAD: f32 = 0.42;
const MAX_GAZE_PITCH_RAD: f32 = 0.30;
const MAX_EYE_CLAMP_RAD: f32 = 0.60;

const SPRING_OMEGA_SLOW: f32 = 14.0;
const SPRING_OMEGA_FAST: f32 = 28.0;
const SPRING_OMEGA_HEAD: f32 = 8.0;
const SPRING_OMEGA_EYE: f32 = 28.0;

/// Behavioral mode governing head posture, blink biasing, prosody, and jaw scaling.
#[cfg_attr(target_arch = "wasm32", wasm_bindgen)]
#[derive(Debug, Clone, Copy, PartialEq, Eq, Default)]
pub enum Mode {
    #[default]
    Idle,
    Listening,
    Thinking,
    Speaking,
    Singing,
}

/// Deterministic, allocation-free layered 60 Hz ARKit-52 facial animator.
#[cfg_attr(target_arch = "wasm32", wasm_bindgen)]
pub struct Animator {
    shapes: ShapeMap,
    rng: SeededRng,

    mode: Mode,
    mood: Mood,
    mood_intensity: f32,
    gaze_target_x: f32,
    gaze_target_y: f32,
    reduced_motion: bool,

    visemes: [f32; VISEME_COUNT],
    override_weights: [f32; ARKIT_COUNT],
    override_blend: f32,
    prosody_energy: f32,
    visitor_rms: f32,
    visitor_pitch_slope: f32,
    glance_override_rad: f32,
    jaw_history: [f32; 3],
    prev_jaw: f32,

    prev_ms: Option<f64>,
    elapsed_s: f32,

    // Blink state machine (with subtle 10 ms eyelid lag asymmetry)
    blink_active: bool,
    blink_phase_s: f32,
    time_since_blink_s: f32,
    next_blink_interval_s: f32,

    // 70/30 mutual eye-contact cadence
    gaze_avert_active: bool,
    gaze_avert_yaw: f32,
    gaze_avert_pitch: f32,
    next_gaze_shift_s: f32,

    // 550 ms smile decay envelope
    smile_l_hold: f32,
    smile_r_hold: f32,

    // Micro-saccade state
    saccade_yaw: f32,
    saccade_pitch: f32,
    next_saccade_s: f32,

    // Listening nod pulse state
    nod_active: bool,
    nod_phase_s: f32,
    next_nod_s: f32,

    // Critically damped springs
    blend_springs: [Spring1D; ARKIT_COUNT],
    head_pitch: Spring1D,
    head_yaw: Spring1D,
    head_roll: Spring1D,
    eye_l_yaw: Spring1D,
    eye_l_pitch: Spring1D,
    eye_r_yaw: Spring1D,
    eye_r_pitch: Spring1D,
}

#[cfg_attr(target_arch = "wasm32", wasm_bindgen)]
impl Animator {
    /// Creates a new deterministic animator initialized from `seed`.
    #[cfg_attr(target_arch = "wasm32", wasm_bindgen(constructor))]
    pub fn new(seed: u32) -> Animator {
        let mut rng = SeededRng::new(seed);
        let next_blink_interval_s = rng.range_f32(2.6, 5.4);
        let next_saccade_s = rng.range_f32(0.7, 2.4);
        let next_nod_s = rng.range_f32(1.8, 3.4);

        Animator {
            shapes: ShapeMap::resolve(),
            rng,
            mode: Mode::Idle,
            mood: Mood::Neutral,
            mood_intensity: 0.0,
            gaze_target_x: 0.0,
            gaze_target_y: 0.0,
            reduced_motion: false,
            visemes: [0.0; VISEME_COUNT],
            override_weights: [0.0; ARKIT_COUNT],
            override_blend: 0.0,
            prosody_energy: 0.0,
            visitor_rms: 0.0,
            visitor_pitch_slope: 0.0,
            glance_override_rad: 0.0,
            jaw_history: [0.0; 3],
            prev_jaw: 0.0,
            prev_ms: None,
            elapsed_s: 0.0,
            blink_active: false,
            blink_phase_s: 0.0,
            time_since_blink_s: 0.0,
            next_blink_interval_s,
            gaze_avert_active: false,
            gaze_avert_yaw: 0.0,
            gaze_avert_pitch: 0.0,
            next_gaze_shift_s: rng.range_f32(2.4, 4.8),
            smile_l_hold: 0.0,
            smile_r_hold: 0.0,
            saccade_yaw: 0.0,
            saccade_pitch: 0.0,
            next_saccade_s,
            nod_active: false,
            nod_phase_s: 0.0,
            next_nod_s,
            blend_springs: [Spring1D::default(); ARKIT_COUNT],
            head_pitch: Spring1D::default(),
            head_yaw: Spring1D::default(),
            head_roll: Spring1D::default(),
            eye_l_yaw: Spring1D::default(),
            eye_l_pitch: Spring1D::default(),
            eye_r_yaw: Spring1D::default(),
            eye_r_pitch: Spring1D::default(),
        }
    }

    pub fn set_mode(&mut self, mode: Mode) {
        self.mode = mode;
    }

    /// Sets the procedural mood (`happy|thoughtful|enthusiastic|neutral|sad|surprised|warm`).
    /// Unknown mood labels safely default to `neutral`.
    pub fn set_mood(&mut self, mood: &str, intensity: f32) {
        self.mood = Mood::from_label(mood);
        self.mood_intensity = clamp_unit(intensity);
    }

    /// Sets normalized gaze target in NDC `[-1.0, 1.0]`.
    pub fn set_gaze_target(&mut self, x: f32, y: f32) {
        self.gaze_target_x = clamp_range(x, -1.0, 1.0);
        self.gaze_target_y = clamp_range(y, -1.0, 1.0);
    }

    /// Enables or disables reduced motion (zeros head sway, breathing, and prosody nods
    /// while preserving lip-sync visemes, ARKit override curves, and blinks).
    pub fn set_reduced_motion(&mut self, enabled: bool) {
        self.reduced_motion = enabled;
        if enabled {
            self.head_pitch.reset(0.0);
            self.head_yaw.reset(0.0);
            self.head_roll.reset(0.0);
            self.saccade_yaw = 0.0;
            self.saccade_pitch = 0.0;
            self.nod_active = false;
            self.nod_phase_s = 0.0;
        }
    }

    /// Pushes 15 Oculus viseme weights (canonical order) clamped to `[0.0, 1.0]`.
    pub fn push_visemes(&mut self, _t_ms: f64, weights_15: &[f32]) {
        let count = weights_15.len().min(VISEME_COUNT);
        for (dst, &src) in self.visemes[..count].iter_mut().zip(&weights_15[..count]) {
            *dst = clamp_unit(src);
        }
        for dst in &mut self.visemes[count..] {
            *dst = 0.0;
        }
    }

    /// Pushes a neural Apple ARKit-52 override frame blended over procedural mood and viseme layers.
    /// The stochastic blink layer remains active on top of the override.
    pub fn push_arkit_override(&mut self, _t_ms: f64, weights_52: &[f32], blend: f32) {
        let count = weights_52.len().min(ARKIT_COUNT);
        for (dst, &src) in self.override_weights[..count]
            .iter_mut()
            .zip(&weights_52[..count])
        {
            *dst = clamp_unit(src);
        }
        for dst in &mut self.override_weights[count..] {
            *dst = 0.0;
        }
        self.override_blend = clamp_unit(blend);
    }

    /// Pushes a Unified Dyadic Brain 59-dim frame (`bs_52` + `neck_yxz_3` + `gaze_rad_2` + `blink_2`)
    /// so critically damped spring physics smoothly upsamples 30 Hz thermal-throttled ML to 60 Hz.
    pub fn push_dyadic_frame(
        &mut self,
        _t_ms: f64,
        bs_52: &[f32],
        neck_yxz_3: &[f32],
        gaze_rad_2: &[f32],
        blink_2: &[f32],
        blend: f32,
    ) {
        let count = bs_52.len().min(ARKIT_COUNT);
        for (dst, &src) in self.override_weights[..count]
            .iter_mut()
            .zip(&bs_52[..count])
        {
            *dst = clamp_unit(src);
        }
        for dst in &mut self.override_weights[count..] {
            *dst = 0.0;
        }
        if blink_2.len() >= 2 {
            let bl = self.shapes.eye_blink_l;
            let br = self.shapes.eye_blink_r;
            self.override_weights[bl] = clamp_unit(self.override_weights[bl].max(clamp_unit(blink_2[0])));
            self.override_weights[br] = clamp_unit(self.override_weights[br].max(clamp_unit(blink_2[1])));
        }
        if neck_yxz_3.len() >= 3 && !self.reduced_motion {
            // Map gentle dyadic head yaw/pitch/roll hints into bounded visitor/gaze targets.
            self.gaze_target_x = clamp_range(neck_yxz_3[0] / MAX_GAZE_YAW_RAD, -1.0, 1.0);
            self.gaze_target_y = clamp_range(neck_yxz_3[1] / MAX_GAZE_PITCH_RAD, -1.0, 1.0);
        }
        if gaze_rad_2.len() >= 2 {
            let gx = clamp_range(gaze_rad_2[0] / MAX_GAZE_YAW_RAD, -1.0, 1.0);
            let gy = clamp_range(gaze_rad_2[1] / MAX_GAZE_PITCH_RAD, -1.0, 1.0);
            self.gaze_target_x = clamp_range(self.gaze_target_x * 0.5 + gx * 0.5, -1.0, 1.0);
            self.gaze_target_y = clamp_range(self.gaze_target_y * 0.5 + gy * 0.5, -1.0, 1.0);
        }
        self.override_blend = clamp_unit(blend);
    }

    /// Pushes speech prosody energy in `[0.0, 1.0]` driving subtle brow raises and head nods.
    pub fn push_prosody(&mut self, _t_ms: f64, energy: f32) {
        self.prosody_energy = clamp_unit(energy);
    }

    /// Pushes visitor audio features for subtle listening nods and rising-pitch curiosity tilts.
    pub fn push_visitor_audio_features(&mut self, rms: f32, pitch_slope: f32) {
        self.visitor_rms = clamp_unit(rms);
        self.visitor_pitch_slope = clamp_range(pitch_slope, -1.0, 1.0);
    }

    /// Applies an additive eye/head glance angle (degrees) when displaying a side card.
    pub fn set_glance_override_deg(&mut self, deg: f32) {
        let clamped_deg = clamp_range(deg, -35.0, 35.0);
        self.glance_override_rad = clamped_deg * (PI / 180.0);
    }

    /// Advances the animator to `now_ms` and writes 60 floats into `out_60`:
    /// - `[0..52]`: Apple ARKit blendshapes (canonical alphabetical order), clamped to `[0.0, 1.0]`
    /// - `[52..56]`: normalized head quaternion `(x, y, z, w)`
    /// - `[56..58]`: `eyeL(yaw, pitch)` radians
    /// - `[58..60]`: `eyeR(yaw, pitch)` radians
    ///
    /// Returns immediately without panicking if `out_60.len() < 60`.
    pub fn tick(&mut self, now_ms: f64, out_60: &mut [f32]) {
        if out_60.len() < OUTPUT_COUNT {
            return;
        }

        let dt_s = self.advance_clock(now_ms);
        let speech_energy = self.compute_speech_energy();

        // 1. Stochastic blink envelope (active in reduced motion & over ARKit overrides).
        let (blink_l, blink_r) = self.step_blink_pair(dt_s, speech_energy);

        // 2. Eye gaze + micro-saccades + Thinking gaze-aside.
        let (eye_l_yaw, eye_l_pitch, eye_r_yaw, eye_r_pitch) = self.step_eyes(dt_s);

        // 3. Head pose (zeroed to identity when reduced_motion is enabled).
        let head_quat = self.step_head(dt_s, eye_l_yaw, eye_l_pitch);

        // 4. Procedural ARKit-52 targets: mood + prosody brow + eye look + Oculus-15 visemes.
        let mut target = [0.0f32; ARKIT_COUNT];
        accumulate_mood(self.mood, self.mood_intensity, &self.shapes, &mut target);

        if !self.reduced_motion
            && matches!(self.mode, Mode::Speaking | Mode::Singing)
            && self.prosody_energy > 0.0
        {
            target[self.shapes.brow_inner_up] += self.prosody_energy * 0.24;
            target[self.shapes.brow_outer_up_l] += self.prosody_energy * 0.18;
            target[self.shapes.brow_outer_up_r] += self.prosody_energy * 0.18;
        }
        if !self.reduced_motion && self.mode == Mode::Thinking {
            target[self.shapes.brow_inner_up] += 0.22;
        }

        accumulate_eye_look(
            eye_l_yaw,
            eye_l_pitch,
            eye_r_yaw,
            eye_r_pitch,
            &self.shapes,
            &mut target,
        );

        let jaw_scale = if self.mode == Mode::Singing {
            SINGING_JAW_SCALE
        } else {
            1.0
        };
        accumulate_visemes(&self.visemes, jaw_scale, &self.shapes, &mut target);

        for v in &mut target {
            *v = clamp_unit(*v);
        }

        // 4b. 550 ms organic smile decay on the procedural layer (neural overrides stay authoritative).
        const SMILE_DECAY_TAU_S: f32 = 0.55;
        let sl = self.shapes.mouth_smile_l;
        let sr = self.shapes.mouth_smile_r;
        let decay = (-dt_s / SMILE_DECAY_TAU_S).exp();
        self.smile_l_hold = (self.smile_l_hold * decay).max(target[sl]);
        self.smile_r_hold = (self.smile_r_hold * decay).max(target[sr]);
        target[sl] = clamp_unit(self.smile_l_hold);
        target[sr] = clamp_unit(self.smile_r_hold);

        // 5. Blend neural ARKit override over procedural layers.
        let blend = self.override_blend;
        if blend > 0.0 {
            let inv = 1.0 - blend;
            for (dst, &ov) in target.iter_mut().zip(&self.override_weights) {
                *dst = clamp_unit(*dst * inv + ov * blend);
            }
        }

        // 6. Smooth all 52 blendshapes with critically damped springs.
        for ch in 0..ARKIT_COUNT {
            let base_omega = if self.shapes.is_fast_channel(ch) {
                SPRING_OMEGA_FAST
            } else {
                SPRING_OMEGA_SLOW
            };
            // Track neural override curves responsively when override blend is high.
            let omega = base_omega + (SPRING_OMEGA_FAST - base_omega) * blend;
            let smoothed = self.blend_springs[ch].step(target[ch], omega, dt_s);
            out_60[ch] = clamp_unit(smoothed);
        }

        // 7. Apply 3-frame smoothing + velocity clamp on jawOpen and keep blink layer on top.
        let jaw_idx = self.shapes.jaw_open;
        self.jaw_history[0] = self.jaw_history[1];
        self.jaw_history[1] = self.jaw_history[2];
        self.jaw_history[2] = out_60[jaw_idx];
        let sg_jaw = (-0.15 * self.jaw_history[0] + 0.50 * self.jaw_history[1] + 0.65 * self.jaw_history[2]).clamp(0.0, 1.0);
        let max_delta = (dt_s.max(0.016)) * 6.0;
        let clamped_jaw = clamp_range(sg_jaw, self.prev_jaw - max_delta, self.prev_jaw + max_delta);
        self.prev_jaw = clamped_jaw;
        out_60[jaw_idx] = clamp_unit(clamped_jaw);

        let bl = self.shapes.eye_blink_l;
        let br = self.shapes.eye_blink_r;
        out_60[bl] = clamp_unit(out_60[bl].max(blink_l));
        out_60[br] = clamp_unit(out_60[br].max(blink_r));

        // 8. Head quaternion and eye angles.
        out_60[52..56].copy_from_slice(&head_quat);
        out_60[56] = eye_l_yaw;
        out_60[57] = eye_l_pitch;
        out_60[58] = eye_r_yaw;
        out_60[59] = eye_r_pitch;
    }
}

impl Animator {
    fn advance_clock(&mut self, now_ms: f64) -> f32 {
        if !now_ms.is_finite() {
            return 0.0;
        }
        match self.prev_ms {
            None => {
                self.prev_ms = Some(now_ms);
                0.0
            }
            Some(prev) if now_ms < prev => {
                // Clean clock reset on backward jump.
                self.prev_ms = Some(now_ms);
                self.elapsed_s = 0.0;
                self.blink_active = false;
                self.blink_phase_s = 0.0;
                self.time_since_blink_s = 0.0;
                self.next_blink_interval_s = self.rng.range_f32(2.6, 5.4);
                self.saccade_yaw = 0.0;
                self.saccade_pitch = 0.0;
                self.next_saccade_s = self.rng.range_f32(0.7, 2.4);
                self.nod_active = false;
                self.nod_phase_s = 0.0;
                self.next_nod_s = self.rng.range_f32(1.8, 3.4);
                0.0
            }
            Some(prev) => {
                let raw_dt = ((now_ms - prev) / 1000.0) as f32;
                let dt_s = clamp_range(raw_dt, 0.0, MAX_DT_S);
                self.prev_ms = Some(now_ms);
                self.elapsed_s += dt_s;
                dt_s
            }
        }
    }

    fn compute_speech_energy(&self) -> f32 {
        let mut viseme_active = 0.0f32;
        for &w in &self.visemes[1..] {
            if w > viseme_active {
                viseme_active = w;
            }
        }
        clamp_unit(self.prosody_energy.max(viseme_active))
    }

    fn blink_envelope(phase_s: f32) -> f32 {
        if phase_s <= 0.0 || phase_s >= BLINK_TOTAL_S {
            0.0
        } else if phase_s < BLINK_CLOSE_S {
            let u = clamp_unit(phase_s / BLINK_CLOSE_S);
            u * u * (3.0 - 2.0 * u)
        } else if phase_s < BLINK_CLOSE_S + BLINK_HOLD_S {
            1.0
        } else {
            let u = clamp_unit((phase_s - BLINK_CLOSE_S - BLINK_HOLD_S) / BLINK_OPEN_S);
            1.0 - (u * u * (3.0 - 2.0 * u))
        }
    }

    fn step_blink_pair(&mut self, dt_s: f32, speech_energy: f32) -> (f32, f32) {
        if self.blink_active {
            self.blink_phase_s += dt_s;
            let val = Self::blink_envelope(self.blink_phase_s);
            if self.blink_phase_s >= BLINK_TOTAL_S {
                self.blink_active = false;
                self.blink_phase_s = 0.0;
                self.time_since_blink_s = 0.0;
                self.next_blink_interval_s = self.rng.range_f32(3.3, 4.3); // ~14-18 blinks/min
            }
            return (clamp_unit(val), clamp_unit(val));
        }

        self.time_since_blink_s += dt_s;
        let speaking = matches!(self.mode, Mode::Speaking | Mode::Singing);
        let in_pause = speaking && speech_energy < 0.15;
        let active_speech = speaking && speech_energy >= 0.25;

        let trigger = if self.time_since_blink_s >= BLINK_HARD_CEILING_S {
            true
        } else if in_pause && self.time_since_blink_s >= 2.2 {
            // Bias blinks into natural phrase/speech pauses.
            self.time_since_blink_s >= self.next_blink_interval_s * 0.72
        } else if active_speech {
            false
        } else {
            self.time_since_blink_s >= self.next_blink_interval_s
        };

        if trigger {
            self.blink_active = true;
            self.blink_phase_s = 0.0;
        }
        (0.0, 0.0)
    }

    fn step_eyes(&mut self, dt_s: f32) -> (f32, f32, f32, f32) {
        if !self.reduced_motion {
            self.next_saccade_s -= dt_s;
            if self.next_saccade_s <= 0.0 {
                self.saccade_yaw = self.rng.range_f32(-0.07, 0.07);
                self.saccade_pitch = self.rng.range_f32(-0.045, 0.045);
                self.next_saccade_s = self.rng.range_f32(0.7, 2.6);
            }
            // 70/30 mutual eye-contact cadence (soft brief aversion ~30% of the time).
            self.next_gaze_shift_s -= dt_s;
            if self.next_gaze_shift_s <= 0.0 {
                if self.gaze_avert_active {
                    self.gaze_avert_active = false;
                    self.gaze_avert_yaw = 0.0;
                    self.gaze_avert_pitch = 0.0;
                    self.next_gaze_shift_s = self.rng.range_f32(2.8, 5.2);
                } else {
                    self.gaze_avert_active = true;
                    self.gaze_avert_yaw = self.rng.range_f32(-0.11, 0.11);
                    self.gaze_avert_pitch = self.rng.range_f32(-0.05, 0.06);
                    self.next_gaze_shift_s = self.rng.range_f32(0.9, 1.8);
                }
            }
        } else {
            self.saccade_yaw = 0.0;
            self.saccade_pitch = 0.0;
            self.gaze_avert_active = false;
            self.gaze_avert_yaw = 0.0;
            self.gaze_avert_pitch = 0.0;
        }

        let mut target_yaw =
            self.gaze_target_x * MAX_GAZE_YAW_RAD + self.saccade_yaw + self.gaze_avert_yaw + self.glance_override_rad;
        let mut target_pitch =
            self.gaze_target_y * MAX_GAZE_PITCH_RAD + self.saccade_pitch + self.gaze_avert_pitch;

        if self.mode == Mode::Thinking {
            // +9 deg yaw, +6 deg pitch gentle gaze-aside choreography.
            target_yaw += 0.157;
            target_pitch += 0.105;
        }

        target_yaw = clamp_range(target_yaw, -MAX_EYE_CLAMP_RAD, MAX_EYE_CLAMP_RAD);
        target_pitch = clamp_range(target_pitch, -MAX_EYE_CLAMP_RAD, MAX_EYE_CLAMP_RAD);

        let ly = clamp_range(
            self.eye_l_yaw.step(target_yaw, SPRING_OMEGA_EYE, dt_s),
            -MAX_EYE_CLAMP_RAD,
            MAX_EYE_CLAMP_RAD,
        );
        let lp = clamp_range(
            self.eye_l_pitch.step(target_pitch, SPRING_OMEGA_EYE, dt_s),
            -MAX_EYE_CLAMP_RAD,
            MAX_EYE_CLAMP_RAD,
        );
        let ry = clamp_range(
            self.eye_r_yaw.step(target_yaw, SPRING_OMEGA_EYE, dt_s),
            -MAX_EYE_CLAMP_RAD,
            MAX_EYE_CLAMP_RAD,
        );
        let rp = clamp_range(
            self.eye_r_pitch.step(target_pitch, SPRING_OMEGA_EYE, dt_s),
            -MAX_EYE_CLAMP_RAD,
            MAX_EYE_CLAMP_RAD,
        );
        (ly, lp, ry, rp)
    }

    fn step_head(&mut self, dt_s: f32, eye_yaw: f32, eye_pitch: f32) -> [f32; 4] {
        if self.reduced_motion {
            self.head_pitch.reset(0.0);
            self.head_yaw.reset(0.0);
            self.head_roll.reset(0.0);
            return [0.0, 0.0, 0.0, 1.0];
        }

        let t = self.elapsed_s;

        // Perlin idle drift sway.
        let mut pitch_tgt = perlin_1d(t * 0.22, 11) * 0.025;
        let mut yaw_tgt = perlin_1d(t * 0.17, 29) * 0.045;
        let mut roll_tgt = perlin_1d(t * 0.14, 47) * 0.020;

        // Gentle breathing cycle (~13 breaths/min).
        pitch_tgt += (t * 0.22 * 2.0 * PI).sin() * 0.012;

        // Subtle head follow toward gaze.
        yaw_tgt += eye_yaw * 0.26;
        pitch_tgt += eye_pitch * 0.22;

        match self.mode {
            Mode::Idle => {}
            Mode::Listening => {
                // Periodic affirmative nods plus subtle listener-audio tilt/nod coupling.
                pitch_tgt -= self.visitor_rms * 0.03;
                roll_tgt += self.visitor_pitch_slope * 0.04;
                if self.nod_active {
                    self.nod_phase_s += dt_s;
                    const NOD_DUR_S: f32 = 0.65;
                    if self.nod_phase_s >= NOD_DUR_S {
                        self.nod_active = false;
                        self.nod_phase_s = 0.0;
                        self.next_nod_s = self.rng.range_f32(2.2, 4.0);
                    } else {
                        let u = self.nod_phase_s / NOD_DUR_S;
                        let pulse = 0.5 * (1.0 - (2.0 * PI * u).cos());
                        pitch_tgt -= pulse * 0.09;
                    }
                } else {
                    self.next_nod_s -= dt_s;
                    if self.next_nod_s <= 0.0 {
                        self.nod_active = true;
                        self.nod_phase_s = 0.0;
                    }
                }
            }
            Mode::Thinking => {
                roll_tgt += 0.07;
                yaw_tgt += 0.06;
                pitch_tgt += 0.04;
            }
            Mode::Speaking | Mode::Singing => {
                if self.prosody_energy > 0.0 {
                    let accent = (t * 2.4 * 2.0 * PI).sin() * 0.035;
                    pitch_tgt -= self.prosody_energy * (0.045 + accent);
                    yaw_tgt += perlin_1d(t * 0.65, 73) * 0.03 * self.prosody_energy;
                }
            }
        }

        let p = self.head_pitch.step(pitch_tgt, SPRING_OMEGA_HEAD, dt_s);
        let y = self.head_yaw.step(yaw_tgt, SPRING_OMEGA_HEAD, dt_s);
        let r = self.head_roll.step(roll_tgt, SPRING_OMEGA_HEAD, dt_s);
        euler_to_quat(p, y, r)
    }
}
