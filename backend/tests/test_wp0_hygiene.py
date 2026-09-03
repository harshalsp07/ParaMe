"""WP-0 hygiene checks: ADMIN_USER_IDS fallback and GEMINI_MODEL validation."""

from __future__ import annotations

import logging
import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from routers.internal import _can_view_deployment_spend
from services.brain import DEFAULT_GEMINI_MODEL, validate_gemini_model


def test_admin_user_ids_takes_precedence_over_legacy_clerk_env(monkeypatch):
    monkeypatch.setenv("ADMIN_USER_IDS", "user_new_admin")
    monkeypatch.setenv("ADMIN_CLERK_USER_IDS", "user_old_admin")

    assert _can_view_deployment_spend("user_new_admin") is True
    assert _can_view_deployment_spend("user_old_admin") is False


def test_admin_clerk_user_ids_fallback_when_admin_user_ids_unset(monkeypatch):
    monkeypatch.delenv("ADMIN_USER_IDS", raising=False)
    monkeypatch.setenv("ADMIN_CLERK_USER_IDS", "user_old_admin")

    assert _can_view_deployment_spend("user_old_admin") is True
    assert _can_view_deployment_spend("user_other") is False


def test_validate_gemini_model_warns_on_deprecated_or_blank(caplog):
    with caplog.at_level(logging.WARNING):
        assert validate_gemini_model("   ") == DEFAULT_GEMINI_MODEL
    assert any("GEMINI_MODEL" in rec.message for rec in caplog.records)

    caplog.clear()
    with caplog.at_level(logging.WARNING):
        assert validate_gemini_model("gemini-1.5-flash") == "gemini-1.5-flash"
    assert any("deprecated" in rec.message.lower() or "retired" in rec.message.lower() for rec in caplog.records)
