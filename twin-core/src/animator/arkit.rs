use crate::timeline::{arkit_index, ARKIT_COUNT, VISEME_COUNT};

use super::springs::clamp_unit;

/// Procedural facial mood presets supported by `Animator::set_mood`.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Default)]
pub(crate) enum Mood {
    #[default]
    Neutral,
    Happy,
    Thoughtful,
    Enthusiastic,
    Sad,
    Surprised,
    Warm,
}

impl Mood {
    #[inline]
    pub(crate) fn from_label(label: &str) -> Self {
        if label.eq_ignore_ascii_case("happy") {
            Self::Happy
        } else if label.eq_ignore_ascii_case("thoughtful") {
            Self::Thoughtful
        } else if label.eq_ignore_ascii_case("enthusiastic") {
            Self::Enthusiastic
        } else if label.eq_ignore_ascii_case("sad") {
            Self::Sad
        } else if label.eq_ignore_ascii_case("surprised") {
            Self::Surprised
        } else if label.eq_ignore_ascii_case("warm") {
            Self::Warm
        } else {
            Self::Neutral
        }
    }
}

#[inline]
fn idx(name: &str) -> usize {
    arkit_index(name).expect("canonical ARKit blendshape name missing from timeline::ARKIT_NAMES")
}

/// Cached canonical indices resolved once from `crate::timeline::ARKIT_NAMES`
/// (single source of truth, zero duplicate ARKit name lists).
#[derive(Debug, Clone, Copy)]
pub(crate) struct ShapeMap {
    pub brow_down_l: usize,
    pub brow_down_r: usize,
    pub brow_inner_up: usize,
    pub brow_outer_up_l: usize,
    pub brow_outer_up_r: usize,
    pub cheek_squint_l: usize,
    pub cheek_squint_r: usize,
    pub eye_blink_l: usize,
    pub eye_blink_r: usize,
    pub eye_look_down_l: usize,
    pub eye_look_down_r: usize,
    pub eye_look_in_l: usize,
    pub eye_look_in_r: usize,
    pub eye_look_out_l: usize,
    pub eye_look_out_r: usize,
    pub eye_look_up_l: usize,
    pub eye_look_up_r: usize,
    pub eye_squint_l: usize,
    pub eye_squint_r: usize,
    pub eye_wide_l: usize,
    pub eye_wide_r: usize,
    pub jaw_open: usize,
    pub mouth_close: usize,
    pub mouth_frown_l: usize,
    pub mouth_frown_r: usize,
    pub mouth_funnel: usize,
    pub mouth_left: usize,
    pub mouth_lower_down_l: usize,
    pub mouth_lower_down_r: usize,
    pub mouth_press_l: usize,
    pub mouth_press_r: usize,
    pub mouth_pucker: usize,
    pub mouth_roll_lower: usize,
    pub mouth_roll_upper: usize,
    pub mouth_shrug_lower: usize,
    pub mouth_shrug_upper: usize,
    pub mouth_smile_l: usize,
    pub mouth_smile_r: usize,
    pub mouth_stretch_l: usize,
    pub mouth_stretch_r: usize,
    pub mouth_upper_up_l: usize,
    pub mouth_upper_up_r: usize,
    pub tongue_out: usize,
}

