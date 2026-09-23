"""TDD tests for WP-1 5-layer acoustic shield and Deepgram/LiveKit 1.5+ branching."""

from __future__ import annotations

import sys
import types
from pathlib import Path
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from agent.acoustic_shield import (
    SpeakerLockFilter,
    build_room_input_options,
    build_stt,
    build_turn_handling,
)


def test_speaker_lock_filter_rejects_background_and_ghost_fillers():
    flt = SpeakerLockFilter(mode="auto", multi_speaker_allowed=False)

    # First close-mic speaker locks in.
    assert flt.allow_utterance(text="Hey Harshal tell me about your work", speaker_id="speaker_0", duration_s=1.8, confidence=0.88) is True
    # Different speaker in background is blocked.
    assert flt.allow_utterance(text="And coming up on the podcast today", speaker_id="speaker_1", duration_s=2.4, confidence=0.92) is False
    # Ghost filler under 0.8s is blocked.
    assert flt.allow_utterance(text="um yeah", speaker_id="speaker_0", duration_s=0.55, confidence=0.90) is False
    # Low confidence is blocked (< 0.72 auto).
    assert flt.allow_utterance(text="hello there friend", speaker_id="speaker_0", duration_s=1.2, confidence=0.65) is False
    # Single word blip < 0.30s is blocked.
    assert flt.allow_utterance(text="wait", speaker_id="speaker_0", duration_s=0.22, confidence=0.95) is False

    # Noisy room raises confidence threshold to 0.78.
    flt.set_mode("noisy_room")
    assert flt.allow_utterance(text="what do you build", speaker_id="speaker_0", duration_s=1.2, confidence=0.75) is False
    assert flt.allow_utterance(text="what do you build", speaker_id="speaker_0", duration_s=1.2, confidence=0.82) is True

    # Push-to-talk gates strictly on ptt_active.
    flt.set_mode("push_to_talk")
    flt.set_ptt_active(False)
    assert flt.allow_utterance(text="can you hear me now", speaker_id="speaker_0", duration_s=1.5, confidence=0.95) is False
    flt.set_ptt_active(True)
    assert flt.allow_utterance(text="can you hear me now", speaker_id="speaker_0", duration_s=1.5, confidence=0.95) is True


def test_speaker_lock_filter_allows_multi_speaker_when_enabled():
    flt = SpeakerLockFilter(mode="auto", multi_speaker_allowed=True)
    assert flt.allow_utterance(text="Hello from Alice", speaker_id="speaker_0", duration_s=1.2, confidence=0.85) is True
    assert flt.allow_utterance(text="Hello from Bob too", speaker_id="speaker_1", duration_s=1.2, confidence=0.85) is True


def test_speaker_lock_filter_blocks_short_echo_during_speech_and_cooldown():
    flt = SpeakerLockFilter(mode="auto", echo_cooldown_s=0.40)
    flt.set_agent_speaking(True)
    # 1-2 word echo/noise while twin is speaking is dropped.
    assert flt.allow_utterance(text="yeah okay", duration_s=1.0, confidence=0.95) is False
    # Clear 3+ word intentional barge-in still goes through.
    assert flt.allow_utterance(text="wait hold on please", duration_s=1.1, confidence=0.95) is True
    # Right after agent stops speaking (inside 400 ms tail), short bleed is still dropped.
    flt.set_agent_speaking(False)
    assert flt.allow_utterance(text="uh huh", duration_s=1.0, confidence=0.95) is False


def test_build_turn_handling_adaptive_and_ptt_modes():
    opts = build_turn_handling("auto", livekit_mode="cloud", is_streaming_stt=True, has_cloud_creds=False)
    assert opts["endpointing"]["mode"] == "dynamic"
    assert opts["interruption"]["mode"] == "adaptive"
    assert opts["interruption"]["min_words"] == 2
    assert opts["interruption"]["resume_false_interruption"] is True
    assert opts["interruption"]["backchannel_boundary"] == (1.0, 1.0)
    assert opts["turn_detection"] == "stt"

    noisy = build_turn_handling("noisy_room", livekit_mode="selfhosted", is_streaming_stt=False, has_cloud_creds=False)
    assert noisy["endpointing"]["mode"] == "dynamic"
    assert noisy["interruption"]["min_words"] >= 3
    assert noisy["turn_detection"] == "vad"

    ptt = build_turn_handling("push_to_talk", livekit_mode="cloud", is_streaming_stt=True, has_cloud_creds=True)
    assert ptt["turn_detection"] == "manual"
    assert ptt["interruption"]["enabled"] is False


