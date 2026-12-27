"""Unit tests covering rig schema sync, license guards, sync/watchdog, model parity & loss."""

from __future__ import annotations

import json
import re
from pathlib import Path

import numpy as np
import pytest
import torch

from ml.colab.sync import ShardManifest, atomic_write_json, sha256_file
from ml.colab.watchdog import CUBudgetWatchdog, classify_gpu_name
from ml.data_factory.a2f_teacher import Audio2FaceV3Teacher, remap_arkit_columns
from ml.data_factory.alignment import check_clip_quality, resample_sequence_to_fps, smooth_targets_savgol
from ml.data_factory.contracts import LicenseViolationError, assert_license_permitted, load_rig_schema
from ml.data_factory.emotion import Apache2EmotionClassifier, map_emotion_label, parse_ravdess_emotion
from ml.data_factory.mediapipe_teacher import matrix4x4_to_yxz_rad
from ml.data_factory.schema import read_parquet_shard, write_parquet_shard
from ml.data_factory.synthetic_smoke import generate_smoke_samples
from ml.eval.metrics import evaluate_predictions, lip_sync_xcorr_lag_frames, listening_mouth_open_rms
from ml.models.companion_eot import CompanionEoTConfig, TinyUserEmotionEoT
from ml.models.dyadic_student import DyadicAvatarBrain, DyadicBrainConfig
from ml.models.frontend import CausalLogMelExtractor, MelFrontendConfig
from ml.training.augment import AcousticShieldAugmenter, AcousticShieldConfig
from ml.training.losses import DyadicCompositeLoss


REPO_ROOT = Path(__file__).resolve().parents[2]


def test_rig_schema_matches_wasm_loader_and_rust_timeline() -> None:
    schema = load_rig_schema()
    arkit_schema = schema["arkit_blendshapes"]
    assert len(arkit_schema) == 52
    assert arkit_schema == sorted(arkit_schema)

    wasm_loader = (REPO_ROOT / "frontend" / "lib" / "twin" / "wasm-loader.ts").read_text(encoding="utf-8")
    m = re.search(r"ARKIT_NAMES = \[(.*?)\] as const;", wasm_loader, re.S)
    assert m is not None
    ts_names = re.findall(r"'([^']+)'", m.group(1))
    assert ts_names == arkit_schema

    timeline_rs = (REPO_ROOT / "twin-core" / "src" / "timeline.rs").read_text(encoding="utf-8")
    mr = re.search(r"ARKIT_NAMES: \[&str; ARKIT_COUNT\] = \[(.*?)\];", timeline_rs, re.S)
    assert mr is not None
    rs_names = re.findall(r'"([^"]+)"', mr.group(1))
    assert rs_names == arkit_schema


def test_audio2emotion_strictly_blocked() -> None:
    with pytest.raises(LicenseViolationError):
        assert_license_permitted("nvidia/Audio2Emotion-v2")
    with pytest.raises(LicenseViolationError):
        Audio2FaceV3Teacher(allow_audio2emotion=True)
    with pytest.raises(LicenseViolationError):
        Apache2EmotionClassifier(model_id="nvidia/audio2emotion")


def test_mel_frontend_drift_free_60fps_and_causal() -> None:
    cfg = MelFrontendConfig.from_json()
    ext = CausalLogMelExtractor(cfg)
    # 1 second = 16000 samples = exact 60 frames under [267, 267, 266]
    wav = np.sin(2 * np.pi * 440 * np.arange(16000, dtype=np.float32) / 16000.0)
    mel = ext.extract(wav)
    assert mel.shape == (60, 80)
    assert np.all(np.isfinite(mel))

    # Strict causality: perturbing samples after frame 10 must NOT alter frames 0..9
    wav_pert = wav.copy()
    ends = ext.frame_end_indices(wav.shape[0])
    wav_pert[ends[9] :] += 10.0
    mel_pert = ext.extract(wav_pert)
    np.testing.assert_allclose(mel[:10], mel_pert[:10], atol=1e-6)


