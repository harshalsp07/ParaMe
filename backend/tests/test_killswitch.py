"""TDD tests for WP-8 instant persona kill-switch (<1s DB + Redis + LiveKit disconnect)."""

from __future__ import annotations

import sys
import uuid
from pathlib import Path
from typing import Any

import pytest

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from routers.killswitch import freeze_persona_state, unfreeze_persona_state
from services.redis_cache import UpstashRedisCache


@pytest.mark.asyncio
async def test_freeze_persona_flips_db_sets_redis_and_terminates_rooms():
    redis = UpstashRedisCache(rest_url="", rest_token="")
    statements: list[str] = []
    disconnected: list[str] = []

    class _FakeDb:
        async def execute(self, stmt, params=None):
            statements.append(str(stmt))

        async def commit(self):
            statements.append("COMMIT")

    async def _terminate_rooms(persona_id: str) -> int:
        disconnected.append(persona_id)
        return 2

    pid = str(uuid.uuid4())
    result = await freeze_persona_state(
        _FakeDb(),
        pid,
        redis_client=redis,
        terminate_rooms_fn=_terminate_rooms,
    )
    assert result["frozen"] is True
    assert result["rooms_terminated"] == 2
    assert await redis.is_kill_switch_active(pid) is True
    assert disconnected == [pid]
    assert any("is_public = false" in s.lower() for s in statements)
    assert "COMMIT" in statements

    unfreeze_res = await unfreeze_persona_state(_FakeDb(), pid, redis_client=redis)
    assert unfreeze_res["frozen"] is False
    assert await redis.is_kill_switch_active(pid) is False
    assert any("is_public = true" in s.lower() for s in statements)
