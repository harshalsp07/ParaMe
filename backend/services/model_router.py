"""4-lane deterministic specialist LLM router with 60s EWMA circuit breakers.

Lanes:
- fast_voice (~70%): Groq `qwen/qwen3.8-27b` (or `openai/gpt-oss-120b` / optional Cerebras)
- deep_eq (~22%): Claude Sonnet via OpenRouter or Gemini Flash/Pro for nuanced EQ/storytelling
- vision (~5%): Gemini Flash Multimodal for images/camera frames
- duplex (opt-in): Gemini Live native audio duplex (`GEMINI_LIVE_ENABLED=1`)
"""

from __future__ import annotations

import os
import re
import time
from dataclasses import dataclass, field
from typing import Literal

Lane = Literal["fast_voice", "deep_eq", "vision", "duplex"]
Provider = Literal["groq", "cerebras", "openrouter_claude", "openrouter_free", "gemini", "gemini_live"]

_DEEP_KEYWORDS_RE = re.compile(
    r"\b(compare|essay|analyze|analyse|write\s+a\s+song|song\s+verse|lyrics|heartfelt|"
    r"advice|relationship|feeling|struggling|overwhelmed|failure|career|strategy|"
    r"architecture|step[- ]by[- ]step|trade[- ]?offs?|remember\s+when|20\d{2})\b",
    re.IGNORECASE,
)

OPENROUTER_FREE_MODELS: tuple[str, ...] = (
    "deepseek/deepseek-chat-v3-0324:free",
    "qwen/qwen-2.5-72b-instruct:free",
    "meta-llama/llama-3.3-70b-instruct:free",
)

DEFAULT_FAST_GROQ_MODEL = "qwen/qwen3.8-27b"
DEFAULT_CLAUDE_EQ_MODEL = "anthropic/claude-sonnet-4"
DEFAULT_GEMINI_EQ_MODEL = "gemini-2.5-flash"
DEFAULT_GEMINI_VISION_MODEL = "gemini-2.5-flash"
DEFAULT_GEMINI_LIVE_MODEL = "gemini-2.5-flash-native-audio-preview"
CIRCUIT_COOLDOWN_S = 60.0
FAILURE_TRIP_THRESHOLD = 3


@dataclass(frozen=True)
class RouteDecision:
    lane: Lane
    provider: Provider
    model: str
    reason: str
    timeout_s: float


@dataclass
class _ProviderHealth:
    failures: int = 0
    ewma_ttft_ms: float = 0.0
    opened_until_monotonic: float = 0.0


