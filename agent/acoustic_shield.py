"""5-layer acoustic shield, speaker lock, Deepgram STT branching, and LiveKit 1.5+ turn handling."""

from __future__ import annotations

import inspect
import logging
import time
from dataclasses import dataclass, field
from typing import Any, Literal

from livekit.agents import inference
from livekit.agents.voice import room_io

logger = logging.getLogger(__name__)

NoiseMode = Literal["auto", "noisy_room", "push_to_talk"]
VALID_NOISE_MODES: frozenset[str] = frozenset({"auto", "noisy_room", "push_to_talk"})


def normalize_noise_mode(raw: str | None) -> NoiseMode:
    cleaned = (raw or "auto").strip().lower()
    if cleaned in VALID_NOISE_MODES:
        return cleaned  # type: ignore[return-value]
    return "auto"


@dataclass
class SpeakerLockFilter:
    """Rejects background speakers, ghost fillers, low-confidence blips, and un-gated PTT speech."""

    mode: NoiseMode = "auto"
    multi_speaker_allowed: bool = False
    locked_speaker_id: str | None = None
    ptt_active: bool = False
    agent_speaking: bool = False
    echo_cooldown_s: float = 0.40
    _last_agent_stopped_at: float = field(default=0.0, init=False, repr=False)

    def set_agent_speaking(self, speaking: bool) -> None:
        if self.agent_speaking and not speaking:
            self._last_agent_stopped_at = time.monotonic()
        self.agent_speaking = bool(speaking)

    def set_mode(self, mode: str) -> None:
        self.mode = normalize_noise_mode(mode)
        if self.mode != "push_to_talk":
            self.ptt_active = False

    def set_ptt_active(self, active: bool) -> None:
        self.ptt_active = bool(active)

    def reset_lock(self) -> None:
        self.locked_speaker_id = None

    def allow_utterance(
        self,
        *,
        text: str,
        speaker_id: str | None = None,
        duration_s: float = 1.0,
        confidence: float = 1.0,
    ) -> bool:
        cleaned = (text or "").strip()
        if not cleaned:
            return False

        if self.mode == "push_to_talk" and not self.ptt_active:
            return False

        words = cleaned.split()
        in_echo_tail = self.agent_speaking or (
            self._last_agent_stopped_at > 0.0
            and (time.monotonic() - self._last_agent_stopped_at) < self.echo_cooldown_s
        )
        # While agent is speaking or inside the 400 ms speaker echo tail, require >= 3 clear words
        # so ambient noise, coughs, and bleed never interrupt — while real barge-ins still work.
        if in_echo_tail and len(words) < 3:
            return False

        # Reject ultra-short single-word blips and ghost fillers.
        if len(words) == 1 and duration_s < 0.30:
            return False
        if duration_s < 0.80 and len(words) <= 2:
            return False

        min_confidence = 0.78 if self.mode == "noisy_room" else 0.72
        if confidence < min_confidence:
            return False

        if speaker_id and not self.multi_speaker_allowed:
            if self.locked_speaker_id is None:
                self.locked_speaker_id = speaker_id
            elif speaker_id != self.locked_speaker_id:
                return False

        return True


def build_turn_handling(
    mode: NoiseMode | str = "auto",
    *,
    livekit_mode: str = "cloud",
    is_streaming_stt: bool = False,
    has_cloud_creds: bool = False,
) -> dict[str, Any]:
    """Return LiveKit Agents 1.5+ TurnHandlingOptions dict tailored to acoustic mode."""
    norm_mode = normalize_noise_mode(mode)
    if norm_mode == "push_to_talk":
        return {
            "turn_detection": "manual",
            "endpointing": {"mode": "fixed", "min_delay": 0.25, "max_delay": 1.2},
            "interruption": {"enabled": False, "mode": "vad"},
        }

    if is_streaming_stt:
        turn_detection: Any = "stt"
    elif livekit_mode.strip().lower() == "cloud" and has_cloud_creds:
        turn_detection = inference.TurnDetector(version="v1", local_fallback=False)
    else:
        turn_detection = "vad"

    is_noisy = norm_mode == "noisy_room"
    return {
        "turn_detection": turn_detection,
        "endpointing": {
            "mode": "dynamic",
            "min_delay": 0.50 if is_noisy else (0.38 if is_streaming_stt else 0.45),
            "max_delay": 1.6 if is_noisy else 1.25,
        },
        "interruption": {
            "enabled": True,
            "mode": "adaptive",
            "min_words": 3 if is_noisy else 2,
            "min_duration": 0.70 if is_noisy else 0.55,
            "resume_false_interruption": True,
            "false_interruption_timeout": 0.9,
            "backchannel_boundary": (1.0, 1.0),
        },
    }


