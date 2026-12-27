"""Async Upstash Redis REST client with connection pooling and bounded RAM fallback."""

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

_MAX_FALLBACK_WINDOWS = 10_000
_INCR_WINDOW_LUA = (
    "local n = redis.call('INCR', KEYS[1]); "
    "if n == 1 then redis.call('EXPIRE', KEYS[1], ARGV[1]); end; "
    "return n"
)


class UpstashRedisCache:
    """Zero-socket serverless Redis REST client; falls back to bounded RAM cache offline."""

    def __init__(
        self,
        *,
        rest_url: str | None = None,
        rest_token: str | None = None,
        client: httpx.AsyncClient | None = None,
        max_fallback_entries: int = 512,
        timeout_s: float = 1.5,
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
        self._pooled_client: httpx.AsyncClient | None = None
        self._timeout_s = max(0.2, float(timeout_s))
        self._fallback = TTLCache(max_entries=max_fallback_entries)
        self._windows: dict[str, deque[float]] = {}
        self._queues: dict[str, deque[str]] = {}

    @property
    def enabled(self) -> bool:
        return bool(self._rest_url and self._rest_token)

    def _get_client(self) -> httpx.AsyncClient:
        if self._client is not None:
            return self._client
        if self._pooled_client is None or self._pooled_client.is_closed:
            self._pooled_client = httpx.AsyncClient(
                timeout=self._timeout_s,
                limits=httpx.Limits(max_connections=20, max_keepalive_connections=10, keepalive_expiry=30.0),
            )
        return self._pooled_client

    async def aclose(self) -> None:
        """Close the pooled HTTP client cleanly on shutdown."""
        if self._pooled_client is not None and not self._pooled_client.is_closed:
            await self._pooled_client.aclose()
        self._pooled_client = None

    async def _exec(self, *command: Any) -> Any:
        if not self.enabled:
            return None
        client = self._get_client()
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

    async def ping(self) -> str:
        """Return 'disabled', 'ok', or 'degraded' for readiness probes."""
        if not self.enabled:
            return "disabled"
        res = await self._exec("PING")
        return "ok" if res == "PONG" else "degraded"

    def _prune_windows(self, now: float, cutoff: float) -> None:
        if len(self._windows) <= _MAX_FALLBACK_WINDOWS:
            return
        stale = [k for k, v in self._windows.items() if not v or v[-1] <= cutoff]
        for k in stale:
            self._windows.pop(k, None)
        while len(self._windows) > _MAX_FALLBACK_WINDOWS:
            oldest_key = next(iter(self._windows))
            self._windows.pop(oldest_key, None)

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
            self._windows.pop(key, None)
            return
        self._fallback.set(key, None, ttl_s=0)
        self._windows.pop(key, None)

    async def get_counter(self, key: str, *, window_s: int = 300) -> int:
        """Read current sliding-window count without incrementing it."""
        if self.enabled:
            raw = await self._exec("GET", key)
            if raw is None:
                return 0
            try:
                return max(0, int(raw))
            except (TypeError, ValueError):
                return 0
        now = time.monotonic()
        cutoff = now - float(window_s)
        bucket = self._windows.get(key)
        if not bucket:
            return 0
        while bucket and bucket[0] <= cutoff:
            bucket.popleft()
        if not bucket:
            self._windows.pop(key, None)
            return 0
        return len(bucket)

    async def incr_sliding_window(self, key: str, *, limit: int, window_s: int = 60) -> bool:
        """Atomically increment window counter and return True if under limit."""
        ttl = max(1, int(window_s))
        if self.enabled:
            count = await self._exec("EVAL", _INCR_WINDOW_LUA, 1, key, ttl)
            if count is not None:
                try:
                    return int(count) <= limit
                except (TypeError, ValueError):
                    pass
            # Fall back to bounded local window if Redis transiently failed.

        now = time.monotonic()
        cutoff = now - float(ttl)
        bucket = self._windows.setdefault(key, deque())
        while bucket and bucket[0] <= cutoff:
            bucket.popleft()
        if len(bucket) >= limit:
            return False
        bucket.append(now)
        self._prune_windows(now, cutoff)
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