impl ShapeMap {
    pub(crate) fn resolve() -> Self {
        Self {
            brow_down_l: idx("browDownLeft"),
            brow_down_r: idx("browDownRight"),
            brow_inner_up: idx("browInnerUp"),
            brow_outer_up_l: idx("browOuterUpLeft"),
            brow_outer_up_r: idx("browOuterUpRight"),
            cheek_squint_l: idx("cheekSquintLeft"),
            cheek_squint_r: idx("cheekSquintRight"),
            eye_blink_l: idx("eyeBlinkLeft"),
            eye_blink_r: idx("eyeBlinkRight"),
            eye_look_down_l: idx("eyeLookDownLeft"),
            eye_look_down_r: idx("eyeLookDownRight"),
            eye_look_in_l: idx("eyeLookInLeft"),
            eye_look_in_r: idx("eyeLookInRight"),
            eye_look_out_l: idx("eyeLookOutLeft"),
            eye_look_out_r: idx("eyeLookOutRight"),
            eye_look_up_l: idx("eyeLookUpLeft"),
            eye_look_up_r: idx("eyeLookUpRight"),
            eye_squint_l: idx("eyeSquintLeft"),
            eye_squint_r: idx("eyeSquintRight"),
            eye_wide_l: idx("eyeWideLeft"),
            eye_wide_r: idx("eyeWideRight"),
            jaw_open: idx("jawOpen"),
            mouth_close: idx("mouthClose"),
            mouth_frown_l: idx("mouthFrownLeft"),
            mouth_frown_r: idx("mouthFrownRight"),
            mouth_funnel: idx("mouthFunnel"),
            mouth_left: idx("mouthLeft"),
            mouth_lower_down_l: idx("mouthLowerDownLeft"),
            mouth_lower_down_r: idx("mouthLowerDownRight"),
            mouth_press_l: idx("mouthPressLeft"),
            mouth_press_r: idx("mouthPressRight"),
            mouth_pucker: idx("mouthPucker"),
            mouth_roll_lower: idx("mouthRollLower"),
            mouth_roll_upper: idx("mouthRollUpper"),
            mouth_shrug_lower: idx("mouthShrugLower"),
            mouth_shrug_upper: idx("mouthShrugUpper"),
            mouth_smile_l: idx("mouthSmileLeft"),
            mouth_smile_r: idx("mouthSmileRight"),
            mouth_stretch_l: idx("mouthStretchLeft"),
            mouth_stretch_r: idx("mouthStretchRight"),
            mouth_upper_up_l: idx("mouthUpperUpLeft"),
            mouth_upper_up_r: idx("mouthUpperUpRight"),
            tongue_out: idx("tongueOut"),
        }
    }

    /// Returns `true` for lip-sync / jaw / tongue channels that use faster springs.
    #[inline]
    pub(crate) fn is_fast_channel(&self, channel: usize) -> bool {
        channel == self.jaw_open
            || channel == self.tongue_out
            || channel == self.mouth_close
            || channel == self.mouth_funnel
            || channel == self.mouth_pucker
            || channel == self.mouth_roll_lower
            || channel == self.mouth_roll_upper
            || channel == self.mouth_press_l
            || channel == self.mouth_press_r
            || channel == self.mouth_lower_down_l
            || channel == self.mouth_lower_down_r
            || channel == self.mouth_upper_up_l
            || channel == self.mouth_upper_up_r
            || channel == self.mouth_stretch_l
            || channel == self.mouth_stretch_r
            || channel == self.mouth_shrug_lower
            || channel == self.mouth_shrug_upper
    }
}

