"""TDD tests for WP-9 FastMCP metadata/tools, Resend digest builder, and LiveKit SIP dispatch config."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
BACKEND_DIR = REPO_ROOT / "backend"
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from mcp_server import MCP_TOOL_NAMES, build_fastmcp_server
from services.digest import build_twin_brief_html, send_resend_digest
from tools.setup_livekit_phone import build_sip_dispatch_rule


def test_mcp_server_declares_expected_stateless_tools():
    assert set(MCP_TOOL_NAMES) == {
        "ask_twin",
        "get_twin_profile",
        "recall_memory",
        "reflect_persona",
        "request_human_intro",
        "retain_memory",
    }
    # Graceful return (None when optional `mcp` package is absent, FastMCP instance when installed).
    srv = build_fastmcp_server()
    if srv is not None:
        assert getattr(srv, "name", "") == "ParaMe"


def test_build_twin_brief_html_contains_stats_and_questions():
    html = build_twin_brief_html(
        display_name="Harshal",
        conversations=12,
        unanswered_questions=["Do you mentor students?"],
    )
    assert "Harshal" in html
    assert "12" in html
    assert "Do you mentor students?" in html


@pytest.mark.asyncio
async def test_send_resend_digest_skips_cleanly_when_unconfigured(monkeypatch):
    monkeypatch.delenv("RESEND_API_KEY", raising=False)
    res = await send_resend_digest(
        to_email="owner@example.com",
        subject="Daily Twin Brief",
        html="<p>Hi</p>",
    )
    assert res["sent"] is False
    assert res["reason"] == "not_configured"


def test_build_sip_dispatch_rule_enforces_max_phone_call_seconds():
    rule = build_sip_dispatch_rule(
        trunk_id="ST_test123",
        agent_name="parame-twin",
        persona_handle="harshal",
        max_call_seconds=180,
    )
    assert rule["trunk_ids"] == ["ST_test123"]
    assert rule["rule"]["dispatchRuleIndividual"]["roomPrefix"] == "sip_harshal_"
    assert rule["metadata"]["max_phone_call_seconds"] == 180
