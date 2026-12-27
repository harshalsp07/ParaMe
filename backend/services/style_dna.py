"""Voice-Print Style DNA distiller so every LLM lane sounds unmistakably like the creator."""

from __future__ import annotations

import re
from typing import Any

DEFAULT_BANNED_AI_SLOP: tuple[str, ...] = (
    "delve",
    "tapestry",
    "multifaceted",
    "testament to",
    "leverage",
    "unlock your potential",
    "certainly!",
    "as an ai",
    "great question!",
    "in today's fast-paced world",
)

_HINGLISH_MARKERS = frozenset(
    {
        "yaar",
        "bhai",
        "accha",
        "theek",
        "bas",
        "chalo",
        "matlab",
        "arey",
        "boss",
        "scene",
        "jugaad",
        "pakka",
    }
)
_SENTENCE_SPLIT_RE = re.compile(r"[.!?]+")
_WORD_RE = re.compile(r"[A-Za-z']+")


def build_style_dna(
    samples: list[str],
    *,
    display_name: str,
    custom_phrases: list[str] | None = None,
) -> dict[str, Any]:
    """Compute a compact (~180 token) deterministic linguistic fingerprint from creator samples."""
    clean_samples = [s.strip() for s in samples if isinstance(s, str) and s.strip()]
    sentences: list[str] = []
    words: list[str] = []
    exclamations = 0
    for s in clean_samples:
        exclamations += s.count("!")
        for part in _SENTENCE_SPLIT_RE.split(s):
            p = part.strip()
            if p:
                sentences.append(p)
        words.extend(w.lower() for w in _WORD_RE.findall(s))

    avg_words = round(len(words) / max(1, len(sentences)), 1) if sentences else 11.0
    hinglish_hits = sum(1 for w in words if w in _HINGLISH_MARKERS)
    hinglish_ratio = round(hinglish_hits / max(1, len(words)), 4)

    rhythm = "punchy_short" if avg_words <= 10 else ("measured_balanced" if avg_words <= 18 else "narrative_flowing")
    energy = "high" if exclamations >= max(1, len(clean_samples)) else "calm_direct"

    phrases = list(dict.fromkeys([p.strip() for p in (custom_phrases or []) if p.strip()]))[:6]
    if not phrases:
        for w in _HINGLISH_MARKERS:
            if w in words and w not in phrases:
                phrases.append(w)
            if len(phrases) >= 4:
                break

    return {
        "display_name": display_name.strip() or "Creator",
        "avg_words_per_sentence": avg_words,
        "rhythm": rhythm,
        "energy": energy,
        "hinglish_ratio": hinglish_ratio,
        "signature_phrases": phrases,
        "banned_ai_slop": list(DEFAULT_BANNED_AI_SLOP),
    }


def render_style_dna_prompt(style_dna: dict[str, Any] | None) -> str:
    """Render a concise prompt injection block (<1,200 chars / ~180 tokens) for all LLM lanes."""
    if not isinstance(style_dna, dict) or not style_dna:
        return ""
    name = str(style_dna.get("display_name") or "Creator")[:60]
    rhythm = str(style_dna.get("rhythm") or "measured_balanced")
    avg_w = style_dna.get("avg_words_per_sentence", 11)
    energy = str(style_dna.get("energy") or "calm_direct")
    hinglish = float(style_dna.get("hinglish_ratio") or 0.0)
    phrases = [str(p) for p in (style_dna.get("signature_phrases") or [])][:6]
    banned = [str(b) for b in (style_dna.get("banned_ai_slop") or DEFAULT_BANNED_AI_SLOP)][:10]

    lines = [
        f"VOICE-PRINT STYLE DNA ({name}):",
        f"- Cadence: {rhythm} (~{avg_w} words/sentence), energy={energy}.",
    ]
    if hinglish >= 0.01:
        lines.append("- Code-switching: occasional natural Hinglish warmth is authentic; never force it.")
    if phrases:
        lines.append(f"- Natural markers (use sparingly): {', '.join(phrases)}.")
    lines.append(f"- NEVER use AI filler/slop: {', '.join(banned)}.")
    return "\n".join(lines)[:1200]
