"""NVIDIA Audio2Face-3D v3.0 teacher wrapper (direct HF ONNX + GPU blendshape solver & SDK fallback).

Strict license hygiene: Audio2Emotion is permanently blocked in code.
"""

from __future__ import annotations

import json
import logging
import subprocess
from pathlib import Path
from typing import Any

import numpy as np

from ml.data_factory.alignment import resample_sequence_to_fps, smooth_targets_savgol
from ml.data_factory.contracts import assert_license_permitted, load_rig_schema

logger = logging.getLogger(__name__)

# Exact order from nvidia/Audio2Face-3D-v3.0/network_info.json
A2F_EMOTION_ORDER = (
    "amazement",
    "anger",
    "cheekiness",
    "disgust",
    "fear",
    "grief",
    "joy",
    "outofbreath",
    "pain",
    "sadness",
)
A2F_IDENTITIES = ("Claire", "James", "Mark")


def map_parame_emotion_to_a2f10(emo_6: np.ndarray | None) -> np.ndarray:
    """Map canonical 6-D emotion [neutral, happy, sad, angry, surprised, empathetic] -> A2F 10-D.

    NOTE: Derived purely from corpus labels or Apache-2.0 SER — NEVER Audio2Emotion.
    """
    out = np.zeros(len(A2F_EMOTION_ORDER), dtype=np.float32)
    if emo_6 is None or emo_6.size != 6:
        return out
    _neu, happy, sad, angry, surprised, empathetic = [float(x) for x in emo_6]
    # Scale moderately so A2F produces crisp, natural expressiveness without grotesque clipping
    out[0] = np.clip(surprised * 0.85, 0.0, 1.0)               # amazement
    out[1] = np.clip(angry * 0.80, 0.0, 1.0)                   # anger
    out[2] = np.clip(happy * 0.25 + empathetic * 0.20, 0.0, 1.0)  # cheekiness / warmth
    out[4] = np.clip(surprised * 0.20, 0.0, 1.0)               # fear
    out[5] = np.clip(sad * 0.30, 0.0, 1.0)                     # grief
    out[6] = np.clip(happy * 0.90 + empathetic * 0.35, 0.0, 1.0)  # joy
    out[9] = np.clip(sad * 0.85, 0.0, 1.0)                     # sadness
    return out


def remap_arkit_columns(
    values: np.ndarray,
    source_names: list[str],
) -> np.ndarray:
    """Remap an arbitrary ARKit blendshape column ordering into canonical ParaMe alphabetical order."""
    schema = load_rig_schema()
    canonical: list[str] = schema["arkit_blendshapes"]
    canon_idx = {name.lower(): i for i, name in enumerate(canonical)}
    out = np.zeros((values.shape[0], len(canonical)), dtype=np.float32)
    for col, raw_name in enumerate(source_names):
        key = raw_name.strip().lower()
        if key in canon_idx:
            out[:, canon_idx[key]] = np.clip(values[:, col].astype(np.float32), 0.0, 1.0)
    return out


