use twin_core::{
    arkit_index, viseme_index, ExpressionTimeline, ARKIT_COUNT, ARKIT_NAMES, VISEME_COUNT,
    VISEME_NAMES,
};

fn approx_eq(a: f32, b: f32, eps: f32) -> bool {
    (a - b).abs() <= eps
}

#[test]
fn canonical_constants_have_expected_order_and_uniqueness() {
    assert_eq!(VISEME_COUNT, 15);
    assert_eq!(
        VISEME_NAMES,
        [
            "sil", "PP", "FF", "TH", "DD", "kk", "CH", "SS", "nn", "RR", "aa", "E", "ih", "oh",
            "ou",
        ]
    );
    assert_eq!(ARKIT_COUNT, 52);
    assert_eq!(ARKIT_NAMES[0], "browDownLeft");
    assert_eq!(ARKIT_NAMES[8], "eyeBlinkLeft");
    assert_eq!(ARKIT_NAMES[24], "jawOpen");
    assert_eq!(ARKIT_NAMES[49], "noseSneerLeft");
    assert_eq!(ARKIT_NAMES[50], "noseSneerRight");
    assert_eq!(ARKIT_NAMES[51], "tongueOut");

    for (i, name) in ARKIT_NAMES.iter().enumerate() {
        assert_eq!(arkit_index(name), Some(i), "mismatch for {name}");
        if i > 0 {
            assert!(
                ARKIT_NAMES[i - 1] < *name,
                "ARKIT_NAMES not strictly sorted at {i}: {} >= {name}",
                ARKIT_NAMES[i - 1]
            );
        }
    }
    for (i, name) in VISEME_NAMES.iter().enumerate() {
        assert_eq!(viseme_index(name), Some(i), "mismatch for {name}");
    }
    assert_eq!(arkit_index("doesNotExist"), None);
    assert_eq!(viseme_index("zz"), None);
}

#[test]
fn phoneme_timeline_interpolates_and_ends() {
    let mut tl = ExpressionTimeline::new();
    tl.load_phonemes_json_str(
        r#"[{"t_ms":0,"dur_ms":100,"viseme":"aa"},{"t_ms":100,"dur_ms":100,"viseme":"PP"}]"#,
    )
    .expect("valid phoneme timeline");

    let aa_idx = viseme_index("aa").unwrap();
    let pp_idx = viseme_index("PP").unwrap();

    let mut out = [0.0f32; VISEME_COUNT];
    assert!(tl.sample_visemes(50.0, &mut out));
    assert!(out[aa_idx] > 0.9, "expected aa > 0.9 at t=50, got {}", out[aa_idx]);
    assert!(approx_eq(out[pp_idx], 0.0, 1e-4));

    assert!(tl.sample_visemes(100.0, &mut out));
    assert!(out[aa_idx] > 0.2 && out[aa_idx] < 0.8, "aa at t=100 was {}", out[aa_idx]);
    assert!(out[pp_idx] > 0.2 && out[pp_idx] < 0.8, "PP at t=100 was {}", out[pp_idx]);
    assert!(approx_eq(out[aa_idx] + out[pp_idx], 1.0, 1e-4));

    assert!(tl.sample_visemes(150.0, &mut out));
    assert!(out[pp_idx] > 0.9, "expected PP > 0.9 at t=150, got {}", out[pp_idx]);

    assert!(!tl.sample_visemes(250.0, &mut out));
    assert!(out.iter().all(|&v| v == 0.0));
}

#[test]
fn phoneme_timeline_handles_empty_negative_and_gaps() {
    let mut tl = ExpressionTimeline::new();
    let mut out = [1.0f32; VISEME_COUNT];

    assert!(!tl.sample_visemes(0.0, &mut out));
    assert!(out.iter().all(|&v| v == 0.0));

    tl.load_phonemes_json_str(
        r#"[{"t_ms":50,"dur_ms":50,"viseme":"oh"},{"t_ms":150,"dur_ms":50,"viseme":"E"}]"#,
    )
    .expect("valid gapped timeline");

    assert!(!tl.sample_visemes(-10.0, &mut out));
    assert!(out.iter().all(|&v| v == 0.0));

    assert!(!tl.sample_visemes(20.0, &mut out));
    assert!(tl.sample_visemes(125.0, &mut out));
    assert!(approx_eq(out[viseme_index("sil").unwrap()], 1.0, 1e-4));
}

