use parame_capture_core::{
    build_c2pa_liveness_assertion, build_html_postcard, compute_coverage_scorecard,
    convert_gaussians_to_splat_bytes, encode_livelink_udp_61, encode_vmc_blend_val,
    encode_vmc_root_pos, guided_filter_alpha, level_positions_with_gravity, prune_gaussians,
    score_frame_qa, sha256_hex, CaptureBundleManifest, EraserSession, GaussianRecord,
    PostcardInput, PuppetSmoother, QaThresholds, SplatPoint,
};

#[test]
fn sha256_matches_nist_abc_vector() {
    assert_eq!(
        sha256_hex(b"abc"),
        "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"
    );
}

#[test]
fn golden_fixture_manifest_builds_c2pa_liveness_assertion() {
    let raw = include_str!("../../fixtures/golden_capture_30f/parame_capture.json");
    let manifest: CaptureBundleManifest = serde_json::from_str(raw).expect("valid golden manifest");
    assert_eq!(manifest.frames.len(), 5);
    assert!(manifest.privacy_policy.no_third_party_training);

    let assertion = build_c2pa_liveness_assertion(&manifest, b"fake-sog-bytes", true);
    assert_eq!(assertion.label, "parame.liveness.v1");
    assert_eq!(assertion.frame_count, 5);
    assert!(assertion.hardware_attested);
    assert_eq!(assertion.challenge_hash_sha256.len(), 64);
    assert_eq!(assertion.asset_sha256.len(), 64);
}

#[test]
fn qa_detects_uneven_lighting_and_computes_scorecard() {
    let w = 24usize;
    let h = 24usize;
    let mut rgb = vec![0u8; w * h * 3];
    for y in 0..h {
        for x in 0..w {
            let idx = (y * w + x) * 3;
            let checker = if (x + y) % 2 == 0 { 15u8 } else { 0u8 };
            let base = if x < w / 2 { 60u8 } else { 190u8 };
            rgb[idx] = base.saturating_add(checker);
            rgb[idx + 1] = base.saturating_add(checker);
            rgb[idx + 2] = base.saturating_add(checker);
        }
    }
    let score = score_frame_qa(&rgb, w, h, 0.0, 0.0, 0.0, 0.9, QaThresholds::default());
    assert!(!score.ok);
    assert!(score.lr_symmetry_ratio < 0.5);
    // Darker left side receives higher adaptive softbox boost
    assert!(score.suggested_softbox_left_boost > score.suggested_softbox_right_boost);

    let card = compute_coverage_scorecard(16, &[150.0; 16], &[0.94; 16]);
    assert_eq!(card.grade, "S+");
}

#[test]
fn guided_filter_preserves_soft_alpha_gradient_on_hair_edge() {
    let w = 16usize;
    let h = 16usize;
    let mut rgb = vec![20u8; w * h * 3];
    let mut mask = vec![0u8; w * h];
    for y in 0..h {
        for x in 0..w {
            if x >= 6 {
                let idx = (y * w + x) * 3;
                rgb[idx] = 220;
                rgb[idx + 1] = 210;
                rgb[idx + 2] = 200;
            }
            if x >= 8 {
                mask[y * w + x] = 255;
            }
        }
    }
    let (refined, stats) = guided_filter_alpha(&rgb, &mask, w, h, 2, 0.01);
    assert_eq!(refined.len(), w * h);
    assert!(stats.soft_edge_pixels > 0);
}

#[test]
fn gravity_leveling_pruning_and_splat_encoding_work_accurately() {
    let mut pts = vec![
        GaussianRecord {
            pos: [0.0, 0.0, 1.0],
            scale: [0.01, 0.01, 0.01],
            quat_xyzw: [0.0, 0.0, 0.0, 1.0],
            rgba: [200, 150, 120, 255],
        },
        GaussianRecord {
            pos: [f32::NAN, 0.0, 0.0],
            scale: [0.01, 0.01, 0.01],
            quat_xyzw: [0.0, 0.0, 0.0, 1.0],
            rgba: [255, 255, 255, 255],
        },
        GaussianRecord {
            pos: [0.1, 0.2, 0.3],
            scale: [0.01, 0.01, 0.01],
            quat_xyzw: [0.0, 0.0, 0.0, 1.0],
            rgba: [10, 10, 10, 5],
        },
    ];
    let (pruned, stats) = prune_gaussians(&pts, 0.05);
    assert_eq!(stats.removed_non_finite, 1);
    assert_eq!(stats.removed_low_opacity, 1);
    assert_eq!(pruned.len(), 1);

    let mut level_me = pruned.clone();
    // Tilted 90deg forward: IMU up points along +Z -> leveling rotates it to [0, 1, 0]
    let q = level_positions_with_gravity(&mut level_me, [0.0, 0.0, 1.0]);
    assert!((level_me[0].pos[1] - 1.0).abs() < 1e-4);
    assert!((level_me[0].quat_xyzw[0] - q[0]).abs() < 1e-4);
    assert!((level_me[0].quat_xyzw[3] - q[3]).abs() < 1e-4);

    pts.truncate(1);
    let splat = convert_gaussians_to_splat_bytes(&level_me);
    assert_eq!(splat.len(), 32);
}

