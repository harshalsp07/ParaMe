"""Acoustic-Shield on-the-fly audio augmentation (noise, RIR reverb, packet loss, EQ/gain, Opus sim).

Always applied strictly to the student input audio while loss is computed against CLEAN teacher labels.
"""

from __future__ import annotations

import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from scipy.signal import butter, fftconvolve, sosfilt


@dataclass
class AcousticShieldConfig:
    enabled: bool = True
    prob: float = 0.85
    sample_rate: int = 16000
    snr_db_range: tuple[float, float] = (5.0, 25.0)
    rir_prob: float = 0.55
    packet_loss_prob: float = 0.40
    packet_loss_rate_range: tuple[float, float] = (0.01, 0.05)
    eq_gain_jitter_prob: float = 0.70
    gain_db_range: tuple[float, float] = (-9.0, 6.0)
    opus_sim_prob: float = 0.65
    opus_bitrate_kbps_range: tuple[int, int] = (12, 32)
    use_ffmpeg_opus: bool = False


def _synthetic_rir(rng: np.random.Generator, sample_rate: int) -> np.ndarray:
    rt60 = float(rng.uniform(0.12, 0.65))
    length = int(min(sample_rate * rt60, sample_rate * 0.5))
    t = np.arange(max(16, length), dtype=np.float32) / float(sample_rate)
    decay = np.exp(-6.91 * t / max(rt60, 0.05))
    rir = rng.normal(0.0, 1.0, size=t.shape).astype(np.float32) * decay
    rir[0] = 1.0
    # Slight early reflection
    refl_idx = int(rng.uniform(0.008, 0.03) * sample_rate)
    if refl_idx < rir.size:
        rir[refl_idx] += float(rng.uniform(0.18, 0.45))
    rir /= float(np.sqrt(np.sum(rir ** 2)) + 1e-8)
    return rir


def _synthetic_ambient_noise(rng: np.random.Generator, n_samples: int, kind: str) -> np.ndarray:
    white = rng.normal(0.0, 1.0, size=n_samples).astype(np.float32)
    if kind == "fan_ac":
        # Low-mid rumble (pink-ish + AC hum)
        sos = butter(2, 420.0 / 8000.0, btype="lowpass", output="sos")
        n = sosfilt(sos, white).astype(np.float32)
        t = np.arange(n_samples, dtype=np.float32) / 16000.0
        hum = 0.08 * np.sin(2.0 * np.pi * float(rng.choice([50.0, 60.0])) * t)
        return n + hum
    if kind == "cafe":
        # Band-limited modulated babble proxy
        sos = butter(2, [220.0 / 8000.0, 3200.0 / 8000.0], btype="bandpass", output="sos")
        n = sosfilt(sos, white).astype(np.float32)
        t = np.arange(n_samples, dtype=np.float32) / 16000.0
        mod = 0.65 + 0.35 * np.sin(2.0 * np.pi * float(rng.uniform(0.5, 2.5)) * t)
        return n * mod
    return white


def _simulate_packet_loss(wav: np.ndarray, rng: np.random.Generator, loss_rate: float, sample_rate: int) -> np.ndarray:
    # 20 ms WebRTC Opus frame = 320 samples
    frame_len = max(1, int(0.020 * sample_rate))
    out = wav.copy()
    n_frames = out.size // frame_len
    for i in range(n_frames):
        if rng.random() < loss_rate:
            s = i * frame_len
            e = s + frame_len
            if i > 0 and rng.random() < 0.6:
                # Simple PLC attenuation repeat
                out[s:e] = out[s - frame_len : s] * 0.45
            else:
                out[s:e] = 0.0
    return out