#[test]
fn arkit_timeline_remaps_non_canonical_name_order() {
    let mut tl = ExpressionTimeline::new();
    tl.load_arkit_frames_json_str(
        r#"{
            "fps": 30,
            "names": ["jawOpen", "eyeBlinkLeft"],
            "frames": [[0.8, 0.25], [0.4, 0.75]]
        }"#,
    )
    .expect("valid arkit payload");

    let jaw_open = arkit_index("jawOpen").unwrap();
    let eye_blink_left = arkit_index("eyeBlinkLeft").unwrap();

    let mut out = [0.0f32; ARKIT_COUNT];
    assert!(tl.sample_arkit(0.0, &mut out));
    assert!(approx_eq(out[jaw_open], 0.8, 1e-4));
    assert!(approx_eq(out[eye_blink_left], 0.25, 1e-4));
    for (i, &val) in out.iter().enumerate() {
        if i != jaw_open && i != eye_blink_left {
            assert_eq!(val, 0.0, "unexpected non-zero weight at canonical index {i}");
        }
    }

    // Halfway between frame 0 (0ms) and frame 1 (33.333...ms)
    assert!(tl.sample_arkit(1000.0 / 60.0, &mut out));
    assert!(approx_eq(out[jaw_open], 0.6, 1e-3));
    assert!(approx_eq(out[eye_blink_left], 0.5, 1e-3));

    assert!(!tl.sample_arkit(-5.0, &mut out));
    assert!(!tl.sample_arkit(100.0, &mut out));
    assert!(out.iter().all(|&v| v == 0.0));
}

#[test]
fn arkit_timeline_catmull_rom_interpolates_and_clamps_overshoot() {
    let mut tl = ExpressionTimeline::new();
    tl.load_arkit_frames_json_str(
        r#"{
            "fps": 10,
            "names": ["jawOpen"],
            "frames": [[0.0], [1.0], [1.0], [0.0]]
        }"#,
    )
    .expect("valid 4-frame arkit payload");

    let jaw_open = arkit_index("jawOpen").unwrap();
    let mut out = [0.0f32; ARKIT_COUNT];

    // Between frame 1 (100ms, 1.0) and frame 2 (200ms, 1.0), Catmull-Rom overshoots above 1.0
    // and must be clamped back to [0.0, 1.0].
    assert!(tl.sample_arkit(150.0, &mut out));
    assert!(out[jaw_open] >= 0.0 && out[jaw_open] <= 1.0);
    assert!(approx_eq(out[jaw_open], 1.0, 1e-4));
}

