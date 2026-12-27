"""Co-Pilot 'Whisper' Human Takeover assistant surfacing visitor context & live reply suggestions."""

from __future__ import annotations

from typing import Any


def build_whisper_payload(
    *,
    session_id: str,
    visitor_message: str,
    relationship: dict[str, Any] | None = None,
    emotion_label: str = "neutral",
    eot_prob: float = 0.0,
    display_name: str = "the creator",
    verified_live_human: bool = False,
) -> dict[str, Any]:
    """Assemble an owner-only real-time whisper card for live human takeover sessions."""
    rel = relationship or {}
    familiarity = float(rel.get("familiarity_score") or 0.1)
    count = int(rel.get("interaction_count") or 1)
    clean_msg = (visitor_message or "").strip()[:300]

    suggestions = [
        f"Appreciate you bringing that up — let's dig right into it.",
        f"Good catch! Here's how I actually think about it ({display_name} live).",
    ]
    if emotion_label in ("sad", "angry"):
        suggestions = [
            "Totally hear you — sorry that felt frustrating, I'm here directly now.",
            "Thanks for being honest about that. Tell me what would help most right now?",
        ]
    elif "?" in clean_msg:
        suggestions = [
            "Great question — quick version first, then we can go deeper if you want.",
            "Yep! Happy to break down the exact numbers or steps live.",
        ]

    return {
        "type": "whisper",
        "session_id": session_id,
        "emotion": emotion_label,
        "eot_prob": round(max(0.0, min(1.0, float(eot_prob))), 3),
        "familiarity_score": round(max(0.0, min(1.0, familiarity)), 2),
        "interaction_count": count,
        "relationship_notes": str(rel.get("relationship_notes") or "")[:240],
        "suggestions": suggestions[:2],
        "verified_live_human": bool(verified_live_human),
    }
