"""PyTorch Dataset reading verified Parquet shards with causal lookahead & deterministic val splits."""

from __future__ import annotations

import hashlib
from pathlib import Path

import numpy as np
import torch
from torch.utils.data import Dataset

from ml.data_factory.schema import DyadicSample, read_parquet_shard
from ml.models.frontend import CausalLogMelExtractor
from ml.training.augment import AcousticShieldAugmenter


def is_val_sample(sample_id: str, val_fraction: float = 0.10) -> bool:
    """Deterministic clip-level split keyed by SHA-1(sample_id)."""
    if val_fraction <= 0.0:
        return False
    digest = hashlib.sha1(sample_id.encode("utf-8")).digest()
    bucket = int.from_bytes(digest[:4], "big") / float(1 << 32)
    return bucket < val_fraction


def split_samples_train_val(
    shard_paths: list[Path | str],
    val_fraction: float = 0.10,
) -> tuple[list[DyadicSample], list[DyadicSample]]:
    """Load verified shards and partition into train/val, guaranteeing non-empty splits when possible."""
    all_samples: list[DyadicSample] = []
    for p in shard_paths:
        all_samples.extend(read_parquet_shard(p))
    if not all_samples:
        raise ValueError("No samples found in provided Parquet shards")
    if len(all_samples) < 4 or val_fraction <= 0.0:
        return all_samples, all_samples

    train: list[DyadicSample] = []
    val: list[DyadicSample] = []
    for s in all_samples:
        if is_val_sample(s.sample_id, val_fraction=val_fraction):
            val.append(s)
        else:
            train.append(s)

    if not val:
        # Ensure at least one val clip (prefer keeping both modes represented if possible)
        val.append(train.pop())
    if not train:
        train = list(all_samples)
    return train, val


class DyadicShardDataset(Dataset):
    """Loads Parquet shards into clips and slices causal lookahead windows."""

    def __init__(
        self,
        shard_paths: list[Path | str],
        *,
        seq_len_frames: int = 240,
        lookahead_frames: int = 4,
        augmenter: AcousticShieldAugmenter | None = None,
        seed: int = 42,
        samples_override: list[DyadicSample] | None = None,
        eval_mode: bool = False,
    ) -> None:
        self.seq_len_frames = seq_len_frames
        self.lookahead_frames = lookahead_frames
        self.augmenter = None if eval_mode else augmenter
        self.eval_mode = eval_mode
        self.mel_extractor = CausalLogMelExtractor()
        self.rng = np.random.default_rng(seed)

        if samples_override is not None:
            self.samples = list(samples_override)
        else:
            self.samples = []
            for p in shard_paths:
                self.samples.extend(read_parquet_shard(p))
        if not self.samples:
            raise ValueError("DyadicShardDataset initialized with zero samples")

    def __len__(self) -> int:
        return len(self.samples)

    def _align_audio_to_mel(self, audio_16k: np.ndarray, total_frames: int) -> np.ndarray:
        """Apply optional acoustic-shield degradation and extract causal log-Mel shifted by lookahead."""
        mel_frames = total_frames + self.lookahead_frames
        wav = self.augmenter(audio_16k, self.rng) if self.augmenter is not None else audio_16k
        mel_full = self.mel_extractor.extract(wav, target_frames=mel_frames)
        return mel_full[self.lookahead_frames : self.lookahead_frames + total_frames]

    def __getitem__(self, idx: int) -> dict[str, torch.Tensor]:
        s = self.samples[idx]
        t_full = s.blendshapes.shape[0]
        mel_full = self._align_audio_to_mel(s.audio_16k, t_full)

        seq = self.seq_len_frames
        if t_full >= seq:
            if self.eval_mode:
                start = max(0, (t_full - seq) // 2)
            else:
                start = int(self.rng.integers(0, t_full - seq + 1)) if t_full > seq else 0
            end = start + seq
            mel = mel_full[start:end]
            bs = s.blendshapes[start:end]
            neck = s.neck_pose[start:end]
            gaze = s.gaze_offset[start:end]
            blink = s.blink_micro[start:end]
            mask = s.valid_mask[start:end]
            vad = s.vad_label[start:end] if s.vad_label is not None else np.zeros(seq, dtype=np.float32)
            eot = s.eot_label[start:end] if s.eot_label is not None else np.zeros(seq, dtype=np.float32)
            bc = s.backchannel_label[start:end] if s.backchannel_label is not None else np.zeros(seq, dtype=np.float32)
        else:
            pad = seq - t_full
            mel = np.pad(mel_full, ((0, pad), (0, 0)))
            bs = np.pad(s.blendshapes, ((0, pad), (0, 0)))
            neck = np.pad(s.neck_pose, ((0, pad), (0, 0)))
            gaze = np.pad(s.gaze_offset, ((0, pad), (0, 0)))
            blink = np.pad(s.blink_micro, ((0, pad), (0, 0)))
            mask = np.pad(s.valid_mask, (0, pad))
            vad = np.pad(s.vad_label, (0, pad)) if s.vad_label is not None else np.zeros(seq, dtype=np.float32)
            eot = np.pad(s.eot_label, (0, pad)) if s.eot_label is not None else np.zeros(seq, dtype=np.float32)
            bc = np.pad(s.backchannel_label, (0, pad)) if s.backchannel_label is not None else np.zeros(seq, dtype=np.float32)

        return {
            "mel": torch.from_numpy(np.ascontiguousarray(mel, dtype=np.float32)),
            "blendshapes": torch.from_numpy(np.ascontiguousarray(bs, dtype=np.float32)),
            "neck_pose": torch.from_numpy(np.ascontiguousarray(neck, dtype=np.float32)),
            "gaze_offset": torch.from_numpy(np.ascontiguousarray(gaze, dtype=np.float32)),
            "blink_micro": torch.from_numpy(np.ascontiguousarray(blink, dtype=np.float32)),
            "emotion": torch.from_numpy(np.ascontiguousarray(s.emotion, dtype=np.float32)),
            "mode": torch.tensor([float(s.mode)], dtype=torch.float32),
            "valid_mask": torch.from_numpy(np.ascontiguousarray(mask, dtype=np.float32)),
            "vad": torch.from_numpy(np.ascontiguousarray(vad, dtype=np.float32)),
            "eot": torch.from_numpy(np.ascontiguousarray(eot, dtype=np.float32)),
            "backchannel": torch.from_numpy(np.ascontiguousarray(bc, dtype=np.float32)),
        }