#[test]
fn rejects_malformed_json_and_clamps_out_of_range_weights() {
    let mut tl = ExpressionTimeline::new();

    // Malformed JSON
    assert!(tl.load_phonemes_json_str("{not valid json").is_err());
    assert!(tl.load_arkit_frames_json_str("{not valid json").is_err());

    // Negative t_ms, non-positive dur_ms, unknown viseme
    assert!(tl
        .load_phonemes_json_str(r#"[{"t_ms":-1,"dur_ms":50,"viseme":"aa"}]"#)
        .is_err());
    assert!(tl
        .load_phonemes_json_str(r#"[{"t_ms":0,"dur_ms":0,"viseme":"aa"}]"#)
        .is_err());
    assert!(tl
        .load_phonemes_json_str(r#"[{"t_ms":0,"dur_ms":50,"viseme":"unknownViseme"}]"#)
        .is_err());

    // Invalid ARKit payloads: bad fps, unknown name, duplicate name, mismatched row len, NaN literal
    assert!(tl
        .load_arkit_frames_json_str(r#"{"fps":0,"names":["jawOpen"],"frames":[[0.5]]}"#)
        .is_err());
    assert!(tl
        .load_arkit_frames_json_str(r#"{"fps":30,"names":["notReal"],"frames":[[0.5]]}"#)
        .is_err());
    assert!(tl
        .load_arkit_frames_json_str(r#"{"fps":30,"names":["jawOpen","jawOpen"],"frames":[[0.5,0.5]]}"#)
        .is_err());
    assert!(tl
        .load_arkit_frames_json_str(r#"{"fps":30,"names":["jawOpen","eyeBlinkLeft"],"frames":[[0.5]]}"#)
        .is_err());
    assert!(tl
        .load_arkit_frames_json_str(r#"{"fps":30,"names":["jawOpen"],"frames":[[NaN]]}"#)
        .is_err());

    // Out-of-range and f32-overflowing (±Inf) weights clamp to [0.0, 1.0]
    tl.load_arkit_frames_json_str(
        r#"{
            "fps": 30,
            "names": ["jawOpen", "eyeBlinkLeft", "mouthSmileLeft", "cheekPuff"],
            "frames": [[2.5, -0.75, 1e40, -1e40]]
        }"#,
    )
    .expect("out-of-range weights should clamp rather than fail");

    let mut out = [0.0f32; ARKIT_COUNT];
    assert!(tl.sample_arkit(0.0, &mut out));
    assert_eq!(out[arkit_index("jawOpen").unwrap()], 1.0);
    assert_eq!(out[arkit_index("eyeBlinkLeft").unwrap()], 0.0);
    assert_eq!(out[arkit_index("mouthSmileLeft").unwrap()], 1.0);
    assert_eq!(out[arkit_index("cheekPuff").unwrap()], 0.0);
}

#[test]
fn clear_resets_both_timelines() {
    let mut tl = ExpressionTimeline::new();
    tl.load_phonemes_json_str(r#"[{"t_ms":0,"dur_ms":100,"viseme":"aa"}]"#)
        .unwrap();
    tl.load_arkit_frames_json_str(r#"{"fps":30,"names":["jawOpen"],"frames":[[0.9]]}"#)
        .unwrap();

    let mut v = [0.0f32; VISEME_COUNT];
    let mut a = [0.0f32; ARKIT_COUNT];
    assert!(tl.sample_visemes(10.0, &mut v));
    assert!(tl.sample_arkit(0.0, &mut a));

    tl.clear();

    assert!(!tl.sample_visemes(10.0, &mut v));
    assert!(v.iter().all(|&x| x == 0.0));
    assert!(!tl.sample_arkit(0.0, &mut a));
    assert!(a.iter().all(|&x| x == 0.0));
}

#[test]
fn failed_load_preserves_existing_state() {
    let mut tl = ExpressionTimeline::new();
    tl.load_phonemes_json_str(r#"[{"t_ms":0,"dur_ms":100,"viseme":"aa"}]"#)
        .unwrap();
    tl.load_arkit_frames_json_str(r#"{"fps":30,"names":["jawOpen"],"frames":[[0.6]]}"#)
        .unwrap();

    assert!(tl
        .load_phonemes_json_str(r#"[{"t_ms":0,"dur_ms":100,"viseme":"bad"}]"#)
        .is_err());
    assert!(tl
        .load_arkit_frames_json_str(r#"{"fps":30,"names":["bad"],"frames":[[0.1]]}"#)
        .is_err());

    let mut v = [0.0f32; VISEME_COUNT];
    let mut a = [0.0f32; ARKIT_COUNT];
    assert!(tl.sample_visemes(50.0, &mut v));
    assert!(v[viseme_index("aa").unwrap()] > 0.9);
    assert!(tl.sample_arkit(0.0, &mut a));
    assert!(approx_eq(a[arkit_index("jawOpen").unwrap()], 0.6, 1e-4));
}

#[test]
fn phoneme_timeline_accepts_legacy_uppercase_vowel_aliases() {
    let mut tl = ExpressionTimeline::new();
    tl.load_phonemes_json_str(
        r#"[{"t_ms":0,"dur_ms":50,"viseme":"I"},{"t_ms":50,"dur_ms":50,"viseme":"O"},{"t_ms":100,"dur_ms":50,"viseme":"U"}]"#,
    )
    .expect("legacy uppercase vowel aliases should load cleanly");

    let mut out = [0.0f32; VISEME_COUNT];
    assert!(tl.sample_visemes(25.0, &mut out));
    assert!(out[viseme_index("ih").unwrap()] > 0.9);
    assert!(tl.sample_visemes(75.0, &mut out));
    assert!(out[viseme_index("oh").unwrap()] > 0.9);
    assert!(tl.sample_visemes(125.0, &mut out));
    assert!(out[viseme_index("ou").unwrap()] > 0.9);
}