def _simulate_opus_codec(
    wav: np.ndarray,
    rng: np.random.Generator,
    bitrate_kbps: int,
    sample_rate: int,
    *,
    use_ffmpeg: bool,
) -> np.ndarray:
    if use_ffmpeg and shutil.which("ffmpeg"):
        try:
            import soundfile as sf

            with tempfile.TemporaryDirectory() as td:
                in_wav = Path(td) / "in.wav"
                opus_file = Path(td) / "c.ogg"
                out_wav = Path(td) / "out.wav"
                sf.write(in_wav, wav, sample_rate)
                subprocess.run(
                    ["ffmpeg", "-y", "-loglevel", "error", "-i", str(in_wav), "-c:a", "libopus", "-b:a", f"{bitrate_kbps}k", str(opus_file)],
                    check=True,
                )
                subprocess.run(
                    ["ffmpeg", "-y", "-loglevel", "error", "-i", str(opus_file), "-ar", str(sample_rate), "-ac", "1", str(out_wav)],
                    check=True,
                )
                decoded, _ = sf.read(out_wav, dtype="float32")
                if decoded.size >= wav.size:
                    return decoded[: wav.size].astype(np.float32)
                return np.pad(decoded.astype(np.float32), (0, wav.size - decoded.size))
        except Exception:
            pass

    # Fast in-memory codec degradation approximation: bitrate-dependent bandwidth cap + mild quantization noise.
    cutoff_hz = float(np.interp(bitrate_kbps, [12, 32], [3600.0, 7200.0]))
    nyq = sample_rate * 0.5
    sos = butter(4, min(0.95, cutoff_hz / nyq), btype="lowpass", output="sos")
    bandlimited = sosfilt(sos, wav).astype(np.float32)
    q_step = float(np.interp(bitrate_kbps, [12, 32], [0.008, 0.0015]))
    quantized = np.round(bandlimited / q_step) * q_step
    return quantized.astype(np.float32)


class AcousticShieldAugmenter:
    """Applies randomized WebRTC/room degradations on CPU/numpy before log-Mel extraction."""

    def __init__(self, cfg: AcousticShieldConfig | None = None, external_noise_clips: list[np.ndarray] | None = None) -> None:
        self.cfg = cfg or AcousticShieldConfig()
        self.external_noise_clips = external_noise_clips or []

    def __call__(self, audio_16k: np.ndarray, rng: np.random.Generator) -> np.ndarray:
        wav = np.asarray(audio_16k, dtype=np.float32).copy()
        if not self.cfg.enabled or wav.size == 0 or rng.random() > self.cfg.prob:
            return wav

        sr = self.cfg.sample_rate

        # 1. Room impulse response (reverb)
        if rng.random() < self.cfg.rir_prob:
            rir = _synthetic_rir(rng, sr)
            wet = fftconvolve(wav, rir, mode="full")[: wav.size].astype(np.float32)
            mix = float(rng.uniform(0.25, 0.75))
            wav = (1.0 - mix) * wav + mix * wet

        # 2. Additive cafe/fan/AC/external ambient noise at SNR 5-25 dB
        snr_db = float(rng.uniform(*self.cfg.snr_db_range))
        if self.external_noise_clips and rng.random() < 0.5:
            src = self.external_noise_clips[int(rng.integers(0, len(self.external_noise_clips)))]
            if src.size >= wav.size:
                start = int(rng.integers(0, src.size - wav.size + 1))
                noise = src[start : start + wav.size].astype(np.float32)
            else:
                reps = int(np.ceil(wav.size / max(1, src.size)))
                noise = np.tile(src, reps)[: wav.size].astype(np.float32)
        else:
            kind = str(rng.choice(["fan_ac", "cafe", "white"]))
            noise = _synthetic_ambient_noise(rng, wav.size, kind)

        sig_rms = float(np.sqrt(np.mean(wav ** 2) + 1e-10))
        noise_rms = float(np.sqrt(np.mean(noise ** 2) + 1e-10))
        target_noise_rms = sig_rms / (10.0 ** (snr_db / 20.0))
        wav = wav + noise * (target_noise_rms / noise_rms)

        # 3. Random EQ tilt & gain jitter
        if rng.random() < self.cfg.eq_gain_jitter_prob:
            if rng.random() < 0.5:
                hp_hz = float(rng.uniform(70.0, 260.0))
                sos_hp = butter(2, hp_hz / (sr * 0.5), btype="highpass", output="sos")
                wav = sosfilt(sos_hp, wav).astype(np.float32)
            gain_db = float(rng.uniform(*self.cfg.gain_db_range))
            wav = wav * float(10.0 ** (gain_db / 20.0))

        # 4. Packet loss concealment
        if rng.random() < self.cfg.packet_loss_prob:
            loss_rate = float(rng.uniform(*self.cfg.packet_loss_rate_range))
            wav = _simulate_packet_loss(wav, rng, loss_rate, sr)

        # 5. Opus / WebRTC bitrate compression
        if rng.random() < self.cfg.opus_sim_prob:
            kbps = int(rng.integers(self.cfg.opus_bitrate_kbps_range[0], self.cfg.opus_bitrate_kbps_range[1] + 1))
            wav = _simulate_opus_codec(wav, rng, kbps, sr, use_ffmpeg=self.cfg.use_ffmpeg_opus)

        return np.clip(wav, -1.0, 1.0).astype(np.float32)
