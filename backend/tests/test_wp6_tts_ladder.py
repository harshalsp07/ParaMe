"""TDD tests for WP-6 session-locked Apache-2.0 voice provider ladder."""

from __future__ import annotations

import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from services.tts import resolve_voice_ladder


def test_resolve_voice_ladder_respects_configured_providers(monkeypatch):
    monkeypatch.setenv("VOICE_T1_PROVIDER", "fish_api")
    monkeypatch.setenv("FISH_AUDIO_API_KEY", "fk-test")
    monkeypatch.delenv("ELEVENLABS_API_KEY", raising=False)
    monkeypatch.setenv("MODAL_QWEN3TTS_URL", "https://modal.test/qwen3")
    monkeypatch.setenv("VOICE_T2_PROVIDER", "kokoro")
    monkeypatch.setenv("MODAL_KOKORO_URL", "https://modal.test/kokoro")
    monkeypatch.delenv("CARTESIA_API_KEY", raising=False)

    ladder = resolve_voice_ladder()
    assert ladder == ["fish_api", "modal_qwen3tts", "kokoro", "edge"]

    monkeypatch.setenv("ELEVENLABS_API_KEY", "el-test")
    monkeypatch.setenv("CARTESIA_API_KEY", "ct-test")
    ladder_full = resolve_voice_ladder()
    assert ladder_full == ["fish_api", "elevenlabs", "modal_qwen3tts", "kokoro", "cartesia", "edge"]
