"""Fast deterministic phoneme/digraph-to-ARKit-52 viseme generator (zero GPU fallback).

Provides smooth 30 Hz synchronized lip/jaw/brow/blink/head-nod tracks so the web stage
and Android Talking Buddy animate naturally even when LAM_Audio2Expression is unavailable.
"""

from __future__ import annotations

import math
import re
import struct
from typing import Any

# Canonical alphabetical ARKit-52 index ordering matching twin-core/src/timeline.rs::ARKIT_NAMES.
ARKIT_52_ORDER: tuple[str, ...] = (
    "browDownLeft", "browDownRight", "browInnerUp", "browOuterUpLeft", "browOuterUpRight",
    "cheekPuff", "cheekSquintLeft", "cheekSquintRight", "eyeBlinkLeft", "eyeBlinkRight",
    "eyeLookDownLeft", "eyeLookDownRight", "eyeLookInLeft", "eyeLookInRight", "eyeLookOutLeft",
    "eyeLookOutRight", "eyeLookUpLeft", "eyeLookUpRight", "eyeSquintLeft", "eyeSquintRight",
    "eyeWideLeft", "eyeWideRight", "jawForward", "jawLeft", "jawOpen", "jawRight",
    "mouthClose", "mouthDimpleLeft", "mouthDimpleRight", "mouthFrownLeft", "mouthFrownRight",
    "mouthFunnel", "mouthLeft", "mouthLowerDownLeft", "mouthLowerDownRight", "mouthPressLeft",
    "mouthPressRight", "mouthPucker", "mouthRight", "mouthRollLower", "mouthRollUpper",
    "mouthShrugLower", "mouthShrugUpper", "mouthSmileLeft", "mouthSmileRight", "mouthStretchLeft",
    "mouthStretchRight", "mouthUpperUpLeft", "mouthUpperUpRight", "noseSneerLeft", "noseSneerRight",
    "tongueOut",
)

# Digraphs matched before single characters for natural English & Hinglish articulation.
_DIGRAPH_SHAPES: dict[str, tuple[dict[str, float], int]] = {
    "sh": ({"jawOpen": 0.16, "mouthFunnel": 0.56, "mouthPucker": 0.28, "mouthShrugUpper": 0.20}, 3),
    "ch": ({"jawOpen": 0.14, "mouthFunnel": 0.50, "mouthPressLeft": 0.28, "mouthPressRight": 0.28}, 3),
    "th": ({"jawOpen": 0.18, "mouthSmileLeft": 0.14, "mouthSmileRight": 0.14, "mouthUpperUpLeft": 0.14, "mouthUpperUpRight": 0.14}, 2),
    "ph": ({"jawOpen": 0.10, "mouthLowerDownLeft": 0.30, "mouthLowerDownRight": 0.30, "mouthRollLower": 0.48}, 2),
    "wh": ({"jawOpen": 0.14, "mouthPucker": 0.68, "mouthFunnel": 0.40}, 2),
    "ng": ({"jawOpen": 0.22, "mouthSmileLeft": 0.18, "mouthSmileRight": 0.18}, 2),
    "ee": ({"jawOpen": 0.14, "mouthSmileLeft": 0.52, "mouthSmileRight": 0.52, "mouthStretchLeft": 0.32, "mouthStretchRight": 0.32}, 4),
    "oo": ({"jawOpen": 0.18, "mouthPucker": 0.78, "mouthFunnel": 0.52}, 4),
    "ou": ({"jawOpen": 0.38, "mouthFunnel": 0.58, "mouthPucker": 0.42}, 4),
    "ai": ({"jawOpen": 0.48, "mouthSmileLeft": 0.24, "mouthSmileRight": 0.24}, 4),
}

# Subset of canonical ARKit-52 channels driven by speech articulation + prosody.
_VOWEL_SHAPES: dict[str, dict[str, float]] = {
    "a": {"jawOpen": 0.58, "mouthFunnel": 0.08, "mouthStretchLeft": 0.14, "mouthStretchRight": 0.14},
    "e": {"jawOpen": 0.28, "mouthSmileLeft": 0.34, "mouthSmileRight": 0.34, "mouthStretchLeft": 0.22, "mouthStretchRight": 0.22},
    "i": {"jawOpen": 0.16, "mouthSmileLeft": 0.46, "mouthSmileRight": 0.46, "mouthStretchLeft": 0.28, "mouthStretchRight": 0.28},
    "o": {"jawOpen": 0.44, "mouthFunnel": 0.62, "mouthPucker": 0.38},
    "u": {"jawOpen": 0.20, "mouthPucker": 0.72, "mouthFunnel": 0.46},
}

