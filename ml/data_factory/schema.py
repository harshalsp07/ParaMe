"""Standardized Parquet/NPZ shard writer & reader for 16 kHz audio + 60 FPS targets."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq

from ml.data_factory.contracts import load_rig_schema

ARKIT_DIM = 52
NECK_DIM = 3
GAZE_DIM = 2
BLINK_DIM = 2
EMOTION_DIM = 6
SAMPLE_RATE = 16000
TARGET_FPS = 60


@dataclass
class DyadicSample:
    sample_id: str
    corpus: str
    audio_16k: np.ndarray        # float32 [N_samples]
    blendshapes: np.ndarray      # float32 [T, 52] in [0, 1]
    neck_pose: np.ndarray        # float32 [T, 3] radians (yaw, pitch, roll) YXZ
    gaze_offset: np.ndarray      # float32 [T, 2] degrees (yawDeg, pitchDeg)
    blink_micro: np.ndarray      # float32 [T, 2] in [0, 1]
    emotion: np.ndarray          # float32 [6] normalized distribution
    mode: int                    # 0 = speaking, 1 = listening
    valid_mask: np.ndarray       # float32 [T] (1.0 valid, 0.0 masked)
    vad_label: np.ndarray | None = None          # float32 [T] optional for companion EoT
    eot_label: np.ndarray | None = None          # float32 [T] optional
    backchannel_label: np.ndarray | None = None  # float32 [T] optional
    meta: dict[str, Any] | None = None

    def validate(self) -> None:
        if self.audio_16k.ndim != 1 or self.audio_16k.size == 0:
            raise ValueError(f"{self.sample_id}: audio_16k must be non-empty 1-D array")
        t = self.blendshapes.shape[0]
        if t == 0:
            raise ValueError(f"{self.sample_id}: empty target sequence")
        if self.blendshapes.shape != (t, ARKIT_DIM):
            raise ValueError(f"{self.sample_id}: blendshapes shape {self.blendshapes.shape} != ({t}, {ARKIT_DIM})")
        if self.neck_pose.shape != (t, NECK_DIM):
            raise ValueError(f"{self.sample_id}: neck_pose shape {self.neck_pose.shape} != ({t}, {NECK_DIM})")
        if self.gaze_offset.shape != (t, GAZE_DIM):
            raise ValueError(f"{self.sample_id}: gaze_offset shape {self.gaze_offset.shape} != ({t}, {GAZE_DIM})")
        if self.blink_micro.shape != (t, BLINK_DIM):
            raise ValueError(f"{self.sample_id}: blink_micro shape {self.blink_micro.shape} != ({t}, {BLINK_DIM})")
        if self.emotion.shape != (EMOTION_DIM,):
            raise ValueError(f"{self.sample_id}: emotion shape {self.emotion.shape} != ({EMOTION_DIM},)")
        if self.mode not in (0, 1):
            raise ValueError(f"{self.sample_id}: mode must be 0 or 1, got {self.mode}")
        if self.valid_mask.shape != (t,):
            raise ValueError(f"{self.sample_id}: valid_mask shape {self.valid_mask.shape} != ({t},)")
        for name, arr in (
            ("audio_16k", self.audio_16k),
            ("blendshapes", self.blendshapes),
            ("neck_pose", self.neck_pose),
            ("gaze_offset", self.gaze_offset),
            ("blink_micro", self.blink_micro),
            ("emotion", self.emotion),
            ("valid_mask", self.valid_mask),
        ):
            if not np.all(np.isfinite(arr)):
                raise ValueError(f"{self.sample_id}: non-finite values in {name}")


def _to_f32_bytes(arr: np.ndarray) -> bytes:
    return np.ascontiguousarray(arr, dtype=np.float32).tobytes()


def write_parquet_shard(samples: list[DyadicSample], out_path: Path | str) -> Path:
    """Atomically write validated samples to a ZSTD-compressed Parquet shard."""
    if not samples:
        raise ValueError("Cannot write an empty shard")

    schema_info = load_rig_schema()
    rows: dict[str, list[Any]] = {
        "sample_id": [],
        "corpus": [],
        "num_samples": [],
        "num_frames": [],
        "mode": [],
        "audio_f32": [],
        "blendshapes_f32": [],
        "neck_pose_f32": [],
        "gaze_offset_f32": [],
        "blink_micro_f32": [],
        "emotion_f32": [],
        "valid_mask_f32": [],
        "vad_f32": [],
        "eot_f32": [],
        "backchannel_f32": [],
        "meta_json": [],
    }

    for s in samples:
        s.validate()
        t = s.blendshapes.shape[0]
        rows["sample_id"].append(s.sample_id)
        rows["corpus"].append(s.corpus)
        rows["num_samples"].append(int(s.audio_16k.shape[0]))
        rows["num_frames"].append(int(t))
        rows["mode"].append(int(s.mode))
        rows["audio_f32"].append(_to_f32_bytes(s.audio_16k))
        rows["blendshapes_f32"].append(_to_f32_bytes(np.clip(s.blendshapes, 0.0, 1.0)))
        rows["neck_pose_f32"].append(_to_f32_bytes(s.neck_pose))
        rows["gaze_offset_f32"].append(_to_f32_bytes(s.gaze_offset))
        rows["blink_micro_f32"].append(_to_f32_bytes(np.clip(s.blink_micro, 0.0, 1.0)))
        rows["emotion_f32"].append(_to_f32_bytes(s.emotion))
        rows["valid_mask_f32"].append(_to_f32_bytes(s.valid_mask))
        rows["vad_f32"].append(_to_f32_bytes(s.vad_label) if s.vad_label is not None else b"")
        rows["eot_f32"].append(_to_f32_bytes(s.eot_label) if s.eot_label is not None else b"")
        rows["backchannel_f32"].append(
            _to_f32_bytes(s.backchannel_label) if s.backchannel_label is not None else b""
        )
        rows["meta_json"].append(
            json.dumps(
                {**(s.meta or {}), "schema_version": schema_info["schema_version"], "fps": TARGET_FPS},
                sort_keys=True,
            )
        )

    table = pa.table(rows)
    target = Path(out_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix(target.suffix + f".tmp.{os.getpid()}")
    pq.write_table(table, tmp, compression="zstd")
    os.replace(tmp, target)
    return target


def read_parquet_shard(path: Path | str) -> list[DyadicSample]:
    table = pq.read_table(Path(path))
    cols = table.to_pydict()
    n = len(cols["sample_id"])
    samples: list[DyadicSample] = []
    for i in range(n):
        t = int(cols["num_frames"][i])
        ns = int(cols["num_samples"][i])
        vad_raw = cols["vad_f32"][i]
        eot_raw = cols["eot_f32"][i]
        bc_raw = cols["backchannel_f32"][i]
        samples.append(
            DyadicSample(
                sample_id=cols["sample_id"][i],
                corpus=cols["corpus"][i],
                audio_16k=np.frombuffer(cols["audio_f32"][i], dtype=np.float32).copy()[:ns],
                blendshapes=np.frombuffer(cols["blendshapes_f32"][i], dtype=np.float32).copy().reshape(t, ARKIT_DIM),
                neck_pose=np.frombuffer(cols["neck_pose_f32"][i], dtype=np.float32).copy().reshape(t, NECK_DIM),
                gaze_offset=np.frombuffer(cols["gaze_offset_f32"][i], dtype=np.float32).copy().reshape(t, GAZE_DIM),
                blink_micro=np.frombuffer(cols["blink_micro_f32"][i], dtype=np.float32).copy().reshape(t, BLINK_DIM),
                emotion=np.frombuffer(cols["emotion_f32"][i], dtype=np.float32).copy().reshape(EMOTION_DIM),
                mode=int(cols["mode"][i]),
                valid_mask=np.frombuffer(cols["valid_mask_f32"][i], dtype=np.float32).copy().reshape(t),
                vad_label=np.frombuffer(vad_raw, dtype=np.float32).copy().reshape(t) if vad_raw else None,
                eot_label=np.frombuffer(eot_raw, dtype=np.float32).copy().reshape(t) if eot_raw else None,
                backchannel_label=np.frombuffer(bc_raw, dtype=np.float32).copy().reshape(t) if bc_raw else None,
                meta=json.loads(cols["meta_json"][i]) if cols["meta_json"][i] else None,
            )
        )
    return samples


def write_npz_shard(samples: list[DyadicSample], out_path: Path | str) -> Path:
    """Alternative compact NPZ shard writer for single-clip debugging/smoke tests."""
    if not samples:
        raise ValueError("Cannot write an empty NPZ shard")
    s = samples[0]
    s.validate()
    target = Path(out_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix(".tmp.npz")
    np.savez_compressed(
        tmp,
        audio_16k=np.ascontiguousarray(s.audio_16k, dtype=np.float32),
        blendshapes=np.ascontiguousarray(s.blendshapes, dtype=np.float32),
        neck_pose=np.ascontiguousarray(s.neck_pose, dtype=np.float32),
        gaze_offset=np.ascontiguousarray(s.gaze_offset, dtype=np.float32),
        blink_micro=np.ascontiguousarray(s.blink_micro, dtype=np.float32),
        emotion=np.ascontiguousarray(s.emotion, dtype=np.float32),
        mode=np.array([s.mode], dtype=np.int64),
        valid_mask=np.ascontiguousarray(s.valid_mask, dtype=np.float32),
    )
    os.replace(tmp, target)
    return target