class GPUNormalEqBlendshapeSolver:
    """Fast PyTorch/GPU projected-gradient solver replicating NVIDIA IBlendshapeSolver math.

    Solves per-frame 52 ARKit weights w_t in [0, 1] using bs_skin_{id}.npz + bs_skin_config_{id}.json:
      min ||B w_t - dv_t||^2 + l2*||w_t||^2 + l1*||w_t||_1 + sym*sum((w_i-w_j)^2) + temp*||w_t-w_{t-1}||^2
    Because G = B^T B is tiny (K x K, K=39 active poses), solving 1000 frames on GPU takes milliseconds.
    """

    def __init__(
        self,
        bs_skin_npz: Path,
        bs_skin_config_json: Path,
        model_data_npz: Path,
        *,
        device: str = "cpu",
        num_iters: int = 80,
    ) -> None:
        import torch

        self.device = torch.device(device)
        self.num_iters = num_iters
        raw_bs = np.load(bs_skin_npz)
        raw_md = np.load(model_data_npz)
        cfg = json.loads(bs_skin_config_json.read_text(encoding="utf-8"))["blendshape_params"]

        self.neutral_skin = raw_md["neutral_skin"].astype(np.float32).reshape(-1)  # [72006]
        pose_names_raw = raw_bs["poseNames"].tolist()
        self.pose_names = [
            p.decode("utf-8") if isinstance(p, (bytes, np.bytes_)) else str(p)
            for p in pose_names_raw
        ]
        # Strip leading "neutral" if present in poseNames
        if self.pose_names and self.pose_names[0].lower() == "neutral":
            self.pose_names = self.pose_names[1:]
        assert len(self.pose_names) == int(cfg["numPoses"]), (
            f"poseNames len={len(self.pose_names)} != numPoses={cfg['numPoses']}"
        )

        # Build full delta matrix B [72006, 52] restricted to active poses
        active_flags = np.asarray(cfg["bsSolveActivePoses"], dtype=np.int32)
        self.active_indices = np.where(active_flags == 1)[0].tolist()
        basis_cols = [raw_bs[self.pose_names[i]].astype(np.float32).reshape(-1) for i in self.active_indices]
        b_mat = np.stack(basis_cols, axis=1)  # [72006, K]

        # Weight using frontal mask if vertex-wise shape matches
        if "frontalMask" in raw_bs:
            fmask = np.asarray(raw_bs["frontalMask"], dtype=np.float32).reshape(-1)
            if fmask.size * 3 == b_mat.shape[0]:
                # Keep gentle weight on non-frontal vertices rather than zeroing out jaw/cheeks
                w_v = np.repeat(np.clip(fmask, 0.15, 1.0), 3)[:, None]
                b_mat = b_mat * w_v
                self.vertex_weight = torch.from_numpy(w_v[:, 0]).to(self.device)
            else:
                self.vertex_weight = None
        else:
            self.vertex_weight = None

        self.multipliers = np.asarray(cfg.get("bsWeightMultipliers", [1.0] * len(self.pose_names)), dtype=np.float32)
        self.offsets = np.asarray(cfg.get("bsWeightOffsets", [0.0] * len(self.pose_names)), dtype=np.float32)

        # Regularization scaled by templateBBSize-normalized Gram diagonal for clean conditioning
        gram = b_mat.T @ b_mat  # [K, K]
        diag_scale = float(np.mean(np.diag(gram))) + 1e-8
        l2 = float(cfg.get("strengthL2regularization", 0.1)) * diag_scale * 0.05
        self.l1 = float(cfg.get("strengthL1regularization", 0.1)) * diag_scale * 0.01
        sym_w = float(cfg.get("strengthSymmetry", 100.0)) * diag_scale * 1e-4
        self.temp_w = float(cfg.get("strengthTemporalSmoothing", 0.15)) * diag_scale * 0.05

        # Add L2 and symmetry pairs into effective Gram matrix H
        h_mat = gram.copy() + np.eye(len(self.active_indices), dtype=np.float32) * l2
        sym_raw = np.asarray(cfg.get("bsSolveSymmetryPoses", [-1] * len(self.pose_names)), dtype=np.int32)
        active_pos = {orig_i: k for k, orig_i in enumerate(self.active_indices)}
        pair_groups: dict[int, list[int]] = {}
        for orig_i, gid in enumerate(sym_raw):
            if gid >= 0 and orig_i in active_pos:
                pair_groups.setdefault(int(gid), []).append(active_pos[orig_i])
        for members in pair_groups.values():
            if len(members) == 2:
                i, j = members
                h_mat[i, i] += sym_w
                h_mat[j, j] += sym_w
                h_mat[i, j] -= sym_w
                h_mat[j, i] -= sym_w

        # Lipschitz constant for fast FISTA step size
        eig_max = float(np.max(np.linalg.eigvalsh(h_mat))) + 2.0 * self.temp_w + 1e-6
        self.step = 1.0 / eig_max

        self.B_T = torch.from_numpy(np.ascontiguousarray(b_mat.T)).to(self.device)  # [K, 72006]
        self.H = torch.from_numpy(np.ascontiguousarray(h_mat)).to(self.device)      # [K, K]
        self.neutral_t = torch.from_numpy(self.neutral_skin).to(self.device)
        self.canon_schema_names = list(load_rig_schema()["arkit_blendshapes"])
        self.active_names = [self.pose_names[i] for i in self.active_indices]

        # Probe whether network output is already delta or absolute skin coords dynamically on first call
        self._is_delta_mode: bool | None = None

    def solve(self, skin_seq: np.ndarray) -> np.ndarray:
        """Solve `[T, 72006]` A2F skin geometry -> canonical `[T, 52]` ARKit weights in `[0, 1]`."""
        import torch

        t_len = skin_seq.shape[0]
        if t_len == 0:
            return np.zeros((0, 52), dtype=np.float32)

        with torch.no_grad():
            skin = torch.from_numpy(np.ascontiguousarray(skin_seq, dtype=np.float32)).to(self.device)
            if self._is_delta_mode is None:
                # Neutral head vertices span ~[-16..158], so absolute skin has large norm (~1e4+)
                raw_norm = float(torch.linalg.vector_norm(skin[0]).item())
                neu_norm = float(torch.linalg.vector_norm(self.neutral_t).item())
                diff_norm = float(torch.linalg.vector_norm(skin[0] - self.neutral_t).item())
                self._is_delta_mode = raw_norm < 0.25 * neu_norm and raw_norm < diff_norm
                logger.info(
                    "A2F skin output mode auto-detected: %s (raw_norm=%.1f, neu_norm=%.1f, diff_norm=%.1f)",
                    "delta" if self._is_delta_mode else "absolute",
                    raw_norm,
                    neu_norm,
                    diff_norm,
                )

            dv = skin if self._is_delta_mode else (skin - self.neutral_t.unsqueeze(0))
            if self.vertex_weight is not None:
                dv = dv * self.vertex_weight.unsqueeze(0)

            rhs = dv @ self.B_T.T  # [T, K]
            k_dim = rhs.shape[1]
            w = torch.zeros((t_len, k_dim), device=self.device, dtype=torch.float32)
            y = w.clone()
            t_mom = 1.0
            step = self.step
            l1_step = self.l1 * step
            temp_w = self.temp_w

            for _ in range(self.num_iters):
                grad = y @ self.H - rhs
                if temp_w > 0.0 and t_len > 1:
                    lap = torch.zeros_like(y)
                    lap[0] = y[0] - y[1]
                    lap[-1] = y[-1] - y[-2]
                    if t_len > 2:
                        lap[1:-1] = 2.0 * y[1:-1] - y[:-2] - y[2:]
                    grad = grad + temp_w * lap
                w_next = torch.clamp(y - step * grad - l1_step, 0.0, 1.0)
                t_next = 0.5 * (1.0 + np.sqrt(1.0 + 4.0 * t_mom * t_mom))
                y = w_next + ((t_mom - 1.0) / t_next) * (w_next - w)
                w = w_next
                t_mom = t_next

            w_np = w.cpu().numpy()

        full_a2f = np.zeros((t_len, len(self.pose_names)), dtype=np.float32)
        for k, orig_i in enumerate(self.active_indices):
            full_a2f[:, orig_i] = np.clip(
                w_np[:, k] * self.multipliers[orig_i] + self.offsets[orig_i],
                0.0,
                1.0,
            )
        return remap_arkit_columns(full_a2f, self.pose_names)


