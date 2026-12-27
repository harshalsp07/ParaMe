"""Frame-level VAD, End-of-Turn (EoT) & backchannel cue label builders at 60 FPS."""

from __future__ import annotations

import numpy as np


def _frames_from_audio_rms(
    audio_16k: np.ndarray,
    num_frames: int,
    *,
    sample_rate: int = 16000,
    fps: int = 60,
) -> np.ndarray:
    """Compute per-frame log-RMS energy aligned to 60 FPS frames."""
    hop = sample_rate / float(fps)
    win = int(round(0.025 * sample_rate))
    wav = np.asarray(audio_16k, dtype=np.float32).reshape(-1)
    n = wav.size
    db = np.full(num_frames, -80.0, dtype=np.float32)
    if n == 0 or num_frames == 0:
        return db
    for i in range(num_frames):
        end = min(n, int(round((i + 1) * hop)))
        start = max(0, end - win)
        if end > start:
            seg = wav[start:end].astype(np.float64)
            rms = float(np.sqrt(np.mean(seg * seg) + 1e-12))
            db[i] = float(20.0 * np.log10(max(rms, 1e-6)))
    return db


def _smooth_hysteresis(active: np.ndarray, min_on: int = 4, min_off: int = 8) -> np.ndarray:
    out = active.astype(np.float32).copy()
    # Bridge brief consonant/plosives dips shorter than min_off frames.
    i = 0
    n = out.size
    while i < n:
        if out[i] < 0.5:
            j = i
            while j < n and out[j] < 0.5:
                j += 1
            if i > 0 and j < n and (j - i) < min_off:
                out[i:j] = 1.0
            i = j
        else:
            i += 1
    # Drop tiny noise blips shorter than min_on frames.
    i = 0
    while i < n:
        if out[i] >= 0.5:
            j = i
            while j < n and out[j] >= 0.5:
                j += 1
            if (j - i) < min_on:
                out[i:j] = 0.0
            i = j
        else:
            i += 1
    return out


def compute_companion_labels_from_audio(
    audio_16k: np.ndarray,
    num_frames: int,
    *,
    sample_rate: int = 16000,
    fps: int = 60,
    vad_override: np.ndarray | None = None,
    listener_nod_signal: np.ndarray | None = None,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Return `(vad, eot, backchannel)` float32 arrays of shape `[num_frames]`.

    - `vad`: 1.0 while speaker is actively speaking (uses ground-truth Seamless VAD when provided).
    - `eot`: soft ramp rising to 1.0 near the end of an utterance / turn-final trailing silence.
    - `backchannel`: positive at mid-utterance micro-pauses (~0.2-0.7 s) OR real listener nods.
    """
    if num_frames <= 0:
        empty = np.zeros(0, dtype=np.float32)
        return empty, empty, empty

    if vad_override is not None and vad_override.size == num_frames:
        vad = np.clip(vad_override.astype(np.float32), 0.0, 1.0)
    else:
        db = _frames_from_audio_rms(audio_16k, num_frames, sample_rate=sample_rate, fps=fps)
        noise_floor = float(np.percentile(db, 15))
        speech_lvl = float(np.percentile(db, 90))
        thresh = max(-48.0, min(-22.0, noise_floor + 0.35 * max(8.0, speech_lvl - noise_floor)))
        vad = _smooth_hysteresis((db >= thresh).astype(np.float32), min_on=4, min_off=10)

    eot = np.zeros(num_frames, dtype=np.float32)
    backchannel = np.zeros(num_frames, dtype=np.float32)

    # Identify contiguous speech spans
    speech_spans: list[tuple[int, int]] = []
    i = 0
    while i < num_frames:
        if vad[i] >= 0.5:
            j = i
            while j < num_frames and vad[j] >= 0.5:
                j += 1
            speech_spans.append((i, j))
            i = j
        else:
            i += 1

    # End-of-turn: trailing silence >= 24 frames (400 ms) after a speech span OR final span end
    ramp_len = max(1, int(round(0.35 * fps)))  # 350 ms anticipatory ramp
    for idx, (_s, e) in enumerate(speech_spans):
        next_s = speech_spans[idx + 1][0] if (idx + 1) < len(speech_spans) else num_frames
        gap = next_s - e
        is_turn_end = (idx == len(speech_spans) - 1 and gap >= 12) or gap >= 27
        if is_turn_end:
            r_start = max(0, e - ramp_len)
            if e > r_start:
                eot[r_start:e] = np.maximum(
                    eot[r_start:e],
                    np.linspace(0.2, 1.0, e - r_start, dtype=np.float32),
                )
            eot[e : min(num_frames, e + int(0.8 * fps))] = 1.0
        elif gap >= 10:
            # Mid-utterance pause (167..450 ms) is a prime backchannel cue
            bc_start = max(0, e - 6)
            bc_end = min(num_frames, next_s)
            backchannel[bc_start:bc_end] = np.maximum(backchannel[bc_start:bc_end], 0.85)

    # Supervise directly from real human listener nods when available (Seamless Interaction m=1)
    if listener_nod_signal is not None and listener_nod_signal.size == num_frames:
        nod_prob = np.clip((np.abs(listener_nod_signal.astype(np.float32)) - 0.025) / 0.06, 0.0, 1.0)
        backchannel = np.maximum(backchannel, nod_prob)

    return vad.astype(np.float32), np.clip(eot, 0.0, 1.0).astype(np.float32), np.clip(backchannel, 0.0, 1.0).astype(np.float32)


def intervals_to_vad_mask(intervals: list[dict] | list[list[float]], num_frames: int, fps: int = 60) -> np.ndarray:
    """Convert Seamless Interaction / WebDataset VAD interval lists into a [num_frames] binary mask."""
    vad = np.zeros(num_frames, dtype=np.float32)
    for item in intervals:
        if isinstance(item, dict):
            st = float(item.get("start", item.get("s", 0.0)))
            en = float(item.get("end", item.get("e", 0.0)))
        elif isinstance(item, (list, tuple)) and len(item) >= 2:
            st, en = float(item[0]), float(item[1])
        else:
            continue
        i0 = max(0, int(round(st * fps)))
        i1 = min(num_frames, int(round(en * fps)))
        if i1 > i0:
            vad[i0:i1] = 1.0
    return vad
