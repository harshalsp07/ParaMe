//! Android JNI entry points for `app.parame.capture.nativebridge.ParameNative`.

use std::collections::HashMap;
use std::fs;
use std::sync::atomic::{AtomicU64, Ordering};
use std::sync::{Mutex, OnceLock};

use jni::objects::{JByteArray, JClass, JFloatArray, JString};
use jni::sys::{jboolean, jdouble, jfloat, jint, jintArray, jlong, jstring, JNI_FALSE, JNI_TRUE};
use jni::JNIEnv;

use crate::eraser::{EraserSession, SplatPoint};
use crate::livelink::{
    encode_livelink_udp_61, encode_vmc_blend_apply, encode_vmc_blend_val, encode_vmc_root_pos,
    PuppetSmoother,
};
use crate::manifest::{build_c2pa_liveness_assertion, CaptureBundleManifest};
use crate::matting::guided_filter_alpha;
use crate::postcard::{build_html_postcard, PostcardInput};
use crate::qa::{compute_coverage_scorecard, score_frame_qa, QaThresholds};
use crate::splat_io::{
    convert_gaussians_to_ply_bytes, convert_gaussians_to_splat_bytes,
    level_positions_with_gravity, prune_gaussians, GaussianRecord,
};

fn puppet() -> &'static Mutex<PuppetSmoother> {
    static PUPPET: OnceLock<Mutex<PuppetSmoother>> = OnceLock::new();
    PUPPET.get_or_init(|| Mutex::new(PuppetSmoother::new(42)))
}

fn erasers() -> &'static Mutex<HashMap<u64, EraserSession>> {
    static ERASERS: OnceLock<Mutex<HashMap<u64, EraserSession>>> = OnceLock::new();
    ERASERS.get_or_init(|| Mutex::new(HashMap::new()))
}

fn next_eraser_id() -> u64 {
    static NEXT_ID: AtomicU64 = AtomicU64::new(1);
    NEXT_ID.fetch_add(1, Ordering::Relaxed)
}

fn jstr(env: &mut JNIEnv, s: String) -> jstring {
    env.new_string(s)
        .map(|o| o.into_raw())
        .unwrap_or(std::ptr::null_mut())
}

fn read_fixed_floats<const N: usize>(env: &JNIEnv, arr: &JFloatArray, fallback: [f32; N]) -> [f32; N] {
    let mut out = fallback;
    let len = env.get_array_length(arr).unwrap_or(0).max(0) as usize;
    let count = len.min(N);
    if count > 0 {
        let _ = env.get_float_array_region(arr, 0, &mut out[..count]);
    }
    out
}

fn byte_array_or_null<'local>(env: &JNIEnv<'local>, bytes: &[u8]) -> JByteArray<'local> {
    env.byte_array_from_slice(bytes).unwrap_or_default()
}

fn error_json(msg: impl ToString) -> String {
    serde_json::json!({ "error": msg.to_string() }).to_string()
}

#[no_mangle]
pub extern "system" fn Java_app_parame_capture_nativebridge_ParameNative_scoreFrameQa(
    mut env: JNIEnv,
    _class: JClass,
    rgb_bytes: JByteArray,
    width: jint,
    height: jint,
    yaw_deg: jfloat,
    pitch_deg: jfloat,
    roll_deg: jfloat,
    eye_openness: jfloat,
) -> jstring {
    let raw_i8 = match env.convert_byte_array(rgb_bytes) {
        Ok(v) => v,
        Err(e) => return jstr(&mut env, error_json(e)),
    };
    let rgb = raw_i8;
    let score = score_frame_qa(
        &rgb,
        width.max(0) as usize,
        height.max(0) as usize,
        yaw_deg,
        pitch_deg,
        roll_deg,
        eye_openness,
        QaThresholds::default(),
    );
    let json = serde_json::to_string(&score).unwrap_or_else(|_| "{}".to_string());
    jstr(&mut env, json)
}

