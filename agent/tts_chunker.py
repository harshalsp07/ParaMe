"""Prosodic clause chunker and monotonic generation epoch tracker for barge-in safety."""

from __future__ import annotations

import re
from dataclasses import dataclass, field

_SENTENCE_END_RE = re.compile(r"[.?!]+(?:\s|$)")
_CLAUSE_END_RE = re.compile(r"[,;:—](?:\s|$)")
_DISCOURSE_MARKER_RE = re.compile(r"\b(?:well|honestly|actually|so|look|listen),\s", re.IGNORECASE)


class ProsodicClauseChunker:
    """Flushes the first chunk fast (8-18w / >=12 comma / 20w hard cap), then 16-45w chunks.

    Use `ProsodicClauseChunker.fast_start()` for sub-300ms speculative voice mode
    (5-14w first clause + discourse-marker onset splits).
    """

    @classmethod
    def fast_start(cls) -> "ProsodicClauseChunker":
        return cls(
            first_min_words=5,
            first_comma_words=7,
            first_max_words=14,
            followup_min_words=14,
            followup_max_words=38,
        )

    def __init__(
        self,
        *,
        first_min_words: int = 8,
        first_comma_words: int = 12,
        first_max_words: int = 20,
        followup_min_words: int = 16,
        followup_max_words: int = 45,
    ) -> None:
        self._first_min_words = first_min_words
        self._first_comma_words = first_comma_words
        self._first_max_words = first_max_words
        self._followup_min_words = followup_min_words
        self._followup_max_words = followup_max_words
        self._buffer = ""
        self._first_emitted = False

    def push(self, token: str) -> list[str]:
        if not token:
            return []
        self._buffer += token
        out: list[str] = []
        while True:
            split_idx = self._find_split_idx(self._buffer)
            if split_idx is None:
                break
            chunk = self._buffer[:split_idx].strip()
            self._buffer = self._buffer[split_idx:].lstrip()
            if chunk:
                self._first_emitted = True
                out.append(chunk)
        return out

    def flush(self) -> str | None:
        remainder = self._buffer.strip()
        self._buffer = ""
        if remainder:
            self._first_emitted = True
        return remainder or None

    def _find_split_idx(self, text: str) -> int | None:
        words = text.split()
        if not words:
            return None
        word_count = len(words)

        if not self._first_emitted:
            if word_count >= self._first_min_words:
                for m in _SENTENCE_END_RE.finditer(text):
                    prefix = text[: m.end()].strip()
                    wc = len(prefix.split())
                    if self._first_min_words <= wc <= self._first_max_words:
                        return m.end()
            if word_count >= self._first_comma_words:
                for m in _CLAUSE_END_RE.finditer(text):
                    prefix = text[: m.end()].strip()
                    wc = len(prefix.split())
                    if self._first_comma_words <= wc <= self._first_max_words:
                        return m.end()
            if self._first_min_words <= 5 and word_count >= 5:
                dm = _DISCOURSE_MARKER_RE.search(text)
                if dm is not None:
                    wc = len(text[: dm.end()].split())
                    if 2 <= wc <= self._first_max_words:
                        return dm.end()
            if word_count > self._first_max_words:
                return _end_of_nth_word(text, self._first_max_words)
            return None

        if word_count >= self._followup_min_words:
            for m in _SENTENCE_END_RE.finditer(text):
                prefix = text[: m.end()].strip()
                wc = len(prefix.split())
                if self._followup_min_words <= wc <= self._followup_max_words:
                    return m.end()
            if word_count >= self._followup_max_words:
                for m in _CLAUSE_END_RE.finditer(text):
                    prefix = text[: m.end()].strip()
                    wc = len(prefix.split())
                    if self._followup_min_words <= wc <= self._followup_max_words:
                        return m.end()
                return _end_of_nth_word(text, self._followup_max_words)
        return None


def _end_of_nth_word(text: str, n: int) -> int | None:
    count = 0
    for m in re.finditer(r"\S+", text):
        count += 1
        if count == n:
            return m.end()
    return None


@dataclass
class GenerationEpochTracker:
    """Tracks monotonic speech epochs and the spoken prefix ledger for clean barge-ins."""

    active_epoch: int = 0
    spoken_ledger: list[tuple[int, str]] = field(default_factory=list)

    def start_turn(self) -> int:
        self.active_epoch += 1
        return self.active_epoch

    def record_spoken(self, epoch: int, text: str) -> bool:
        cleaned = (text or "").strip()
        if not cleaned or epoch != self.active_epoch:
            return False
        self.spoken_ledger.append((epoch, cleaned))
        return True

    def spoken_prefix(self, epoch: int | None = None) -> str:
        target = self.active_epoch if epoch is None else epoch
        parts = [txt for ep, txt in self.spoken_ledger if ep == target]
        return " ".join(parts).strip()

    def interrupt(self) -> tuple[dict[str, object], str]:
        prev_prefix = self.spoken_prefix(self.active_epoch)
        self.active_epoch += 1
        interrupted_summary = f"{prev_prefix} [interrupted]".strip() if prev_prefix else "[interrupted]"
        flush_event: dict[str, object] = {
            "type": "audio_epoch_flush",
            "epoch": self.active_epoch,
        }
        return flush_event, interrupted_summary
