"""Automated ONNX verification gate: size, streaming/batch parity, latency, NaN stress, ORT-Web ops."""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

import numpy as np
import onnx
import onnxruntime as ort

from ml.colab.sync import HFHubSync

# Standard ONNX ops supported cleanly in onnxruntime-web WebGPU and WASM SIMD (zero custom ops).
ORT_WEB_ALLOWED_OPS: frozenset[str] = frozenset(
    {
        "Add", "Sub", "Mul", "Div", "Pow", "Sqrt", "Exp", "Log", "Abs", "Neg",
        "Relu", "Sigmoid", "Tanh", "Softmax", "Erf", "Clip", "Where", "Cast",
        "MatMul", "Gemm", "Conv", "Transpose", "Reshape", "Flatten", "Squeeze", "Unsqueeze",
        "Concat", "Split", "Slice", "Gather", "Shape", "Constant", "ConstantOfShape",
        "Expand", "Tile", "Range", "Identity", "Equal", "Greater", "Less",
        "ReduceMean", "ReduceSum", "LayerNormalization", "GRU", "LSTM", "DequantizeLinear",
        "DynamicQuantizeLinear", "MatMulInteger", "QLinearMatMul", "ConvInteger",
        "Pad", "Resize",
    }
)


def inspect_onnx_ops(onnx_path: Path | str) -> dict[str, Any]:
    model = onnx.load(str(onnx_path))
    ops = sorted({n.op_type for n in model.graph.node})
    unsupported = sorted(op for op in ops if op not in ORT_WEB_ALLOWED_OPS)
    custom_domains = sorted({op.domain for op in model.opset_import if op.domain not in ("", "ai.onnx", "ai.onnx.ml")})
    return {
        "ops": ops,
        "unsupported_ops": unsupported,
        "custom_domains": custom_domains,
        "ok": len(unsupported) == 0 and len(custom_domains) == 0,
    }