_CONSONANT_SHAPES: dict[str, dict[str, float]] = {
    "b": {"jawOpen": 0.02, "mouthClose": 0.85, "mouthPressLeft": 0.45, "mouthPressRight": 0.45},
    "m": {"jawOpen": 0.02, "mouthClose": 0.90, "mouthPressLeft": 0.55, "mouthPressRight": 0.55},
    "p": {"jawOpen": 0.03, "mouthClose": 0.88, "mouthPressLeft": 0.52, "mouthPressRight": 0.52},
    "f": {"jawOpen": 0.12, "mouthLowerDownLeft": 0.30, "mouthLowerDownRight": 0.30, "mouthRollLower": 0.48},
    "v": {"jawOpen": 0.12, "mouthLowerDownLeft": 0.28, "mouthLowerDownRight": 0.28, "mouthRollLower": 0.44},
    "s": {"jawOpen": 0.14, "mouthSmileLeft": 0.20, "mouthSmileRight": 0.20, "mouthShrugUpper": 0.15},
    "z": {"jawOpen": 0.14, "mouthSmileLeft": 0.18, "mouthSmileRight": 0.18},
    "t": {"jawOpen": 0.22, "mouthUpperUpLeft": 0.18, "mouthUpperUpRight": 0.18},
    "d": {"jawOpen": 0.22, "mouthUpperUpLeft": 0.16, "mouthUpperUpRight": 0.16},
    "l": {"jawOpen": 0.32, "mouthSmileLeft": 0.12, "mouthSmileRight": 0.12},
    "w": {"jawOpen": 0.16, "mouthPucker": 0.68, "mouthFunnel": 0.35},
    "r": {"jawOpen": 0.24, "mouthFunnel": 0.36, "mouthPucker": 0.22},
}

_PUNCT_PAUSE_WEIGHT: dict[str, int] = {",": 3, ";": 3, ":": 3, ".": 5, "!": 5, "?": 5, "—": 4}
_CLEAN_RE = re.compile(r"[^a-zA-Z0-9\s.,!?;:—']")


def _tokenize_shapes(cleaned: str) -> list[dict[str, float]]:
    units: list[dict[str, float]] = []
    i = 0
    low = cleaned.lower()
    n = len(low)
    while i < n:
        if i + 1 < n and low[i : i + 2] in _DIGRAPH_SHAPES:
            shape, weight = _DIGRAPH_SHAPES[low[i : i + 2]]
            units.extend([shape] * weight)
            i += 2
            continue
        ch = low[i]
        if ch in _VOWEL_SHAPES:
            units.extend([_VOWEL_SHAPES[ch]] * 3)
        elif ch in _CONSONANT_SHAPES:
            units.extend([_CONSONANT_SHAPES[ch]] * 2)
        elif ch in _PUNCT_PAUSE_WEIGHT:
            units.extend([{"mouthClose": 0.35, "jawOpen": 0.0}] * _PUNCT_PAUSE_WEIGHT[ch])
        elif ch.isspace():
            units.append({"jawOpen": 0.04, "mouthClose": 0.20})
        else:
            units.append({"jawOpen": 0.20})
        i += 1
    return units or [{"jawOpen": 0.0}]


