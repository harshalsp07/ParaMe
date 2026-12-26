#include "sfm_engine.hpp"

#include <jni.h>
#include <sstream>
#include <string>

namespace {

std::string json_escape(const std::string& s) {
    std::string out;
    out.reserve(s.size() + 8);
    for (char c : s) {
        switch (c) {
            case '\"': out += "\\\""; break;
            case '\\': out += "\\\\"; break;
            case '\n': out += "\\n"; break;
            case '\r': out += "\\r"; break;
            case '\t': out += "\\t"; break;
            default: out.push_back(c); break;
        }
    }
    return out;
}

std::string jstring_to_std(JNIEnv* env, jstring js) {
    if (!js) return {};
    const char* chars = env->GetStringUTFChars(js, nullptr);
    if (!chars) return {};
    std::string out(chars);
    env->ReleaseStringUTFChars(js, chars);
    return out;
}

} // namespace

extern "C" JNIEXPORT void JNICALL
Java_app_parame_capture_sfm_SfmNative_requestCancel(JNIEnv*, jclass) {
    parame_sfm::request_cancel();
}

extern "C" JNIEXPORT jstring JNICALL
Java_app_parame_capture_sfm_SfmNative_runIncrementalSfm(
    JNIEnv* env,
    jclass,
    jstring frames_dir_j,
    jstring masks_dir_j,
    jstring out_dir_j,
    jboolean use_masks_for_sfm,
    jfloat focal_hint_px,
    jint max_image_dim,
    jboolean dense_mvs,
    jobject callback
) {
    parame_sfm::SfmOptions opts;
    opts.frames_dir = jstring_to_std(env, frames_dir_j);
    opts.masks_dir = jstring_to_std(env, masks_dir_j);
    opts.out_dir = jstring_to_std(env, out_dir_j);
    opts.use_masks_for_sfm = (use_masks_for_sfm == JNI_TRUE);
    opts.focal_hint_px = focal_hint_px;
    opts.max_image_dim = (max_image_dim >= 320 && max_image_dim <= 1600) ? max_image_dim : 960;
    opts.dense_mvs = (dense_mvs == JNI_TRUE);

    jmethodID on_prog = nullptr;
    if (callback != nullptr) {
        jclass cls = env->GetObjectClass(callback);
        if (cls != nullptr) {
            on_prog = env->GetMethodID(cls, "onProgress", "(ILjava/lang/String;)V");
        }
    }

    auto res = parame_sfm::run_incremental_sfm(opts, [&](int pct, const std::string& stage) {
        if (callback != nullptr && on_prog != nullptr) {
            jstring s = env->NewStringUTF(stage.c_str());
            env->CallVoidMethod(callback, on_prog, static_cast<jint>(pct), s);
            env->DeleteLocalRef(s);
            if (env->ExceptionCheck()) env->ExceptionClear();
        }
    });

    std::ostringstream oss;
    oss << "{"
        << "\"ok\":" << (res.ok ? "true" : "false") << ","
        << "\"error\":\"" << json_escape(res.error) << "\","
        << "\"total_frames\":" << res.total_frames << ","
        << "\"registered_frames\":" << res.registered_frames << ","
        << "\"sparse_points\":" << res.sparse_points << ","
        << "\"dense_points\":" << res.dense_points << ","
        << "\"mean_reproj_err_px\":" << res.mean_reproj_err_px << ","
        << "\"elapsed_ms\":" << res.elapsed_ms << ","
        << "\"transforms_path\":\"" << json_escape(res.transforms_path) << "\","
        << "\"init_ply_path\":\"" << json_escape(res.init_ply_path) << "\""
        << "}";
    return env->NewStringUTF(oss.str().c_str());
}
