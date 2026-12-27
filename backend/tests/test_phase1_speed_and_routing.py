"""TDD tests for Phase 1: 4-lane model_router, style_dna, cf_workers_ai, prefetch, and packed visemes."""

from __future__ import annotations

import struct
import sys
import uuid
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))


def test_model_router_selects_all_4_lanes_and_circuit_breaks(monkeypatch):
    from services.model_router import ModelRouter

    monkeypatch.setenv("ADAPTIVE_MODEL_ROUTING", "true")
    monkeypatch.setenv("GROQ_API_KEY", "gsk_test")
    monkeypatch.setenv("GEMINI_API_KEY", "gem_test")
    monkeypatch.setenv("OPENROUTER_API_KEY", "or_test")
    monkeypatch.setenv("GEMINI_LIVE_ENABLED", "1")

    router = ModelRouter()
    # Lane 1: natural fast voice reflex
    d1 = router.route("Hey! How's your day going?", channel="voice")
    assert d1.lane == "fast_voice"
    assert d1.provider == "groq"

    # Lane 2: deep emotional / storytelling / songwriting / multi-hop memory
    d2 = router.route(
        "Write a heartfelt song verse comparing my 2022 college startup failure with what I learned this year.",
        channel="web",
    )
    assert d2.lane == "deep_eq"
    assert d2.provider in ("openrouter_claude", "gemini")

    # Lane 3: vision multimodal
    d3 = router.route("What is in this photo?", channel="web", has_image=True)
    assert d3.lane == "vision"
    assert d3.provider == "gemini"

    # Lane 4: opt-in native duplex
    d4 = router.route("Let's talk live", channel="voice", prefer_duplex=True)
    assert d4.lane == "duplex"
    assert d4.provider == "gemini_live"

    # Circuit breaker trips after 3 consecutive failures on groq and fails over cleanly.
    router.record_failure("groq")
    router.record_failure("groq")
    router.record_failure("groq")
    d_fallback = router.route("Yo what's up?", channel="voice")
    assert d_fallback.provider != "groq"


def test_style_dna_builds_compact_card_and_bans_ai_slop():
    from services.style_dna import build_style_dna, render_style_dna_prompt

    samples = [
        "Honestly yaar, ship the tiny slice first and measure it! Overengineering kills weekends.",
        "Wait, let's check the numbers before guessing—if p50 is > 300ms, we fix the hot path.",
        "No fluff, no corporate buzzwords. Keep it sharp and real.",
    ]
    dna = build_style_dna(samples, display_name="Harshal")
    assert dna["avg_words_per_sentence"] > 0
    assert dna["hinglish_ratio"] > 0
    assert "delve" in [w.lower() for w in dna["banned_ai_slop"]]
    prompt = render_style_dna_prompt(dna)
    assert "VOICE-PRINT STYLE DNA" in prompt
    assert "Harshal" in prompt
    assert len(prompt) <= 1200  # compact ~180 tokens


@pytest.mark.asyncio
async def test_cf_workers_ai_disabled_gracefully_and_calls_rest_when_enabled(monkeypatch):
    from services.cf_workers_ai import CFWorkersAIClient

    disabled = CFWorkersAIClient(account_id="", api_token="")
    assert disabled.enabled is False
    assert await disabled.summarize("hello world") is None

    captured: list[tuple[str, dict]] = []

    async def fake_post(url: str, headers: dict, json_body: dict):
        captured.append((url, json_body))
        return {"success": True, "result": {"response": "Concise summary."}}

    enabled = CFWorkersAIClient(
        account_id="acct123",
        api_token="tok_abc",
        post_fn=fake_post,
    )
    assert enabled.enabled is True
    out = await enabled.summarize("Long conversation transcript...")
    assert out == "Concise summary."
    assert "acct123/ai/run/" in captured[0][0]


def test_pack_visemes_float32_produces_exact_aligned_binary():
    from services.visemes import generate_viseme_track, pack_visemes_float32

    track = generate_viseme_track("Hello world!", fps=30, duration_s=0.5, mood="happy")
    buf = pack_visemes_float32(track)
    assert len(buf) > 0
    # 53 float32 values per frame (52 ARKit + 1 head pitch) = 212 bytes per frame
    assert len(buf) % (53 * 4) == 0
    n_frames = len(buf) // (53 * 4)
    assert n_frames == len(track["frames"])
    unpacked = struct.unpack(f"<{53}f", buf[: 53 * 4])
    assert all(0.0 <= v <= 1.0 for v in unpacked[:52])


@pytest.mark.asyncio
async def test_internal_brain_prefetch_stores_bounded_redis_context(monkeypatch):
    from routers import internal as internal_router

    monkeypatch.setenv("INTERNAL_API_SECRET", "pref-secret-123")
    stored: dict[str, tuple[dict, int]] = {}

    async def fake_set_json(key: str, value: dict, *, ttl_s: int = 60):
        stored[key] = (value, ttl_s)

    monkeypatch.setattr(internal_router.shared_redis, "set_json", fake_set_json)
    from services.rag import MemoryHit

    monkeypatch.setattr(
        internal_router,
        "recall_memories",
        AsyncMock(
            return_value={
                "hits": [
                    MemoryHit(
                        id="m1",
                        narrative_text="Built ParaMe in 2026",
                        source_type="manual",
                        media_url=None,
                        metadata={},
                        captured_at="2026-12-01",
                        score=0.9,
                    )
                ],
                "is_low_confidence": False,
            }
        ),
    )
    monkeypatch.setattr(
        internal_router,
        "load_identity_context_block",
        AsyncMock(return_value={"text": "Builder from India", "scene_titles": []}),
    )

    class _FakeDB:
        async def execute(self, stmt, params=None):
            return SimpleNamespace(
                fetchone=lambda: SimpleNamespace(
                    id=uuid.uuid4(),
                    handle="harshal",
                    tenant_id=uuid.uuid4(),
                    display_name="Harshal",
                    style_dna={"tone": "direct"},
                )
            )

    app = FastAPI()
    app.include_router(internal_router.router)
    app.dependency_overrides[internal_router.get_db] = lambda: _FakeDB()

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        unauth = await client.post(
            "/internal/brain/prefetch",
            json={"persona_handle": "harshal", "session_id": "s1", "partial_transcript": "tell me about parame"},
        )
        assert unauth.status_code == 401

        res = await client.post(
            "/internal/brain/prefetch",
            headers={"X-Internal-Secret": "pref-secret-123"},
            json={"persona_handle": "harshal", "session_id": "s1", "partial_transcript": "tell me about parame"},
        )
        assert res.status_code == 200
        body = res.json()
        assert body["cached"] is True
        assert body["cache_key"].startswith("prefetch:s1:")
        assert body["ttl_s"] == 8
        assert body["cache_key"] in stored
        assert stored[body["cache_key"]][1] == 8
