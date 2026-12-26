//! Android JNI bridge exposing real `ArthurBrussee/brush` (Burn + CubeCL + wgpu Vulkan)
//! 3D Gaussian Splatting training directly inside ParaMe Capture.

#![cfg(target_os = "android")]

use std::fs;
use std::path::PathBuf;
use std::sync::atomic::{AtomicBool, Ordering};
use std::time::Instant;

use brush_process::config::TrainStreamConfig;
use brush_process::message::{ProcessMessage, TrainMessage};
use brush_process::{DataSource, burn_init_setup, create_process_with_device};
use jni::JNIEnv;
use jni::objects::{JClass, JObject, JString, JValue};
use jni::sys::{jint, jstring};
use tokio::sync::OnceCell;
use tokio_stream::StreamExt;

static DEVICE: OnceCell<brush_process::ProcessDevice> = OnceCell::const_new();
static CANCEL_REQUESTED: AtomicBool = AtomicBool::new(false);

fn jstr(env: &mut JNIEnv, s: String) -> jstring {
    env.new_string(s)
        .map(|o| o.into_raw())
        .unwrap_or(std::ptr::null_mut())
}

fn notify_progress(
    env: &mut JNIEnv,
    callback: &JObject,
    iter: i32,
    total_iters: i32,
    splats: i32,
    stage: &str,
) {
    if callback.is_null() {
        return;
    }
    if let Ok(stage_j) = env.new_string(stage) {
        let stage_obj = JObject::from(stage_j);
        let _ = env.call_method(
            callback,
            "onProgress",
            "(IIILjava/lang/String;)V",
            &[
                JValue::Int(iter),
                JValue::Int(total_iters),
                JValue::Int(splats),
                JValue::Object(&stage_obj),
            ],
        );
        // Clear any Java exception raised inside listener so native loop never aborts.
        if env.exception_check().unwrap_or(false) {
            let _ = env.exception_clear();
        }
    }
}

#[unsafe(no_mangle)]
pub extern "system" fn Java_app_parame_capture_brush_BrushNative_requestCancel(
    _env: JNIEnv,
    _class: JClass,
) {
    CANCEL_REQUESTED.store(true, Ordering::SeqCst);
}

#[unsafe(no_mangle)]
pub extern "system" fn Java_app_parame_capture_brush_BrushNative_probeVulkanInfo(
    mut env: JNIEnv,
    _class: JClass,
) -> jstring {
    let result = std::panic::catch_unwind(|| {
        let rt = tokio::runtime::Builder::new_current_thread()
            .enable_all()
            .build();
        let Ok(rt) = rt else {
            return serde_json::json!({
                "ok": false,
                "error": "Failed to initialize Tokio runtime"
            })
            .to_string();
        };
        rt.block_on(async {
            let instance = wgpu::Instance::new(wgpu::InstanceDescriptor::new_without_display_handle());
            match instance
                .request_adapter(&wgpu::RequestAdapterOptions {
                    power_preference: wgpu::PowerPreference::HighPerformance,
                    compatible_surface: None,
                    force_fallback_adapter: false,
                    apply_limit_buckets: false,
                })
                .await
            {
                Ok(adapter) => {
                    let info = adapter.get_info();
                    serde_json::json!({
                        "ok": true,
                        "name": info.name,
                        "backend": format!("{:?}", info.backend),
                        "device_type": format!("{:?}", info.device_type),
                        "driver": info.driver,
                        "driver_info": info.driver_info,
                    })
                    .to_string()
                }
                Err(e) => serde_json::json!({
                    "ok": false,
                    "error": format!("No Vulkan/wgpu adapter available: {e}")
                })
                .to_string(),
            }
        })
    });

    let payload = result.unwrap_or_else(|_| {
        serde_json::json!({ "ok": false, "error": "Panic during Vulkan adapter probe" }).to_string()
    });
    jstr(&mut env, payload)
}

