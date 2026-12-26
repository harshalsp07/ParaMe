#include "sfm_engine.hpp"

#include <opencv2/calib3d.hpp>
#include <opencv2/core.hpp>
#include <opencv2/features2d.hpp>
#include <opencv2/imgcodecs.hpp>
#include <opencv2/imgproc.hpp>
#include <opencv2/video/tracking.hpp>

#include <algorithm>
#include <atomic>
#include <chrono>
#include <cmath>
#include <cstdint>
#include <filesystem>
#include <fstream>
#include <iomanip>
#include <limits>
#include <map>
#include <numeric>
#include <set>
#include <sstream>
#include <unordered_map>
#include <vector>

namespace fs = std::filesystem;

namespace parame_sfm {

namespace {

std::atomic<bool> g_cancel{false};

struct FrameData {
    std::string filename;       // e.g. "0000.jpg"
    std::string full_path;
    std::string mask_path;
    int orig_w = 0;
    int orig_h = 0;
    int work_w = 0;
    int work_h = 0;
    double work_scale = 1.0;

    cv::Mat gray;
    cv::Mat bgr;
    cv::Mat mask;               // 8-bit 0/255 foreground mask (may be empty)
    std::vector<cv::KeyPoint> kps;
    cv::Mat desc;               // RootSIFT float32 (N x 128)
    std::vector<cv::Vec3b> kp_bgr;

