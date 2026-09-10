"""TDD tests for WP-3 Upstash Redis REST cache, Turnstile guard, Cloudflare AI Gateway, and telemetry."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import httpx
import pytest

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from services.redis_cache import UpstashRedisCache
from services.telemetry import TelemetryShipper
from services.turnstile import verify_turnstile_token


@pytest.mark.asyncio
async def test_upstash_redis_cache_falls_back_cleanly_when_unset(monkeypatch):
    monkeypatch.delenv("UPSTASH_REDIS_REST_URL", raising=False)
    monkeypatch.delenv("UPSTASH_REDIS_REST_TOKEN", raising=False)
    cache = UpstashRedisCache()
    assert cache.enabled is False

    await cache.set_json("k1", {"hello": "world"}, ttl_s=60)
    assert await cache.get_json("k1") == {"hello": "world"}

    assert await cache.incr_sliding_window("rl:ip1", limit=2, window_s=60) is True
    assert await cache.incr_sliding_window("rl:ip1", limit=2, window_s=60) is True
    assert await cache.incr_sliding_window("rl:ip1", limit=2, window_s=60) is False

    assert await cache.acquire_lock("warm:harshal", ttl_s=30) is True
    assert await cache.acquire_lock("warm:harshal", ttl_s=30) is False

    await cache.lpush_job("q:mem", {"text": "moved to Tokyo"})
    assert await cache.rpop_job("q:mem") == {"text": "moved to Tokyo"}
    assert await cache.rpop_job("q:mem") is None

    assert await cache.is_kill_switch_active("persona-1") is False
    await cache.set_json("frozen:persona-1", 1, ttl_s=300)
    assert await cache.is_kill_switch_active("persona-1") is True


@pytest.mark.asyncio
async def test_upstash_redis_cache_calls_rest_pipeline_when_configured():
    seen: list[dict[str, object]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(
            {
                "url": str(request.url),
                "auth": request.headers.get("authorization"),
                "body": json.loads(request.content.decode("utf-8")),
            }
        )
        return httpx.Response(200, json={"result": json.dumps({"ok": True})})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        cache = UpstashRedisCache(
            rest_url="https://example.upstash.io",
            rest_token="tok-123",
            client=client,
        )
        assert cache.enabled is True
        val = await cache.get_json("k1")
        assert val == {"ok": True}
    assert seen[0]["auth"] == "Bearer tok-123"
    assert seen[0]["body"] == ["GET", "k1"]


@pytest.mark.asyncio
async def test_turnstile_noop_when_unset_and_verifies_when_configured(monkeypatch):
    monkeypatch.delenv("TURNSTILE_SECRET_KEY", raising=False)
    assert await verify_turnstile_token(None) is True

    monkeypatch.setenv("TURNSTILE_SECRET_KEY", "ts-secret")
    assert await verify_turnstile_token("") is False

    def ok_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"success": True})

    def fail_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"success": False})

    async with httpx.AsyncClient(transport=httpx.MockTransport(ok_handler)) as client:
        assert await verify_turnstile_token("tok-ok", client=client) is True
    async with httpx.AsyncClient(transport=httpx.MockTransport(fail_handler)) as client:
        assert await verify_turnstile_token("tok-bad", client=client) is False


@pytest.mark.asyncio
async def test_telemetry_shipper_drops_safely_when_queue_full_and_flushes_axiom():
    shipped: list[list[dict[str, object]]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        rows = [json.loads(line) for line in request.content.decode("utf-8").splitlines() if line.strip()]
        shipped.append(rows)
        return httpx.Response(200, json={"ingested": len(rows)})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        shipper = TelemetryShipper(
            max_queue_size=2,
            axiom_token="ax-tok",
            axiom_dataset="parame",
            client=client,
        )
        assert shipper.emit_log({"event": "e1"}) is True
        assert shipper.emit_log({"event": "e2"}) is True
        assert shipper.emit_log({"event": "e3"}) is False  # bounded drop, never blocks
        flushed = await shipper.flush_once()
        assert flushed == 2
    assert len(shipped[0]) == 2
    assert shipped[0][0]["event"] == "e1"