#[unsafe(no_mangle)]
pub extern "system" fn Java_app_parame_capture_brush_BrushNative_trainDatasetVulkan(
    mut env: JNIEnv,
    _class: JClass,
    dataset_path_j: JString,
    out_dir_j: JString,
    total_steps: jint,
    max_resolution: jint,
    max_splats: jint,
    refine_every: jint,
    callback: JObject,
) -> jstring {
    android_logger::init_once(
        android_logger::Config::default().with_max_level(log::LevelFilter::Info),
    );
    CANCEL_REQUESTED.store(false, Ordering::SeqCst);

    let dataset_path: String = env
        .get_string(&dataset_path_j)
        .map(|s| s.into())
        .unwrap_or_default();
    let out_dir: String = env
        .get_string(&out_dir_j)
        .map(|s| s.into())
        .unwrap_or_default();

    if dataset_path.is_empty() || out_dir.is_empty() {
        return jstr(
            &mut env,
            serde_json::json!({ "ok": false, "error": "dataset_path or out_dir is empty" })
                .to_string(),
        );
    }
    if let Err(e) = fs::create_dir_all(&out_dir) {
        return jstr(
            &mut env,
            serde_json::json!({ "ok": false, "error": format!("Failed to create out_dir: {e}") })
                .to_string(),
        );
    }

    let steps = total_steps.clamp(50, 30_000) as u32;
    let max_res = max_resolution.clamp(256, 1280) as u32;
    let cap_splats = max_splats.clamp(5_000, 500_000) as u32;
    let refine = refine_every.clamp(25, steps as i32) as u32;

    let env_ptr = &mut env as *mut JNIEnv;
    let cb_ptr = &callback as *const JObject;

    let out_json = std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| {
        let start = Instant::now();
        let rt = match tokio::runtime::Builder::new_multi_thread()
            .worker_threads(2)
            .enable_all()
            .build()
        {
            Ok(rt) => rt,
            Err(e) => {
                return serde_json::json!({
                    "ok": false,
                    "error": format!("Tokio init failed: {e}")
                })
                .to_string();
            }
        };

        rt.block_on(async move {
            let env_ref = unsafe { &mut *env_ptr };
            let cb_ref = unsafe { &*cb_ptr };
            notify_progress(env_ref, cb_ref, 0, steps as i32, 0, "Initializing Burn + Vulkan GPU…");

            let device = DEVICE.get_or_init(burn_init_setup).await.clone();
            let source = DataSource::Path(dataset_path.clone());
            let out_dir_clone = out_dir.clone();

            let mut cfg = TrainStreamConfig::default();
            cfg.train_config.total_train_iters = steps;
            cfg.train_config.max_splats = cap_splats;
            cfg.train_config.refine_every = refine;
            cfg.train_config.growth_stop_iter = (steps as f32 * 0.75) as u32;
            // Start cleanly from masked portraits + seeded `init.ply` without dissolving opacity into fog.
            cfg.train_config.background_color = vec![0.05, 0.05, 0.05];
            cfg.train_config.background_noise_strength = 0.35;
            cfg.train_config.ssim_weight = 0.25;
            cfg.train_config.opac_decay = 0.002;
            cfg.train_config.growth_grad_threshold = 0.0018;
            cfg.model_config.sh_degree = 1; // crisp mobile speed + low VRAM
            cfg.load_config.alpha_mode = None; // defaults to AlphaMode::Masked (white=keep, black=ignore)
            cfg.load_config.max_resolution = max_res;
            // Cap mobile RAM cache to 256 MiB to stay safely under Android lmkd limits.
            cfg.load_config.max_scene_batch_cache_size = 256 * 1024 * 1024;
            cfg.process_config.export_path = out_dir_clone.clone();
            cfg.process_config.export_name = "brush_trained.ply".to_owned();
            cfg.process_config.export_every = steps;
            cfg.process_config.eval_every = steps.max(1000);
            cfg.process_config.eval_save_to_disk = false;

            let mut process = create_process_with_device(source, device, async move |_| Some(cfg));
            let mut last_iter: u32 = 0;
            let mut last_splats: u32 = 0;
            let mut cancelled = false;

            while let Some(msg_res) = process.stream.next().await {
                if CANCEL_REQUESTED.load(Ordering::SeqCst) {
                    cancelled = true;
                    break;
                }
                match msg_res {
                    Ok(ProcessMessage::StartLoading { name, .. }) => {
                        notify_progress(env_ref, cb_ref, 0, steps as i32, 0, &format!("Loading {name}…"));
                    }
                    Ok(ProcessMessage::TrainMessage(TrainMessage::Dataset { dataset })) => {
                        let count = dataset.train.views.len();
                        notify_progress(
                            env_ref,
                            cb_ref,
                            0,
                            steps as i32,
                            0,
                            &format!("Loaded {count} views — starting Burn autodiff…"),
                        );
                    }
                    Ok(ProcessMessage::TrainMessage(TrainMessage::TrainStep { iter, .. })) => {
                        last_iter = iter;
                        if iter == 1 || iter % 20 == 0 || iter >= steps {
                            notify_progress(
                                env_ref,
                                cb_ref,
                                iter as i32,
                                steps as i32,
                                last_splats as i32,
                                &format!("Training Vulkan step {iter}/{steps}"),
                            );
                        }
                    }
                    Ok(ProcessMessage::TrainMessage(TrainMessage::RefineStep {
                        cur_splat_count,
                        iter,
                    })) => {
                        last_splats = cur_splat_count;
                        last_iter = iter;
                        notify_progress(
                            env_ref,
                            cb_ref,
                            iter as i32,
                            steps as i32,
                            cur_splat_count as i32,
                            &format!("Refined to {cur_splat_count} Gaussians"),
                        );
                    }
                    Ok(ProcessMessage::TrainMessage(TrainMessage::DoneTraining)) => {
                        notify_progress(
                            env_ref,
                            cb_ref,
                            steps as i32,
                            steps as i32,
                            last_splats as i32,
                            "Exporting trained .ply…",
                        );
                    }
                    Ok(ProcessMessage::Warning { error }) => {
                        log::warn!("Brush warning: {error}");
                    }
                    Ok(_) => {}
                    Err(e) => {
                        return serde_json::json!({
                            "ok": false,
                            "error": format!("Brush training error: {e}"),
                            "iter": last_iter,
                            "num_splats": last_splats,
                        })
                        .to_string();
                    }
                }
            }

            if cancelled {
                return serde_json::json!({
                    "ok": false,
                    "cancelled": true,
                    "error": "Training cancelled",
                    "iter": last_iter,
                    "num_splats": last_splats,
                })
                .to_string();
            }

            let expected_ply = PathBuf::from(&out_dir_clone).join("brush_trained.ply");
            let exported_path = if expected_ply.is_file() {
                Some(expected_ply.clone())
            } else {
                // Fallback: look for any newest .ply written into out_dir by brush-process.
                fs::read_dir(&out_dir_clone)
                    .ok()
                    .and_then(|rd| {
                        rd.filter_map(Result::ok)
                            .map(|e| e.path())
                            .filter(|p| p.extension().and_then(|s| s.to_str()) == Some("ply"))
                            .max_by_key(|p| p.metadata().and_then(|m| m.modified()).ok())
                    })
            };

            if let Some(ply_path) = exported_path {
                serde_json::json!({
                    "ok": true,
                    "exported_ply": ply_path.to_string_lossy(),
                    "iter": last_iter,
                    "num_splats": last_splats,
                    "elapsed_ms": start.elapsed().as_millis() as u64,
                })
                .to_string()
            } else {
                // Export final snapshot directly from splat_view if brush-process skipped export_every.
                if let Some(splats) = process.splat_view.latest() {
                    let count = splats.num_splats();
                    match brush_serde::splat_to_ply(splats, None).await {
                        Ok(bytes) => match fs::write(&expected_ply, &bytes) {
                            Ok(()) => serde_json::json!({
                                "ok": true,
                                "exported_ply": expected_ply.to_string_lossy(),
                                "iter": last_iter,
                                "num_splats": count,
                                "elapsed_ms": start.elapsed().as_millis() as u64,
                            })
                            .to_string(),
                            Err(e) => serde_json::json!({
                                "ok": false,
                                "error": format!("Failed writing final .ply: {e}")
                            })
                            .to_string(),
                        },
                        Err(e) => serde_json::json!({
                            "ok": false,
                            "error": format!("Failed serializing final .ply: {e}")
                        })
                        .to_string(),
                    }
                } else {
                    serde_json::json!({
                        "ok": false,
                        "error": "Training finished without producing a .ply output"
                    })
                    .to_string()
                }
            }
        })
    }));

    let payload = out_json.unwrap_or_else(|_| {
        serde_json::json!({ "ok": false, "error": "Panic inside Burn/Vulkan trainer" }).to_string()
    });
    jstr(&mut env, payload)
}
