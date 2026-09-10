"""Async Upstash Redis REST client with seamless in-memory TTLCache fallback when unset."""

from __future__ import annotations

import json
import logging
import os
import time
from collections import deque
from typing import Any

import httpx

from services.ttl_cache import TTLCache

logger = logging.getLogger(__name__)


class UpstashRedisCache:
    """Zero-socket serverless Redis REST client; falls back to bounded RAM cache offline."""

    def __init__(
        self,
        *,
        rest_url: str | None = None,
        rest_token: str | None = None,
        client: httpx.AsyncClient | None = None,
        max_fallback_entries: int = 512,
    ) -> None:
        self._rest_url = (
            rest_url
            if rest_url is not None
            else os.environ.get("UPSTASH_REDIS_REST_URL", "")
        ).strip().rstrip("/")
        self._rest_token = (
            rest_token
            if rest_token is not None
            else os.environ.get("UPSTASH_REDIS_REST_TOKEN", "")
        ).strip()
        self._client = client
        self._fallback = TTLCache(max_entries=max_fallback_entries)
        self._windows: dict[str, deque[float]] = {}
        self._queues: dict[str, deque[str]] = {}

    @property
    def enabled(self) -> bool:
        return bool(self._rest_url and self._rest_token)

    async def _exec(self, *command: Any) -> Any:
        if not self.enabled:
            return None
        owns = self._client is None
        client = self._client or httpx.AsyncClient(timeout=3.0)
        try:
            resp = await client.post(
                self._rest_url,
                headers={"Authorization": f"Bearer {self._rest_token}"},
                json=list(command),
            )
            resp.raise_for_status()
            payload = resp.json()
            return payload.get("result") if isinstance(payload, dict) else None
        except Exception as exc:
            logger.warning("Upstash Redis command %s failed (%s); falling back", command[0], type(exc).__name__)
            return None
        finally:
            if owns:
                await client.aclose()

    async def get_json(self, key: str) -> Any:
        if self.enabled:
            raw = await self._exec("GET", key)
            if raw is None:
                return None
            if isinstance(raw, str):
                try:
                    return json.loads(raw)
                except ValueError:
                    return raw
            return raw
        hit, val = self._fallback.get(key)
        return val if hit else None

    async def set_json(self, key: str, value: Any, *, ttl_s: int = 60) -> None:
        encoded = json.dumps(value)
        if self.enabled:
            await self._exec("SET", key, encoded, "EX", max(1, int(ttl_s)))
            return
        self._fallback.set(key, value, ttl_s=float(ttl_s))

    async def delete(self, key: str) -> None:
        if self.enabled:
            await self._exec("DEL", key)
            return
        self._fallback.set(key, None, ttl_s=0)

    async def incr_sliding_window(self, key: str, *, limit: int, window_s: int = 60) -> bool:
        """Return True if under limit, False if rate-limited."""
        if self.enabled:
            count = await self._exec("INCR", key)
            try:
                num = int(count or 0)
            except (TypeError, ValueError):
                return True
            if num == 1:
                await self._exec("EXPIRE", key, max(1, int(window_s)))
            return num <= limit

        now = time.monotonic()
        cutoff = now - float(window_s)
        bucket = self._windows.setdefault(key, deque())
        while bucket and bucket[0] <= cutoff:
            bucket.popleft()
        if len(bucket) >= limit:
            return False
        bucket.append(now)
        return True

    async def acquire_lock(self, key: str, *, ttl_s: int = 30) -> bool:
        if self.enabled:
            res = await self._exec("SET", key, "1", "NX", "EX", max(1, int(ttl_s)))
            return res == "OK"
        hit, _val = self._fallback.get(key)
        if hit:
            return False
        self._fallback.set(key, 1, ttl_s=float(ttl_s))
        return True

    async def lpush_job(self, queue_key: str, job: dict[str, Any]) -> None:
        encoded = json.dumps(job)
        if self.enabled:
            await self._exec("LPUSH", queue_key, encoded)
            return
        self._queues.setdefault(queue_key, deque()).appendleft(encoded)

    async def rpop_job(self, queue_key: str) -> dict[str, Any] | None:
        if self.enabled:
            raw = await self._exec("RPOP", queue_key)
        else:
            q = self._queues.get(queue_key)
            raw = q.pop() if q else None
        if not raw or not isinstance(raw, str):
            return None
        try:
            parsed = json.loads(raw)
            return parsed if isinstance(parsed, dict) else None
        except ValueError:
            return None

    async def is_kill_switch_active(self, persona_id: str) -> bool:
        val = await self.get_json(f"frozen:{persona_id}")
        return bool(val)


shared_redis = UpstashRedisCache()
