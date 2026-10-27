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