/// Adds procedural mood preset weights scaled by `intensity` into `out`.
#[inline]
pub(crate) fn accumulate_mood(
    mood: Mood,
    intensity: f32,
    s: &ShapeMap,
    out: &mut [f32; ARKIT_COUNT],
) {
    let k = clamp_unit(intensity);
    if k <= 0.0 || mood == Mood::Neutral {
        return;
    }

    match mood {
        Mood::Neutral => {}
        Mood::Happy => {
            out[s.mouth_smile_l] += 0.55 * k;
            out[s.mouth_smile_r] += 0.55 * k;
            out[s.cheek_squint_l] += 0.35 * k;
            out[s.cheek_squint_r] += 0.35 * k;
            out[s.eye_squint_l] += 0.22 * k;
            out[s.eye_squint_r] += 0.22 * k;
            out[s.brow_inner_up] += 0.15 * k;
            out[s.brow_outer_up_l] += 0.15 * k;
            out[s.brow_outer_up_r] += 0.15 * k;
        }
        Mood::Warm => {
            out[s.mouth_smile_l] += 0.32 * k;
            out[s.mouth_smile_r] += 0.32 * k;
            out[s.cheek_squint_l] += 0.20 * k;
            out[s.cheek_squint_r] += 0.20 * k;
            out[s.eye_squint_l] += 0.15 * k;
            out[s.eye_squint_r] += 0.15 * k;
            out[s.brow_inner_up] += 0.18 * k;
        }
        Mood::Enthusiastic => {
            out[s.mouth_smile_l] += 0.65 * k;
            out[s.mouth_smile_r] += 0.65 * k;
            out[s.cheek_squint_l] += 0.40 * k;
            out[s.cheek_squint_r] += 0.40 * k;
            out[s.brow_inner_up] += 0.35 * k;
            out[s.brow_outer_up_l] += 0.35 * k;
            out[s.brow_outer_up_r] += 0.35 * k;
            out[s.eye_wide_l] += 0.22 * k;
            out[s.eye_wide_r] += 0.22 * k;
            out[s.jaw_open] += 0.08 * k;
        }
        Mood::Thoughtful => {
            out[s.brow_down_l] += 0.28 * k;
            out[s.brow_down_r] += 0.28 * k;
            out[s.brow_inner_up] += 0.22 * k;
            out[s.eye_squint_l] += 0.18 * k;
            out[s.eye_squint_r] += 0.18 * k;
            out[s.mouth_press_l] += 0.20 * k;
            out[s.mouth_press_r] += 0.20 * k;
            out[s.mouth_pucker] += 0.12 * k;
            out[s.mouth_left] += 0.08 * k;
        }
        Mood::Sad => {
            out[s.brow_inner_up] += 0.55 * k;
            out[s.brow_down_l] += 0.18 * k;
            out[s.brow_down_r] += 0.18 * k;
            out[s.mouth_frown_l] += 0.52 * k;
            out[s.mouth_frown_r] += 0.52 * k;
            out[s.mouth_shrug_lower] += 0.22 * k;
            out[s.eye_look_down_l] += 0.15 * k;
            out[s.eye_look_down_r] += 0.15 * k;
        }
        Mood::Surprised => {
            out[s.brow_inner_up] += 0.65 * k;
            out[s.brow_outer_up_l] += 0.65 * k;
            out[s.brow_outer_up_r] += 0.65 * k;
            out[s.eye_wide_l] += 0.58 * k;
            out[s.eye_wide_r] += 0.58 * k;
            out[s.jaw_open] += 0.28 * k;
            out[s.mouth_funnel] += 0.15 * k;
        }
    }
}

