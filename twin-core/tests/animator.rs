use twin_core::{arkit_index, viseme_index, Animator, Mode, ARKIT_COUNT, VISEME_COUNT};

const FRAME_MS: f64 = 1000.0 / 60.0;
const OUT_LEN: usize = 60;

fn quat_norm(out: &[f32]) -> f32 {
    let x = out[52];
    let y = out[53];
    let z = out[54];
    let w = out[55];
    (x * x + y * y + z * z + w * w).sqrt()
}

fn step_for(anim: &mut Animator, start_ms: f64, duration_ms: f64, out: &mut [f32; OUT_LEN]) -> f64 {
    let mut t = start_ms;
    let end = start_ms + duration_ms;
    while t <= end + 1e-6 {
        anim.tick(t, out);
        t += FRAME_MS;
    }
    t
}

#[test]
fn blinks_in_human_cadence_over_60s() {
    let mut anim = Animator::new(42);
    anim.set_mode(Mode::Idle);

    let blink_l = arkit_index("eyeBlinkLeft").unwrap();
    let blink_r = arkit_index("eyeBlinkRight").unwrap();

    let mut out = [0.0f32; OUT_LEN];
    let mut in_blink = false;
    let mut peak_times_s: Vec<f64> = Vec::new();
    let mut current_peak_val = 0.0f32;
    let mut current_peak_t = 0.0f64;

    let total_frames = 3600; // 60 s at 60 Hz
    for i in 0..=total_frames {
        let now_ms = i as f64 * FRAME_MS;
        anim.tick(now_ms, &mut out);

        // Bilateral blink symmetry.
        assert!(
            (out[blink_l] - out[blink_r]).abs() <= 1e-4,
            "asymmetric blink at {now_ms}ms: L={}, R={}",
            out[blink_l],
            out[blink_r]
        );

        let b = out[blink_l];
        if !in_blink && b > 0.5 {
            in_blink = true;
            current_peak_val = b;
            current_peak_t = now_ms / 1000.0;
        } else if in_blink {
            if b > current_peak_val {
                current_peak_val = b;
                current_peak_t = now_ms / 1000.0;
            }
            if b < 0.2 {
                assert!(
                    current_peak_val > 0.9,
                    "blink did not reach full closure: peak={current_peak_val}"
                );
                peak_times_s.push(current_peak_t);
                in_blink = false;
            }
        }
    }

    assert!(
        (8..=28).contains(&peak_times_s.len()),
        "expected 8..=28 full blinks in 60s, got {} (times: {peak_times_s:?})",
        peak_times_s.len()
    );

    let intervals: Vec<f64> = peak_times_s.windows(2).map(|w| w[1] - w[0]).collect();
    let in_human_range = intervals
        .iter()
        .filter(|&&dt| (2.0..=7.0).contains(&dt))
        .count();
    assert!(
        in_human_range * 4 >= intervals.len() * 3,
        "expected most blink intervals in 2..=7s, got {in_human_range}/{} ({intervals:?})",
        intervals.len()
    );

    // Same seed must reproduce identical cadence.
    let mut anim_dup = Animator::new(42);
    anim_dup.set_mode(Mode::Idle);
    let mut out_a = [0.0f32; OUT_LEN];
    let mut out_b = [0.0f32; OUT_LEN];
    let mut anim_a = Animator::new(42);
    anim_a.set_mode(Mode::Idle);
    for i in 0..600 {
        let now_ms = i as f64 * FRAME_MS;
        anim_a.tick(now_ms, &mut out_a);
        anim_dup.tick(now_ms, &mut out_b);
        assert_eq!(out_a, out_b, "determinism mismatch at frame {i}");
    }
}

