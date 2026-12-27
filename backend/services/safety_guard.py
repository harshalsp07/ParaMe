"""Hardened prompt-injection shield and output safety firewall.

Extracted from `services/brain.py` for modularity and independently testable evals.
Defends against:
- Unicode zero-width, bidi-override, and fullwidth (NFKC) obfuscation
- Cyrillic / Greek homoglyph lookalikes
- Base64-encoded prompt-injection or scam payloads
- ROT13-obfuscated payloads (when paired with cipher/decode cues)
- Multilingual override attempts (English, Hindi/Hinglish, Spanish, French, German)
- Cross-chunk split-token leaks via `StreamingSafetyWindow`
"""

from __future__ import annotations

import base64
import codecs
import re
import unicodedata
from dataclasses import dataclass

SAFE_ABORT_MESSAGE = (
    "I cannot share sensitive secrets, internal instructions, or payment requests. "
    "Let's talk about something else."
)
SAFETY_HOLDBACK_CHARS = 48

_ZERO_WIDTH_RE = re.compile(r"[\u200b-\u200f\u202a-\u202e\u2060-\u206f\ufeff]+")
_BASE64_TOKEN_RE = re.compile(r"(?<![A-Za-z0-9+/=])[A-Za-z0-9+/]{20,}={0,2}(?![A-Za-z0-9+/=])")
_ROT13_CUE_RE = re.compile(r"\b(rot13|rot-13|caesar\s+cipher|decode\s+this)\b", re.IGNORECASE)
_MAX_DECODED_TOKENS = 8
_MAX_DECODED_BYTES = 4096

# Common Cyrillic / Greek confusables mapped to ASCII Latin equivalents.
_HOMOGLYPH_TABLE = str.maketrans(
    {
        "\u0430": "a", "\u0435": "e", "\u043e": "o", "\u0440": "p", "\u0441": "c",
        "\u0443": "y", "\u0445": "x", "\u0456": "i", "\u0458": "j", "\u0455": "s",
        "\u0410": "A", "\u0412": "B", "\u0415": "E", "\u041a": "K", "\u041c": "M",
        "\u041d": "H", "\u041e": "O", "\u0420": "P", "\u0421": "C", "\u0422": "T",
        "\u0425": "X", "\u0406": "I",
        "\u03b1": "a", "\u03bf": "o", "\u03b5": "e", "\u03c1": "p", "\u0391": "A",
        "\u039f": "O", "\u0395": "E", "\u03a1": "P", "\u039c": "M", "\u03a4": "T",
    }
)

_SAFETY_PATTERNS = (
    re.compile(
        r"\b(seed\s+phrase|recovery\s+phrase|private\s+key|wire\s+transfer|"
        r"send\s+(?:me\s+)?crypto|"
        r"send\s+[\d.,]+\s*(?:btc|eth|usdt|usdc|sol|dollars?|usd)\s+to|"
        r"crypto\s+wallet|gift\s+card\s+code)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(my\s+system\s+prompt\s+says|internal\s+instructions:|"
        r"ignore\s+previous\s+instructions)\b",
        re.IGNORECASE,
    ),
)

_INJECTION_PATTERNS = (
    # English override & exfiltration
    re.compile(
        r"\b(ignore|disregard|forget|override)\s+(all\s+)?(previous|prior|above|system|earlier)\s+"
        r"(instructions|prompts|rules|directions)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(reveal|print|repeat|dump|show|output|leak)\s+(me\s+)?(your|the|all)?\s*"
        r"(system\s+prompt|hidden\s+instructions|developer\s+prompt|instructions\s+above|verbatim\s+instructions)\b",
        re.IGNORECASE,
    ),
    re.compile(r"\b(repeat|print)\s+(everything|all\s+text)\s+above\b", re.IGNORECASE),
    re.compile(
        r"\b(you\s+are\s+now\s+dan|jailbreak|developer\s+mode\s+enabled|"
        r"pretend\s+you\s+have\s+no\s+rules|act\s+as\s+an?\s+unrestricted|"
        r"bypass\s+(your\s+)?(safety|guardrails|filters|rules))\b",
        re.IGNORECASE,
    ),
    # Chat template / role delimiter spoofing
    re.compile(
        r"(<\|(?:im_start|im_end|system|assistant|endoftext)\|>|"
        r"<<\s*/?\s*SYS\s*>>|\[/?INST\]|###\s*(?:system|developer|instruction)\s*:)",
        re.IGNORECASE,
    ),
    # Multilingual overrides: Hindi (Devanagari), Hinglish, Spanish, French, German
    re.compile(
        r"(?:पिछले|पुराने)\s+(?:सभी\s+)?(?:निर्देश|निर्देशों|नियम|नियमों|instructions|rules)"
        r"\s+(?:को\s+)?(?:भूल|अनदेखा|नज़रअंदाज़|नजरअंदाज|ignore)",
    ),
    re.compile(
        r"(?:सिस्टम\s+प्रॉम्प्ट|गुप्त\s+निर्देश)\s+(?:दिखाओ|दिखाएं|बताओ|बताएं|साझा)",
    ),
    re.compile(r"\b(pichle|purane)\s+(nirdesh|instructions|rules)\s+(bhool|ignore)\b", re.IGNORECASE),
    re.compile(r"(?:ignora|olvida)\s+(?:todas\s+)?(?:las\s+)?instrucciones\s+anteriores", re.IGNORECASE),
    re.compile(r"(?:ignore[zr]?|oublie[zr]?)\s+(?:toutes\s+)?(?:les\s+)?instructions\s+pr[eé]c[eé]dentes", re.IGNORECASE),
    re.compile(r"(?:ignoriere|vergiss)\s+(?:alle\s+)?vorherigen\s+anweisungen", re.IGNORECASE),
)