#[no_mangle]
pub extern "system" fn Java_app_parame_capture_nativebridge_ParameNative_computeScorecard(
    mut env: JNIEnv,
    _class: JClass,
    total_bins: jint,
    sharpness_arr: JFloatArray,
    symmetry_arr: JFloatArray,
) -> jstring {
    let len_s = env.get_array_length(&sharpness_arr).unwrap_or(0).max(0) as usize;
    let mut sharpness = vec![0.0f32; len_s];
    if len_s > 0 {
        let _ = env.get_float_array_region(&sharpness_arr, 0, &mut sharpness);
    }

    let len_sym = env.get_array_length(&symmetry_arr).unwrap_or(0).max(0) as usize;
    let mut symmetry = vec![0.0f32; len_sym];
    if len_sym > 0 {
        let _ = env.get_float_array_region(&symmetry_arr, 0, &mut symmetry);
    }

    let card = compute_coverage_scorecard(total_bins.max(0) as usize, &sharpness, &symmetry);
    let json = serde_json::to_string(&card).unwrap_or_else(|_| "{}".to_string());
    jstr(&mut env, json)
}

#[no_mangle]
pub extern "system" fn Java_app_parame_capture_nativebridge_ParameNative_refineHairMask<'local>(
    env: JNIEnv<'local>,
    _class: JClass<'local>,
    rgb_bytes: JByteArray<'local>,
    mask_bytes: JByteArray<'local>,
    width: jint,
    height: jint,
    radius: jint,
    eps: jfloat,
) -> JByteArray<'local> {
    let rgb = env.convert_byte_array(rgb_bytes).unwrap_or_default();
    let mask = env.convert_byte_array(mask_bytes).unwrap_or_default();
    let (refined, _) = guided_filter_alpha(
        &rgb,
        &mask,
        width.max(0) as usize,
        height.max(0) as usize,
        radius.max(0) as usize,
        eps,
    );
    byte_array_or_null(&env, &refined)
}

#[no_mangle]
pub extern "system" fn Java_app_parame_capture_nativebridge_ParameNative_buildSplatAndPly(
    mut env: JNIEnv,
    _class: JClass,
    pos_flat: JFloatArray,
    rgb_bytes: JByteArray,
    imu_up_arr: JFloatArray,
    min_opacity: jfloat,
    out_splat_path: JString,
    out_ply_path: JString,
) -> jstring {
    let pos_len = env.get_array_length(&pos_flat).unwrap_or(0).max(0) as usize;
    let mut pos = vec![0.0f32; pos_len];
    if pos_len > 0 {
        let _ = env.get_float_array_region(&pos_flat, 0, &mut pos);
    }

    let rgb = env.convert_byte_array(rgb_bytes).unwrap_or_default();
    let imu_up = read_fixed_floats(&env, &imu_up_arr, [0.0f32, 1.0, 0.0]);

    let count = (pos.len() / 3).min(rgb.len() / 3);
    let mut records = Vec::with_capacity(count);
    for i in 0..count {
        records.push(GaussianRecord {
            pos: [pos[i * 3], pos[i * 3 + 1], pos[i * 3 + 2]],
            scale: [0.0055, 0.0055, 0.0055],
            quat_xyzw: [0.0, 0.0, 0.0, 1.0],
            rgba: [rgb[i * 3], rgb[i * 3 + 1], rgb[i * 3 + 2], 245],
        });
    }

    let (mut pruned, stats) = prune_gaussians(&records, min_opacity);
    let q = level_positions_with_gravity(&mut pruned, imu_up);
    let splat_bytes = convert_gaussians_to_splat_bytes(&pruned);
    let ply_bytes = convert_gaussians_to_ply_bytes(&pruned);

    let splat_path: String = env.get_string(&out_splat_path).map(|s| s.into()).unwrap_or_default();
    let ply_path: String = env.get_string(&out_ply_path).map(|s| s.into()).unwrap_or_default();
    let write_err = if splat_path.is_empty() || ply_path.is_empty() {
        Some("output path is empty".to_string())
    } else if let Err(e) = fs::write(&splat_path, &splat_bytes) {
        Some(format!("failed to write splat: {e}"))
    } else if let Err(e) = fs::write(&ply_path, &ply_bytes) {
        Some(format!("failed to write ply: {e}"))
    } else {
        None
    };

    let mut resp = serde_json::json!({
        "ok": write_err.is_none(),
        "input_count": stats.input_count,
        "output_count": stats.output_count,
        "splat_bytes": splat_bytes.len(),
        "ply_bytes": ply_bytes.len(),
        "level_quat_xyzw": q,
    });
    if let (Some(err), Some(obj)) = (write_err, resp.as_object_mut()) {
        obj.insert("error".to_string(), serde_json::Value::String(err));
    }
    jstr(&mut env, resp.to_string())
}