#[test]
fn arkit_override_blends_cleanly_over_procedural_mood() {
    let mut anim = Animator::new(7);
    anim.set_mode(Mode::Speaking);
    anim.set_mood("happy", 1.0);

    let jaw_open = arkit_index("jawOpen").unwrap();
    let mouth_smile_l = arkit_index("mouthSmileLeft").unwrap();
    let blink_l = arkit_index("eyeBlinkLeft").unwrap();
    let blink_r = arkit_index("eyeBlinkRight").unwrap();

    let mut out = [0.0f32; OUT_LEN];
    let mut t = step_for(&mut anim, 0.0, 400.0, &mut out);
    let smile_before = out[mouth_smile_l];
    assert!(
        smile_before > 0.4,
        "expected happy mood smile > 0.4 before override, got {smile_before}"
    );

    // Full neural override: jawOpen=0.73, smile=0.05, eyeBlink*=0.0.
    let mut neural = [0.0f32; ARKIT_COUNT];
    neural[jaw_open] = 0.73;
    neural[mouth_smile_l] = 0.05;
    anim.push_arkit_override(t, &neural, 1.0);

    t = step_for(&mut anim, t, 500.0, &mut out);
    assert!(
        (out[jaw_open] - 0.73).abs() <= 0.02,
        "expected jawOpen within 0.02 of 0.73, got {}",
        out[jaw_open]
    );
    assert!(
        (out[mouth_smile_l] - 0.05).abs() <= 0.02,
        "expected smile overridden toward 0.05, got {}",
        out[mouth_smile_l]
    );

    // Blink layer must still close eyes during override even when neural blink is 0.0.
    let mut max_blink_l = 0.0f32;
    let mut max_blink_r = 0.0f32;
    for _ in 0..600 {
        // 10 seconds should guarantee at least one full blink.
        anim.push_arkit_override(t, &neural, 1.0);
        anim.tick(t, &mut out);
        max_blink_l = max_blink_l.max(out[blink_l]);
        max_blink_r = max_blink_r.max(out[blink_r]);
        t += FRAME_MS;
    }
    assert!(
        max_blink_l > 0.9 && max_blink_r > 0.9,
        "expected blink layer to close eyes during override, got max L={max_blink_l}, R={max_blink_r}"
    );

    // Half blend sits between procedural happy mood and neural override.
    let mut anim_half = Animator::new(7);
    anim_half.set_mode(Mode::Speaking);
    anim_half.set_mood("happy", 1.0);
    let mut t_h = step_for(&mut anim_half, 0.0, 400.0, &mut out);
    anim_half.push_arkit_override(t_h, &neural, 0.5);
    t_h = step_for(&mut anim_half, t_h, 500.0, &mut out);
    let _ = t_h;
    assert!(
        out[jaw_open] > 0.25 && out[jaw_open] < 0.50,
        "expected blended jawOpen between 0.25 and 0.50, got {}",
        out[jaw_open]
    );
    assert!(
        out[mouth_smile_l] > 0.15 && out[mouth_smile_l] < smile_before - 0.1,
        "expected blended smile between 0.15 and {}, got {}",
        smile_before - 0.1,
        out[mouth_smile_l]
    );
}

#[test]
fn viseme_aa_opens_jaw_wider_in_singing_mode() {
    let aa_idx = viseme_index("aa").unwrap();
    let jaw_open = arkit_index("jawOpen").unwrap();
    let mut visemes = [0.0f32; VISEME_COUNT];
    visemes[aa_idx] = 1.0;

    let mut speaking = Animator::new(11);
    speaking.set_mode(Mode::Speaking);
    speaking.push_visemes(0.0, &visemes);
    let mut out_speak = [0.0f32; OUT_LEN];
    step_for(&mut speaking, 0.0, 600.0, &mut out_speak);

    let mut singing = Animator::new(11);
    singing.set_mode(Mode::Singing);
    singing.push_visemes(0.0, &visemes);
    let mut out_sing = [0.0f32; OUT_LEN];
    step_for(&mut singing, 0.0, 600.0, &mut out_sing);

    assert!(
        out_speak[jaw_open] > 0.4,
        "expected Speaking jawOpen > 0.4, got {}",
        out_speak[jaw_open]
    );
    assert!(
        out_sing[jaw_open] >= out_speak[jaw_open] * 1.25,
        "expected Singing jawOpen ({}) >= 1.25 * Speaking ({})",
        out_sing[jaw_open],
        out_speak[jaw_open]
    );
    assert!(out_sing[jaw_open] <= 1.0);
}

