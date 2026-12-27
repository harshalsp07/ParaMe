"""Zero-hallucination identity grounding gate feeding the /dashboard/questions flywheel."""

from __future__ import annotations

import re
from dataclasses import dataclass

PERSONAL_FACT_RE = re.compile(
    r"\b(where\s+do\s+you|what(?:'s|\s+is)\s+your|did\s+you|have\s+you|when\s+did\s+you|"
    r"who\s+is\s+your|favorite|opinion\s+on|how\s+old|salary|address|phone\s+number|college)\b",
    re.IGNORECASE,
)

DEFAULT_GROUNDING_THRESHOLD = 0.42


@dataclass(frozen=True)
class GroundingDecision:
    is_personal_query: bool
    confidence: float
    grounded: bool
    flywheel_offer: dict[str, str] | None


def evaluate_grounding(
    query: str,
    *,
    max_rag_score: float,
    display_name: str = "the creator",
    threshold: float = DEFAULT_GROUNDING_THRESHOLD,
) -> GroundingDecision:
    """Suppress hallucinated personal claims when recall score falls below threshold."""
    clean_q = (query or "").strip()
    is_personal = bool(PERSONAL_FACT_RE.search(clean_q))
    score = max(0.0, min(1.0, float(max_rag_score)))
    if not is_personal or score >= threshold:
        return GroundingDecision(
            is_personal_query=is_personal,
            confidence=score,
            grounded=True,
            flywheel_offer=None,
        )
    return GroundingDecision(
        is_personal_query=True,
        confidence=score,
        grounded=False,
        flywheel_offer={
            "type": "flywheel_offer",
            "question_draft": clean_q[:300],
            "prompt": f"I haven't talked about that yet — want me to ask the real {display_name}?",
        },
    )
