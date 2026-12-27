#pragma once

#include <functional>
#include <string>

namespace parame_sfm {

struct SfmOptions {
    std::string frames_dir;
    std::string masks_dir;        // Optional; empty disables mask loading
    std::string out_dir;
    bool use_masks_for_sfm = true; // True for solo selfie turns (ignore stationary wall!), false for orbiting still head
    float focal_hint_px = 0.0f;    // Optional focal length in pixels at ORIGINAL image width
    int max_image_dim = 960;       // Working resolution for fast, accurate mobile SfM
    int max_features = 2800;       // Tuned for ~35% faster mobile matching with high pose recall
    bool dense_mvs = true;         // Add bidirectional masked optical-flow semi-dense multi-view points
    int dense_grid_step = 8;       // Balanced pixel grid step for fast semi-dense triangulation
};

struct SfmResult {
    bool ok = false;
    std::string error;
    int total_frames = 0;
    int registered_frames = 0;
    int sparse_points = 0;
    int dense_points = 0;
    double mean_reproj_err_px = 0.0;
    long long elapsed_ms = 0;
    std::string transforms_path;
    std::string init_ply_path;
    std::string colmap_dir;
};

using ProgressFn = std::function<void(int pct, const std::string& stage)>;

// Cancels any running SfM pipeline cooperatively.
void request_cancel();

// Runs full clean-room incremental Structure-from-Motion + semi-dense multi-view triangulation.
SfmResult run_incremental_sfm(const SfmOptions& opts, const ProgressFn& on_progress);

} // namespace parame_sfm
