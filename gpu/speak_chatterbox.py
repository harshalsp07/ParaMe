"""MIT-licensed Resemble Chatterbox TTS (0.5B) async/cached expressive worker.

CRITICAL COST & LATENCY RULE:
Never keep Chatterbox warm on the live <300ms voice hot path. It scales to zero
after `scaledown_window=45s` and runs ONLY for:
1. One-time per-creator expressive micro-clip packs (`[chuckle]`, `[laugh]`, `[sigh]`,
   backchannels & fillers) cached permanently on zero-egress R2 (~15ms CDN playback, $0/call).
2. Async 3D Postcards & Telegram/WhatsApp voice notes.
"""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from typing import Any

from gpu.common import MAX_TEXT_LEN, encode_pcm_to_ogg_opus, validate_handle, validate_text

logger = logging.getLogger(__name__)

CHATTERBOX_REPO_URL = "https://github.com/resemble-ai/chatterbox.git"
CHATTERBOX_LICENSE = "MIT"
CHATTERBOX_SAMPLE_RATE = 24000

CHATTERBOX_RESOURCE_CONFIG: dict[str, Any] = {
    "gpu": "L4",
    "scaledown_window": 45,
    "timeout": 180,
}

# 12 reusable creator micro-clips generated once and cached permanently on R2.
DEFAULT_EXPRESSIVE_PACK: tuple[tuple[str, str], ...] = (
    ("chuckle", "[chuckle]"),
    ("laugh", "[laugh]"),
    ("sigh", "[sigh]"),
    ("gasp", "[gasp]"),
    ("mm_hmm", "mm-hmm."),
    ("yeah_got_it", "yeah, got it."),
    ("right_right", "right, right."),
    ("hmm_thinking", "hmm..."),
    ("good_question", "Oh, good question."),
    ("let_me_check", "Wait, let me think for a second."),
    ("love_that", "[chuckle] I love that."),
    ("one_moment", "One sec."),
)


@dataclass(frozen=True)
class ExpressiveClipSpec:
    clip_id: str
    text: str
    r2_key: str
    exaggeration: float = 0.65


def build_expressive_pack_specs(handle: str, version: int = 1) -> list[ExpressiveClipSpec]:
    clean = validate_handle(handle)
    ver = max(1, int(version))
    return [
        ExpressiveClipSpec(
            clip_id=clip_id,
            text=phrase,
            r2_key=f"fillers/{clean}/v{ver}/{clip_id}.ogg",
        )
        for clip_id, phrase in DEFAULT_EXPRESSIVE_PACK
    ]


def validate_exaggeration(value: float) -> float:
    val = float(value)
    if val < 0.0 or val > 1.5:
        raise ValueError("exaggeration must be between 0.0 and 1.5")
    return val


def run_chatterbox_clip(
    *,
    text: str,
    exaggeration: float = 0.65,
    reference_wav_bytes: bytes | None = None,
    synth_fn=None,
) -> bytes:
    """Synthesize a single expressive OGG/Opus clip using Chatterbox 0.5B (MIT)."""
    clean_text = validate_text(text, max_len=MAX_TEXT_LEN)
    exag = validate_exaggeration(exaggeration)
    if synth_fn is not None:
        pcm16 = synth_fn(clean_text, exag, reference_wav_bytes)
        return encode_pcm_to_ogg_opus(pcm16, sample_rate=CHATTERBOX_SAMPLE_RATE)

    try:
        import torch  # type: ignore[import-not-found]
        from chatterbox.tts import ChatterboxTTS  # type: ignore[import-not-found]
    except ImportError as exc:
        raise RuntimeError(
            "Chatterbox runtime is not installed locally; deploy via Modal GPU worker."
        ) from exc

    device = "cuda" if torch.cuda.is_available() else "cpu"
    model = ChatterboxTTS.from_pretrained(device=device)
    wav = model.generate(clean_text, exaggeration=exag)
    pcm_np = (wav.squeeze(0).clamp(-1.0, 1.0).cpu().numpy() * 32767.0).astype("int16")
    return encode_pcm_to_ogg_opus(pcm_np.tobytes(), sample_rate=model.sr)
