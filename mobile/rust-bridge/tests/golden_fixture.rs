//! Integration check against golden_capture_30f fixture manifest & Rust QA engine.

use std::fs;
use std::path::PathBuf;

use parame_capture_core::qa::{compute_coverage_scorecard, compute_laplacian_variance, score_frame_qa};

#[test]
fn golden_capture_30f_manifest_and_qa_contract() {
    let manifest_path = PathBuf::from(env!("CARGO_MANIFEST_DIR"))
        .join("..")
        .join("fixtures")
        .join("golden_capture_30f")
        .join("parame_capture.json");
    assert!(manifest_path.is_file(), "golden fixture manifest missing at {:?}", manifest_path);

    let raw = fs::read_to_string(&manifest_path).expect("read golden manifest");
    let parsed: serde_json::Value = serde_json::from_str(&raw).expect("parse golden JSON");
    assert_eq!(parsed["schema_version"], 1);
    assert_eq!(parsed["privacy_policy"]["no_third_party_training"], true);
    assert_eq!(parsed["privacy_policy"]["owner_authorized_voice_only"], true);
    assert!(parsed["light_probe"]["lr_symmetry_ratio"].as_f64().unwrap_or(0.0) >= 0.85);

    // Deterministic synthetic 32x32 frame QA smoke check (sharp checkerboard)
    let w = 32usize;
    let h = 32usize;
    let mut rgb = vec![0u8; w * h * 3];
    for y in 0..h {
        for x in 0..w {
            let v = if (x / 2 + y / 2) % 2 == 0 { 220 } else { 40 };
            let i = (y * w + x) * 3;
            rgb[i] = v;
            rgb[i + 1] = v;
            rgb[i + 2] = v;
        }
    }
    let lap = compute_laplacian_variance(&rgb, w, h);
    assert!(lap > 100.0, "expected sharp laplacian variance, got {lap}");
    let qa = score_frame_qa(&rgb, w, h, 0.0, 0.0, 0.0, 0.9, Default::default());
    assert!(qa.sharpness >= 0.0);

    let scorecard = compute_coverage_scorecard(16, &vec![240.0; 16], &vec![0.94; 16]);
    assert!(scorecard.coverage_pct >= 99.0);
    assert!(matches!(scorecard.grade.as_str(), "S+" | "S" | "A"));
}
