"""Tests for persona-aware opening greeting with honest AI twin disclosure."""

from __future__ import annotations

import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from agent.main import build_opening_greeting


def test_build_opening_greeting_respects_custom_and_discloses_ai():
    g = build_opening_greeting({"voice_config": {"greeting": "Welcome to the workshop!"}}, "Harshal")
    assert "Welcome to the workshop!" in g
    assert "AI twin" in g

    g_already = build_opening_greeting(
        {"voice_config": {"greeting": "Hey, I'm Harshal's AI twin — ready to brainstorm?"}},
        "Harshal",
    )
    assert g_already == "Hey, I'm Harshal's AI twin — ready to brainstorm?"


def test_build_opening_greeting_default_is_conversational_and_honest():
    g = build_opening_greeting({"bio": "Building fast 3D tools in Rust."}, "Harshal")
    assert "AI twin" in g
    assert "What would you like to talk about?" not in g


def test_parse_dispatch_context_extracts_visitor_id_safely():
    from agent.main import parse_dispatch_context, parse_dispatch_metadata

    h, sid, vid = parse_dispatch_context(
        '{"persona_handle":"Harshal","session_id":"s-42","visitor_id":"v-abc"}',
        default_handle="fallback",
        default_session_id="def",
    )
    assert (h, sid, vid) == ("harshal", "s-42", "v-abc")

    # Legacy 2-tuple wrapper remains compatible
    assert parse_dispatch_metadata(
        '{"persona_handle":"Harshal","session_id":"s-42","visitor_id":"v-abc"}',
        default_handle="fallback",
        default_session_id="def",
    ) == ("harshal", "s-42")