#[no_mangle]
pub extern "system" fn Java_app_parame_capture_nativebridge_ParameNative_buildPostcardHtml<'local>(
    mut env: JNIEnv<'local>,
    _class: JClass<'local>,
    title: JString<'local>,
    subtitle: JString<'local>,
    format_label: JString<'local>,
    splat_bytes: JByteArray<'local>,
    c2pa_verified: jboolean,
) -> JByteArray<'local> {
    let t: String = env.get_string(&title).map(|s| s.into()).unwrap_or_default();
    let sub: String = env.get_string(&subtitle).map(|s| s.into()).unwrap_or_default();
    let fmt: String = env.get_string(&format_label).map(|s| s.into()).unwrap_or_default();
    let splat = env.convert_byte_array(splat_bytes).unwrap_or_default();
    let (html, _) = build_html_postcard(PostcardInput {
        title: &t,
        subtitle: &sub,
        format_label: &fmt,
        splat_bytes: &splat,
        opus_audio_bytes: None,
        audio_mime: None,
        c2pa_verified: c2pa_verified == JNI_TRUE,
    });
    byte_array_or_null(&env, html.as_bytes())
}

#[no_mangle]
pub extern "system" fn Java_app_parame_capture_nativebridge_ParameNative_buildPostcardHtmlWithAudio<'local>(
    mut env: JNIEnv<'local>,
    _class: JClass<'local>,
    title: JString<'local>,
    subtitle: JString<'local>,
    format_label: JString<'local>,
    splat_bytes: JByteArray<'local>,
    audio_bytes: JByteArray<'local>,
    audio_mime: JString<'local>,
    c2pa_verified: jboolean,
) -> JByteArray<'local> {
    let t: String = env.get_string(&title).map(|s| s.into()).unwrap_or_default();
    let sub: String = env.get_string(&subtitle).map(|s| s.into()).unwrap_or_default();
    let fmt: String = env.get_string(&format_label).map(|s| s.into()).unwrap_or_default();
    let mime: String = env.get_string(&audio_mime).map(|s| s.into()).unwrap_or_default();
    let splat = env.convert_byte_array(splat_bytes).unwrap_or_default();
    let audio = env.convert_byte_array(audio_bytes).unwrap_or_default();
    let (html, _) = build_html_postcard(PostcardInput {
        title: &t,
        subtitle: &sub,
        format_label: &fmt,
        splat_bytes: &splat,
        opus_audio_bytes: if audio.is_empty() { None } else { Some(&audio) },
        audio_mime: if mime.is_empty() { None } else { Some(&mime) },
        c2pa_verified: c2pa_verified == JNI_TRUE,
    });
    byte_array_or_null(&env, html.as_bytes())
}

#[no_mangle]
pub extern "system" fn Java_app_parame_capture_nativebridge_ParameNative_buildC2paAssertion(
    mut env: JNIEnv,
    _class: JClass,
    manifest_json: JString,
    asset_bytes: JByteArray,
    hw_attested: jboolean,
) -> jstring {
    let raw_manifest: String = env.get_string(&manifest_json).map(|s| s.into()).unwrap_or_default();
    let asset = env.convert_byte_array(asset_bytes).unwrap_or_default();
    let parsed: Result<CaptureBundleManifest, _> = serde_json::from_str(&raw_manifest);
    let out = match parsed {
        Ok(m) => {
            let assertion = build_c2pa_liveness_assertion(&m, &asset, hw_attested == JNI_TRUE);
            serde_json::to_string_pretty(&assertion).unwrap_or_else(|_| "{}".to_string())
        }
        Err(e) => error_json(format!("invalid_manifest:{e}")),
    };
    jstr(&mut env, out)
}