/// Maps 15 Oculus visemes (aligned with `met4citizen/TalkingHead`) onto Apple ARKit-52 weights.
///
/// Order: `sil, PP, FF, TH, DD, kk, CH, SS, nn, RR, aa, E, ih, oh, ou`.
/// `jaw_scale` scales only the viseme-driven `jawOpen` contribution (e.g. `1.35` in `Singing`).
#[inline]
pub(crate) fn accumulate_visemes(
    visemes: &[f32; VISEME_COUNT],
    jaw_scale: f32,
    s: &ShapeMap,
    out: &mut [f32; ARKIT_COUNT],
) {
    let mut add = |shape: usize, w: f32| {
        if w > 0.0 {
            out[shape] += w;
        }
    };

    let mut jaw_delta = 0.0f32;

    // 1: PP
    let pp = visemes[1];
    if pp > 0.0 {
        add(s.mouth_close, 0.70 * pp);
        add(s.mouth_press_l, 0.55 * pp);
        add(s.mouth_press_r, 0.55 * pp);
        add(s.mouth_roll_upper, 0.25 * pp);
        add(s.mouth_roll_lower, 0.25 * pp);
    }
    // 2: FF
    let ff = visemes[2];
    if ff > 0.0 {
        jaw_delta += 0.08 * ff;
        add(s.mouth_lower_down_l, 0.15 * ff);
        add(s.mouth_lower_down_r, 0.15 * ff);
        add(s.mouth_roll_lower, 0.55 * ff);
        add(s.mouth_upper_up_l, 0.28 * ff);
        add(s.mouth_upper_up_r, 0.28 * ff);
        add(s.mouth_funnel, 0.10 * ff);
    }
    // 3: TH
    let th = visemes[3];
    if th > 0.0 {
        jaw_delta += 0.22 * th;
        add(s.tongue_out, 0.35 * th);
        add(s.mouth_upper_up_l, 0.15 * th);
        add(s.mouth_upper_up_r, 0.15 * th);
        add(s.mouth_lower_down_l, 0.15 * th);
        add(s.mouth_lower_down_r, 0.15 * th);
    }
    // 4: DD
    let dd = visemes[4];
    if dd > 0.0 {
        jaw_delta += 0.22 * dd;
        add(s.mouth_close, 0.08 * dd);
        add(s.mouth_upper_up_l, 0.15 * dd);
        add(s.mouth_upper_up_r, 0.15 * dd);
        add(s.mouth_lower_down_l, 0.18 * dd);
        add(s.mouth_lower_down_r, 0.18 * dd);
    }
    // 5: kk
    let kk = visemes[5];
    if kk > 0.0 {
        jaw_delta += 0.26 * kk;
        add(s.mouth_stretch_l, 0.12 * kk);
        add(s.mouth_stretch_r, 0.12 * kk);
        add(s.mouth_lower_down_l, 0.15 * kk);
        add(s.mouth_lower_down_r, 0.15 * kk);
    }
    // 6: CH
    let ch = visemes[6];
    if ch > 0.0 {
        jaw_delta += 0.18 * ch;
        add(s.mouth_funnel, 0.45 * ch);
        add(s.mouth_pucker, 0.28 * ch);
        add(s.mouth_shrug_upper, 0.20 * ch);
        add(s.mouth_upper_up_l, 0.12 * ch);
        add(s.mouth_upper_up_r, 0.12 * ch);
    }
    // 7: SS
    let ss = visemes[7];
    if ss > 0.0 {
        jaw_delta += 0.12 * ss;
        add(s.mouth_stretch_l, 0.28 * ss);
        add(s.mouth_stretch_r, 0.28 * ss);
        add(s.mouth_lower_down_l, 0.20 * ss);
        add(s.mouth_lower_down_r, 0.20 * ss);
        add(s.mouth_upper_up_l, 0.15 * ss);
        add(s.mouth_upper_up_r, 0.15 * ss);
    }
    // 8: nn
    let nn = visemes[8];
    if nn > 0.0 {
        jaw_delta += 0.16 * nn;
        add(s.mouth_close, 0.12 * nn);
        add(s.mouth_upper_up_l, 0.10 * nn);
        add(s.mouth_upper_up_r, 0.10 * nn);
        add(s.mouth_lower_down_l, 0.12 * nn);
        add(s.mouth_lower_down_r, 0.12 * nn);
    }
    // 9: RR
    let rr = visemes[9];
    if rr > 0.0 {
        jaw_delta += 0.20 * rr;
        add(s.mouth_funnel, 0.32 * rr);
        add(s.mouth_pucker, 0.25 * rr);
        add(s.mouth_roll_lower, 0.15 * rr);
    }
    // 10: aa (0.65 * 1.35 = 0.8775 in Singing, unclipped and > 1.25x Speaking)
    let aa = visemes[10];
    if aa > 0.0 {
        jaw_delta += 0.65 * aa;
        add(s.mouth_lower_down_l, 0.35 * aa);
        add(s.mouth_lower_down_r, 0.35 * aa);
        add(s.mouth_upper_up_l, 0.12 * aa);
        add(s.mouth_upper_up_r, 0.12 * aa);
        add(s.mouth_stretch_l, 0.10 * aa);
        add(s.mouth_stretch_r, 0.10 * aa);
    }
    // 11: E
    let e = visemes[11];
    if e > 0.0 {
        jaw_delta += 0.35 * e;
        add(s.mouth_stretch_l, 0.38 * e);
        add(s.mouth_stretch_r, 0.38 * e);
        add(s.mouth_smile_l, 0.18 * e);
        add(s.mouth_smile_r, 0.18 * e);
        add(s.mouth_lower_down_l, 0.20 * e);
        add(s.mouth_lower_down_r, 0.20 * e);
    }
    // 12: ih
    let ih = visemes[12];
    if ih > 0.0 {
        jaw_delta += 0.24 * ih;
        add(s.mouth_stretch_l, 0.30 * ih);
        add(s.mouth_stretch_r, 0.30 * ih);
        add(s.mouth_smile_l, 0.14 * ih);
        add(s.mouth_smile_r, 0.14 * ih);
        add(s.mouth_upper_up_l, 0.14 * ih);
        add(s.mouth_upper_up_r, 0.14 * ih);
    }
    // 13: oh
    let oh = visemes[13];
    if oh > 0.0 {
        jaw_delta += 0.48 * oh;
        add(s.mouth_funnel, 0.55 * oh);
        add(s.mouth_pucker, 0.35 * oh);
        add(s.mouth_lower_down_l, 0.20 * oh);
        add(s.mouth_lower_down_r, 0.20 * oh);
    }
    // 14: ou
    let ou = visemes[14];
    if ou > 0.0 {
        jaw_delta += 0.18 * ou;
        add(s.mouth_pucker, 0.72 * ou);
        add(s.mouth_funnel, 0.38 * ou);
    }

    if jaw_delta > 0.0 {
        out[s.jaw_open] += jaw_delta * jaw_scale;
    }
}