class Audio2FaceOnnxSolverTeacher:
    """Direct Hugging Face `nvidia/Audio2Face-3D-v3.0` ONNX + GPU normal-equation blendshape solver."""

    def __init__(
        self,
        *,
        model_name: str = "nvidia/Audio2Face-3D-v3.0",
        cache_dir: str | Path | None = None,
        hf_token: str | None = None,
        identities: tuple[str, ...] = A2F_IDENTITIES,
        target_fps: int = 60,
        seed: int = 42,
        device: str | None = None,
    ) -> None:
        assert_license_permitted(model_name, context="Audio2FaceOnnxSolverTeacher")
        import onnxruntime as ort
        import torch
        from huggingface_hub import hf_hub_download

        self.model_name = model_name
        self.target_fps = target_fps
        self.identities = tuple(identities)
        self.rng = np.random.default_rng(seed)
        self.device = device or ("cuda" if torch.cuda.is_available() else "cpu")
        self._clip_counter = 0

        def _dl(fname: str) -> Path:
            return Path(
                hf_hub_download(
                    repo_id=model_name,
                    filename=fname,
                    cache_dir=str(cache_dir) if cache_dir else None,
                    token=hf_token,
                )
            )

        self.net_info = json.loads(_dl("network_info.json").read_text(encoding="utf-8"))
        onnx_path = _dl("network.onnx")

        providers = ["CUDAExecutionProvider", "CPUExecutionProvider"] if self.device.startswith("cuda") else ["CPUExecutionProvider"]
        opts = ort.SessionOptions()
        opts.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
        self.session = ort.InferenceSession(str(onnx_path), sess_options=opts, providers=providers)
        self.active_providers = self.session.get_providers()

        self.input_meta = [(i.name, list(i.shape), i.type) for i in self.session.get_inputs()]
        self.output_meta = [(o.name, list(o.shape), o.type) for o in self.session.get_outputs()]
        logger.info("Loaded A2F-3D v3.0 ONNX (%s) inputs=%s outputs=%s", self.active_providers, self.input_meta, self.output_meta)

        self.params = self.net_info["params"]
        self.skin_size = int(self.params["skin_size"])
        self.tongue_size = int(self.params["tongue_size"])
        self.jaw_size = int(self.params["jaw_size"])
        self.eyes_size = int(self.params["eyes_size"])
        self.n_diff_steps = int(self.params["num_diffusion_steps"])
        self.n_gru_layers = int(self.params["num_gru_layers"])
        self.gru_dim = int(self.params["gru_latent_dim"])
        self.left_trunc = int(self.params["num_frames_left_truncate"])
        self.right_trunc = int(self.params["num_frames_right_truncate"])
        self.center_frames = int(self.params["num_frames_center"])
        self.total_frames_win = self.left_trunc + self.center_frames + self.right_trunc
        self.total_geom = self.skin_size + self.tongue_size + self.jaw_size + self.eyes_size
        self.win_len = int(self.net_info["audio_params"]["buffer_len"])
        self.hop_samples = self.win_len // 2  # 30 center frames at 60 FPS = 8000 samples

        self.solvers: dict[str, GPUNormalEqBlendshapeSolver] = {}
        self.saccades: dict[str, np.ndarray] = {}
        for ident in self.identities:
            bs_npz = _dl(f"bs_skin_{ident}.npz")
            bs_cfg = _dl(f"bs_skin_config_{ident}.json")
            md_npz = _dl(f"model_data_{ident}.npz")
            self.solvers[ident] = GPUNormalEqBlendshapeSolver(bs_npz, bs_cfg, md_npz, device=self.device)
            md = np.load(md_npz)
            if "saccade_rot_matrix" in md:
                self.saccades[ident] = md["saccade_rot_matrix"].astype(np.float32)

    def _map_input_names(self) -> dict[str, str]:
        names = [m[0] for m in self.input_meta]
        low = {n.lower(): n for n in names}

        def _find(*candidates: str) -> str:
            for c in candidates:
                if c in low:
                    return low[c]
            for c in candidates:
                for ln, orig in low.items():
                    if c in ln:
                        return orig
            raise KeyError(f"Could not find input matching {candidates} in {names}")

        return {
            "window": _find("window", "audio"),
            "identity": _find("identity", "actor"),
            "emotion": _find("emotion", "emo"),
            "latents": _find("input_latents", "latent"),
            "noise": _find("noise"),
        }

    def _map_output_names(self) -> tuple[str, str]:
        names = [m[0] for m in self.output_meta]
        pred_name = next((n for n in names if "latent" not in n.lower()), names[0])
        lat_name = next((n for n in names if "latent" in n.lower()), names[-1])
        return pred_name, lat_name

    def infer_waveform(
        self,
        audio_16k: np.ndarray,
        *,
        emotion_6d: np.ndarray | None = None,
        identity: str | None = None,
        target_frames: int | None = None,
    ) -> dict[str, np.ndarray]:
        wav = np.asarray(audio_16k, dtype=np.float32).reshape(-1)
        if wav.size == 0:
            raise ValueError("Empty waveform passed to A2F-3D v3.0")

        ident = identity or self.identities[self._clip_counter % len(self.identities)]
        self._clip_counter += 1
        ident_idx = A2F_IDENTITIES.index(ident) if ident in A2F_IDENTITIES else 0
        id_vec = np.zeros((1, len(A2F_IDENTITIES)), dtype=np.float32)
        id_vec[0, ident_idx] = 1.0

        emo_10 = map_parame_emotion_to_a2f10(emotion_6d)
        emo_chunk = np.broadcast_to(emo_10[None, None, :], (1, self.center_frames, len(A2F_EMOTION_ORDER))).copy()

        # Pad audio left/right by half window so frame 0 aligns cleanly with sample 0
        pad_l = self.win_len // 4  # 4000 samples = 15 frames
        pad_r = self.win_len
        padded = np.pad(wav, (pad_l, pad_r), mode="constant")

        in_map = self._map_input_names()
        pred_out_name, lat_out_name = self._map_output_names()
        out_names = [o[0] for o in self.output_meta]
        pred_idx = out_names.index(pred_out_name)
        lat_idx = out_names.index(lat_out_name)

        latents = np.zeros((self.n_gru_layers, self.n_diff_steps, 1, self.gru_dim), dtype=np.float32)
        # Fixed gentle diffusion noise seed per clip avoids frame-to-frame shimmer
        clip_noise = self.rng.normal(
            0.0, 1.0, size=(1, self.n_diff_steps + 1, self.total_frames_win, self.total_geom)
        ).astype(np.float32)

        expected_frames = target_frames or max(1, int(round((wav.size / 16000.0) * self.target_fps)))
        skin_chunks: list[np.ndarray] = []
        eye_chunks: list[np.ndarray] = []
        cursor = 0
        produced = 0

        while produced < expected_frames:
            win = padded[cursor : cursor + self.win_len]
            if win.size < self.win_len:
                win = np.pad(win, (0, self.win_len - win.size))
            feed = {
                in_map["window"]: win[None, :].astype(np.float32),
                in_map["identity"]: id_vec,
                in_map["emotion"]: emo_chunk.astype(np.float32),
                in_map["latents"]: latents,
                in_map["noise"]: clip_noise,
            }
            outs = self.session.run(None, feed)
            pred = np.asarray(outs[pred_idx], dtype=np.float32)
            latents = np.asarray(outs[lat_idx], dtype=np.float32)

            # Reshape prediction to [T_out, total_geom]
            if pred.ndim == 3:
                pred_seq = pred[0]
            elif pred.ndim == 2:
                pred_seq = pred
            else:
                pred_seq = pred.reshape(-1, self.total_geom)

            # If model emits full 60 frames, trim left/right truncate windows -> 30 center frames
            if pred_seq.shape[0] == self.total_frames_win:
                pred_center = pred_seq[self.left_trunc : self.left_trunc + self.center_frames]
            else:
                pred_center = pred_seq[: self.center_frames]

            skin_chunks.append(pred_center[:, : self.skin_size])
            eye_chunks.append(pred_center[:, -self.eyes_size :])
            produced += pred_center.shape[0]
            cursor += self.hop_samples

        skin_all = np.concatenate(skin_chunks, axis=0)[:expected_frames]
        eyes_all = np.concatenate(eye_chunks, axis=0)[:expected_frames]

        bs_52 = self.solvers[ident].solve(skin_all)
        bs_52 = smooth_targets_savgol(bs_52, window_length=5, polyorder=2, clip_range=(0.0, 1.0))

        # Extract eyeball gaze yaw/pitch safely from A2F eyes output (4 dims: L_x, L_y, R_x, R_y or similar)
        gaze = np.zeros((expected_frames, 2), dtype=np.float32)
        if eyes_all.shape[1] >= 4 and np.all(np.isfinite(eyes_all)):
            yaw_raw = 0.5 * (eyes_all[:, 0] + eyes_all[:, 2])
            pitch_raw = 0.5 * (eyes_all[:, 1] + eyes_all[:, 3])
            # Auto-detect radians vs degrees from magnitude
            scale = 1.0 if max(float(np.max(np.abs(yaw_raw))), float(np.max(np.abs(pitch_raw)))) > 1.5 else (180.0 / np.pi)
            gaze[:, 0] = np.clip(yaw_raw * scale, -25.78, 25.78)
            gaze[:, 1] = np.clip(pitch_raw * scale, -20.05, 20.05)

        blink = bs_52[:, [8, 9]].copy()
        return {
            "blendshapes": bs_52.astype(np.float32),
            "gaze_offset": gaze.astype(np.float32),
            "blink_micro": blink.astype(np.float32),
            "identity": np.array([ident_idx], dtype=np.int64),
        }


