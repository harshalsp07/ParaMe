"""Two-stage speculative turn-taking controller for sub-300ms perceived latency.

Stage 1: When a Deepgram partial transcript has >=4 words and stays stable >=150ms,
         trigger /internal/brain/prefetch (max 2 times per turn).
Stage 2: When TinyUserEmotionEoT signals eot_prob >= 0.80, begin pre-streaming the
         LLM + first clause PCM (<= 64 KB). Commit immediately on final ASR if
         normalized token overlap >= 0.85, otherwise abort & flush in <20ms.
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass, field

_TOKEN_RE = re.compile(r"[a-z0-9']+")


def normalize_tokens(text: str) -> list[str]:
    return _TOKEN_RE.findall((text or "").lower())


def normalized_token_overlap(a: str, b: str) -> float:
    ta = set(normalize_tokens(a))
    tb = set(normalize_tokens(b))
    if not ta and not tb:
        return 1.0
    if not ta or not tb:
        return 0.0
    return len(ta & tb) / max(len(ta), len(tb))


@dataclass
class SpeculativeTurnController:
    min_words: int = 4
    stable_ms: float = 150.0
    max_prefetches_per_turn: int = 2
    eot_threshold: float = 0.80
    commit_overlap: float = 0.85
    epoch: int = 0
    prefetches_this_turn: int = 0
    _last_partial: str = ""
    _partial_since_ms: float = 0.0
    _prefetched_partials: set[str] = field(default_factory=set)
    active_prestream_text: str | None = None

    def reset_turn(self) -> None:
        self.prefetches_this_turn = 0
        self._last_partial = ""
        self._partial_since_ms = 0.0
        self._prefetched_partials.clear()
        self.active_prestream_text = None

    def should_prefetch(self, partial: str, *, now_ms: float | None = None) -> bool:
        now = (time.monotonic() * 1000.0) if now_ms is None else float(now_ms)
        cleaned = " ".join(normalize_tokens(partial))
        if len(cleaned.split()) < self.min_words:
            return False
        if self.prefetches_this_turn >= self.max_prefetches_per_turn:
            return False
        if cleaned in self._prefetched_partials:
            return False
        if cleaned != self._last_partial:
            self._last_partial = cleaned
            self._partial_since_ms = now
            return False
        if (now - self._partial_since_ms) >= self.stable_ms:
            self._prefetched_partials.add(cleaned)
            self.prefetches_this_turn += 1
            return True
        return False

    def should_prestream(self, partial: str, *, eot_prob: float) -> bool:
        if self.active_prestream_text is not None:
            return False
        cleaned = " ".join(normalize_tokens(partial))
        return len(cleaned.split()) >= self.min_words and float(eot_prob) >= self.eot_threshold

    def mark_prestream_started(self, partial: str) -> None:
        self.epoch += 1
        self.active_prestream_text = (partial or "").strip()

    def evaluate_final(self, final_transcript: str) -> str:
        """Return 'commit' if speculative prestream matches final ASR closely enough, else 'cancel'."""
        if not self.active_prestream_text:
            return "fresh"
        overlap = normalized_token_overlap(self.active_prestream_text, final_transcript)
        if overlap >= self.commit_overlap:
            return "commit"
        return "cancel"

    def cancel_on_barge_in(self) -> dict[str, object]:
        """Abort any active speculation and return the <20ms client flush event."""
        self.epoch += 1
        self.reset_turn()
        return {"type": "audio_epoch_flush", "epoch": self.epoch}