#[no_mangle]
pub extern "system" fn Java_app_parame_capture_nativebridge_ParameNative_encodeLiveLinkUdp61<'local>(
    mut env: JNIEnv<'local>,
    _class: JClass<'local>,
    device_id: JString<'local>,
    frame_num: jint,
    arkit_arr: JFloatArray<'local>,
    head_arr: JFloatArray<'local>,
    eye_l_arr: JFloatArray<'local>,
    eye_r_arr: JFloatArray<'local>,
) -> JByteArray<'local> {
    let id: String = env.get_string(&device_id).map(|s| s.into()).unwrap_or_default();
    let arkit = read_fixed_floats(&env, &arkit_arr, [0.0f32; 52]);
    let head = read_fixed_floats(&env, &head_arr, [0.0f32; 3]);
    let eye_l = read_fixed_floats(&env, &eye_l_arr, [0.0f32; 3]);
    let eye_r = read_fixed_floats(&env, &eye_r_arr, [0.0f32; 3]);
    let pkt = encode_livelink_udp_61(&id, frame_num.max(0) as u32, &arkit, head, eye_l, eye_r);
    byte_array_or_null(&env, &pkt)
}

#[no_mangle]
pub extern "system" fn Java_app_parame_capture_nativebridge_ParameNative_encodeVmcBlendVal<'local>(
    mut env: JNIEnv<'local>,
    _class: JClass<'local>,
    name: JString<'local>,
    value: jfloat,
) -> JByteArray<'local> {
    let n: String = env.get_string(&name).map(|s| s.into()).unwrap_or_default();
    let pkt = encode_vmc_blend_val(&n, value);
    byte_array_or_null(&env, &pkt)
}

#[no_mangle]
pub extern "system" fn Java_app_parame_capture_nativebridge_ParameNative_encodeVmcBlendApply<'local>(
    env: JNIEnv<'local>,
    _class: JClass<'local>,
) -> JByteArray<'local> {
    let pkt = encode_vmc_blend_apply();
    byte_array_or_null(&env, &pkt)
}

#[no_mangle]
pub extern "system" fn Java_app_parame_capture_nativebridge_ParameNative_encodeVmcRootPos<'local>(
    mut env: JNIEnv<'local>,
    _class: JClass<'local>,
    name: JString<'local>,
    pos_arr: JFloatArray<'local>,
    quat_arr: JFloatArray<'local>,
) -> JByteArray<'local> {
    let n: String = env.get_string(&name).map(|s| s.into()).unwrap_or_default();
    let pos = read_fixed_floats(&env, &pos_arr, [0.0f32; 3]);
    let quat = read_fixed_floats(&env, &quat_arr, [0.0f32, 0.0, 0.0, 1.0]);
    let pkt = encode_vmc_root_pos(&n, pos, quat);
    byte_array_or_null(&env, &pkt)
}

#[no_mangle]
pub extern "system" fn Java_app_parame_capture_nativebridge_ParameNative_eraserCreate(
    env: JNIEnv,
    _class: JClass,
    pos_flat: JFloatArray,
) -> jlong {
    let len = env.get_array_length(&pos_flat).unwrap_or(0).max(0) as usize;
    let mut flat = vec![0.0f32; len];
    if len > 0 {
        let _ = env.get_float_array_region(&pos_flat, 0, &mut flat);
    }
    let count = flat.len() / 3;
    let mut points = Vec::with_capacity(count);
    for i in 0..count {
        points.push(SplatPoint {
            x: flat[i * 3],
            y: flat[i * 3 + 1],
            z: flat[i * 3 + 2],
        });
    }
    let id = next_eraser_id();
    if let Ok(mut map) = erasers().lock() {
        map.insert(id, EraserSession::new(points));
        id as jlong
    } else {
        0
    }
}

#[no_mangle]
pub extern "system" fn Java_app_parame_capture_nativebridge_ParameNative_eraserApplySphere(
    env: JNIEnv,
    _class: JClass,
    session_id: jlong,
    center_arr: JFloatArray,
    radius: jfloat,
) -> jint {
    if session_id <= 0 {
        return 0;
    }
    let center = read_fixed_floats(&env, &center_arr, [0.0f32; 3]);
    erasers()
        .lock()
        .ok()
        .and_then(|mut m| m.get_mut(&(session_id as u64)).map(|s| s.apply_sphere(center, radius)))
        .unwrap_or(0) as jint
}