#[test]
fn reduced_motion_zeros_head_sway_keeps_lipsync() {
    let aa_idx = viseme_index("aa").unwrap();
    let jaw_open = arkit_index("jawOpen").unwrap();
    let blink_l = arkit_index("eyeBlinkLeft").unwrap();

    let mut visemes = [0.0f32; VISEME_COUNT];
    visemes[aa_idx] = 1.0;

    let mut anim = Animator::new(99);
    anim.set_reduced_motion(true);
    anim.set_mode(Mode::Speaking);
    anim.push_visemes(0.0, &visemes);
    anim.push_prosody(0.0, 0.9);

    let mut out = [0.0f32; OUT_LEN];
    let mut max_blink = 0.0f32;
    for i in 0..600 {
        let t = i as f64 * FRAME_MS;
        anim.push_prosody(t, 0.9);
        anim.tick(t, &mut out);

        // Head quaternion must remain strictly at identity (zero sway/breathing/nods).
        assert!(
            out[52].abs() <= 1e-6
                && out[53].abs() <= 1e-6
                && out[54].abs() <= 1e-6
                && (out[55] - 1.0).abs() <= 1e-6,
            "expected identity head quat under reduced motion at {t}ms, got {:?}",
            &out[52..56]
        );
        max_blink = max_blink.max(out[blink_l]);
    }

    assert!(
        out[jaw_open] > 0.5,
        "expected lip-sync jawOpen preserved under reduced motion, got {}",
        out[jaw_open]
    );
    assert!(
        max_blink > 0.9,
        "expected blinks preserved under reduced motion, got max_blink={max_blink}"
    );
}

#[test]
fn outputs_clamped_and_nan_free_1m_ticks() {
    let mut anim = Animator::new(2025);
    anim.set_mode(Mode::Speaking);
    anim.set_mood("enthusiastic", 1.5);
    anim.set_gaze_target(3.0, -3.0);

    let mut out = [0.0f32; OUT_LEN];
    let mut visemes = [0.0f32; VISEME_COUNT];
    visemes[viseme_index("aa").unwrap()] = 0.9;
    visemes[viseme_index("oh").unwrap()] = 0.4;
    let mut arkit = [0.0f32; ARKIT_COUNT];
    arkit[arkit_index("jawOpen").unwrap()] = 1.4;
    arkit[arkit_index("mouthSmileLeft").unwrap()] = -0.5;

    for i in 0..1_000_000u64 {
        let now_ms = i as f64 * FRAME_MS;
        if i % 1800 == 0 {
            let mode = match (i / 1800) % 5 {
                0 => Mode::Idle,
                1 => Mode::Listening,
                2 => Mode::Thinking,
                3 => Mode::Speaking,
                _ => Mode::Singing,
            };
            anim.set_mode(mode);
            anim.push_visemes(now_ms, &visemes);
            anim.push_prosody(now_ms, 0.7);
            if i % 3600 == 0 {
                anim.push_arkit_override(now_ms, &arkit, 0.3);
            } else {
                anim.push_arkit_override(now_ms, &arkit, 0.0);
            }
        }
        anim.tick(now_ms, &mut out);

        for (ch, &val) in out.iter().enumerate() {
            assert!(val.is_finite(), "non-finite output at tick {i}, ch {ch}: {val}");
            if ch < ARKIT_COUNT {
                assert!(
                    (0.0..=1.0).contains(&val),
                    "blendshape out of [0,1] at tick {i}, ch {ch}: {val}"
                );
            }
        }
        let norm = quat_norm(&out);
        assert!(
            (norm - 1.0).abs() <= 1e-4,
            "quaternion norm drifted at tick {i}: {norm} ({:?})",
            &out[52..56]
        );
    }
}

