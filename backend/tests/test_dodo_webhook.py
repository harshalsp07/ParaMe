"""TDD tests for WP-8 Dodo Payments raw-byte webhook unwrap and usage_events.ingest metering."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

import pytest

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from services.billing_dodo import ingest_voice_minute_usage, unwrap_dodo_webhook


def test_unwrap_dodo_webhook_passes_exact_raw_bytes_to_sdk():
    seen: dict[str, Any] = {}

    class _FakeWebhooks:
        def unwrap(self, raw_body: bytes, *, headers: dict[str, str]):
            seen["raw_body"] = raw_body
            seen["headers"] = headers
            return {"event_id": "evt_1", "type": "subscription.active"}

    class _FakeClient:
        webhooks = _FakeWebhooks()

    payload = b'{"type":  "subscription.active"}'
    event = unwrap_dodo_webhook(
        payload,
        {"webhook-id": "w_1", "webhook-signature": "sig"},
        client=_FakeClient(),
    )
    assert seen["raw_body"] == payload
    assert isinstance(seen["raw_body"], bytes)
    assert event["event_id"] == "evt_1"


@pytest.mark.asyncio
async def test_ingest_voice_minute_usage_calls_exact_dodo_method():
    captured: list[dict[str, Any]] = []

    class _FakeUsageEvents:
        async def ingest(self, *, events: list[dict[str, Any]]):
            captured.extend(events)
            return {"ingested_count": len(events)}

    class _FakeClient:
        usage_events = _FakeUsageEvents()

    res = await ingest_voice_minute_usage(
        event_id="sess-42",
        customer_id="cust_99",
        minutes=2.5,
        client=_FakeClient(),
    )
    assert res["ingested_count"] == 1
    assert captured == [
        {
            "event_id": "sess-42",
            "customer_id": "cust_99",
            "event_name": "voice.minute",
            "metadata": {"minutes": 2.5},
        }
    ]


@pytest.mark.asyncio
async def test_dodo_webhook_route_updates_tenant_plan_and_is_idempotent(monkeypatch):
    from types import SimpleNamespace

    from fastapi import FastAPI
    from httpx import ASGITransport, AsyncClient

    from db.session import get_db
    from routers import billing as billing_router

    monkeypatch.setenv("DODO_PAYMENTS_WEBHOOK_KEY", "whsec_test")
    events_seen: set[str] = set()
    tenants: dict[str, dict[str, Any]] = {}

    class _FakeDB:
        async def execute(self, stmt, params=None):
            sql = str(stmt)
            p = dict(params or {})
            if "INSERT INTO billing_webhook_events" in sql:
                eid = p["event_id"]
                if eid in events_seen:
                    return SimpleNamespace(fetchone=lambda: None)
                events_seen.add(eid)
                return SimpleNamespace(fetchone=lambda: SimpleNamespace(event_id=eid))
            if "INSERT INTO tenants" in sql:
                owner = p["owner_user_id"]
                existing = tenants.get(owner, {})
                tenants[owner] = {
                    "plan_tier": p["plan_tier"],
                    "dodo_customer_id": p["customer_id"] or existing.get("dodo_customer_id"),
                }
                return SimpleNamespace(fetchone=lambda: SimpleNamespace(id="t1"))
            if "UPDATE tenants" in sql:
                for row in tenants.values():
                    if row.get("dodo_customer_id") == p["customer_id"]:
                        row["plan_tier"] = p["plan_tier"]
                        return SimpleNamespace(fetchone=lambda: SimpleNamespace(id="t1"))
                return SimpleNamespace(fetchone=lambda: None)
            return SimpleNamespace(fetchone=lambda: None)

        async def commit(self):
            return None

    active_evt = {
        "event_id": "evt_act_1",
        "type": "subscription.active",
        "data": {"customer_id": "cust_1", "metadata": {"clerk_user_id": "user_42"}},
    }
    cancel_evt = {
        "event_id": "evt_can_1",
        "type": "subscription.cancelled",
        "data": {"customer_id": "cust_1"},
    }

    current_event: dict[str, Any] = active_evt
    monkeypatch.setattr(billing_router, "unwrap_dodo_webhook", lambda raw, headers: current_event)

    app = FastAPI()
    app.include_router(billing_router.router)
    app.dependency_overrides[get_db] = lambda: _FakeDB()

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        r1 = await client.post("/api/billing/webhooks/dodo", content=b"{}")
        assert r1.status_code == 200
        assert r1.json() == {"received": True, "duplicate": False, "plan_updated": True}
        assert tenants["user_42"] == {"plan_tier": "pro", "dodo_customer_id": "cust_1"}

        # Duplicate event must not re-apply
        r_dup = await client.post("/api/billing/webhooks/dodo", content=b"{}")
        assert r_dup.status_code == 200
        assert r_dup.json() == {"received": True, "duplicate": True, "plan_updated": False}

        # Cancellation by customer_id downgrades back to free
        current_event = cancel_evt
        r_cancel = await client.post("/api/billing/webhooks/dodo", content=b"{}")
        assert r_cancel.status_code == 200
        assert r_cancel.json() == {"received": True, "duplicate": False, "plan_updated": True}
        assert tenants["user_42"]["plan_tier"] == "free"
