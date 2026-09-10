"""TDD tests for WP-8 EU AI Act Art. 50 biometric consent challenge, ECAPA gate, and 403 enforcement."""

from __future__ import annotations

import sys
import uuid
from pathlib import Path

import pytest
from fastapi import HTTPException

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from services.consent import (
    CONSENT_COSINE_THRESHOLD,
    compute_consent_hash,
    issue_consent_challenge,
    verify_consent_score,
)
from services.redis_cache import UpstashRedisCache


@pytest.mark.asyncio
async def test_issue_consent_challenge_stores_nonce_with_5min_ttl():
    redis = UpstashRedisCache(rest_url="", rest_token="")
    challenge = await issue_consent_challenge("persona-1", redis_client=redis)
    assert challenge["ttl_s"] == 300
    assert challenge["nonce"] in challenge["phrase"]
    stored = await redis.get_json(f"consent_nonce:persona-1")
    assert stored["nonce"] == challenge["nonce"]


def test_verify_consent_score_rejects_below_065_and_hashes_sha256():
    assert CONSENT_COSINE_THRESHOLD == 0.65
    with pytest.raises(HTTPException) as exc:
        verify_consent_score(0.58)
    assert exc.value.status_code == 403
    assert exc.value.detail == "CONSENT_MISMATCH"

    assert verify_consent_score(0.71) is True
    digest = compute_consent_hash("persona-1", "nonce-abc", "audio-sha", 0.71)
    assert len(digest) == 64


@pytest.mark.asyncio
async def test_consent_verify_rejects_client_without_internal_secret_and_status_uses_verified_at(monkeypatch):
    from datetime import datetime, timezone
    from types import SimpleNamespace

    from fastapi import FastAPI
    from httpx import ASGITransport, AsyncClient

    from db.session import get_db
    from routers import consent as consent_router
    from services.auth import ClerkUser, require_clerk_user
    from services.redis_cache import shared_redis

    pid = uuid.uuid4()
    tid = uuid.uuid4()
    now = datetime.now(timezone.utc)
    seen_sql: list[str] = []

    class _FakeDB:
        async def execute(self, stmt, params=None):
            s = str(stmt)
            seen_sql.append(s)
            if "FROM personas" in s:
                return SimpleNamespace(
                    fetchone=lambda: SimpleNamespace(
                        id=pid,
                        tenant_id=tid,
                        clerk_user_id="owner_1",
                        handle="harshal",
                        consent_verified_at=now,
                    )
                )
            if "FROM consent_ledger" in s:
                return SimpleNamespace(
                    fetchone=lambda: SimpleNamespace(
                        ledger_hash="a" * 64,
                        cosine_score=0.82,
                        verified_at=now,
                    )
                )
            return SimpleNamespace(fetchone=lambda: None)

        async def commit(self):
            return None

    app = FastAPI()
    app.include_router(consent_router.router)
    app.dependency_overrides[get_db] = lambda: _FakeDB()
    app.dependency_overrides[require_clerk_user] = lambda: ClerkUser(sub="owner_1", email="o@test")

    await shared_redis.set_json(f"consent_nonce:{pid}", {"nonce": "ABCD1234"}, ttl_s=300)
    payload = {
        "persona_handle": "harshal",
        "nonce": "ABCD1234",
        "audio_sha256": "b" * 64,
        "cosine_score": 0.99,
    }

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        monkeypatch.delenv("INTERNAL_API_SECRET", raising=False)
        r_unset = await client.post("/api/consent/verify", json=payload)
        assert r_unset.status_code == 503

        monkeypatch.setenv("INTERNAL_API_SECRET", "internal-consent-secret")
        r_spoof = await client.post("/api/consent/verify", json=payload)
        assert r_spoof.status_code == 401

        r_ok = await client.post(
            "/api/consent/verify",
            json=payload,
            headers={"X-Internal-Secret": "internal-consent-secret"},
        )
        assert r_ok.status_code == 200
        assert r_ok.json()["status"] == "verified"

        r_status = await client.get("/api/consent/status?handle=harshal")
        assert r_status.status_code == 200
        body = r_status.json()
        assert body["verified"] is True
        assert body["latest_ledger"]["verified_at"] is not None
        assert body["latest_ledger"]["created_at"] == body["latest_ledger"]["verified_at"]

    ledger_select = next(s for s in seen_sql if "FROM consent_ledger" in s)
    assert "verified_at" in ledger_select
    assert "created_at" not in ledger_select