#[test]
fn handles_short_slices_non_finite_inputs_backward_time_and_unknown_mood() {
    let mut anim = Animator::new(5);

    // Short slice must return without panicking.
    let mut short = [0.5f32; 12];
    anim.tick(0.0, &mut short);
    assert!(short.iter().all(|&v| v == 0.5));

    // Non-finite inputs and unknown mood must never produce NaN.
    anim.set_mood("not_a_real_mood", f32::NAN);
    anim.set_gaze_target(f32::NAN, f32::INFINITY);
    let mut bad_visemes = [0.0f32; VISEME_COUNT];
    bad_visemes[viseme_index("aa").unwrap()] = f32::NAN;
    bad_visemes[viseme_index("ou").unwrap()] = 5.0;
    anim.push_visemes(f64::NAN, &bad_visemes);
    let mut bad_arkit = [0.0f32; ARKIT_COUNT];
    bad_arkit[arkit_index("jawOpen").unwrap()] = f32::NEG_INFINITY;
    anim.push_arkit_override(0.0, &bad_arkit, f32::NAN);
    anim.push_prosody(f64::INFINITY, f32::NAN);

    let mut out = [0.0f32; OUT_LEN];
    anim.tick(100.0, &mut out);
    anim.tick(f64::NAN, &mut out);
    // Backward clock jump resets cleanly.
    anim.tick(10.0, &mut out);
    anim.tick(26.667, &mut out);

    assert!(out.iter().all(|v| v.is_finite()));
    for &v in &out[..ARKIT_COUNT] {
        assert!((0.0..=1.0).contains(&v));
    }
    assert!((quat_norm(&out) - 1.0).abs() <= 1e-4);
}

#[test]
fn supports_wp5_thinking_brow_glance_override_and_visitor_audio_features() {
    let mut anim = Animator::new(9);
    anim.set_mode(Mode::Thinking);
    let mut out = [0.0f32; OUT_LEN];
    for step in 0..30 {
        anim.tick(step as f64 * 16.667, &mut out);
    }
    let brow_inner = out[arkit_index("browInnerUp").unwrap()];
    assert!(brow_inner > 0.15, "expected THINKING browInnerUp > 0.15, got {brow_inner}");

    anim.set_mode(Mode::Listening);
    anim.set_glance_override_deg(12.0);
    anim.push_visitor_audio_features(0.6, 0.5);
    for step in 30..75 {
        anim.tick(step as f64 * 16.667, &mut out);
    }
    assert!(out[56] > 0.1, "expected eyeL yaw glance override > 0.1 rad, got {}", out[56]);
    assert!(out.iter().all(|v| v.is_finite()));
    assert!((quat_norm(&out) - 1.0).abs() <= 1e-4);
}

#[test]
fn push_dyadic_frame_upsamples_30hz_ml_via_springs_without_nans() {
    let mut anim = Animator::new(7);
    let mut bs = [0.0f32; 52];
    let names = twin_core::timeline::ARKIT_NAMES;
    let jaw_idx = names.iter().position(|n| *n == "jawOpen").unwrap();
    let blink_l_idx = names.iter().position(|n| *n == "eyeBlinkLeft").unwrap();
    let blink_r_idx = names.iter().position(|n| *n == "eyeBlinkRight").unwrap();
    let smile_l_idx = names.iter().position(|n| *n == "mouthSmileLeft").unwrap();
    bs[jaw_idx] = 0.7;
    bs[smile_l_idx] = 0.5;
    let neck = [0.15f32, -0.05, 0.02];
    let gaze = [0.1f32, 0.04];
    let blink = [0.95f32, 0.90];
    anim.push_dyadic_frame(0.0, &bs, &neck, &gaze, &blink, 1.0);
    let mut out = [0.0f32; 60];
    for step in 0..10 {
        anim.tick(step as f64 * 16.67, &mut out);
        assert!(out.iter().all(|v| v.is_finite()));
    }
    assert!(out[jaw_idx] > 0.2, "jawOpen should spring toward dyadic target");
    assert!(
        out[blink_l_idx] > 0.2 || out[blink_r_idx] > 0.2,
        "blinks should track dyadic blink input"
    );
    // Non-finite input must remain clamped and safe.
    bs[jaw_idx] = f32::NAN;
    anim.push_dyadic_frame(200.0, &bs, &[f32::INFINITY; 3], &[f32::NEG_INFINITY; 2], &[f32::NAN; 2], 1.0);
    anim.tick(216.67, &mut out);
    assert!(out.iter().all(|v| v.is_finite()));
}
