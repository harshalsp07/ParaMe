"""Metrics: Lip Vertex Error (LVE surrogate / FLAME), upper-face MAE, jitter, listening closure & F1."""

from __future__ import annotations

from typing import Any

import numpy as np

from ml.data_factory.contracts import load_rig_schema


def lip_vertex_error_surrogate(
    pred_bs: np.ndarray,
    tgt_bs: np.ndarray,
    mouth_indices: list[int] | None = None,
    *,
    vertex_basis: np.ndarray | None = None,
) -> float:
    """Compute Lip Vertex Error (LVE).

    When a FLAME lip blendshape displacement basis `[52, V_lip, 3]` is supplied, returns
    exact mean L2 max-over-vertices error in mm/meters. Otherwise computes the canonical
    per-frame max absolute error across ARKit lip channels (explicitly reported as surrogate).
    """
    if vertex_basis is not None:
        diff = (pred_bs - tgt_bs)  # [T, 52]
        disp = np.einsum("tc,cvk->tvk", diff, vertex_basis)
        dists = np.linalg.norm(disp, axis=-1)  # [T, V_lip]
        return float(np.mean(np.max(dists, axis=-1)))

    idx = mouth_indices if mouth_indices is not None else load_rig_schema()["mouth_indices"]
    mouth_diff = np.abs(pred_bs[:, idx] - tgt_bs[:, idx])
    return float(np.mean(np.max(mouth_diff, axis=-1)))


def upper_face_mae(pred_bs: np.ndarray, tgt_bs: np.ndarray) -> float:
    idx = load_rig_schema()["upper_face_indices"]
    return float(np.mean(np.abs(pred_bs[:, idx] - tgt_bs[:, idx])))


def velocity_jitter(seq: np.ndarray) -> float:
    if seq.shape[0] < 2:
        return 0.0
    return float(np.mean(np.linalg.norm(np.diff(seq, axis=0), axis=-1)))


def acceleration_jitter(seq: np.ndarray) -> float:
    if seq.shape[0] < 3:
        return 0.0
    acc = seq[2:] - 2.0 * seq[1:-1] + seq[:-2]
    return float(np.mean(np.linalg.norm(acc, axis=-1)))


def listening_mouth_open_rms(pred_bs: np.ndarray) -> float:
    idx = load_rig_schema()["mouth_open_indices"]
    return float(np.sqrt(np.mean(np.square(pred_bs[:, idx]))))


def lip_sync_xcorr_lag_frames(audio_env: np.ndarray, jaw_open: np.ndarray, max_lag: int = 12) -> int:
    """Estimate optimal frame lag between audio envelope and jawOpen via normalized cross-correlation."""
    a = audio_env - np.mean(audio_env)
    j = jaw_open - np.mean(jaw_open)
    if np.std(a) < 1e-6 or np.std(j) < 1e-6:
        return 0
    best_lag = 0
    best_score = -1e9
    for lag in range(-max_lag, max_lag + 1):
        if lag >= 0:
            aa, jj = a[: a.size - lag], j[lag:]
        else:
            aa, jj = a[-lag:], j[: j.size + lag]
        if aa.size < 4:
            continue
        score = float(np.dot(aa, jj) / (np.linalg.norm(aa) * np.linalg.norm(jj) + 1e-8))
        if score > best_score:
            best_score = score
            best_lag = lag
    return best_lag


def binary_f1(pred_prob: np.ndarray, tgt_binary: np.ndarray, threshold: float = 0.5) -> float:
    pred = (pred_prob >= threshold).astype(np.int32)
    tgt = (tgt_binary >= 0.5).astype(np.int32)
    tp = int(np.sum((pred == 1) & (tgt == 1)))
    fp = int(np.sum((pred == 1) & (tgt == 0)))
    fn = int(np.sum((pred == 0) & (tgt == 1)))
    denom = 2 * tp + fp + fn
    return float((2.0 * tp) / denom) if denom > 0 else 0.0


def listening_backchannel_f1(
    pred_neck_pitch: np.ndarray,
    tgt_neck_pitch: np.ndarray,
    *,
    nod_threshold_rad: float = 0.035,
) -> float:
    """Detect affirmative nod events (|pitch| > threshold) and compute F1."""
    return binary_f1(np.abs(pred_neck_pitch), (np.abs(tgt_neck_pitch) > nod_threshold_rad).astype(np.float32), threshold=nod_threshold_rad)


def evaluate_predictions(
    pred_bs: np.ndarray,
    pred_neck: np.ndarray,
    tgt_bs: np.ndarray,
    tgt_neck: np.ndarray,
    *,
    mode: int = 0,
    audio_env: np.ndarray | None = None,
) -> dict[str, Any]:
    metrics: dict[str, Any] = {
        "lve_surrogate": round(lip_vertex_error_surrogate(pred_bs, tgt_bs), 5),
        "upper_face_mae": round(upper_face_mae(pred_bs, tgt_bs), 5),
        "vel_jitter_pred": round(velocity_jitter(pred_bs), 5),
        "vel_jitter_tgt": round(velocity_jitter(tgt_bs), 5),
        "acc_jitter_pred": round(acceleration_jitter(pred_bs), 5),
        "acc_jitter_tgt": round(acceleration_jitter(tgt_bs), 5),
    }
    if mode == 1:
        metrics["listen_mouth_rms"] = round(listening_mouth_open_rms(pred_bs), 5)
        metrics["backchannel_f1"] = round(listening_backchannel_f1(pred_neck[:, 1], tgt_neck[:, 1]), 5)
    elif audio_env is not None:
        metrics["lipsync_lag_frames"] = lip_sync_xcorr_lag_frames(audio_env, pred_bs[:, 24])
    return metrics