def _set_provider_tag(stt_obj: Any, provider: str) -> None:
    try:
        stt_obj._parame_provider = provider
    except (AttributeError, TypeError):
        pass


def build_stt(
    persona_keyterms: list[str],
    stt_mode: str = "nova3",
    *,
    language: str = "multi",
    deepgram_mod: Any = None,
) -> Any:
    """Build Deepgram STTv2 (Flux) or STT (Nova-3) using signature inspection."""
    if deepgram_mod is None:
        try:
            from livekit.plugins import deepgram as deepgram_mod  # type: ignore[no-redef]
        except Exception as exc:  # pragma: no cover - optional dependency
            raise RuntimeError("livekit-plugins-deepgram is not installed") from exc

    norm_mode = (stt_mode or "nova3").strip().lower()
    if norm_mode == "flux" and hasattr(deepgram_mod, "STTv2"):
        hints = ["en", "hi"] if language.strip().lower() == "multi" else [language.split("-")[0].lower()]
        flux_kwargs: dict[str, Any] = {
            "model": "flux-general-multi" if len(hints) > 1 or hints == ["multi"] else "flux-general-en",
            "language_hint": hints,
        }
        if persona_keyterms:
            flux_kwargs["keyterm"] = persona_keyterms
        try:
            params = inspect.signature(deepgram_mod.STTv2).parameters
        except (TypeError, ValueError):
            params = {}
        has_var_kw = any(p.kind is inspect.Parameter.VAR_KEYWORD for p in params.values())
        if params and not has_var_kw:
            flux_kwargs = {k: v for k, v in flux_kwargs.items() if k in params}
        stt_obj = deepgram_mod.STTv2(**flux_kwargs)
        _set_provider_tag(stt_obj, "deepgram")
        return stt_obj

    dg_kwargs: dict[str, Any] = {
        "model": "nova-3",
        "language": language,
        "enable_diarization": True,
        "interim_results": True,
        "smart_format": True,
        "punctuate": True,
        "no_delay": True,
        "filler_words": False,
        "vad_events": True,
        "endpointing_ms": 350,
        "utterance_end_ms": 1000,
    }
    try:
        params = inspect.signature(deepgram_mod.STT).parameters
    except (TypeError, ValueError):
        params = {}
    has_var_kw = any(p.kind is inspect.Parameter.VAR_KEYWORD for p in params.values())
    if persona_keyterms:
        if "keyterm" in params or (not params and not has_var_kw) or (has_var_kw and "keywords" not in params):
            dg_kwargs["keyterm"] = persona_keyterms
        elif "keywords" in params:
            dg_kwargs["keywords"] = [(term, 1.5) for term in persona_keyterms]
    if params and not has_var_kw:
        dg_kwargs = {k: v for k, v in dg_kwargs.items() if k in params}
    stt_obj = deepgram_mod.STT(**dg_kwargs)
    _set_provider_tag(stt_obj, "deepgram")
    return stt_obj


def build_room_input_options(
    *,
    is_telephony: bool = False,
    livekit_mode: str = "cloud",
    noise_cancellation_mod: Any = None,
) -> room_io.RoomInputOptions:
    """Attach cloud-only BVC / BVCTelephony strictly when LIVEKIT_MODE == 'cloud'."""
    nc_opts = None
    if livekit_mode.strip().lower() == "cloud":
        mod = noise_cancellation_mod
        if mod is None:
            try:
                from livekit.plugins import noise_cancellation as mod  # type: ignore[assignment]
            except Exception:  # pragma: no cover - optional dependency
                mod = None
        if mod is not None:
            try:
                nc_opts = mod.BVCTelephony() if is_telephony else mod.BVC()
            except Exception as exc:
                logger.warning("Failed to initialize LiveKit cloud BVC (%s)", type(exc).__name__)
                nc_opts = None
    return room_io.RoomInputOptions(noise_cancellation=nc_opts)