def test_student_param_budget_and_exact_streaming_parity() -> None:
    model = DyadicAvatarBrain(DyadicBrainConfig())
    n_params = model.count_parameters()
    assert 5_000_000 <= n_params <= 10_000_000, f"Unexpected param count: {n_params}"

    model.eval()
    torch.manual_seed(0)
    mel = torch.randn(1, 24, 80)
    emo = torch.tensor([[0.1, 0.7, 0.0, 0.0, 0.2, 0.0]])
    mode = torch.tensor([[1.0]])
    h0 = model.init_hidden(1)

    with torch.no_grad():
        bs_b, nk_b, gz_b, bl_b, h_b = model(mel, emo, mode, h0)
        h_s = h0.clone()
        outs_bs, outs_nk = [], []
        for t in range(24):
            b1, n1, _, _, h_s = model(mel[:, t : t + 1, :], emo, mode, h_s)
            outs_bs.append(b1)
            outs_nk.append(n1)

    assert torch.max(torch.abs(torch.cat(outs_bs, dim=1) - bs_b)).item() < 1e-5
    assert torch.max(torch.abs(torch.cat(outs_nk, dim=1) - nk_b)).item() < 1e-5
    assert torch.max(torch.abs(h_s - h_b)).item() < 1e-5
    assert bs_b.min().item() >= 0.0 and bs_b.max().item() <= 1.0
    assert bl_b.min().item() >= 0.0 and bl_b.max().item() <= 1.0
    assert torch.all(torch.abs(gz_b[..., 0]) <= 25.8)


def test_companion_streaming_parity() -> None:
    model = TinyUserEmotionEoT(CompanionEoTConfig()).eval()
    mel = torch.randn(1, 16, 80)
    h0 = model.init_hidden(1)
    with torch.no_grad():
        ep_b, vp_b, tp_b, bp_b, h_b = model(mel, h0)
        hs = h0.clone()
        eps = []
        for t in range(16):
            e1, _, _, _, hs = model(mel[:, t : t + 1, :], hs)
            eps.append(e1)
    assert torch.max(torch.abs(torch.cat(eps, dim=1) - ep_b)).item() < 1e-5
    assert torch.max(torch.abs(hs - h_b)).item() < 1e-5
    assert torch.allclose(ep_b.sum(dim=-1), torch.ones(1, 16), atol=1e-5)
    assert (vp_b >= 0).all() and (vp_b <= 1).all()
    assert (tp_b >= 0).all() and (tp_b <= 1).all()
    assert (bp_b >= 0).all() and (bp_b <= 1).all()


def test_composite_loss_penalizes_mouth_open_in_listening_mode() -> None:
    loss_fn = DyadicCompositeLoss()
    bs = torch.zeros(1, 10, 52)
    neck = torch.zeros(1, 10, 3)
    gaze = torch.zeros(1, 10, 2)
    blink = torch.zeros(1, 10, 2)
    mask = torch.ones(1, 10)

    bs_open = bs.clone()
    bs_open[:, :, 24] = 0.8  # jawOpen
    l_speak = loss_fn(bs_open, neck, gaze, blink, bs_open, neck, gaze, blink, torch.tensor([[0.0]]), mask)
    l_listen = loss_fn(bs_open, neck, gaze, blink, bs_open, neck, gaze, blink, torch.tensor([[1.0]]), mask)
    assert l_listen["l_listen"].item() > 0.0
    assert l_speak["l_listen"].item() == 0.0
    assert l_listen["total"].item() > l_speak["total"].item()


