"""Streaming sentence boundary splitter tuned for fast first-chunk TTS."""

from __future__ import annotations

import re

MIN_SENTENCE_CHARS = 18

_SINGLE_WORD_ABBREVIATIONS = frozenset(
    {"dr", "mr", "mrs", "ms", "prof", "vs", "etc", "st"}
)
_MULTI_DOT_ABBR_RE = re.compile(r"(?:^|[\s(\"'\[])(?:e\.g|i\.e)$", re.IGNORECASE)
_LAST_WORD_RE = re.compile(r"([A-Za-z]+)$")
_URL_PREFIX_RE = re.compile(r"^(?:https?://|www\.)", re.IGNORECASE)


class SentenceBuffer:
    """Incrementally buffers streamed tokens and emits complete sentences.

    Preserves common abbreviations (e.g., i.e., Dr., Mr., Mrs., Ms., Prof.,
    vs., etc., St.), decimals (2.5), URLs, and ellipses (...), splitting on
    `.`, `?`, `!`, or `\\n` once the buffered candidate reaches `min_chars`.
    """

    def __init__(self, min_chars: int = MIN_SENTENCE_CHARS) -> None:
        if min_chars < 1:
            raise ValueError("min_chars must be >= 1")
        self.min_chars = min_chars
        self._buffer = ""

    def push(self, token: str) -> list[str]:
        """Append a streamed token and return zero or more completed sentences."""
        if not token:
            return []
        self._buffer += token
        return self._drain()

    def flush(self) -> str | None:
        """Emit any remaining buffered text at end-of-stream."""
        remaining = self._buffer.strip()
        self._buffer = ""
        return remaining or None

    def _drain(self) -> list[str]:
        emitted: list[str] = []

        while True:
            split_idx = self._find_split_index(self._buffer)
            if split_idx is None:
                break
            candidate = self._buffer[:split_idx].strip()
            self._buffer = self._buffer[split_idx:].lstrip()
            if candidate:
                emitted.append(candidate)

        return emitted

    def _find_split_index(self, text: str) -> int | None:
        length = len(text)
        i = 0
        while i < length:
            ch = text[i]

            if ch == "\n":
                candidate = text[:i].strip()
                if len(candidate) >= self.min_chars:
                    return i + 1
                i += 1
                continue

            if ch in ".?!":
                # Keep consecutive punctuation together (e.g. "...", "?!", "!!").
                run_end = i + 1
                while run_end < length and text[run_end] in ".?!":
                    run_end += 1

                # Require a lookahead char after the punctuation run so decimals
                # (2.5), URLs (example.com/path), and split ellipses ("." + ".")
                # are never cut mid-token.
                if run_end >= length:
                    return None

                next_char = text[run_end]
                # Allow a closing quote or paren immediately before whitespace.
                after_punct = run_end
                if next_char in "\"')]" and run_end + 1 < length:
                    after_punct = run_end + 1
                    next_char = text[after_punct]
                elif next_char in "\"')]":
                    return None

                if not next_char.isspace():
                    i = run_end
                    continue

                is_ellipsis = ch == "." and (run_end - i) >= 2
                if is_ellipsis:
                    i = run_end
                    continue

                if ch == "." and self._is_non_breaking_period(text, i):
                    i = run_end
                    continue

                candidate = text[:after_punct].strip()
                if len(candidate) >= self.min_chars:
                    return after_punct

                i = run_end
                continue

            i += 1

        return None

    @staticmethod
    def _is_non_breaking_period(text: str, dot_index: int) -> bool:
        prefix = text[:dot_index]
        if not prefix:
            return True

        # Check multi-dot abbreviations like "e.g." and "i.e."
        if _MULTI_DOT_ABBR_RE.search(prefix):
            return True

        # Extract the current whitespace-delimited token ending at the dot.
        token_start = len(prefix)
        while token_start > 0 and not prefix[token_start - 1].isspace():
            token_start -= 1
        token = prefix[token_start:]

        # Skip URLs ending with a dot inside a path/domain fragment.
        if "://" in token or _URL_PREFIX_RE.match(token):
            return True

        word_match = _LAST_WORD_RE.search(token)
        if word_match:
            word = word_match.group(1).lower()
            if word in _SINGLE_WORD_ABBREVIATIONS:
                return True

        return False