def test_build_stt_branches_flux_sttv2_and_nova3_keywords_vs_keyterm():
    flux_kwargs: dict[str, Any] = {}
    nova_keywords_kwargs: dict[str, Any] = {}
    nova_keyterm_kwargs: dict[str, Any] = {}

    class _FakeSTTv2:
        def __init__(self, *, model: str = "", language_hint: list[str] | None = None, keyterm: list[str] | None = None) -> None:
            flux_kwargs.update(model=model, language_hint=language_hint, keyterm=keyterm)

    class _FakeNovaKeywords:
        def __init__(
            self,
            *,
            model: str = "",
            language: str = "",
            enable_diarization: bool = False,
            interim_results: bool = True,
            keywords: list[tuple[str, float]] | None = None,
        ) -> None:
            nova_keywords_kwargs.update(
                model=model,
                language=language,
                enable_diarization=enable_diarization,
                interim_results=interim_results,
                keywords=keywords,
            )

    class _FakeNovaKeyterm:
        def __init__(
            self,
            *,
            model: str = "",
            language: str = "",
            enable_diarization: bool = False,
            interim_results: bool = True,
            keyterm: list[str] | None = None,
        ) -> None:
            nova_keyterm_kwargs.update(
                model=model,
                language=language,
                enable_diarization=enable_diarization,
                interim_results=interim_results,
                keyterm=keyterm,
            )

    dg_flux = types.SimpleNamespace(STTv2=_FakeSTTv2, STT=_FakeNovaKeyterm)
    stt_flux = build_stt(["Harshal", "ParaMe"], stt_mode="flux", language="multi", deepgram_mod=dg_flux)
    assert getattr(stt_flux, "_parame_provider") == "deepgram"
    assert flux_kwargs == {
        "model": "flux-general-multi",
        "language_hint": ["en", "hi"],
        "keyterm": ["Harshal", "ParaMe"],
    }

    dg_kw = types.SimpleNamespace(STT=_FakeNovaKeywords)
    stt_kw = build_stt(["Harshal", "ParaMe"], stt_mode="nova3", language="multi", deepgram_mod=dg_kw)
    assert getattr(stt_kw, "_parame_provider") == "deepgram"
    assert nova_keywords_kwargs["model"] == "nova-3"
    assert nova_keywords_kwargs["enable_diarization"] is True
    assert nova_keywords_kwargs["keywords"] == [("Harshal", 1.5), ("ParaMe", 1.5)]

    dg_kt = types.SimpleNamespace(STT=_FakeNovaKeyterm)
    stt_kt = build_stt(["Harshal"], stt_mode="nova3", language="multi", deepgram_mod=dg_kt)
    assert getattr(stt_kt, "_parame_provider") == "deepgram"
    assert nova_keyterm_kwargs["keyterm"] == ["Harshal"]


def test_build_room_input_options_gates_bvc_on_livekit_cloud():
    calls: list[str] = []

    class _FakeNC:
        @staticmethod
        def BVC() -> str:
            calls.append("BVC")
            return "bvc-web"

        @staticmethod
        def BVCTelephony() -> str:
            calls.append("BVCTelephony")
            return "bvc-tel"

    # Self-hosted SFU must NOT attach cloud-only BVC.
    selfhosted = build_room_input_options(is_telephony=False, livekit_mode="selfhosted", noise_cancellation_mod=_FakeNC)
    assert selfhosted.noise_cancellation is None
    assert calls == []

    # Cloud web attaches BVC().
    cloud_web = build_room_input_options(is_telephony=False, livekit_mode="cloud", noise_cancellation_mod=_FakeNC)
    assert cloud_web.noise_cancellation == "bvc-web"

    # Cloud telephony attaches BVCTelephony().
    cloud_tel = build_room_input_options(is_telephony=True, livekit_mode="cloud", noise_cancellation_mod=_FakeNC)
    assert cloud_tel.noise_cancellation == "bvc-tel"
    assert calls == ["BVC", "BVCTelephony"]