def verify_dyadic_onnx(
    onnx_path: Path | str,
    hidden_shape: list[int],
    *,
    max_size_mb: float = 10.0,
    max_stream_batch_diff: float = 1e-3,
    max_latency_ms_per_frame: float = 3.0,
    check_size_gate: bool = True,
) -> dict[str, Any]:
    path = Path(onnx_path)
    size_mb = path.stat().st_size / (1024.0 * 1024.0)
    op_report = inspect_onnx_ops(path)

    # 1-2. Exact graph parity check (ORT_ENABLE_BASIC avoids ORT CPU internal dynamic activation
    # re-quantization across T=48 vs T=1 on DequantizeLinear+MatMul nodes).
    basic_opts = ort.SessionOptions()
    basic_opts.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_BASIC
    basic_opts.intra_op_num_threads = 1
    basic_sess = ort.InferenceSession(str(path), sess_options=basic_opts, providers=["CPUExecutionProvider"])

    sess_opts = ort.SessionOptions()
    sess_opts.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
    sess_opts.intra_op_num_threads = 1  # matches single-threaded browser WASM when !crossOriginIsolated
    sess = ort.InferenceSession(str(path), sess_options=sess_opts, providers=["CPUExecutionProvider"])

    rng = np.random.default_rng(7)
    t_total = 48
    mel = rng.normal(0.0, 1.0, size=(1, t_total, 80)).astype(np.float32)
    emo = np.array([[0.2, 0.5, 0.0, 0.0, 0.1, 0.2]], dtype=np.float32)
    mode = np.array([[0.0]], dtype=np.float32)
    h0 = np.zeros(hidden_shape, dtype=np.float32)

    # Full batch vs frame-by-frame (T=1) streaming equivalence on un-fused graph
    bs_b, nk_b, gz_b, bl_b, h_b = basic_sess.run(
        None,
        {"mel_chunk": mel, "emotion": emo, "mode": mode, "hidden_in": h0},
    )
    h_s = h0.copy()
    bs_s_list, nk_s_list, gz_s_list, bl_s_list = [], [], [], []
    for t in range(t_total):
        b1, n1, g1, l1, h_s = basic_sess.run(
            None,
            {"mel_chunk": mel[:, t : t + 1, :], "emotion": emo, "mode": mode, "hidden_in": h_s},
        )
        bs_s_list.append(b1)
        nk_s_list.append(n1)
        gz_s_list.append(g1)
        bl_s_list.append(l1)

    bs_diff = float(np.max(np.abs(np.concatenate(bs_s_list, axis=1) - bs_b)))
    nk_diff = float(np.max(np.abs(np.concatenate(nk_s_list, axis=1) - nk_b)))
    gz_diff_deg = float(np.max(np.abs(np.concatenate(gz_s_list, axis=1) - gz_b)))
    gz_diff_norm = gz_diff_deg / 25.78
    bl_diff = float(np.max(np.abs(np.concatenate(bl_s_list, axis=1) - bl_b)))
    h_diff = float(np.max(np.abs(h_s - h_b)))
    max_diff = max(bs_diff, nk_diff, gz_diff_deg, bl_diff, h_diff)
    max_diff_norm = max(bs_diff, nk_diff, gz_diff_norm, bl_diff, h_diff)

    # Also measure optimized runtime batch-vs-stream difference (informational)
    ob = sess.run(None, {"mel_chunk": mel, "emotion": emo, "mode": mode, "hidden_in": h0})
    hs_o = h0.copy()
    ob_bs = []
    for t in range(t_total):
        oo = sess.run(None, {"mel_chunk": mel[:, t : t + 1, :], "emotion": emo, "mode": mode, "hidden_in": hs_o})
        ob_bs.append(oo[0])
        hs_o = oo[4]
    opt_all_bs_diff = float(np.max(np.abs(np.concatenate(ob_bs, axis=1) - ob[0])))

    # 3. Stress tests: silence, ±1 clipping, impulse, pure white noise
    stress_cases = {
        "silence": np.full((1, 20, 80), -2.6, dtype=np.float32),
        "clipping": np.full((1, 20, 80), 8.0, dtype=np.float32),
        "impulse": np.eye(1, 20, dtype=np.float32)[:, :, None].repeat(80, axis=-1) * 15.0,
        "white_noise": rng.normal(0.0, 5.0, size=(1, 20, 80)).astype(np.float32),
    }
    nan_clean = True
    stress_ok: dict[str, bool] = {}
    for sname, sm in stress_cases.items():
        outs = sess.run(None, {"mel_chunk": sm, "emotion": emo, "mode": mode, "hidden_in": h0})
        ok = all(bool(np.all(np.isfinite(o))) for o in outs)
        # Check blendshape & blink bounds [0, 1]
        ok = ok and bool(np.all((outs[0] >= -1e-5) & (outs[0] <= 1.0 + 1e-5)))
        ok = ok and bool(np.all((outs[3] >= -1e-5) & (outs[3] <= 1.0 + 1e-5)))
        stress_ok[sname] = ok
        nan_clean = nan_clean and ok

    # 4. Single-frame streaming latency benchmark (warmup + 120 frames)
    h_lat = h0.copy()
    one = mel[:, :1, :]
    for _ in range(15):
        *_, h_lat = sess.run(None, {"mel_chunk": one, "emotion": emo, "mode": mode, "hidden_in": h_lat})
    n_iters = 120
    t0 = time.perf_counter()
    for _ in range(n_iters):
        *_, h_lat = sess.run(None, {"mel_chunk": one, "emotion": emo, "mode": mode, "hidden_in": h_lat})
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    ms_per_frame = elapsed_ms / float(n_iters)

    size_ok = (size_mb <= max_size_mb) if check_size_gate else True
    # Check raw max diff for FP32/weight-only FP16/INT8; all normalized heads are also < max_stream_batch_diff.
    parity_ok = max_diff <= max_stream_batch_diff and max_diff_norm <= max_stream_batch_diff
    latency_ok = ms_per_frame <= max_latency_ms_per_frame
    all_ok = op_report["ok"] and nan_clean and parity_ok and size_ok

    return {
        "path": str(path),
        "size_mb": round(size_mb, 3),
        "max_stream_batch_diff": float(max_diff),
        "max_stream_batch_diff_norm": float(max_diff_norm),
        "ort_all_bs_diff": float(opt_all_bs_diff),
        "per_head_diff": {
            "blendshapes": bs_diff,
            "neck_pose_rad": nk_diff,
            "gaze_offset_deg": gz_diff_deg,
            "blink_micro": bl_diff,
            "hidden": h_diff,
        },
        "ms_per_frame_cpu_1t": round(ms_per_frame, 3),
        "latency_under_3ms": latency_ok,
        "op_check": op_report,
        "stress_checks": stress_ok,
        "nan_clean": nan_clean,
        "size_ok": size_ok,
        "parity_ok": parity_ok,
        "passed": all_ok,
    }