#[test]
fn non_finite_and_overflow_inputs_do_not_panic_or_produce_nan() {
    let score = score_frame_qa(
        &[128u8; 16 * 16 * 3],
        16,
        16,
        f32::NAN,
        0.0,
        0.0,
        f32::NAN,
        QaThresholds::default(),
    );
    assert!(!score.ok);
    assert!(score.eye_openness.is_finite());
    assert_ne!(score.hint, "Ready — lock this angle");
    assert!(serde_json::to_string(&score).is_ok());

    let overflow_card = score_frame_qa(&[], usize::MAX, 4, 0.0, 0.0, 0.0, 0.9, QaThresholds::default());
    assert!(!overflow_card.ok);

    let card = compute_coverage_scorecard(4, &[f32::NAN, 120.0], &[f32::INFINITY, 0.9]);
    assert!(card.avg_sharpness.is_finite() && card.avg_symmetry_pct.is_finite());

    let (empty_mask, _) = guided_filter_alpha(&[], &[], usize::MAX, 4, 2, f32::NAN);
    assert!(empty_mask.is_empty());

    let mut sess = EraserSession::new(vec![SplatPoint { x: 0.0, y: 0.0, z: 0.0 }]);
    assert_eq!(sess.apply_sphere([f32::NAN, 0.0, 0.0], 1.0), 0);
    assert_eq!(sess.crop_cylinder([0.0, 0.0], 1.0, f32::NAN, 1.0), 0);
    assert_eq!(sess.active_count(), 1);

    let mut smoother = PuppetSmoother::new(7);
    let frame = smoother.step(16.0, f32::NAN, &[0.0; 52]);
    assert!(frame.iter().all(|v| v.is_finite()));
}

#[test]
fn eraser_sphere_cylinder_and_undo_redo_restore_exact_counts() {
    let mut sess = EraserSession::new(vec![
        SplatPoint { x: 0.0, y: 0.0, z: 0.0 },
        SplatPoint { x: 0.1, y: 0.0, z: 0.0 },
        SplatPoint { x: 3.0, y: 0.0, z: 0.0 },
    ]);
    assert_eq!(sess.apply_sphere([3.0, 0.0, 0.0], 0.5), 1);
    assert_eq!(sess.active_count(), 2);
    assert!(sess.undo());
    assert_eq!(sess.active_count(), 3);
    assert!(sess.redo());
    assert_eq!(sess.active_count(), 2);
    assert!(sess.undo());
    assert_eq!(sess.crop_cylinder([0.0, 0.0], 1.0, -1.0, 1.0), 1);
    assert_eq!(sess.active_count(), 2);
}

#[test]
fn livelink_udp_61_vmc_osc_and_puppet_smoother() {
    let mut raw = vec![0.0f32; 52];
    raw[24] = 0.8; // jawOpen
    let pkt = encode_livelink_udp_61("pixel9", 7, &raw, [0.1, -0.2, 0.0], [0.0; 3], [0.0; 3]);
    assert_eq!(pkt[0], 6);
    assert_eq!(pkt[pkt.len() - 61 * 4 - 1], 61);
    let first_float = f32::from_be_bytes(pkt[pkt.len() - 61 * 4..pkt.len() - 60 * 4].try_into().unwrap());
    assert_eq!(first_float, 0.0);

    let osc = encode_vmc_blend_val("Joy", 0.75);
    assert_eq!(osc.len() % 4, 0);
    assert!(osc.starts_with(b"/VMC/Ext/Blend/Val\0"));

    let root = encode_vmc_root_pos("Root", [0.0, 1.0, 0.0], [0.0, 0.0, 0.0, 1.0]);
    assert_eq!(root.len() % 4, 0);

    let apply = parame_capture_core::encode_vmc_blend_apply();
    assert_eq!(apply.len() % 4, 0);
    assert!(apply.starts_with(b"/VMC/Ext/Blend/Apply\0"));

    let mut smoother = PuppetSmoother::new(42);
    smoother.zero_neutral(&[0.2; 52]);
    let frame = smoother.step(16.0, 0.4, &raw);
    assert_eq!(frame.len(), 60);
    assert!(frame.iter().all(|v| v.is_finite()));
}

#[test]
fn offline_html_postcard_escapes_title_and_stays_within_4mb_budget() {
    let (html, stats) = build_html_postcard(PostcardInput {
        title: "Harshal <Twin>",
        subtitle: "Studio scan",
        format_label: ".sog v3",
        splat_bytes: b"sample-sog-payload",
        opus_audio_bytes: Some(b"opus-bytes"),
        audio_mime: None,
        c2pa_verified: true,
    });
    assert!(html.contains("Harshal &lt;Twin&gt;"));
    assert!(html.contains("Verified live capture"));
    assert!(html.contains("c2pa-manifest"));
    assert!(html.contains("createAnalyser"));
    assert!(html.contains("data:audio/ogg;base64,"));
    assert!(html.contains("getFloat32") && html.contains("atob") && html.contains("pointerdown"));
    assert!(html.contains("wheel"));
    assert!(stats.has_audio);
    assert!(stats.within_4mb_budget);

    let (wav_html, wav_stats) = build_html_postcard(PostcardInput {
        title: "Talking Card",
        subtitle: "Voice note",
        format_label: ".splat",
        splat_bytes: b"sample",
        opus_audio_bytes: Some(b"RIFFWAVE"),
        audio_mime: Some("audio/wav"),
        c2pa_verified: false,
    });
    assert!(wav_html.contains("data:audio/wav;base64,"));
    assert!(wav_stats.has_audio);
}