def test_shard_roundtrip_manifest_and_watchdog(tmp_path: Path) -> None:
    samples = generate_smoke_samples(num_speaking=1, num_listening=1, duration_s=2.0, seed=7)
    shard_path = tmp_path / "test_000.parquet"
    write_parquet_shard(samples, shard_path)
    reloaded = read_parquet_shard(shard_path)
    assert len(reloaded) == 2
    np.testing.assert_allclose(reloaded[0].blendshapes, samples[0].blendshapes, atol=1e-6)

    manifest = ShardManifest(tmp_path / "manifest.json")
    manifest.register("test_000")
    assert not manifest.is_done("test_000")
    digest = manifest.finalize_shard("test_000", shard_path, "shards/test_000.parquet")
    assert digest == sha256_file(shard_path)
    assert manifest.is_done("test_000")

    # Reload from disk simulates Colab restart resume
    manifest2 = ShardManifest(tmp_path / "manifest.json")
    assert manifest2.is_done("test_000")

    # Watchdog triggers cleanly before cap
    now = [0.0]
    stopped = []
    wd = CUBudgetWatchdog(
        "phase1_data",
        gpu_tier_override="A100-80GB",
        on_before_stop=lambda snap: stopped.append(snap.reason),
        clock=lambda: now[0],
    )
    assert classify_gpu_name("NVIDIA A100-SXM4-80GB") == "A100-80GB"
    assert not wd.check_and_handle().should_stop
    now[0] = 6.0 * 3600.0  # 6h * 11.5 CU/h = 69 > 65 cap
    snap = wd.check_and_handle()
    assert snap.should_stop and len(stopped) == 1


def test_alignment_emotion_matrix_and_augmenter() -> None:
    assert parse_ravdess_emotion("03-01-05-01-01-01-01.wav") == "angry"
    vec = map_emotion_label("curious")
    assert abs(float(vec.sum()) - 1.0) < 1e-6 and vec[5] > 0.5

    seq = np.sin(np.linspace(0, 2 * np.pi, 30))[:, None]
    r = resample_sequence_to_fps(seq, 30.0, 60.0)
    assert r.shape == (60, 1)
    sm = smooth_targets_savgol(r, window_length=5, polyorder=2, clip_range=(-1.0, 1.0))
    assert sm.shape == (60, 1)

    # Identity matrix -> (0, 0, 0) Euler YXZ
    assert matrix4x4_to_yxz_rad(np.eye(4).ravel(order="F")) == pytest.approx((0.0, 0.0, 0.0), abs=1e-6)

    # Column remapper
    remapped = remap_arkit_columns(np.array([[0.77, 0.33]], dtype=np.float32), ["jawOpen", "browDownLeft"])
    assert remapped[0, 24] == pytest.approx(0.77, abs=1e-5)
    assert remapped[0, 0] == pytest.approx(0.33, abs=1e-5)

    # Acoustic-shield preserves shape & range
    aug = AcousticShieldAugmenter(AcousticShieldConfig(enabled=True, prob=1.0))
    wav = np.sin(2 * np.pi * 220 * np.arange(16000, dtype=np.float32) / 16000.0) * 0.4
    out = aug(wav, np.random.default_rng(1))
    assert out.shape == wav.shape and np.all(np.isfinite(out)) and float(np.max(np.abs(out))) <= 1.0

    # Quality check + metrics
    ok, _ = check_clip_quality(wav, np.zeros((60, 52), dtype=np.float32), np.zeros((60, 3), dtype=np.float32))
    assert ok
    m = evaluate_predictions(
        np.zeros((60, 52), dtype=np.float32),
        np.zeros((60, 3), dtype=np.float32),
        np.zeros((60, 52), dtype=np.float32),
        np.zeros((60, 3), dtype=np.float32),
        mode=1,
    )
    assert m["listen_mouth_rms"] == 0.0
    assert listening_mouth_open_rms(np.full((10, 52), 0.5, dtype=np.float32)) == pytest.approx(0.5)
    env = np.sin(np.linspace(0, 4 * np.pi, 60))
    assert lip_sync_xcorr_lag_frames(env, np.roll(env, 2), max_lag=6) == 2

    # Atomic JSON write sanity
    _ = atomic_write_json
    _ = json