class ModelRouter:
    """Deterministic <0.5ms router keeping Groq dedicated to fast live voice."""

    def __init__(self) -> None:
        self._health: dict[str, _ProviderHealth] = {}

    def _is_available(self, provider: str) -> bool:
        now = time.monotonic()
        st = self._health.get(provider)
        if st is not None and now < st.opened_until_monotonic:
            return False
        if provider == "groq":
            return bool(os.environ.get("GROQ_API_KEY", "").strip())
        if provider == "cerebras":
            return bool(os.environ.get("CEREBRAS_API_KEY", "").strip())
        if provider in ("openrouter_claude", "openrouter_free"):
            return bool(os.environ.get("OPENROUTER_API_KEY", "").strip())
        if provider == "gemini":
            return bool(os.environ.get("GEMINI_API_KEY", "").strip())
        if provider == "gemini_live":
            return bool(
                os.environ.get("GEMINI_API_KEY", "").strip()
                and os.environ.get("GEMINI_LIVE_ENABLED", "").strip().lower() in ("1", "true", "yes")
            )
        return False

    def record_success(self, provider: str, ttft_ms: float | None = None) -> None:
        st = self._health.setdefault(provider, _ProviderHealth())
        st.failures = 0
        st.opened_until_monotonic = 0.0
        if ttft_ms is not None and ttft_ms > 0:
            st.ewma_ttft_ms = ttft_ms if st.ewma_ttft_ms == 0 else (0.3 * ttft_ms + 0.7 * st.ewma_ttft_ms)

    def record_failure(self, provider: str) -> None:
        st = self._health.setdefault(provider, _ProviderHealth())
        st.failures += 1
        if st.failures >= FAILURE_TRIP_THRESHOLD:
            st.opened_until_monotonic = time.monotonic() + CIRCUIT_COOLDOWN_S

    def _adaptive_enabled(self) -> bool:
        return os.environ.get("ADAPTIVE_MODEL_ROUTING", "true").strip().lower() in ("1", "true", "yes")

    def _fast_voice_candidates(self) -> list[tuple[Provider, str, float]]:
        groq_model = os.environ.get("VOICE_GROQ_MODEL", "").strip() or os.environ.get("GROQ_MODEL", "").strip() or DEFAULT_FAST_GROQ_MODEL
        cerebras_model = os.environ.get("CEREBRAS_MODEL", "llama-3.3-70b").strip()
        primary = os.environ.get("LLM_PRIMARY", "groq").strip().lower()
        ordered: list[tuple[Provider, str, float]] = []
        if primary == "cerebras":
            ordered.append(("cerebras", cerebras_model, 1.8))
        ordered.append(("groq", groq_model, 2.4))
        if primary != "cerebras":
            ordered.append(("cerebras", cerebras_model, 1.8))
        ordered.append(("gemini", os.environ.get("GEMINI_MODEL", DEFAULT_GEMINI_EQ_MODEL).strip() or DEFAULT_GEMINI_EQ_MODEL, 3.5))
        ordered.append(("openrouter_free", OPENROUTER_FREE_MODELS[0], 4.5))
        return ordered

    def _deep_eq_candidates(self) -> list[tuple[Provider, str, float]]:
        pref = os.environ.get("DEEP_LLM_PROVIDER", "openrouter_claude").strip().lower()
        claude_model = os.environ.get("DEEP_CLAUDE_MODEL", DEFAULT_CLAUDE_EQ_MODEL).strip() or DEFAULT_CLAUDE_EQ_MODEL
        gemini_model = os.environ.get("DEEP_GEMINI_MODEL", DEFAULT_GEMINI_EQ_MODEL).strip() or DEFAULT_GEMINI_EQ_MODEL
        if pref == "gemini":
            return [
                ("gemini", gemini_model, 5.0),
                ("openrouter_claude", claude_model, 6.0),
                ("groq", os.environ.get("GROQ_MODEL", DEFAULT_FAST_GROQ_MODEL).strip() or DEFAULT_FAST_GROQ_MODEL, 3.5),
                ("openrouter_free", OPENROUTER_FREE_MODELS[0], 5.5),
            ]
        return [
            ("openrouter_claude", claude_model, 6.0),
            ("gemini", gemini_model, 5.0),
            ("groq", os.environ.get("GROQ_MODEL", DEFAULT_FAST_GROQ_MODEL).strip() or DEFAULT_FAST_GROQ_MODEL, 3.5),
            ("openrouter_free", OPENROUTER_FREE_MODELS[0], 5.5),
        ]

    def _pick(self, lane: Lane, candidates: list[tuple[Provider, str, float]], reason: str) -> RouteDecision:
        for provider, model, timeout_s in candidates:
            if self._is_available(provider):
                return RouteDecision(
                    lane=lane,
                    provider=provider,
                    model=model,
                    reason=reason,
                    timeout_s=timeout_s,
                )
        fallback_provider, fallback_model, fallback_timeout = candidates[0]
        return RouteDecision(
            lane=lane,
            provider=fallback_provider,
            model=fallback_model,
            reason=f"{reason}_no_healthy_key_fallback",
            timeout_s=fallback_timeout,
        )

    def route(
        self,
        message: str,
        *,
        channel: str = "web",
        has_image: bool = False,
        has_complex_tools: bool = False,
        prefer_duplex: bool = False,
    ) -> RouteDecision:
        """Select optimal specialist lane + provider in <0.5ms."""
        clean = (message or "").strip()
        if prefer_duplex and self._is_available("gemini_live"):
            return RouteDecision(
                lane="duplex",
                provider="gemini_live",
                model=os.environ.get("GEMINI_LIVE_MODEL", DEFAULT_GEMINI_LIVE_MODEL),
                reason="native_audio_duplex_opt_in",
                timeout_s=8.0,
            )

        if has_image:
            return self._pick(
                "vision",
                [
                    ("gemini", os.environ.get("GEMINI_VISION_MODEL", DEFAULT_GEMINI_VISION_MODEL), 5.0),
                    ("openrouter_claude", os.environ.get("DEEP_CLAUDE_MODEL", DEFAULT_CLAUDE_EQ_MODEL), 6.0),
                ],
                "multimodal_image_input",
            )

        if not self._adaptive_enabled():
            return self._pick("fast_voice", self._fast_voice_candidates(), "adaptive_routing_disabled")

        word_count = len(clean.split())
        needs_deep = has_complex_tools or (word_count >= 16 and bool(_DEEP_KEYWORDS_RE.search(clean))) or (
            channel != "voice" and bool(_DEEP_KEYWORDS_RE.search(clean)) and word_count >= 10
        )
        if needs_deep:
            return self._pick("deep_eq", self._deep_eq_candidates(), "deep_eq_or_multi_hop")

        return self._pick("fast_voice", self._fast_voice_candidates(), "fast_conversational_reflex")


shared_model_router = ModelRouter()
