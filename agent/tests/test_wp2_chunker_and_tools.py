"""TDD tests for WP-2 ProsodicClauseChunker, GenerationEpochTracker, and live voice tool forwarding."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import httpx
import pytest
from livekit.agents import function_tool, llm

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from agent.tts_chunker import GenerationEpochTracker, ProsodicClauseChunker
from agent.twin_llm import TwinBrainLLM, _extract_history_and_tool_results
from agent.twin_tools import TwinToolContext, build_twin_tools


def test_prosodic_clause_chunker_flushes_fast_first_chunk_and_longer_followup():
    chunker = ProsodicClauseChunker()
    # 12 words ending at a comma triggers fast first chunk (8-18w / >=12 comma).
    first = chunker.push("When you build a real time digital twin from scratch right now, ")
    assert len(first) == 1
    assert first[0].endswith(",")
    assert 8 <= len(first[0].split()) <= 18

    # Follow-up chunk waits past 15 words until sentence/clause boundary or 45w cap.
    mid = chunker.push("it needs clean acoustic gating and careful prosodic chunking, ")
    assert mid == []
    more = chunker.push("so every turn sounds relaxed, grounded, warm, and genuinely natural without rushing your listeners.")
    assert len(more) == 1
    assert len(more[0].split()) >= 16
    assert chunker.flush() is None


def test_prosodic_clause_chunker_enforces_first_chunk_hard_cap():
    chunker = ProsodicClauseChunker()
    words = " ".join(f"word{i}" for i in range(21)) + " "
    out = chunker.push(words)
    assert len(out) == 1
    assert len(out[0].split()) == 20
    assert chunker.flush() == "word20"


def test_generation_epoch_tracker_interrupt_records_spoken_prefix():
    tracker = GenerationEpochTracker()
    ep1 = tracker.start_turn()
    assert ep1 == 1
    tracker.record_spoken(ep1, "I started building ParaMe")
    tracker.record_spoken(ep1, "last summer.")
    # Stale epoch writes are ignored.
    tracker.record_spoken(0, "should not appear")

    flush_evt, interrupted_text = tracker.interrupt()
    assert flush_evt == {"type": "audio_epoch_flush", "epoch": 2}
    assert interrupted_text == "I started building ParaMe last summer. [interrupted]"
    assert tracker.active_epoch == 2


@pytest.mark.asyncio
async def test_twin_llm_forwards_tools_and_emits_function_tool_calls():
    seen_payloads: list[dict[str, Any]] = []
    published: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_payloads.append(json.loads(request.content.decode("utf-8")))
        lines = [
            json.dumps({"type": "meta", "trace_id": "tr_1", "resolved_mode": "natural"}),
            json.dumps({
                "type": "tool_call",
                "call_id": "tc_1",
                "name": "show_card",
                "arguments": {"card_type": "repo", "title": "pavtar"},
            }),
            json.dumps({"type": "card", "card_id": "c_1", "card_type": "repo", "payload": {"title": "pavtar"}, "glance_deg": 12}),
            json.dumps({"type": "token", "t": "Sure, pulling that up."}),
            json.dumps({"type": "done", "session_id": "s1", "provider": "groq", "timings_ms": {"rag_ms": 10.0, "llm_ttft_ms": 40.0}}),
        ]
        return httpx.Response(200, content=("\n".join(lines) + "\n").encode("utf-8"))

    @function_tool(name="show_card")
    async def show_card(card_type: str, title: str) -> str:
        """Show a card beside the avatar."""
        return f"shown {card_type}:{title}"

    chat_ctx = llm.ChatContext()
    chat_ctx.add_message(role="user", content="Show me the repo")
    chat_ctx.items.append(
        llm.FunctionCall(call_id="tc_prev", name="recall_memory", arguments='{"query":"kyoto"}')
    )
    chat_ctx.items.append(
        llm.FunctionCallOutput(call_id="tc_prev", output="Kyoto 2025 trip", is_error=False)
    )

    history, user_msg, tool_results = _extract_history_and_tool_results(chat_ctx)
    assert user_msg == "Show me the repo"
    assert len(tool_results) == 1
    assert tool_results[0]["call_id"] == "tc_prev"
    assert tool_results[0]["output"] == "Kyoto 2025 trip"

    async def _pub(evt: dict[str, Any]) -> None:
        published.append(evt)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        brain_llm = TwinBrainLLM(
            api_base_url="http://backend:8000",
            internal_secret="sec",
            persona_handle="harshal",
            session_id="s1",
            client=client,
            publish_data_fn=_pub,
        )
        stream = brain_llm.chat(chat_ctx=chat_ctx, tools=[show_card])
        chunks = [c async for c in stream]
        await stream.aclose()

    assert seen_payloads[0]["tools"]
    assert seen_payloads[0]["tools"][0]["name"] == "show_card"
    assert len(seen_payloads[0]["tool_results"]) == 1

    tool_chunks = [c for c in chunks if c.delta and c.delta.tool_calls]
    assert len(tool_chunks) == 1
    tc = tool_chunks[0].delta.tool_calls[0]
    assert tc.call_id == "tc_1"
    assert tc.name == "show_card"
    assert json.loads(tc.arguments) == {"card_type": "repo", "title": "pavtar"}
    assert any(p["type"] == "show_card" for p in published)


def test_build_twin_tools_registers_all_eight_live_tools():
    ctx = TwinToolContext(
        api_base_url="http://backend:8000",
        persona_handle="harshal",
        persona_id="00000000-0000-0000-0000-000000000001",
        session_id="sess-8",
        internal_secret="sec",
    )
    tools = build_twin_tools(ctx)
    names = {t.info.name if hasattr(t, "info") else getattr(t, "__name__", "") for t in tools}
    assert names == {
        "recall_memory",
        "show_photo",
        "show_card",
        "now_playing",
        "set_scene",
        "book_meeting",
        "sing",
        "request_human",
    }