class Audio2FaceV3Teacher:
    """Unified Audio2Face-3D v3.0 teacher: SDK binary/module if present, else direct HF ONNX+Solver."""

    def __init__(
        self,
        *,
        model_name: str = "nvidia/Audio2Face-3D-v3.0",
        sdk_bin: str | None = None,
        allow_audio2emotion: bool = False,
        target_fps: int = 60,
        batch_size: int = 16,
        use_hf_onnx: bool = True,
        hf_token: str | None = None,
        cache_dir: str | Path | None = None,
        device: str | None = None,
    ) -> None:
        if allow_audio2emotion:
            assert_license_permitted("audio2emotion", context="Audio2FaceV3Teacher flag")
        assert_license_permitted(model_name, context="Audio2FaceV3Teacher model_name")
        self.model_name = model_name
        self.sdk_bin = sdk_bin
        self.target_fps = target_fps
        self.batch_size = batch_size
        self.use_hf_onnx = use_hf_onnx
        self.hf_token = hf_token
        self.cache_dir = cache_dir
        self.device = device
        self._sdk_module: Any = None
        self._onnx_teacher: Audio2FaceOnnxSolverTeacher | None = None
        self._backend = self._probe_backend()

    @property
    def available(self) -> bool:
        return self._backend != "none"

    @property
    def backend(self) -> str:
        return self._backend

    def _probe_backend(self) -> str:
        if self.sdk_bin and Path(self.sdk_bin).exists():
            return "sdk_bin"
        try:
            import audio2face_3d_sdk as sdk  # type: ignore[import-not-found]

            self._sdk_module = sdk
            return "sdk_py"
        except Exception:
            pass
        if self.use_hf_onnx:
            try:
                import onnxruntime  # noqa: F401
                import huggingface_hub  # noqa: F401
                import torch  # noqa: F401

                return "hf_onnx"
            except Exception:
                pass
        return "none"

    def _ensure_onnx_teacher(self) -> Audio2FaceOnnxSolverTeacher:
        if self._onnx_teacher is None:
            self._onnx_teacher = Audio2FaceOnnxSolverTeacher(
                model_name=self.model_name,
                cache_dir=self.cache_dir,
                hf_token=self.hf_token,
                target_fps=self.target_fps,
                device=self.device,
            )
        return self._onnx_teacher

    def infer_batch_waveforms(
        self,
        waveforms: list[np.ndarray],
        *,
        emotions_6d: list[np.ndarray] | None = None,
        target_frames_list: list[int] | None = None,
    ) -> list[dict[str, np.ndarray]]:
        if self._backend == "hf_onnx":
            teacher = self._ensure_onnx_teacher()
            out: list[dict[str, np.ndarray]] = []
            for i, wav in enumerate(waveforms):
                emo = emotions_6d[i] if emotions_6d is not None else None
                tf = target_frames_list[i] if target_frames_list is not None else None
                out.append(teacher.infer_waveform(wav, emotion_6d=emo, target_frames=tf))
            return out
        raise RuntimeError(f"infer_batch_waveforms requires hf_onnx backend, got {self._backend}")

    def infer_batch(
        self,
        wav_paths: list[Path],
        sample_rate: int = 16000,
        *,
        emotions_6d: list[np.ndarray] | None = None,
    ) -> list[dict[str, np.ndarray]]:
        if not self.available:
            raise RuntimeError(
                "Audio2Face-3D v3.0 backend unavailable. Install onnxruntime-gpu + huggingface_hub + torch "
                "or Audio2Face-3D-SDK."
            )
        if self._backend == "hf_onnx":
            import soundfile as sf

            wavs = []
            for wp in wav_paths:
                arr, _sr = sf.read(str(wp), dtype="float32")
                if arr.ndim > 1:
                    arr = arr.mean(axis=1)
                wavs.append(arr)
            return self.infer_batch_waveforms(wavs, emotions_6d=emotions_6d)

        results: list[dict[str, np.ndarray]] = []
        for wav_path in wav_paths:
            results.append(self._infer_single_sdk(wav_path, sample_rate=sample_rate))
        return results

    def _infer_single_sdk(self, wav_path: Path, sample_rate: int) -> dict[str, np.ndarray]:
        if self._backend == "sdk_bin" and self.sdk_bin:
            out_npz = wav_path.with_suffix(".a2f.npz")
            cmd = [
                self.sdk_bin,
                "--model", self.model_name,
                "--audio", str(wav_path),
                "--output", str(out_npz),
                "--solver", "iblendshape",
                "--disable-audio2emotion",
            ]
            subprocess.run(cmd, check=True, capture_output=True, text=True)
            data = np.load(out_npz)
            names = [str(n) for n in data["names"].tolist()]
            raw_bs = remap_arkit_columns(data["blendshapes"], names)
            src_fps = float(data["fps"]) if "fps" in data else 60.0
            bs_60 = smooth_targets_savgol(
                resample_sequence_to_fps(raw_bs, src_fps, self.target_fps),
                window_length=5,
                polyorder=2,
                clip_range=(0.0, 1.0),
            )
            gaze_60 = (
                resample_sequence_to_fps(data["gaze_deg"], src_fps, self.target_fps)
                if "gaze_deg" in data
                else np.zeros((bs_60.shape[0], 2), dtype=np.float32)
            )
            return {"blendshapes": bs_60, "gaze_offset": gaze_60, "blink_micro": bs_60[:, [8, 9]].copy()}

        runner = self._sdk_module.InferenceRunner(model_name=self.model_name, use_blendshape_solver=True)
        out = runner.run_file(str(wav_path), sample_rate=sample_rate)
        raw_bs = remap_arkit_columns(np.asarray(out["weights"]), list(out["names"]))
        src_fps = float(out.get("fps", 60.0))
        bs_60 = smooth_targets_savgol(
            resample_sequence_to_fps(raw_bs, src_fps, self.target_fps),
            window_length=5,
            polyorder=2,
            clip_range=(0.0, 1.0),
        )
        gaze_60 = np.zeros((bs_60.shape[0], 2), dtype=np.float32)
        if "eyeball_deg" in out:
            gaze_60 = resample_sequence_to_fps(np.asarray(out["eyeball_deg"]), src_fps, self.target_fps)
        return {
            "blendshapes": bs_60,
            "gaze_offset": gaze_60.astype(np.float32),
            "blink_micro": bs_60[:, [8, 9]].copy(),
        }