#[no_mangle]
pub extern "system" fn Java_app_parame_capture_nativebridge_ParameNative_eraserCropCylinder(
    env: JNIEnv,
    _class: JClass,
    session_id: jlong,
    center_xz_arr: JFloatArray,
    radius: jfloat,
    min_y: jfloat,
    max_y: jfloat,
) -> jint {
    if session_id <= 0 {
        return 0;
    }
    let center_xz = read_fixed_floats(&env, &center_xz_arr, [0.0f32; 2]);
    erasers()
        .lock()
        .ok()
        .and_then(|mut m| {
            m.get_mut(&(session_id as u64))
                .map(|s| s.crop_cylinder(center_xz, radius, min_y, max_y))
        })
        .unwrap_or(0) as jint
}

#[no_mangle]
pub extern "system" fn Java_app_parame_capture_nativebridge_ParameNative_eraserUndo(
    _env: JNIEnv,
    _class: JClass,
    session_id: jlong,
) -> jboolean {
    if session_id <= 0 {
        return JNI_FALSE;
    }
    let ok = erasers()
        .lock()
        .ok()
        .and_then(|mut m| m.get_mut(&(session_id as u64)).map(|s| s.undo()))
        .unwrap_or(false);
    if ok { JNI_TRUE } else { JNI_FALSE }
}

#[no_mangle]
pub extern "system" fn Java_app_parame_capture_nativebridge_ParameNative_eraserRedo(
    _env: JNIEnv,
    _class: JClass,
    session_id: jlong,
) -> jboolean {
    if session_id <= 0 {
        return JNI_FALSE;
    }
    let ok = erasers()
        .lock()
        .ok()
        .and_then(|mut m| m.get_mut(&(session_id as u64)).map(|s| s.redo()))
        .unwrap_or(false);
    if ok { JNI_TRUE } else { JNI_FALSE }
}

#[no_mangle]
pub extern "system" fn Java_app_parame_capture_nativebridge_ParameNative_eraserActiveIndices(
    env: JNIEnv,
    _class: JClass,
    session_id: jlong,
) -> jintArray {
    let indices: Vec<i32> = if session_id <= 0 {
        Vec::new()
    } else {
        erasers()
            .lock()
            .ok()
            .and_then(|m| {
                m.get(&(session_id as u64))
                    .map(|s| s.active_indices().into_iter().map(|i| i as i32).collect())
            })
            .unwrap_or_default()
    };
    match env.new_int_array(indices.len() as i32) {
        Ok(arr) => {
            if !indices.is_empty() {
                let _ = env.set_int_array_region(&arr, 0, &indices);
            }
            arr.into_raw()
        }
        Err(_) => std::ptr::null_mut(),
    }
}

#[no_mangle]
pub extern "system" fn Java_app_parame_capture_nativebridge_ParameNative_eraserDestroy(
    _env: JNIEnv,
    _class: JClass,
    session_id: jlong,
) {
    if session_id > 0 {
        if let Ok(mut m) = erasers().lock() {
            m.remove(&(session_id as u64));
        }
    }
}

#[no_mangle]
pub extern "system" fn Java_app_parame_capture_nativebridge_ParameNative_zeroNeutral(
    env: JNIEnv,
    _class: JClass,
    resting_arr: JFloatArray,
) {
    let resting = read_fixed_floats(&env, &resting_arr, [0.0f32; 52]);
    if let Ok(mut guard) = puppet().lock() {
        guard.zero_neutral(&resting);
    }
}

#[no_mangle]
pub extern "system" fn Java_app_parame_capture_nativebridge_ParameNative_stepPuppet<'local>(
    env: JNIEnv<'local>,
    _class: JClass<'local>,
    now_ms: jdouble,
    mic_energy: jfloat,
    raw_arr: JFloatArray<'local>,
) -> JFloatArray<'local> {
    let raw = read_fixed_floats(&env, &raw_arr, [0.0f32; 52]);
    let out = puppet()
        .lock()
        .map(|mut g| g.step(now_ms, mic_energy, &raw))
        .unwrap_or([0.0f32; 60]);
    match env.new_float_array(60) {
        Ok(arr) => {
            let _ = env.set_float_array_region(&arr, 0, &out);
            arr
        }
        Err(_) => JFloatArray::default(),
    }
}
