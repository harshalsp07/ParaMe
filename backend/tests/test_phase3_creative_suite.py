"""Tests for Phase 3 creative suite: Live Pulse privacy, Whisper co-pilot, and routers."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))


def test_live_pulse_strips_calendar_titles_and_caps_voice_memos():
    from services.live_pulse import sanitize_pulse_payload

    cal = sanitize_pulse_payload("calendar_busy", {"busy": True, "title": "Secret M&A Call", "attendees": ["ceo@acme.com"]})
    assert cal == {"busy": True}

    memo = sanitize_pulse_payload("voice_memo", {"audio_r2_key": "pulse/h/m.ogg", "caption": "Quick note", "duration_s": 90})
    assert memo["duration_s"] == 15.0

    sp = sanitize_pulse_payload("spotify_status", {"track": "Midnight City", "artist": "M83", "is_playing": True})
    assert sp["is_playing"] is True


def test_whisper_copilot_returns_bounded_suggestions_and_attestation_flag():
    from services.whisper_copilot import build_whisper_payload

    payload = build_whisper_payload(
        session_id="sess_1",
        visitor_message="Can we talk about pricing?",
        relationship={"familiarity_score": 0.72, "interaction_count": 4, "relationship_notes": "Warm lead"},
        emotion_label="curious",
        eot_prob=0.91,
        display_name="Harshal",
        verified_live_human=True,
    )
    assert payload["type"] == "whisper"
    assert len(payload["suggestions"]) == 2
    assert payload["verified_live_human"] is True
    assert payload["familiarity_score"] == 0.72
    assert payload["interaction_count"] == 4


def test_phase3_migrations_have_rls_and_parame_app_grants():
    for fname in (
        "0015_twin_3d_assets_and_wardrobe.sql",
        "0016_interactive_postcards.sql",
        "0017_multi_twin_stages.sql",
        "0018_live_pulse_presence.sql",
    ):
        sql = (BACKEND_DIR / "db" / "migrations" / fname).read_text(encoding="utf-8")
        assert "ENABLE ROW LEVEL SECURITY" in sql
        assert "TO parame_app" in sql