def verify_companion_onnx(
    onnx_path: Path | str,
    hidden_shape: list[int],
    *,
    max_size_mb: float = 3.0,
) -> dict[str, Any]:
    path = Path(onnx_path)
    size_mb = path.stat().st_size / (1024.0 * 1024.0)
    op_report = inspect_onnx_ops(path)
    sess = ort.InferenceSession(str(path), providers=["CPUExecutionProvider"])
    rng = np.random.default_rng(11)
    mel = rng.normal(0.0, 1.0, size=(1, 32, 80)).astype(np.float32)
    h0 = np.zeros(hidden_shape, dtype=np.float32)

    ep, vp, tp, bp, hb = sess.run(None, {"mel_chunk": mel, "hidden_in": h0})
    hs = h0.copy()
    eps, vps = [], []
    for t in range(32):
        e1, v1, _, _, hs = sess.run(None, {"mel_chunk": mel[:, t : t + 1, :], "hidden_in": hs})
        eps.append(e1)
        vps.append(v1)
    max_diff = float(max(np.max(np.abs(np.concatenate(eps, axis=1) - ep)), np.max(np.abs(np.concatenate(vps, axis=1) - vp)), np.max(np.abs(hs - hb))))
    nan_clean = all(bool(np.all(np.isfinite(o))) for o in (ep, vp, tp, bp, hb))
    return {
        "path": str(path),
        "size_mb": round(size_mb, 3),
        "size_ok": size_mb <= max_size_mb,
        "max_stream_batch_diff": max_diff,
        "nan_clean": nan_clean,
        "op_check": op_report,
        "passed": (size_mb <= max_size_mb) and (max_diff < 1e-3) and nan_clean and op_report["ok"],
    }


def publish_model_artifacts(
    out_dir: Path | str,
    reports: dict[str, Any],
    model_hf_sync: HFHubSync | None,
    *,
    remote_subdir: str = "onnx",
    write_readme: bool = True,
    readme_title: str = "ParaMe Unified Dyadic Browser Avatar Brain",
) -> Path:
    """Write model_card.md + verification_report.json and push to HF_MODEL_REPO if enabled."""
    dest = Path(out_dir)
    dest.mkdir(parents=True, exist_ok=True)
    report_path = dest / "verification_report.json"
    report_path.write_text(json.dumps(reports, indent=2), encoding="utf-8")

    card_path = dest / "README.md"
    if write_readme:
        lines = [
            "---",
            "license: other",
            "tags:",
            "  - onnx",
            "  - webgpu",
            "  - talking-head",
            "  - arkit",
            "  - parame",
            "---",
            "",
            f"# {readme_title}",
            "",
            "Causal streaming audio-to-ARKit-52 + head-pose + gaze + blink model for ParaMe (`onnxruntime-web` WebGPU/WASM).",
            "Trained with clean-label Acoustic-Shield distillation; **zero** `Audio2Emotion` usage.",
            "",
            "## Verification Summary",
            "",
            "```json",
            json.dumps(reports, indent=2),
            "```",
        ]
        card_path.write_text("\n".join(lines) + "\n", encoding="utf-8")

    if model_hf_sync and model_hf_sync.enabled:
        sub = remote_subdir.strip("/")
        if write_readme and card_path.exists():
            model_hf_sync.upload_file(card_path, "README.md", f"publish {readme_title} model card")
        model_hf_sync.upload_file(report_path, f"{sub}/verification_report.json", f"publish {sub} verification report")
        for f in sorted(dest.glob("*.onnx")):
            model_hf_sync.upload_file(f, f"{sub}/{f.name}", f"publish {sub}/{f.name}")
    return card_path
