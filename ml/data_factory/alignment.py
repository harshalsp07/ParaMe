"""60 FPS target resampling, Savitzky-Golay / cubic-spline smoothing & quality filtering."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import numpy as np
from scipy.interpolate import CubicSpline
from scipy.signal import savgol_filter


def resample_sequence_to_fps(
    values: np.ndarray,
    src_fps: float,
    target_fps: float = 60.0,
    target_frames: int | None = None,
    *,
    method: str = "cubic",
) -> np.ndarray:
    """Resample [T_src, D] sequence cleanly to target_fps using cubic spline or linear interp."""
    arr = np.asarray(values, dtype=np.float64)
    squeeze = arr.ndim == 1
    if squeeze:
        arr = arr[:, None]
    t_src, d = arr.shape
    if t_src == 0:
        raise ValueError("Cannot resample empty sequence")
    duration_s = max(1e-6, (t_src - 1) / max(src_fps, 1e-6)) if t_src > 1 else 1.0 / max(src_fps, 1e-6)
    t_dst = target_frames if target_frames is not None else max(1, int(round((t_src / src_fps) * target_fps)))

    if t_src == 1:
        out = np.repeat(arr, t_dst, axis=0)
        return out[:, 0].astype(np.float32) if squeeze else out.astype(np.float32)

    x_src = np.linspace(0.0, duration_s, t_src)
    x_dst = np.linspace(0.0, duration_s, t_dst)

    # Interpolate over NaN gaps per column before spline fitting.
    cleaned = arr.copy()
    for c in range(d):
        col = cleaned[:, c]
        valid = np.isfinite(col)
        if not np.any(valid):
            cleaned[:, c] = 0.0
        elif not np.all(valid):
            cleaned[:, c] = np.interp(x_src, x_src[valid], col[valid])

    if method == "cubic" and t_src >= 4:
        cs = CubicSpline(x_src, cleaned, axis=0, bc_type="natural")
        out = cs(x_dst)
    else:
        out = np.stack([np.interp(x_dst, x_src, cleaned[:, c]) for c in range(d)], axis=1)

    return out[:, 0].astype(np.float32) if squeeze else out.astype(np.float32)


def smooth_targets_savgol(
    values: np.ndarray,
    *,
    window_length: int = 5,
    polyorder: int = 2,
    clip_range: tuple[float, float] | None = None,
) -> np.ndarray:
    """Apply gentle Savitzky-Golay smoothing to remove tracker jitter without blunting plosives."""
    arr = np.asarray(values, dtype=np.float32)
    t = arr.shape[0]
    wl = int(window_length)
    if wl % 2 == 0:
        wl += 1
    if t < wl or wl <= polyorder:
        out = arr.copy()
    else:
        out = savgol_filter(arr, window_length=wl, polyorder=polyorder, axis=0).astype(np.float32)
    if clip_range is not None:
        out = np.clip(out, clip_range[0], clip_range[1])
    return out


def compute_audio_rms_db(audio_16k: np.ndarray) -> float:
    rms = float(np.sqrt(np.mean(np.square(audio_16k.astype(np.float64))) + 1e-12))
    return float(20.0 * np.log10(max(rms, 1e-6)))


def compute_silence_ratio(audio_16k: np.ndarray, frame_len: int = 320, threshold_db: float = -45.0) -> float:
    n = audio_16k.size
    if n < frame_len:
        return 1.0 if compute_audio_rms_db(audio_16k) < threshold_db else 0.0
    n_frames = n // frame_len
    frames = audio_16k[: n_frames * frame_len].reshape(n_frames, frame_len)
    rms = np.sqrt(np.mean(frames.astype(np.float64) ** 2, axis=1) + 1e-12)
    db = 20.0 * np.log10(np.maximum(rms, 1e-6))
    return float(np.mean(db < threshold_db))


@dataclass
class QualityFilterConfig:
    min_clip_seconds: float = 0.8
    max_clip_seconds: float = 15.0
    min_rms_db: float = -48.0
    max_silence_ratio: float = 0.65
    max_abs_head_yaw_deg: float = 55.0
    max_abs_head_pitch_deg: float = 45.0
    max_abs_head_roll_deg: float = 35.0
    max_tracking_nan_ratio: float = 0.05


@dataclass
class RejectionTracker:
    accepted: int = 0
    rejected_by_reason: dict[str, int] = field(default_factory=dict)

    def record_accept(self) -> None:
        self.accepted += 1

    def record_reject(self, reason: str) -> None:
        self.rejected_by_reason[reason] = self.rejected_by_reason.get(reason, 0) + 1

    def summary(self) -> dict[str, Any]:
        total = self.accepted + sum(self.rejected_by_reason.values())
        return {
            "total": total,
            "accepted": self.accepted,
            "rejected": total - self.accepted,
            "reasons": dict(sorted(self.rejected_by_reason.items())),
        }


def check_clip_quality(
    audio_16k: np.ndarray,
    blendshapes: np.ndarray,
    neck_pose_rad: np.ndarray,
    *,
    sample_rate: int = 16000,
    mode: int = 0,
    cfg: QualityFilterConfig | None = None,
) -> tuple[bool, str]:
    """Return (passed, reason) for a candidate clip."""
    q = cfg or QualityFilterConfig()
    if audio_16k.size == 0 or not np.all(np.isfinite(audio_16k)):
        return False, "corrupt_audio"

    dur_s = audio_16k.size / float(sample_rate)
    if dur_s < q.min_clip_seconds:
        return False, "too_short"
    if dur_s > q.max_clip_seconds:
        return False, "too_long"

    # For listening clips (m=1), silence is valuable (pauses/nods), so relax silence checks.
    if mode == 0:
        if compute_audio_rms_db(audio_16k) < q.min_rms_db:
            return False, "too_quiet"
        if compute_silence_ratio(audio_16k) > q.max_silence_ratio:
            return False, "excessive_silence"

    nan_ratio = float(np.mean(~np.isfinite(blendshapes)))
    if nan_ratio > q.max_tracking_nan_ratio:
        return False, "tracking_nan_ratio"

    if neck_pose_rad.size > 0 and np.all(np.isfinite(neck_pose_rad)):
        deg = np.rad2deg(np.abs(neck_pose_rad))
        if (
            np.percentile(deg[:, 0], 98) > q.max_abs_head_yaw_deg
            or np.percentile(deg[:, 1], 98) > q.max_abs_head_pitch_deg
            or np.percentile(deg[:, 2], 98) > q.max_abs_head_roll_deg
        ):
            return False, "extreme_head_pose"

    return True, "ok"
