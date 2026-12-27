"""Privacy-first Live Pulse sanitization ensuring calendar titles and private details never leak."""

from __future__ import annotations

from typing import Any, Literal

PulseKind = Literal["spotify_status", "calendar_busy", "voice_memo"]


def sanitize_pulse_payload(kind: PulseKind, raw: dict[str, Any]) -> dict[str, Any]:
    """Strip disallowed fields strictly by pulse kind (free/busy only for calendar)."""
    if kind == "calendar_busy":
        return {"busy": bool(raw.get("busy", False))}
    if kind == "spotify_status":
        track = str(raw.get("track") or "").strip()[:120]
        artist = str(raw.get("artist") or "").strip()[:100]
        return {"track": track, "artist": artist, "is_playing": bool(raw.get("is_playing", False))}
    if kind == "voice_memo":
        audio_key = str(raw.get("audio_r2_key") or "").strip()[:240]
        caption = str(raw.get("caption") or "").strip()[:200]
        duration_s = min(15.0, max(0.0, float(raw.get("duration_s") or 0.0)))
        return {"audio_r2_key": audio_key, "caption": caption, "duration_s": round(duration_s, 1)}
    raise ValueError(f"Unsupported pulse kind: {kind}")