    bool registered = false;
    cv::Mat R;                  // 3x3 double world-to-camera
    cv::Mat t;                  // 3x1 double world-to-camera
};

struct MatchPair {
    int i = -1;
    int j = -1;
    std::vector<cv::DMatch> matches; // queryIdx = kp in i, trainIdx = kp in j
};

struct TrackPoint {
    cv::Vec3d xyz{0.0, 0.0, 0.0};
    cv::Vec3d rgb{0.8, 0.7, 0.6}; // [0..1]
    bool valid = true;
    bool is_dense = false;
    float radius = 0.008f;
    std::vector<std::pair<int, int>> obs; // (frame_idx, kp_idx)
};

static inline void to_rootsift(cv::Mat& desc) {
    if (desc.empty()) return;
    desc.convertTo(desc, CV_32F);
    for (int r = 0; r < desc.rows; ++r) {
        float* ptr = desc.ptr<float>(r);
        double l1 = 1e-7;
        for (int c = 0; c < desc.cols; ++c) l1 += std::abs(ptr[c]);
        const float inv = static_cast<float>(1.0 / l1);
        for (int c = 0; c < desc.cols; ++c) {
            ptr[c] = std::sqrt(std::max(0.0f, ptr[c] * inv));
        }
    }
}

static std::vector<cv::DMatch> mutual_ratio_match(
    const cv::Mat& desc_a,
    const cv::Mat& desc_b,
    float ratio = 0.78f
) {
    if (desc_a.rows < 8 || desc_b.rows < 8) return {};
    cv::BFMatcher matcher(cv::NORM_L2);

    std::vector<std::vector<cv::DMatch>> knn_ab, knn_ba;
    matcher.knnMatch(desc_a, desc_b, knn_ab, 2);
    matcher.knnMatch(desc_b, desc_a, knn_ba, 2);

    std::unordered_map<int, int> best_ba;
    best_ba.reserve(knn_ba.size() * 2);
    for (const auto& pair : knn_ba) {
        if (pair.size() >= 2 && pair[0].distance < ratio * pair[1].distance) {
            best_ba[pair[0].queryIdx] = pair[0].trainIdx;
        }
    }

    std::vector<cv::DMatch> good;
    good.reserve(std::min(knn_ab.size(), knn_ba.size()));
    for (const auto& pair : knn_ab) {
        if (pair.size() < 2) continue;
        if (pair[0].distance >= ratio * pair[1].distance) continue;
        auto it = best_ba.find(pair[0].trainIdx);
        if (it != best_ba.end() && it->second == pair[0].queryIdx) {
            good.push_back(pair[0]);
        }
    }
    return good;
}

static double triangulation_angle_deg(
    const cv::Vec3d& c1,
    const cv::Vec3d& c2,
    const cv::Vec3d& x
) {
    cv::Vec3d r1 = x - c1;
    cv::Vec3d r2 = x - c2;
    double n1 = cv::norm(r1);
    double n2 = cv::norm(r2);
    if (n1 < 1e-8 || n2 < 1e-8) return 0.0;
    double cos_a = std::clamp(r1.dot(r2) / (n1 * n2), -1.0, 1.0);
    return std::acos(cos_a) * (180.0 / 3.14159265358979323846);
}

static cv::Vec3d cam_center(const FrameData& f) {
    cv::Mat c = -f.R.t() * f.t;
    return {c.at<double>(0), c.at<double>(1), c.at<double>(2)};
}

static cv::Point2d project_pt(const FrameData& f, const cv::Mat& K, const cv::Vec3d& x) {
    cv::Mat xm = (cv::Mat_<double>(3, 1) << x[0], x[1], x[2]);
    cv::Mat xc = f.R * xm + f.t;
    double z = xc.at<double>(2);
    if (z <= 1e-6) return {-1e9, -1e9};
    double u = K.at<double>(0, 0) * xc.at<double>(0) / z + K.at<double>(0, 2);
    double v = K.at<double>(1, 1) * xc.at<double>(1) / z + K.at<double>(1, 2);
    return {u, v};
}

static bool triangulate_pair_point(
    const FrameData& fa,
    const FrameData& fb,
    const cv::Mat& K,
    const cv::Point2f& pa,
    const cv::Point2f& pb,
    double max_err_px,
    double min_angle_deg,
    cv::Vec3d& out_xyz
) {
    cv::Mat Pa(3, 4, CV_64F), Pb(3, 4, CV_64F);
    fa.R.copyTo(Pa(cv::Rect(0, 0, 3, 3)));
    fa.t.copyTo(Pa(cv::Rect(3, 0, 1, 3)));
    Pb.setTo(0);
    fb.R.copyTo(Pb(cv::Rect(0, 0, 3, 3)));
    fb.t.copyTo(Pb(cv::Rect(3, 0, 1, 3)));
    Pa = K * Pa;
    Pb = K * Pb;

    cv::Mat pts1(2, 1, CV_64F), pts2(2, 1, CV_64F), x4d;
    pts1.at<double>(0, 0) = pa.x; pts1.at<double>(1, 0) = pa.y;
    pts2.at<double>(0, 0) = pb.x; pts2.at<double>(1, 0) = pb.y;
    cv::triangulatePoints(Pa, Pb, pts1, pts2, x4d);
    double w = x4d.at<double>(3, 0);
    if (std::abs(w) < 1e-9) return false;
    cv::Vec3d x(
        x4d.at<double>(0, 0) / w,
        x4d.at<double>(1, 0) / w,
        x4d.at<double>(2, 0) / w
    );
    if (!std::isfinite(x[0]) || !std::isfinite(x[1]) || !std::isfinite(x[2])) return false;

    // Cheirality check in both cameras
    cv::Mat xm = (cv::Mat_<double>(3, 1) << x[0], x[1], x[2]);
    cv::Mat xa = fa.R * xm + fa.t;
    cv::Mat xb = fb.R * xm + fb.t;
    if (xa.at<double>(2) <= 0.02 || xb.at<double>(2) <= 0.02) return false;

    double ang = triangulation_angle_deg(cam_center(fa), cam_center(fb), x);
    if (ang < min_angle_deg || ang > 120.0) return false;

    cv::Point2d ea = project_pt(fa, K, x);
    cv::Point2d eb = project_pt(fb, K, x);
    double err_a = std::hypot(ea.x - pa.x, ea.y - pa.y);
    double err_b = std::hypot(eb.x - pb.x, eb.y - pb.y);
    if (err_a > max_err_px || err_b > max_err_px) return false;

    out_xyz = x;
    return true;
}

static bool refine_point_gauss_newton(
    const std::vector<FrameData>& frames,
    const cv::Mat& K,
    TrackPoint& tp,
    double max_err_px
) {
    if (tp.obs.size() < 2) return false;
    const double fx = K.at<double>(0, 0);
    const double fy = K.at<double>(1, 1);
    const double cx = K.at<double>(0, 2);
    const double cy = K.at<double>(1, 2);
    const double huber_delta = 1.5;

    cv::Vec3d x = tp.xyz;
    for (int iter = 0; iter < 5; ++iter) {
        cv::Matx33d H = cv::Matx33d::zeros();
        cv::Vec3d g(0, 0, 0);
        for (const auto& [fi, ki] : tp.obs) {
            const FrameData& f = frames[fi];
            if (!f.registered) continue;
            cv::Mat xm = (cv::Mat_<double>(3, 1) << x[0], x[1], x[2]);
            cv::Mat xc = f.R * xm + f.t;
            double X = xc.at<double>(0), Y = xc.at<double>(1), Z = xc.at<double>(2);
            if (Z <= 0.02) return false;
            double u = fx * X / Z + cx;
            double v = fy * Y / Z + cy;
            double rx = u - f.kps[ki].pt.x;
            double ry = v - f.kps[ki].pt.y;
            double rmag = std::hypot(rx, ry);
            double w = (rmag > huber_delta) ? (huber_delta / rmag) : 1.0;

            double invZ = 1.0 / Z;
            double invZ2 = invZ * invZ;
            // d(u,v)/d(X,Y,Z) * R
            cv::Vec3d j_cam_u(fx * invZ, 0.0, -fx * X * invZ2);
            cv::Vec3d j_cam_v(0.0, fy * invZ, -fy * Y * invZ2);
            cv::Vec3d ju, jv;
            for (int c = 0; c < 3; ++c) {
                ju[c] = j_cam_u[0] * f.R.at<double>(0, c) + j_cam_u[1] * f.R.at<double>(1, c) + j_cam_u[2] * f.R.at<double>(2, c);
                jv[c] = j_cam_v[0] * f.R.at<double>(0, c) + j_cam_v[1] * f.R.at<double>(1, c) + j_cam_v[2] * f.R.at<double>(2, c);
            }
            for (int r = 0; r < 3; ++r) {
                g[r] += w * (ju[r] * rx + jv[r] * ry);
                for (int c = 0; c < 3; ++c) {
                    H(r, c) += w * (ju[r] * ju[c] + jv[r] * jv[c]);
                }
            }
        }
        H(0, 0) += 1e-4; H(1, 1) += 1e-4; H(2, 2) += 1e-4;
        cv::Vec3d dx;
        if (!cv::solve(H, -g, dx, cv::DECOMP_CHOLESKY)) break;
        x += dx;
        if (cv::norm(dx) < 1e-6) break;
    }

    if (!std::isfinite(x[0]) || !std::isfinite(x[1]) || !std::isfinite(x[2])) return false;
    int good = 0;
    for (const auto& [fi, ki] : tp.obs) {
        const FrameData& f = frames[fi];
        if (!f.registered) continue;
        cv::Point2d p = project_pt(f, K, x);
        if (std::hypot(p.x - f.kps[ki].pt.x, p.y - f.kps[ki].pt.y) <= max_err_px) good++;
    }
    if (good < 2) return false;
    tp.xyz = x;
    return true;
}

static void global_alternating_bundle_refinement(
    std::vector<FrameData>& frames,
    std::vector<TrackPoint>& tracks,
    const cv::Mat& K,
    int seed_a,
    int rounds = 3
) {
    for (int round = 0; round < rounds; ++round) {
        if (g_cancel.load()) return;
        // 1) Refine 3D points with Huber Gauss-Newton
        for (auto& tp : tracks) {
            if (!tp.valid || tp.is_dense || tp.obs.size() < 2) continue;
            if (!refine_point_gauss_newton(frames, K, tp, 3.0)) {
                tp.valid = false;
            }
        }
        // 2) Refine every camera pose except seed_a (fixes gauge freedom) via LM PnP
        for (size_t fi = 0; fi < frames.size(); ++fi) {
            if (!frames[fi].registered || static_cast<int>(fi) == seed_a) continue;
            std::vector<cv::Point3f> obj;
            std::vector<cv::Point2f> img;
            for (const auto& tp : tracks) {
                if (!tp.valid || tp.is_dense) continue;
                for (const auto& [ofi, oki] : tp.obs) {
                    if (ofi == static_cast<int>(fi)) {
                        obj.emplace_back(
                            static_cast<float>(tp.xyz[0]),
                            static_cast<float>(tp.xyz[1]),
                            static_cast<float>(tp.xyz[2])
                        );
                        img.push_back(frames[fi].kps[oki].pt);
                        break;
                    }
                }
            }
            if (obj.size() < 12) continue;
            cv::Mat rvec, tvec;
            cv::Rodrigues(frames[fi].R, rvec);
            frames[fi].t.copyTo(tvec);
            cv::solvePnPRefineLM(
                obj, img, K, cv::Mat(), rvec, tvec,
                cv::TermCriteria(cv::TermCriteria::EPS + cv::TermCriteria::COUNT, 20, 1e-5)
            );
            if (cv::checkRange(rvec) && cv::checkRange(tvec)) {
                cv::Rodrigues(rvec, frames[fi].R);
                tvec.copyTo(frames[fi].t);
            }
        }
    }
}

static bool has_image_ext(const fs::path& p) {
    auto ext = p.extension().string();
    std::transform(ext.begin(), ext.end(), ext.begin(), ::tolower);
    return ext == ".jpg" || ext == ".jpeg" || ext == ".png";
}

// Normalizes scene center to (0,0,0) and median radius to ~0.22m so Brush/GL viewers frame naturally.
static void normalize_scene(std::vector<FrameData>& frames, std::vector<TrackPoint>& tracks) {
    std::vector<double> xs, ys, zs;
    for (const auto& tp : tracks) {
        if (!tp.valid) continue;
        xs.push_back(tp.xyz[0]); ys.push_back(tp.xyz[1]); zs.push_back(tp.xyz[2]);
    }
    if (xs.size() < 10) return;
    auto med = [](std::vector<double>& v) {
        std::nth_element(v.begin(), v.begin() + v.size() / 2, v.end());
        return v[v.size() / 2];
    };
    cv::Vec3d center(med(xs), med(ys), med(zs));

    std::vector<double> dists;
    dists.reserve(tracks.size());
    for (const auto& tp : tracks) {
        if (!tp.valid) continue;
        dists.push_back(cv::norm(tp.xyz - center));
    }
    double med_r = std::max(1e-4, med(dists));
    // Clamp extreme outlier points far beyond 3.5x median radius
    for (auto& tp : tracks) {
        if (!tp.valid) continue;
        if (cv::norm(tp.xyz - center) > med_r * 3.8) tp.valid = false;
    }
    double scale = 0.22 / med_r;

    for (auto& tp : tracks) {
        if (!tp.valid) continue;
        tp.xyz = (tp.xyz - center) * scale;
    }
    for (auto& f : frames) {
        if (!f.registered) continue;
        // New cam center C' = (C - center) * scale -> t' = -R * C' = (t + R * center) * scale
        cv::Mat cm = (cv::Mat_<double>(3, 1) << center[0], center[1], center[2]);
        f.t = (f.t + f.R * cm) * scale;
    }
}

// Estimates local point spacing to size initial 3DGS Gaussians tightly to real stereo density.
static void estimate_splat_radii(std::vector<TrackPoint>& tracks) {
    std::vector<int> alive;
    alive.reserve(tracks.size());
    for (size_t i = 0; i < tracks.size(); ++i) {
        if (tracks[i].valid) alive.push_back(static_cast<int>(i));
    }
    const size_t n = alive.size();
    if (n < 10) return;

    // Sample up to 600 reference neighbors for O(N) fast robust spacing estimate on mobile
    const size_t stride = std::max<size_t>(1, n / 400);
    std::vector<float> nn;
    nn.reserve(n / stride + 1);
    for (size_t a = 0; a < n; a += stride) {
        const cv::Vec3d& pa = tracks[alive[a]].xyz;
        double d1 = 1e9, d2 = 1e9;
        for (size_t b = 0; b < n; b += std::max<size_t>(1, n / 1500)) {
            if (a == b) continue;
            double d = cv::norm(pa - tracks[alive[b]].xyz);
            if (d < d1) { d2 = d1; d1 = d; }
            else if (d < d2) { d2 = d; }
        }
        if (d2 < 1.0) nn.push_back(static_cast<float>(d2));
    }
    float med_d = 0.008f;
    if (!nn.empty()) {
        std::nth_element(nn.begin(), nn.begin() + nn.size() / 2, nn.end());
        med_d = std::clamp(nn[nn.size() / 2] * 0.72f, 0.0028f, 0.022f);
    }
    for (int idx : alive) {
        tracks[idx].radius = tracks[idx].is_dense ? med_d * 0.85f : med_d * 1.15f;
    }
}

static void add_dense_flow_points(
    const std::vector<FrameData>& frames,
    const cv::Mat& K,
    std::vector<TrackPoint>& tracks,
    int grid_step
) {
    std::vector<int> reg;
    for (size_t i = 0; i < frames.size(); ++i) {
        if (frames[i].registered) reg.push_back(static_cast<int>(i));
    }
    if (reg.size() < 2) return;

    const int max_total_dense = 36000;
    int added = 0;
    const int step = std::clamp(grid_step, 4, 16);

    for (size_t ri = 0; ri + 1 < reg.size() && added < max_total_dense; ++ri) {
        if (g_cancel.load()) break;
        const FrameData& fa = frames[reg[ri]];
        const FrameData& fb = frames[reg[ri + 1]];

        // Pick a dense foreground grid in frame A
        std::vector<cv::Point2f> pts_a;
        pts_a.reserve((fa.work_w / step) * (fa.work_h / step));
        const bool has_mask = !fa.mask.empty();
        for (int y = step; y < fa.work_h - step; y += step) {
            for (int x = step; x < fa.work_w - step; x += step) {
                if (has_mask && fa.mask.at<uint8_t>(y, x) < 160) continue;
                pts_a.emplace_back(static_cast<float>(x), static_cast<float>(y));
            }
        }
        if (pts_a.size() < 20) continue;

        std::vector<cv::Point2f> pts_b, pts_back;
        std::vector<uchar> st_fwd, st_bwd;
        std::vector<float> err_fwd, err_bwd;
        cv::calcOpticalFlowPyrLK(fa.gray, fb.gray, pts_a, pts_b, st_fwd, err_fwd, cv::Size(21, 21), 3);
        cv::calcOpticalFlowPyrLK(fb.gray, fa.gray, pts_b, pts_back, st_bwd, err_bwd, cv::Size(21, 21), 3);

        for (size_t k = 0; k < pts_a.size() && added < max_total_dense; ++k) {
            if (!st_fwd[k] || !st_bwd[k]) continue;
            if (cv::norm(pts_a[k] - pts_back[k]) > 1.2f) continue; // strict forward-backward consistency!
            const int bx = static_cast<int>(std::round(pts_b[k].x));
            const int by = static_cast<int>(std::round(pts_b[k].y));
            if (bx < 1 || by < 1 || bx >= fb.work_w - 1 || by >= fb.work_h - 1) continue;
            if (!fb.mask.empty() && fb.mask.at<uint8_t>(by, bx) < 140) continue;

            cv::Vec3d xyz;
            if (!triangulate_pair_point(fa, fb, K, pts_a[k], pts_b[k], 2.0, 2.0, xyz)) continue;

            const int ax = static_cast<int>(std::round(pts_a[k].x));
            const int ay = static_cast<int>(std::round(pts_a[k].y));
            cv::Vec3b ca = fa.bgr.at<cv::Vec3b>(ay, ax);
            cv::Vec3b cb = fb.bgr.at<cv::Vec3b>(by, bx);

            TrackPoint tp;
            tp.xyz = xyz;
            tp.rgb = {
                0.5 * (ca[2] + cb[2]) / 255.0,
                0.5 * (ca[1] + cb[1]) / 255.0,
                0.5 * (ca[0] + cb[0]) / 255.0,
            };
            tp.is_dense = true;
            tp.valid = true;
            tracks.push_back(std::move(tp));
            added++;
        }
    }
}

static bool write_init_ply(const std::string& path, const std::vector<TrackPoint>& tracks) {
    std::vector<const TrackPoint*> keep;
    keep.reserve(tracks.size());
    for (const auto& tp : tracks) {
        if (tp.valid) keep.push_back(&tp);
    }
    if (keep.empty()) return false;

    std::ofstream out(path, std::ios::binary);
    if (!out) return false;
    out << "ply\n"
        << "format binary_little_endian 1.0\n"
        << "element vertex " << keep.size() << "\n"
        << "property float x\nproperty float y\nproperty float z\n"
        << "property float f_dc_0\nproperty float f_dc_1\nproperty float f_dc_2\n"
        << "property float opacity\n"
        << "property float scale_0\nproperty float scale_1\nproperty float scale_2\n"
        << "property float rot_0\nproperty float rot_1\nproperty float rot_2\nproperty float rot_3\n"
        << "end_header\n";

    constexpr float kShC0 = 0.28209479f;
    constexpr float kLogitOpacity = 1.25f; // sigmoid(1.25) ≈ 0.78 solid stereo-seeded initialization

    for (const auto* tp : keep) {
        float ls = std::log(std::max(0.0015f, tp->radius));
        float row[14] = {
            static_cast<float>(tp->xyz[0]),
            static_cast<float>(tp->xyz[1]),
            static_cast<float>(tp->xyz[2]),
            static_cast<float>((tp->rgb[0] - 0.5) / kShC0),
            static_cast<float>((tp->rgb[1] - 0.5) / kShC0),
            static_cast<float>((tp->rgb[2] - 0.5) / kShC0),
            kLogitOpacity,
            ls, ls, ls,
            1.0f, 0.0f, 0.0f, 0.0f,
        };
        out.write(reinterpret_cast<const char*>(row), sizeof(row));
    }
    return out.good();
}

static bool write_transforms_json(
    const std::string& path,
    const std::vector<FrameData>& frames,
    const cv::Mat& K_work,
    const std::string& ply_name
) {
    // Pick reference orig dims from first registered frame
    int ref_w = 0, ref_h = 0;
    double fx_orig = 0.0, fy_orig = 0.0;
    for (const auto& f : frames) {
        if (!f.registered) continue;
        ref_w = f.orig_w;
        ref_h = f.orig_h;
        fx_orig = K_work.at<double>(0, 0) / f.work_scale;
        fy_orig = K_work.at<double>(1, 1) / f.work_scale;
        break;
    }
    if (ref_w <= 0 || ref_h <= 0) return false;

    std::ofstream out(path);
    if (!out) return false;
    out << std::fixed << std::setprecision(8);
    out << "{\n"
        << "  \"w\": " << ref_w << ",\n"
        << "  \"h\": " << ref_h << ",\n"
        << "  \"fl_x\": " << fx_orig << ",\n"
        << "  \"fl_y\": " << fy_orig << ",\n"
        << "  \"cx\": " << (ref_w * 0.5) << ",\n"
        << "  \"cy\": " << (ref_h * 0.5) << ",\n"
        << "  \"ply_file_path\": \"" << ply_name << "\",\n"
        << "  \"frames\": [\n";

    bool first = true;
    for (const auto& f : frames) {
        if (!f.registered) continue;
        if (!first) out << ",\n";
        first = false;

        // OpenCV world-to-camera [R|t] -> camera-to-world [R^T | -R^T t] -> OpenGL (flip Y and Z cols!)
        cv::Mat Rt = f.R.t();
        cv::Mat C = -Rt * f.t;
        double m[4][4] = {
            { Rt.at<double>(0, 0), -Rt.at<double>(0, 1), -Rt.at<double>(0, 2), C.at<double>(0) },
            { Rt.at<double>(1, 0), -Rt.at<double>(1, 1), -Rt.at<double>(1, 2), C.at<double>(1) },
            { Rt.at<double>(2, 0), -Rt.at<double>(2, 1), -Rt.at<double>(2, 2), C.at<double>(2) },
            { 0.0, 0.0, 0.0, 1.0 }
        };

        out << "    {\n"
            << "      \"file_path\": \"frames/" << f.filename << "\",\n"
            << "      \"w\": " << f.orig_w << ",\n"
            << "      \"h\": " << f.orig_h << ",\n"
            << "      \"fl_x\": " << (K_work.at<double>(0, 0) / f.work_scale) << ",\n"
            << "      \"fl_y\": " << (K_work.at<double>(1, 1) / f.work_scale) << ",\n"
            << "      \"cx\": " << (f.orig_w * 0.5) << ",\n"
            << "      \"cy\": " << (f.orig_h * 0.5) << ",\n"
            << "      \"transform_matrix\": [\n";
        for (int r = 0; r < 4; ++r) {
            out << "        [" << m[r][0] << ", " << m[r][1] << ", " << m[r][2] << ", " << m[r][3] << "]";
            if (r < 3) out << ",";
            out << "\n";
        }
        out << "      ]\n    }";
    }
    out << "\n  ]\n}\n";
    return out.good();
}

} // namespace

void request_cancel() {
    g_cancel.store(true);
}

SfmResult run_incremental_sfm(const SfmOptions& opts, const ProgressFn& on_progress) {
    g_cancel.store(false);
    const auto t0 = std::chrono::steady_clock::now();
    SfmResult res;

    auto report = [&](int pct, const std::string& msg) {
        if (on_progress) on_progress(pct, msg);
    };

    if (!fs::is_directory(opts.frames_dir)) {
        res.error = "Frames directory not found";
        return res;
    }
    fs::create_directories(opts.out_dir);

    std::vector<fs::path> img_paths;
    for (const auto& entry : fs::directory_iterator(opts.frames_dir)) {
        if (entry.is_regular_file() && has_image_ext(entry.path())) {
            img_paths.push_back(entry.path());
        }
    }
    std::sort(img_paths.begin(), img_paths.end());
    res.total_frames = static_cast<int>(img_paths.size());
    if (res.total_frames < 3) {
        res.error = "Need at least 3 sharp frames for real multi-view SfM";
        return res;
    }

    report(5, "Extracting RootSIFT features across " + std::to_string(res.total_frames) + " frames…");
    auto sift = cv::SIFT::create(opts.max_features, 3, 0.03, 12, 1.6);

    std::vector<FrameData> frames;
    frames.reserve(img_paths.size());
    for (size_t i = 0; i < img_paths.size(); ++i) {
        if (g_cancel.load()) { res.error = "SfM cancelled"; return res; }
        cv::Mat raw = cv::imread(img_paths[i].string(), cv::IMREAD_COLOR);
        if (raw.empty()) continue;

        FrameData fd;
        fd.filename = img_paths[i].filename().string();
        fd.full_path = img_paths[i].string();
        fd.orig_w = raw.cols;
        fd.orig_h = raw.rows;
        fd.work_scale = std::min(1.0, static_cast<double>(opts.max_image_dim) / std::max(raw.cols, raw.rows));
        fd.work_w = std::max(64, static_cast<int>(std::round(raw.cols * fd.work_scale)));
        fd.work_h = std::max(64, static_cast<int>(std::round(raw.rows * fd.work_scale)));

        if (fd.work_scale < 0.999) {
            cv::resize(raw, fd.bgr, cv::Size(fd.work_w, fd.work_h), 0, 0, cv::INTER_AREA);
        } else {
            fd.bgr = raw;
        }
        cv::cvtColor(fd.bgr, fd.gray, cv::COLOR_BGR2GRAY);

        if (!opts.masks_dir.empty()) {
            fs::path mp = fs::path(opts.masks_dir) / (img_paths[i].stem().string() + ".png");
            if (fs::is_regular_file(mp)) {
                cv::Mat m = cv::imread(mp.string(), cv::IMREAD_GRAYSCALE);
                if (!m.empty()) {
                    cv::resize(m, fd.mask, cv::Size(fd.work_w, fd.work_h), 0, 0, cv::INTER_LINEAR);
                    fd.mask_path = mp.string();
                }
            }
        }

        cv::Mat det_mask;
        if (opts.use_masks_for_sfm && !fd.mask.empty()) {
            cv::threshold(fd.mask, det_mask, 110, 255, cv::THRESH_BINARY);
        }
        sift->detectAndCompute(fd.gray, det_mask, fd.kps, fd.desc);
        to_rootsift(fd.desc);

        fd.kp_bgr.reserve(fd.kps.size());
        for (const auto& kp : fd.kps) {
            int x = std::clamp(static_cast<int>(std::round(kp.pt.x)), 0, fd.work_w - 1);
            int y = std::clamp(static_cast<int>(std::round(kp.pt.y)), 0, fd.work_h - 1);
            fd.kp_bgr.push_back(fd.bgr.at<cv::Vec3b>(y, x));
        }
        frames.push_back(std::move(fd));
        report(5 + static_cast<int>((i + 1) * 22 / img_paths.size()),
               "RootSIFT " + std::to_string(i + 1) + "/" + std::to_string(img_paths.size()));
    }

    if (frames.size() < 3) {
        res.error = "Too few readable frames after decoding";
        return res;
    }

    const int n = static_cast<int>(frames.size());
    const double s0 = frames[0].work_scale;
    const double f_orig = (opts.focal_hint_px > frames[0].orig_w * 0.4f && std::isfinite(opts.focal_hint_px))
        ? static_cast<double>(opts.focal_hint_px)
        : static_cast<double>(std::max(frames[0].orig_w, frames[0].orig_h)) * 0.85;
    const double f_work = f_orig * s0;
    const cv::Mat K = (cv::Mat_<double>(3, 3) <<
        f_work, 0.0, frames[0].work_w * 0.5,
        0.0, f_work, frames[0].work_h * 0.5,
        0.0, 0.0, 1.0);

    // Match sequential window + wide ring pairs for solid loop closure
    report(30, "Matching RootSIFT features across camera views…");
    std::vector<MatchPair> pairs;
    std::set<std::pair<int, int>> pair_seen;
    auto try_pair = [&](int i, int j) {
        if (i == j) return;
        if (i > j) std::swap(i, j);
        if (!pair_seen.insert({i, j}).second) return;
        auto good = mutual_ratio_match(frames[i].desc, frames[j].desc, 0.78f);
        if (good.size() >= 20) {
            pairs.push_back({i, j, std::move(good)});
        }
    };
    for (int i = 0; i < n; ++i) {
        if (g_cancel.load()) { res.error = "SfM cancelled"; return res; }
        for (int d = 1; d <= 5 && i + d < n; ++d) try_pair(i, i + d);
        if (n >= 10) try_pair(i, (i + n / 2) % n);
        if (n >= 6 && i < 3) try_pair(i, n - 1 - i);
    }

    if (pairs.empty()) {
        res.error = "Not enough visual feature overlap between photos — move slower in brighter light.";
        return res;
    }

    // Score candidate seed pairs by Essential Matrix inliers & healthy baseline angle
    report(48, "Finding optimal wide-baseline seed pair…");
    int best_seed_idx = -1;
    double best_score = -1.0;
    cv::Mat best_R, best_t;
    std::vector<uchar> best_mask;

    auto ranked = pairs;
    std::sort(ranked.begin(), ranked.end(), [](const MatchPair& a, const MatchPair& b) {
        return a.matches.size() > b.matches.size();
    });
    const size_t check_n = std::min<size_t>(ranked.size(), 18);

    for (size_t pi = 0; pi < check_n; ++pi) {
        const auto& mp = ranked[pi];
        if (mp.matches.size() < 32) continue;
        std::vector<cv::Point2f> pts1, pts2;
        pts1.reserve(mp.matches.size());
        pts2.reserve(mp.matches.size());
        for (const auto& m : mp.matches) {
            pts1.push_back(frames[mp.i].kps[m.queryIdx].pt);
            pts2.push_back(frames[mp.j].kps[m.trainIdx].pt);
        }
        cv::Mat inl;
        cv::Mat E = cv::findEssentialMat(pts1, pts2, K, cv::RANSAC, 0.999, 1.5, inl);
        if (E.empty() || E.rows != 3) continue;
        cv::Mat R, t;
        int cheir = cv::recoverPose(E, pts1, pts2, K, R, t, inl);
        if (cheir < 24) continue;

        // Compute median parallax angle
        FrameData tmpA, tmpB;
        tmpA.R = cv::Mat::eye(3, 3, CV_64F); tmpA.t = cv::Mat::zeros(3, 1, CV_64F);
        tmpB.R = R; tmpB.t = t;
        std::vector<double> angs;
        for (size_t k = 0; k < mp.matches.size(); ++k) {
            if (!inl.at<uchar>(static_cast<int>(k))) continue;
            cv::Vec3d xyz;
            if (triangulate_pair_point(tmpA, tmpB, K, pts1[k], pts2[k], 3.0, 1.5, xyz)) {
                angs.push_back(triangulation_angle_deg(cam_center(tmpA), cam_center(tmpB), xyz));
            }
        }
        if (angs.size() < 18) continue;
        std::nth_element(angs.begin(), angs.begin() + angs.size() / 2, angs.end());
        double med_ang = angs[angs.size() / 2];
        double ang_bonus = (med_ang >= 3.5 && med_ang <= 45.0) ? 1.4 : 0.7;
        double score = static_cast<double>(angs.size()) * ang_bonus;
        if (score > best_score) {
            best_score = score;
            best_seed_idx = static_cast<int>(pi);
            best_R = R.clone();
            best_t = t.clone();
            best_mask.assign(inl.datastart, inl.dataend);
        }
    }

    if (best_seed_idx < 0) {
        res.error = "Failed to initialize 3D camera pair — try capturing wider head/camera parallax with steady light.";
        return res;
    }

    const MatchPair& seed = ranked[best_seed_idx];
    frames[seed.i].registered = true;
    frames[seed.i].R = cv::Mat::eye(3, 3, CV_64F);
    frames[seed.i].t = cv::Mat::zeros(3, 1, CV_64F);
    frames[seed.j].registered = true;
    frames[seed.j].R = best_R.clone();
    frames[seed.j].t = best_t.clone();

    // Maintain mapping (frame_idx, kp_idx) -> track_idx
    std::vector<TrackPoint> tracks;
    std::unordered_map<uint64_t, int> kp_to_track;
    auto key_of = [](int fi, int ki) -> uint64_t {
        return (static_cast<uint64_t>(fi) << 32) | static_cast<uint32_t>(ki);
    };

    for (size_t k = 0; k < seed.matches.size(); ++k) {
        if (k >= best_mask.size() || !best_mask[k]) continue;
        const auto& m = seed.matches[k];
        cv::Vec3d xyz;
        if (!triangulate_pair_point(
                frames[seed.i], frames[seed.j], K,
                frames[seed.i].kps[m.queryIdx].pt,
                frames[seed.j].kps[m.trainIdx].pt,
                2.8, 1.5, xyz)) continue;
        TrackPoint tp;
        tp.xyz = xyz;
        cv::Vec3b ca = frames[seed.i].kp_bgr[m.queryIdx];
        cv::Vec3b cb = frames[seed.j].kp_bgr[m.trainIdx];
        tp.rgb = {
            0.5 * (ca[2] + cb[2]) / 255.0,
            0.5 * (ca[1] + cb[1]) / 255.0,
            0.5 * (ca[0] + cb[0]) / 255.0,
        };
        tp.obs = {{seed.i, m.queryIdx}, {seed.j, m.trainIdx}};
        int tid = static_cast<int>(tracks.size());
        tracks.push_back(std::move(tp));
        kp_to_track[key_of(seed.i, m.queryIdx)] = tid;
        kp_to_track[key_of(seed.j, m.trainIdx)] = tid;
    }

    // Lookup table of matches indexed by unordered pair
    std::map<std::pair<int, int>, const MatchPair*> pair_map;
    for (const auto& mp : pairs) pair_map[{mp.i, mp.j}] = &mp;

    // Incremental PnP registration loop
    report(58, "Registering remaining cameras via PnP RANSAC…");
    while (true) {
        if (g_cancel.load()) { res.error = "SfM cancelled"; return res; }
        int best_f = -1;
        std::vector<cv::Point3f> best_obj;
        std::vector<cv::Point2f> best_img;
        std::vector<std::pair<int, int>> best_links; // (kp_idx, track_idx)

        for (int cand = 0; cand < n; ++cand) {
            if (frames[cand].registered) continue;
            std::vector<cv::Point3f> obj;
            std::vector<cv::Point2f> img;
            std::vector<std::pair<int, int>> links;
            std::set<int> used_kp;

            for (int reg = 0; reg < n; ++reg) {
                if (!frames[reg].registered) continue;
                int a = std::min(cand, reg), b = std::max(cand, reg);
                auto pit = pair_map.find({a, b});
                if (pit == pair_map.end()) continue;
                for (const auto& m : pit->second->matches) {
                    int kp_reg = (reg == a) ? m.queryIdx : m.trainIdx;
                    int kp_cnd = (cand == a) ? m.queryIdx : m.trainIdx;
                    if (used_kp.count(kp_cnd)) continue;
                    auto tit = kp_to_track.find(key_of(reg, kp_reg));
                    if (tit == kp_to_track.end()) continue;
                    const TrackPoint& tp = tracks[tit->second];
                    if (!tp.valid) continue;
                    used_kp.insert(kp_cnd);
                    obj.emplace_back(
                        static_cast<float>(tp.xyz[0]),
                        static_cast<float>(tp.xyz[1]),
                        static_cast<float>(tp.xyz[2])
                    );
                    img.push_back(frames[cand].kps[kp_cnd].pt);
                    links.emplace_back(kp_cnd, tit->second);
                }
            }
            if (obj.size() > best_obj.size() && obj.size() >= 12) {
                best_f = cand;
                best_obj = std::move(obj);
                best_img = std::move(img);
                best_links = std::move(links);
            }
        }
        if (best_f < 0) break;

        cv::Mat rvec, tvec, inl;
        bool ok = cv::solvePnPRansac(
            best_obj, best_img, K, cv::Mat(), rvec, tvec, false,
            180, 3.0f, 0.99, inl, cv::SOLVEPNP_EPNP
        );
        if (!ok || cv::countNonZero(inl) < 8) {
            // Mark as tried by skipping further attempts via pseudo flag? break gracefully if stuck
            break;
        }
        cv::Mat R, t = tvec.clone();
        cv::Rodrigues(rvec, R);
        frames[best_f].registered = true;
        frames[best_f].R = R;
        frames[best_f].t = t;

        for (int k = 0; k < inl.rows; ++k) {
            int idx = inl.at<int>(k);
            auto [kp_cnd, tid] = best_links[idx];
            tracks[tid].obs.emplace_back(best_f, kp_cnd);
            kp_to_track[key_of(best_f, kp_cnd)] = tid;
        }

        // Triangulate new tracks against all already-registered neighbors
        for (int reg = 0; reg < n; ++reg) {
            if (reg == best_f || !frames[reg].registered) continue;
            int a = std::min(best_f, reg), b = std::max(best_f, reg);
            auto pit = pair_map.find({a, b});
            if (pit == pair_map.end()) continue;
            for (const auto& m : pit->second->matches) {
                int kp_reg = (reg == a) ? m.queryIdx : m.trainIdx;
                int kp_cnd = (best_f == a) ? m.queryIdx : m.trainIdx;
                if (kp_to_track.count(key_of(best_f, kp_cnd)) || kp_to_track.count(key_of(reg, kp_reg))) continue;
                cv::Vec3d xyz;
                if (!triangulate_pair_point(
                        frames[reg], frames[best_f], K,
                        frames[reg].kps[kp_reg].pt,
                        frames[best_f].kps[kp_cnd].pt,
                        2.8, 1.8, xyz)) continue;
                TrackPoint tp;
                tp.xyz = xyz;
                cv::Vec3b ca = frames[reg].kp_bgr[kp_reg];
                cv::Vec3b cb = frames[best_f].kp_bgr[kp_cnd];
                tp.rgb = {
                    0.5 * (ca[2] + cb[2]) / 255.0,
                    0.5 * (ca[1] + cb[1]) / 255.0,
                    0.5 * (ca[0] + cb[0]) / 255.0,
                };
                tp.obs = {{reg, kp_reg}, {best_f, kp_cnd}};
                int tid = static_cast<int>(tracks.size());
                tracks.push_back(std::move(tp));
                kp_to_track[key_of(reg, kp_reg)] = tid;
                kp_to_track[key_of(best_f, kp_cnd)] = tid;
            }
        }
    }

    int reg_count = 0;
    for (const auto& f : frames) if (f.registered) reg_count++;
    res.registered_frames = reg_count;
    if (reg_count < 2) {
        res.error = "Could not register enough views for 3D reconstruction.";
        return res;
    }

    report(74, "Running Huber bundle refinement (" + std::to_string(reg_count) + "/" + std::to_string(n) + " cameras)…");
    global_alternating_bundle_refinement(frames, tracks, K, seed.i, 3);

    // Measure mean reprojection error across sparse tracks
    double err_sum = 0.0;
    int err_cnt = 0;
    int sparse_valid = 0;
    for (const auto& tp : tracks) {
        if (!tp.valid) continue;
        sparse_valid++;
        for (const auto& [fi, ki] : tp.obs) {
            if (!frames[fi].registered) continue;
            cv::Point2d p = project_pt(frames[fi], K, tp.xyz);
            double e = std::hypot(p.x - frames[fi].kps[ki].pt.x, p.y - frames[fi].kps[ki].pt.y);
            if (e < 20.0) { err_sum += e; err_cnt++; }
        }
    }
    res.sparse_points = sparse_valid;
    res.mean_reproj_err_px = (err_cnt > 0) ? (err_sum / err_cnt) : 0.0;

    if (opts.dense_mvs) {
        report(84, "Triangulating semi-dense multi-view stereo surface…");
        size_t before = tracks.size();
        add_dense_flow_points(frames, K, tracks, opts.dense_grid_step);
        res.dense_points = static_cast<int>(tracks.size() - before);
    }

    report(93, "Normalizing metric scale & exporting init.ply + transforms.json…");
    normalize_scene(frames, tracks);
    estimate_splat_radii(tracks);

    const std::string ply_path = (fs::path(opts.out_dir) / "init.ply").string();
    const std::string tf_path = (fs::path(opts.out_dir) / "transforms.json").string();
    if (!write_init_ply(ply_path, tracks)) {
        res.error = "Failed writing SfM init.ply";
        return res;
    }
    if (!write_transforms_json(tf_path, frames, K, "init.ply")) {
        res.error = "Failed writing Nerfstudio transforms.json";
        return res;
    }

    const auto t1 = std::chrono::steady_clock::now();
    res.elapsed_ms = std::chrono::duration_cast<std::chrono::milliseconds>(t1 - t0).count();
    res.transforms_path = tf_path;
    res.init_ply_path = ply_path;
    res.ok = true;
    report(100, "SfM ready: " + std::to_string(res.registered_frames) + " cams, " +
                std::to_string(res.sparse_points + res.dense_points) + " real 3D pts");
    return res;
}

} // namespace parame_sfm
