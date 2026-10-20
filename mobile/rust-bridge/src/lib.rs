//! Portable Rust core for ParaMe Capture (shared by Android NDK and CI tests).

pub mod eraser;
#[cfg(target_os = "android")]
pub mod jni_bridge;
pub mod livelink;
pub mod manifest;
pub mod matting;
pub mod postcard;
pub mod qa;
pub mod splat_io;

pub use eraser::{EraserSession, SplatPoint};
pub use livelink::{
    encode_livelink_udp_61, encode_vmc_blend_apply, encode_vmc_blend_val, encode_vmc_root_pos,
    NeutralCalibrator, PuppetSmoother,
};
pub use manifest::{
    build_c2pa_liveness_assertion, sha256_hex, CaptureBundleManifest, ConsentPolicy,
};
pub use matting::{guided_filter_alpha, MaskStats};
pub use postcard::{build_html_postcard, PostcardInput, PostcardStats};
pub use qa::{
    compute_coverage_scorecard, compute_laplacian_variance, compute_lighting_symmetry,
    compute_mean_luma, score_frame_qa, FrameQaScore, HaloScorecard, QaThresholds,
};
pub use splat_io::{
    convert_gaussians_to_splat_bytes, level_positions_with_gravity, prune_gaussians,
    GaussianRecord, SplatPruneStats,
};
