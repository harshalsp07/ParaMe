"""Wave 5 Red-Team & multi-worker hardening tests (Dodo HMAC, Upstash Lua RL, /metrics, /ready, Turnstile, R2 purge)."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import sys
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from services.billing_dodo import (
    _verify_standard_webhook,
    create_checkout_session,
    unwrap_dodo_webhook,
)
from services.env import extract_client_ip, get_env_name, is_production
from services.redis_cache import UpstashRedisCache
from services.turnstile import MAX_TURNSTILE_TOKEN_LENGTH, verify_turnstile_token


def _sign_std_webhook(body: bytes, webhook_id: str, ts: int, secret_b64: str) -> dict[str, str]:
    key = base64.b64decode(secret_b64)
    sig_input = f"{webhook_id}.{ts}.".encode("utf-8") + body
    sig = base64.b64encode(hmac.new(key, sig_input, hashlib.sha256).digest()).decode("ascii")
    return {
        "webhook-id": webhook_id,
        "webhook-timestamp": str(ts),
        "webhook-signature": f"v1,{sig}",
    }


def test_dodo_standard_webhook_hmac_verification(monkeypatch):
    raw_secret = base64.b64encode(b"super-secret-dodo-webhook-key-32").decode("ascii")
    whsec = f"whsec_{raw_secret}"
    body = b'{"event_id":"evt_1","type":"subscription.active","data":{}}'
    now = int(time.time())
    headers = _sign_std_webhook(body, "msg_123", now, raw_secret)

    # Valid signature passes
    parsed = _verify_standard_webhook(body, headers, whsec, now=now)
    assert parsed["event_id"] == "evt_1"

    # Multi-signature rotation header passes when second entry matches
    rotated_headers = dict(headers)
    rotated_headers["webhook-signature"] = f"v1,invalidSig== {headers['webhook-signature']}"
    assert _verify_standard_webhook(body, rotated_headers, whsec, now=now)["event_id"] == "evt_1"

    # Tampered body rejected
    with pytest.raises(ValueError, match="signature"):
        _verify_standard_webhook(body + b" ", headers, whsec, now=now)

    # Wrong secret rejected
    wrong_secret = f"whsec_{base64.b64encode(b'other-secret-key-bytes-32-padded').decode('ascii')}"
    with pytest.raises(ValueError, match="signature"):
        _verify_standard_webhook(body, headers, wrong_secret, now=now)

    # Stale replay rejected (>300s)
    with pytest.raises(ValueError, match="timestamp"):
        _verify_standard_webhook(body, headers, whsec, now=now + 301)

    # Missing headers rejected
    with pytest.raises(ValueError, match="Missing"):
        _verify_standard_webhook(body, {"webhook-id": "msg_123"}, whsec, now=now)

    # unwrap_dodo_webhook works seamlessly without dodopayments SDK installed
    monkeypatch.setenv("DODO_PAYMENTS_WEBHOOK_KEY", whsec)
    assert unwrap_dodo_webhook(body, headers)["event_id"] == "evt_1"


@pytest.mark.asyncio
async def test_dodo_rest_checkout_fallback_sets_idempotency_key(monkeypatch):
    seen: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(
            {
                "url": str(request.url),
                "auth": request.headers.get("authorization"),
                "idem": request.headers.get("idempotency-key"),
                "body": json.loads(request.content.decode("utf-8")),
            }
        )
        return httpx.Response(200, json={"checkout_url": "https://checkout.dodopayments.com/s_123"})

    monkeypatch.setenv("DODO_PAYMENTS_API_KEY", "dodo_test_abc")
    monkeypatch.setenv("DODO_ENVIRONMENT", "test_mode")
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as hc:
        res = await create_checkout_session(
            product_id="pdt_pro",
            customer_email="u@example.com",
            return_url="https://parame.harshalsp.com/dashboard/billing",
            idempotency_key="idem-checkout-1",
            http_client=hc,
        )
    assert res["checkout_url"] == "https://checkout.dodopayments.com/s_123"
    assert seen[0]["url"] == "https://test.dodopayments.com/checkouts"
    assert seen[0]["auth"] == "Bearer dodo_test_abc"
    assert seen[0]["idem"] == "idem-checkout-1"


@pytest.mark.asyncio
async def test_upstash_atomic_eval_and_fallback():
    calls: list[list[Any]] = []
    mode = {"fail": False, "count": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        cmd = json.loads(request.content.decode("utf-8"))
        calls.append(cmd)
        if mode["fail"]:
            return httpx.Response(503, json={"error": "boom"})
        if cmd[0] == "PING":
            return httpx.Response(200, json={"result": "PONG"})
        if cmd[0] == "EVAL":
            mode["count"] += 1
            return httpx.Response(200, json={"result": mode["count"]})
        if cmd[0] == "GET":
            return httpx.Response(200, json={"result": str(mode["count"])})
        return httpx.Response(200, json={"result": 1})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as hc:
        cache = UpstashRedisCache(rest_url="https://example.upstash.io", rest_token="tok", client=hc)
        assert await cache.ping() == "ok"
        assert await cache.incr_sliding_window("rl:a", limit=2, window_s=60) is True
        assert await cache.incr_sliding_window("rl:a", limit=2, window_s=60) is True
        assert await cache.incr_sliding_window("rl:a", limit=2, window_s=60) is False
        assert await cache.get_counter("rl:a", window_s=60) == 3

        # Verify Lua script is used atomically in a single round-trip
        assert calls[1][0] == "EVAL"

        # Transient outage falls back cleanly to local window and marks ping degraded
        mode["fail"] = True
        assert await cache.ping() == "degraded"
        assert await cache.incr_sliding_window("rl:fallback", limit=1, window_s=60) is True
        assert await cache.incr_sliding_window("rl:fallback", limit=1, window_s=60) is False


@pytest.mark.asyncio
async def test_turnstile_length_and_action_checks(monkeypatch):
    monkeypatch.setenv("TURNSTILE_SECRET_KEY", "ts-sec")
    monkeypatch.setenv("TURNSTILE_HOSTNAMES", "parame.harshalsp.com")

    assert await verify_turnstile_token("x" * (MAX_TURNSTILE_TOKEN_LENGTH + 1)) is False

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={"success": True, "hostname": "parame.harshalsp.com", "action": "livekit_token"},
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as hc:
        assert await verify_turnstile_token("ok", expected_action="livekit_token", client=hc) is True
        assert await verify_turnstile_token("ok", expected_action="wrong_action", client=hc) is False

    seen_payloads: list[str] = []

    def inspect_handler(request: httpx.Request) -> httpx.Response:
        seen_payloads.append(request.content.decode("utf-8"))
        return httpx.Response(200, json={"success": True, "hostname": "parame.harshalsp.com"})

    monkeypatch.delenv("TURNSTILE_VERIFY_REMOTEIP", raising=False)
    async with httpx.AsyncClient(transport=httpx.MockTransport(inspect_handler)) as hc:
        assert await verify_turnstile_token("ok", remote_ip="2001:db8::1", client=hc) is True
    assert "remoteip=" not in seen_payloads[-1]

    monkeypatch.setenv("TURNSTILE_VERIFY_REMOTEIP", "1")
    async with httpx.AsyncClient(transport=httpx.MockTransport(inspect_handler)) as hc:
        assert await verify_turnstile_token("ok", remote_ip="203.0.113.7", client=hc) is True
    assert "remoteip=203.0.113.7" in seen_payloads[-1]


def test_unified_env_and_proxy_ip_helpers(monkeypatch):
    monkeypatch.delenv("ENVIRONMENT", raising=False)
    monkeypatch.delenv("NEXT_PUBLIC_APP_URL", raising=False)
    monkeypatch.setenv("ENV", "production")
    assert get_env_name() == "production"
    assert is_production(fail_closed=False) is True
    assert is_production(fail_closed=True) is True

    monkeypatch.setenv("ENVIRONMENT", "development")
    monkeypatch.setenv("ENV", "development")
    assert is_production(fail_closed=False) is False
    assert is_production(fail_closed=True) is False

    fake_req = SimpleNamespace(
        headers={"cf-connecting-ip": "203.0.113.5", "x-forwarded-for": "198.51.100.1, 10.0.0.1"},
        client=SimpleNamespace(host="172.18.0.2"),
    )
    monkeypatch.delenv("TRUST_PROXY_HEADERS", raising=False)
    assert extract_client_ip(fake_req) == "172.18.0.2"
    monkeypatch.setenv("TRUST_PROXY_HEADERS", "1")
    assert extract_client_ip(fake_req) == "203.0.113.5"


@pytest.mark.asyncio
async def test_metrics_fails_closed_in_prod_and_ready_reports_redis(monkeypatch):
    import main as main_mod

    monkeypatch.setenv("ENVIRONMENT", "production")
    monkeypatch.delenv("METRICS_AUTH_TOKEN", raising=False)
    async with AsyncClient(transport=ASGITransport(app=main_mod.app), base_url="http://test") as client:
        r_unauth = await client.get("/metrics")
        assert r_unauth.status_code == 401

        monkeypatch.setenv("METRICS_AUTH_TOKEN", "top-secret-metrics-tok")
        assert (await client.get("/metrics")).status_code == 401
        assert (await client.get("/metrics", headers={"Authorization": "Bearer wrong"})).status_code == 401
        r_ok = await client.get("/metrics", headers={"Authorization": "Bearer top-secret-metrics-tok"})
        assert r_ok.status_code == 200
        assert b"http_requests_total" in r_ok.content

    class _FakeSess:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return None

        async def execute(self, *args, **kwargs):
            return SimpleNamespace(scalar=lambda: 1)

    monkeypatch.setattr(main_mod, "AsyncSessionLocal", lambda: _FakeSess())
    async with AsyncClient(transport=ASGITransport(app=main_mod.app), base_url="http://test") as client:
        r_ready = await client.get("/ready")
        assert r_ready.status_code == 200
        assert r_ready.json()["db"] == "ok"
        assert r_ready.json()["redis"] in ("ok", "disabled", "degraded")


@pytest.mark.asyncio
async def test_device_pair_exchange_uses_distributed_redis_lockout(monkeypatch):
    from db.session import get_db
    from routers import device_auth

    calls: dict[str, int] = {"count": 0}

    class _FakeRedis:
        enabled = True

        async def get_counter(self, key: str, *, window_s: int = 300) -> int:
            return calls["count"]

        async def incr_sliding_window(self, key: str, *, limit: int, window_s: int = 60) -> bool:
            calls["count"] += 1
            return calls["count"] <= limit

        async def delete(self, key: str) -> None:
            calls["count"] = 0

    class _FakeDB:
        async def execute(self, *args, **kwargs):
            return SimpleNamespace(fetchone=lambda: None)

        async def commit(self):
            return None

    monkeypatch.setattr(device_auth, "shared_redis", _FakeRedis())
    monkeypatch.setenv("TRUST_PROXY_HEADERS", "1")
    app = FastAPI()
    app.include_router(device_auth.router)
    app.dependency_overrides[get_db] = lambda: _FakeDB()

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        headers = {"CF-Connecting-IP": "198.51.100.42"}
        for _ in range(4):
            r = await client.post("/api/device/pair/exchange", json={"code": "000000"}, headers=headers)
            assert r.status_code == 401
        r5 = await client.post("/api/device/pair/exchange", json={"code": "000000"}, headers=headers)
        assert r5.status_code == 401
        r6 = await client.post("/api/device/pair/exchange", json={"code": "000000"}, headers=headers)
        assert r6.status_code == 429


@pytest.mark.asyncio
async def test_privacy_account_delete_purges_r2_objects_when_configured(monkeypatch):
    from db.session import get_db
    from routers import privacy as privacy_router
    from services.auth import ClerkUser, require_clerk_user

    deleted_keys: list[tuple[str, str]] = []

    class _FakeStorage:
        def delete_object(self, bucket: str, key: str) -> bool:
            deleted_keys.append((bucket, key))
            return True

    class _FakeDB:
        async def execute(self, stmt, params=None):
            sql = str(stmt)
            if "FROM room_backdrops" in sql:
                return SimpleNamespace(fetchall=lambda: [SimpleNamespace(storage_key="rooms/harshal/studio.spz")])
            if "FROM audio_clips" in sql:
                return SimpleNamespace(fetchall=lambda: [SimpleNamespace(storage_key="audio/harshal/sample.wav")])
            if "FROM personas WHERE clerk_user_id" in sql:
                return SimpleNamespace(fetchall=lambda: [])
            return SimpleNamespace(fetchall=lambda: [], fetchone=lambda: None)

        async def commit(self):
            return None

    async def _fake_owner(db, handle, user):
        return SimpleNamespace(id="pid-1", tenant_id="tid-1", handle=handle)

    monkeypatch.setenv("R2_ENDPOINT", "https://r2.example.com")
    monkeypatch.setenv("R2_ACCESS_KEY_ID", "ak")
    monkeypatch.setenv("R2_SECRET_ACCESS_KEY", "sk")
    monkeypatch.setattr(privacy_router, "require_persona_owner", _fake_owner)
    monkeypatch.setattr(privacy_router, "R2Storage", lambda: _FakeStorage())

    app = FastAPI()
    app.include_router(privacy_router.router)
    app.dependency_overrides[get_db] = lambda: _FakeDB()
    app.dependency_overrides[require_clerk_user] = lambda: ClerkUser(sub="user_1", email="u@example.com")

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        r = await client.request(
            "DELETE",
            "/api/privacy/account",
            json={"handle": "harshal", "confirm_phrase": "DELETE harshal"},
        )
        assert r.status_code == 200
        body = r.json()
        assert body["deleted"] is True
        assert body["r2_objects_deleted"] == 2
        assert ("public", "rooms/harshal/studio.spz") in deleted_keys
        assert ("public", "audio/harshal/sample.wav") in deleted_keys