/// Projects smoothed eye yaw/pitch angles (radians) into ARKit `eyeLook*` blendshapes.
///
/// Convention: `+yaw` looks viewer-right (avatar's left eye looks in, right eye looks out);
/// `+pitch` looks up.
#[inline]
pub(crate) fn accumulate_eye_look(
    eye_l_yaw: f32,
    eye_l_pitch: f32,
    eye_r_yaw: f32,
    eye_r_pitch: f32,
    s: &ShapeMap,
    out: &mut [f32; ARKIT_COUNT],
) {
    const MAX_YAW_RAD: f32 = 0.45;
    const MAX_PITCH_RAD: f32 = 0.32;

    if eye_l_yaw > 0.0 {
        out[s.eye_look_in_l] += clamp_unit(eye_l_yaw / MAX_YAW_RAD);
    } else if eye_l_yaw < 0.0 {
        out[s.eye_look_out_l] += clamp_unit(-eye_l_yaw / MAX_YAW_RAD);
    }
    if eye_r_yaw > 0.0 {
        out[s.eye_look_out_r] += clamp_unit(eye_r_yaw / MAX_YAW_RAD);
    } else if eye_r_yaw < 0.0 {
        out[s.eye_look_in_r] += clamp_unit(-eye_r_yaw / MAX_YAW_RAD);
    }

    if eye_l_pitch > 0.0 {
        out[s.eye_look_up_l] += clamp_unit(eye_l_pitch / MAX_PITCH_RAD);
    } else if eye_l_pitch < 0.0 {
        out[s.eye_look_down_l] += clamp_unit(-eye_l_pitch / MAX_PITCH_RAD);
    }
    if eye_r_pitch > 0.0 {
        out[s.eye_look_up_r] += clamp_unit(eye_r_pitch / MAX_PITCH_RAD);
    } else if eye_r_pitch < 0.0 {
        out[s.eye_look_down_r] += clamp_unit(-eye_r_pitch / MAX_PITCH_RAD);
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn shape_map_resolves_against_canonical_timeline_names() {
        let map = ShapeMap::resolve();
        assert_eq!(map.jaw_open, arkit_index("jawOpen").unwrap());
        assert_eq!(map.eye_blink_l, arkit_index("eyeBlinkLeft").unwrap());
        assert_eq!(map.eye_blink_r, arkit_index("eyeBlinkRight").unwrap());
        assert!(map.is_fast_channel(map.jaw_open));
        assert!(!map.is_fast_channel(map.brow_inner_up));
    }

    #[test]
    fn unknown_mood_defaults_to_neutral() {
        assert_eq!(Mood::from_label("mystery"), Mood::Neutral);
        assert_eq!(Mood::from_label("HAPPY"), Mood::Happy);
        assert_eq!(Mood::from_label("warm"), Mood::Warm);
    }
}