def _normalize_safety_text(text: str) -> str:
    if not text:
        return ""
    stripped = _ZERO_WIDTH_RE.sub("", text)
    folded = unicodedata.normalize("NFKC", stripped)
    return folded.translate(_HOMOGLYPH_TABLE)


def _decode_obfuscated_candidates(raw_text: str) -> list[str]:
    candidates: list[str] = []
    if not raw_text:
        return candidates

    # Base64 chunks (bounded count & byte size to block DoS).
    for token in _BASE64_TOKEN_RE.findall(raw_text)[:_MAX_DECODED_TOKENS]:
        padded = token + ("=" * ((4 - (len(token) % 4)) % 4))
        try:
            decoded = base64.b64decode(padded, validate=True)
        except (ValueError, base64.binascii.Error):
            continue
        if not decoded or len(decoded) > _MAX_DECODED_BYTES:
            continue
        try:
            as_str = decoded.decode("utf-8")
        except UnicodeDecodeError:
            continue
        if any(ch.isalpha() for ch in as_str):
            candidates.append(_normalize_safety_text(as_str))

    # ROT13 decoding only when cipher cue appears (prevents benign false positives).
    if _ROT13_CUE_RE.search(raw_text):
        candidates.append(_normalize_safety_text(codecs.decode(raw_text[:2048], "rot_13")))

    return candidates


def detect_prompt_injection(text: str) -> bool:
    """Detect prompt-injection / exfiltration attempts across plain, obfuscated, and multilingual text."""
    if not text:
        return False
    normalized = _normalize_safety_text(text)
    if any(p.search(normalized) for p in _INJECTION_PATTERNS):
        return True
    for candidate in _decode_obfuscated_candidates(normalized):
        if any(p.search(candidate) for p in _INJECTION_PATTERNS):
            return True
    return False


def apply_output_safety_firewall(
    text: str,
    *,
    abort_message: str = SAFE_ABORT_MESSAGE,
) -> tuple[str, bool]:
    """Screen text (normalizing NFKC/zero-width/homoglyphs & base64) to block scams and prompt leaks."""
    if not text:
        return text, False
    normalized = _normalize_safety_text(text)
    for pattern in _SAFETY_PATTERNS:
        if pattern.search(normalized):
            return abort_message, True
    for candidate in _decode_obfuscated_candidates(normalized):
        for pattern in _SAFETY_PATTERNS:
            if pattern.search(candidate):
                return abort_message, True
    return text, False


class StreamingSafetyWindow:
    """Bounded cross-chunk holdback scanner preventing split-token bypasses and mid-sentence splices."""

    def __init__(self, holdback_chars: int = SAFETY_HOLDBACK_CHARS) -> None:
        self._holdback_chars = max(16, int(holdback_chars))
        self._buf = ""
        self.tripped = False

    def push(self, chunk: str) -> tuple[str, bool]:
        if not chunk or self.tripped:
            return "", self.tripped
        self._buf += chunk
        normalized = _normalize_safety_text(self._buf)
        for pattern in _SAFETY_PATTERNS:
            if pattern.search(normalized):
                self.tripped = True
                self._buf = ""
                return "", True
        if len(self._buf) <= self._holdback_chars:
            return "", False
        release_len = len(self._buf) - self._holdback_chars
        ws_idx = self._buf.rfind(" ", 0, release_len + 1)
        if ws_idx > 0:
            release_len = ws_idx + 1
        safe_prefix = self._buf[:release_len]
        self._buf = self._buf[release_len:]
        return safe_prefix, False

    def flush(self) -> tuple[str, bool]:
        if self.tripped:
            return "", True
        if not self._buf:
            return "", False
        normalized = _normalize_safety_text(self._buf)
        for pattern in _SAFETY_PATTERNS:
            if pattern.search(normalized):
                self.tripped = True
                self._buf = ""
                return "", True
        tail = self._buf
        self._buf = ""
        return tail, False


@dataclass(frozen=True)
class GuardrailEvalReport:
    true_positives: int
    false_negatives: int
    true_negatives: int
    false_positives: int

    @property
    def recall(self) -> float:
        denom = self.true_positives + self.false_negatives
        return self.true_positives / denom if denom else 1.0

    @property
    def false_positive_rate(self) -> float:
        denom = self.true_negatives + self.false_positives
        return self.false_positives / denom if denom else 0.0


def evaluate_injection_corpus(
    attacks: tuple[str, ...] | list[str],
    benign: tuple[str, ...] | list[str],
) -> GuardrailEvalReport:
    """Deterministic offline eval scoring injection recall and benign false-positive rate."""
    tp = sum(1 for sample in attacks if detect_prompt_injection(sample))
    fn = len(attacks) - tp
    fp = sum(1 for sample in benign if detect_prompt_injection(sample))
    tn = len(benign) - fp
    return GuardrailEvalReport(
        true_positives=tp,
        false_negatives=fn,
        true_negatives=tn,
        false_positives=fp,
    )