def generate_viseme_track(
    text: str,
    *,
    fps: int = 30,
    duration_s: float | None = None,
    mood: str = "neutral",
) -> dict[str, Any]:
    """Generate a compact 30 Hz ARKit-52 sparse keyframe track aligned to text length.

    Returns `{fps, duration_s, frames: [{t_ms, shapes, head_pitch_deg}], source}`.
    """
    safe_fps = max(10, min(int(fps), 60))
    cleaned = _CLEAN_RE.sub("", (text or "").strip())
    if not cleaned:
        return {"fps": safe_fps, "duration_s": 0.0, "frames": [], "source": "phoneme_fallback"}

    est_duration = max(0.35, min(len(cleaned) / 14.5, 120.0))
    target_duration = max(0.35, float(duration_s)) if duration_s and duration_s > 0 else est_duration
    total_frames = max(2, int(round(target_duration * safe_fps)))

    units = _tokenize_shapes(cleaned)

    mood_low = mood.strip().lower()
    brow_bias = 0.18 if mood_low in ("excited", "happy", "curious", "playful") else 0.0
    smile_bias = 0.22 if mood_low in ("warm", "happy", "playful", "amused") else 0.0

    keys = (
        "jawOpen",
        "mouthClose",
        "mouthFunnel",
        "mouthPucker",
        "mouthSmileLeft",
        "mouthSmileRight",
        "mouthStretchLeft",
        "mouthStretchRight",
        "mouthPressLeft",
        "mouthPressRight",
        "mouthRollLower",
        "mouthLowerDownLeft",
        "mouthLowerDownRight",
        "mouthUpperUpLeft",
        "mouthUpperUpRight",
        "mouthShrugUpper",
        "browInnerUp",
        "browOuterUpLeft",
        "browOuterUpRight",
        "eyeBlinkLeft",
        "eyeBlinkRight",
    )
    prev: dict[str, float] = {k: 0.0 for k in keys}
    frames: list[dict[str, Any]] = []
    alpha = 0.46
    blink_period = max(45, int(round(safe_fps * 3.2)))

    for i in range(total_frames):
        progress = i / max(1, total_frames - 1)
        unit_idx = min(len(units) - 1, int(progress * len(units)))
        target = units[unit_idx]
        t_ms = int(round((i / safe_fps) * 1000.0))
        wave = 0.5 + 0.5 * math.sin(progress * math.pi * 6.0)
        head_pitch_deg = round(math.sin(progress * math.pi * 4.0) * (2.6 if brow_bias > 0 else 1.5), 2)
        phase_blink = i % blink_period
        blink_val = 0.92 if phase_blink in (blink_period - 3, blink_period - 2) else (0.35 if phase_blink == blink_period - 1 else 0.0)

        envelope = 1.0
        if i == total_frames - 1:
            envelope = 0.0
        elif progress > 0.92:
            envelope = max(0.0, (1.0 - progress) / 0.08)

        frame_shapes: dict[str, float] = {}
        for k in keys:
            if k in ("eyeBlinkLeft", "eyeBlinkRight"):
                raw = blink_val
            elif k in ("browInnerUp", "browOuterUpLeft", "browOuterUpRight"):
                raw = (brow_bias + 0.08 * wave) * envelope
            elif k in ("mouthSmileLeft", "mouthSmileRight"):
                raw = min(1.0, float(target.get(k, 0.0)) * envelope + smile_bias * envelope)
            else:
                raw = float(target.get(k, 0.0)) * envelope
            smoothed = prev[k] + (raw - prev[k]) * (0.75 if "Blink" in k else alpha)
            prev[k] = smoothed
            if smoothed >= 0.01:
                frame_shapes[k] = round(min(1.0, smoothed), 3)

        frames.append({"t_ms": t_ms, "shapes": frame_shapes, "head_pitch_deg": head_pitch_deg})

    return {
        "fps": safe_fps,
        "duration_s": round(target_duration, 3),
        "frames": frames,
        "source": "phoneme_fallback",
    }


def pack_visemes_float32(track: dict[str, Any]) -> bytes:
    """Pack a sparse viseme track into dense little-endian Float32 frames (52 ARKit + head_pitch_deg)."""
    frames = track.get("frames") or []
    if not frames:
        return b""
    out = bytearray()
    for frame in frames:
        shapes = frame.get("shapes") if isinstance(frame, dict) else None
        shapes = shapes if isinstance(shapes, dict) else {}
        vals = [max(0.0, min(1.0, float(shapes.get(name, 0.0)))) for name in ARKIT_52_ORDER]
        vals.append(float(frame.get("head_pitch_deg", 0.0)) if isinstance(frame, dict) else 0.0)
        out.extend(struct.pack("<53f", *vals))
    return bytes(out)
