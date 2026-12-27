"""MediaPipe Face Landmarker video extractor for head pose (YXZ rad), gaze (deg), and listening cues."""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any

import numpy as np

from ml.data_factory.alignment import resample_sequence_to_fps, smooth_targets_savgol
from ml.data_factory.a2f_teacher import remap_arkit_columns


def matrix4x4_to_yxz_rad(mat: np.ndarray) -> tuple[float, float, float]:
    """Extract intrinsic YXZ Euler (yaw, pitch, roll) radians from a column-major 4x4 MediaPipe matrix.

    Matches `twin-core/src/animator/springs.rs::euler_to_quat` and `RIG_CONTRACT.md`:
    R = R_y(yaw) * R_x(pitch) * R_z(roll).
    """
    m = np.asarray(mat, dtype=np.float64).reshape(4, 4, order="F")
    r00, r02 = m[0, 0], m[0, 2]
    r10, r11, r12 = m[1, 0], m[1, 1], m[1, 2]
    r20, r22 = m[2, 0], m[2, 2]

    sin_pitch = max(-1.0, min(1.0, -r12))
    pitch = math.asin(sin_pitch)
    cos_pitch = math.cos(pitch)
    if abs(cos_pitch) > 1e-4:
        yaw = math.atan2(r02, r22)
        roll = math.atan2(r10, r11)
    else:
        yaw = math.atan2(-r20, r00)
        roll = 0.0
    return float(yaw), float(pitch), float(roll)


def estimate_gaze_deg_from_blendshapes(bs_52: np.ndarray) -> np.ndarray:
    """Convert canonical ARKit eyeLook* channels into [yawDeg, pitchDeg] gaze offsets."""
    # Canonical indices from rig_schema.json:
    # 10/11 DownL/R, 12/13 InL/R, 14/15 OutL/R, 16/17 UpL/R
    # +yaw looks viewer-right (avatar left looks In, right looks Out).
    yaw_l = bs_52[:, 12] - bs_52[:, 14]
    yaw_r = bs_52[:, 15] - bs_52[:, 13]
    pitch_l = bs_52[:, 16] - bs_52[:, 10]
    pitch_r = bs_52[:, 17] - bs_52[:, 11]
    yaw_deg = 0.5 * (yaw_l + yaw_r) * 25.78
    pitch_deg = 0.5 * (pitch_l + pitch_r) * 20.05
    return np.stack([yaw_deg, pitch_deg], axis=-1).astype(np.float32)


class MediaPipePoseTeacher:
    """Extracts 60 FPS head pose deltas, gaze, blink micro-timing, and listener expressions."""

    def __init__(
        self,
        model_asset_path: str | Path = "face_landmarker.task",
        *,
        target_fps: int = 60,
        savgol_window: int = 5,
        savgol_polyorder: int = 2,
    ) -> None:
        self.model_asset_path = Path(model_asset_path)
        self.target_fps = target_fps
        self.savgol_window = savgol_window
        self.savgol_polyorder = savgol_polyorder

    def extract_video(self, video_path: Path | str) -> dict[str, np.ndarray]:
        import cv2
        import mediapipe as mp  # type: ignore[import-not-found]
        from mediapipe.tasks import python as mp_python  # type: ignore[import-not-found]
        from mediapipe.tasks.python import vision  # type: ignore[import-not-found]

        if not self.model_asset_path.exists():
            raise FileNotFoundError(
                f"MediaPipe model asset missing at {self.model_asset_path}. "
                "Download face_landmarker.task (Apache-2.0) in Colab setup."
            )

        cap = cv2.VideoCapture(str(video_path))
        if not cap.isOpened():
            raise RuntimeError(f"Failed to open video: {video_path}")

        src_fps = float(cap.get(cv2.CAP_PROP_FPS) or 30.0)
        opts = vision.FaceLandmarkerOptions(
            base_options=mp_python.BaseOptions(model_asset_path=str(self.model_asset_path)),
            running_mode=vision.RunningMode.VIDEO,
            num_faces=1,
            output_face_blendshapes=True,
            output_facial_transformation_matrixes=True,
        )

        pose_rows: list[list[float]] = []
        bs_rows: list[list[float]] = []
        bs_names: list[str] | None = None
        frame_idx = 0

        try:
            with vision.FaceLandmarker.create_from_options(opts) as landmarker:
                while True:
                    ok, frame_bgr = cap.read()
                    if not ok:
                        break
                    frame_rgb = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2RGB)
                    mp_img = mp.Image(image_format=mp.ImageFormat.SRGB, data=frame_rgb)
                    ts_ms = int(round((frame_idx / max(src_fps, 1e-6)) * 1000.0))
                    res: Any = landmarker.detect_for_video(mp_img, ts_ms)
                    frame_idx += 1

                    if res.facial_transformation_matrixes:
                        y, p, r = matrix4x4_to_yxz_rad(res.facial_transformation_matrixes[0])
                        pose_rows.append([y, p, r])
                    else:
                        pose_rows.append([np.nan, np.nan, np.nan])

                    if res.face_blendshapes:
                        cats = res.face_blendshapes[0]
                        if bs_names is None:
                            bs_names = [c.category_name for c in cats]
                        bs_rows.append([float(c.score) for c in cats])
                    else:
                        bs_rows.append([np.nan] * (len(bs_names) if bs_names else 52))
        finally:
            cap.release()

        if not pose_rows:
            raise RuntimeError(f"Zero video frames read from {video_path}")

        pose_arr = np.asarray(pose_rows, dtype=np.float32)
        pose_60 = resample_sequence_to_fps(pose_arr, src_fps, self.target_fps)
        # Convert absolute head pose into zero-centered deltas relative to clip median pose.
        median_pose = np.nanmedian(pose_60, axis=0, keepdims=True)
        pose_delta = np.nan_to_num(pose_60 - median_pose, nan=0.0)
        pose_delta = smooth_targets_savgol(
            pose_delta,
            window_length=self.savgol_window,
            polyorder=self.savgol_polyorder,
            clip_range=(-0.55, 0.55),
        )
        pose_delta[:, 1] = np.clip(pose_delta[:, 1], -0.45, 0.45)
        pose_delta[:, 2] = np.clip(pose_delta[:, 2], -0.35, 0.35)

        if bs_names:
            bs_canonical = remap_arkit_columns(np.asarray(bs_rows, dtype=np.float32), bs_names)
        else:
            bs_canonical = np.zeros((len(pose_rows), 52), dtype=np.float32)

        bs_60 = smooth_targets_savgol(
            resample_sequence_to_fps(bs_canonical, src_fps, self.target_fps),
            window_length=self.savgol_window,
            polyorder=self.savgol_polyorder,
            clip_range=(0.0, 1.0),
        )
        gaze_60 = estimate_gaze_deg_from_blendshapes(bs_60)
        blink_60 = bs_60[:, [8, 9]].copy()

        return {
            "blendshapes": bs_60,
            "neck_pose": pose_delta.astype(np.float32),
            "gaze_offset": gaze_60.astype(np.float32),
            "blink_micro": blink_60.astype(np.float32),
        }
