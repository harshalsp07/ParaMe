"""Exact causal 80-bin log-Mel spectrogram frontend matching TS AudioWorklet bit-for-bit.

Single source of truth constants: ml/configs/mel_frontend.json.
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass
from pathlib import Path

import numpy as np

MEL_CONFIG_PATH = Path(__file__).resolve().parents[1] / "configs" / "mel_frontend.json"


@dataclass(frozen=True)
class MelFrontendConfig:
    sample_rate: int = 16000
    fps: int = 60
    hop_cycle: tuple[int, ...] = (267, 267, 266)
    n_fft: int = 512
    win_length: int = 400
    n_mels: int = 80
    f_min: float = 20.0
    f_max: float = 7600.0
    power: float = 2.0
    log_eps: float = 1e-6
    log_clip_min: float = -13.815510557964274
    cmvn_mean: float = -6.0
    cmvn_std: float = 3.0

    @classmethod
    def from_json(cls, path: Path | str = MEL_CONFIG_PATH) -> "MelFrontendConfig":
        raw = json.loads(Path(path).read_text(encoding="utf-8"))
        return cls(
            sample_rate=int(raw["sample_rate"]),
            fps=int(raw["fps"]),
            hop_cycle=tuple(int(x) for x in raw["hop_cycle"]),
            n_fft=int(raw["n_fft"]),
            win_length=int(raw["win_length"]),
            n_mels=int(raw["n_mels"]),
            f_min=float(raw["f_min"]),
            f_max=float(raw["f_max"]),
            power=float(raw["power"]),
            log_eps=float(raw["log_eps"]),
            log_clip_min=float(raw["log_clip_min"]),
            cmvn_mean=float(raw["cmvn_mean"]),
            cmvn_std=float(raw["cmvn_std"]),
        )


def hz_to_mel_htk(hz: float | np.ndarray) -> float | np.ndarray:
    return 2595.0 * np.log10(1.0 + np.asarray(hz, dtype=np.float64) / 700.0)


def mel_to_hz_htk(mel: float | np.ndarray) -> float | np.ndarray:
    return 700.0 * (np.power(10.0, np.asarray(mel, dtype=np.float64) / 2595.0) - 1.0)


def build_periodic_hann_window(win_length: int) -> np.ndarray:
    """Periodic Hann window: w[n] = 0.5 - 0.5 * cos(2*pi*n / win_length)."""
    n = np.arange(win_length, dtype=np.float64)
    return (0.5 - 0.5 * np.cos(2.0 * math.pi * n / float(win_length))).astype(np.float32)


def build_htk_slaney_mel_filterbank(cfg: MelFrontendConfig) -> np.ndarray:
    """Build [n_mels, n_fft // 2 + 1] HTK-scale, Slaney-area-normalized Mel filterbank."""
    n_freqs = cfg.n_fft // 2 + 1
    fft_freqs = np.arange(n_freqs, dtype=np.float64) * (float(cfg.sample_rate) / float(cfg.n_fft))
    mel_min = float(hz_to_mel_htk(cfg.f_min))
    mel_max = float(hz_to_mel_htk(cfg.f_max))
    mel_points = np.linspace(mel_min, mel_max, cfg.n_mels + 2, dtype=np.float64)
    hz_points = np.asarray(mel_to_hz_htk(mel_points), dtype=np.float64)

    fb = np.zeros((cfg.n_mels, n_freqs), dtype=np.float64)
    for m in range(cfg.n_mels):
        f_left = hz_points[m]
        f_center = hz_points[m + 1]
        f_right = hz_points[m + 2]
        lower_slope = (fft_freqs - f_left) / max(f_center - f_left, 1e-12)
        upper_slope = (f_right - fft_freqs) / max(f_right - f_center, 1e-12)
        tri = np.maximum(0.0, np.minimum(lower_slope, upper_slope))
        enorm = 2.0 / max(f_right - f_left, 1e-12)
        fb[m] = tri * enorm
    return fb.astype(np.float32)


class CausalLogMelExtractor:
    """Exact causal 80-bin log-Mel extractor at drift-free 60.000 FPS (hop cycle [267, 267, 266])."""

    def __init__(self, cfg: MelFrontendConfig | None = None) -> None:
        self.cfg = cfg or MelFrontendConfig.from_json()
        self.window = build_periodic_hann_window(self.cfg.win_length)
        self.mel_fb = build_htk_slaney_mel_filterbank(self.cfg)

    def frame_end_indices(self, num_samples: int) -> list[int]:
        """Return causal exclusive sample end indices for every frame fitting in num_samples."""
        ends: list[int] = []
        cursor = 0
        idx = 0
        cycle = self.cfg.hop_cycle
        while True:
            cursor += cycle[idx % len(cycle)]
            if cursor > num_samples:
                break
            ends.append(cursor)
            idx += 1
        return ends

    def extract(self, audio_16k: np.ndarray, *, target_frames: int | None = None) -> np.ndarray:
        """Convert mono float32 audio [N] into causal normalized log-Mel [T, n_mels]."""
        wav = np.asarray(audio_16k, dtype=np.float32).reshape(-1)
        cfg = self.cfg
        if target_frames is not None:
            ends: list[int] = []
            cursor = 0
            for i in range(target_frames):
                cursor += cfg.hop_cycle[i % len(cfg.hop_cycle)]
                ends.append(cursor)
        else:
            ends = self.frame_end_indices(wav.shape[0])

        t = len(ends)
        if t == 0:
            return np.zeros((0, cfg.n_mels), dtype=np.float32)

        fft_buf = np.zeros((t, cfg.n_fft), dtype=np.float32)
        for i, end_idx in enumerate(ends):
            start_idx = end_idx - cfg.win_length
            # Extract strictly causal window [start_idx, end_idx), zero-padded outside [0, len(wav)).
            src_start = max(0, start_idx)
            src_end = min(wav.shape[0], end_idx)
            if src_end > src_start:
                dst_start = src_start - start_idx
                dst_end = dst_start + (src_end - src_start)
                fft_buf[i, dst_start:dst_end] = wav[src_start:src_end]
            fft_buf[i, : cfg.win_length] *= self.window

        spec = np.fft.rfft(fft_buf, n=cfg.n_fft, axis=-1)
        power = (spec.real.astype(np.float32) ** 2 + spec.imag.astype(np.float32) ** 2)
        if cfg.power != 2.0:
            power = np.power(np.maximum(power, 0.0), cfg.power * 0.5).astype(np.float32)

        mel_energy = power @ self.mel_fb.T
        log_mel = np.log(np.maximum(mel_energy, cfg.log_eps))
        log_mel = np.maximum(log_mel, cfg.log_clip_min)
        norm_mel = (log_mel - cfg.cmvn_mean) / cfg.cmvn_std
        return np.ascontiguousarray(norm_mel, dtype=np.float32)


def export_mel_parity_fixture(
    out_json_path: Path | str,
    *,
    duration_s: float = 0.25,
    seed: int = 123,
) -> dict:
    """Write a small deterministic waveform + expected log-Mel fixture for Python<->JS parity tests."""
    cfg = MelFrontendConfig.from_json()
    extractor = CausalLogMelExtractor(cfg)
    n_samples = int(round(duration_s * cfg.sample_rate))
    t = np.arange(n_samples, dtype=np.float64) / float(cfg.sample_rate)
    rng = np.random.default_rng(seed)
    wav = (
        0.35 * np.sin(2.0 * np.pi * 220.0 * t)
        + 0.20 * np.sin(2.0 * np.pi * 660.0 * t + 0.4)
        + 0.12 * np.sin(2.0 * np.pi * 1750.0 * t)
        + 0.05 * rng.normal(0.0, 1.0, size=n_samples)
    ).astype(np.float32)
    mel = extractor.extract(wav)
    payload = {
        "config": json.loads(MEL_CONFIG_PATH.read_text(encoding="utf-8")),
        "audio_16k": [round(float(x), 7) for x in wav.tolist()],
        "expected_mel": [[round(float(v), 7) for v in row] for row in mel.tolist()],
        "shape": list(mel.shape),
    }
    target = Path(out_json_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(payload), encoding="utf-8")
    return payload
