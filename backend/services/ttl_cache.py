"""Lightweight bounded in-memory TTL cache scoped by DB engine/bind."""

from __future__ import annotations

import time
from collections import OrderedDict
from typing import Any

MAX_ENTRIES = 512


class TTLCache:
    """Small LRU-evicting TTL cache safe for single-worker asyncio FastAPI."""

    def __init__(self, max_entries: int = MAX_ENTRIES) -> None:
        self._max_entries = max(1, max_entries)
        self._items: OrderedDict[Any, tuple[float, Any]] = OrderedDict()

    def get(self, key: Any) -> tuple[bool, Any]:
        entry = self._items.get(key)
        if entry is None:
            return False, None
        expires_at, value = entry
        if time.monotonic() >= expires_at:
            self._items.pop(key, None)
            return False, None
        self._items.move_to_end(key)
        return True, value

    def set(self, key: Any, value: Any, ttl_s: float) -> None:
        if ttl_s <= 0:
            self._items.pop(key, None)
            return
        expires_at = time.monotonic() + ttl_s
        self._items[key] = (expires_at, value)
        self._items.move_to_end(key)
        while len(self._items) > self._max_entries:
            self._items.popitem(last=False)

    def invalidate_where(self, predicate) -> None:
        for key in list(self._items.keys()):
            if predicate(key):
                self._items.pop(key, None)

    def clear(self) -> None:
        self._items.clear()


def bind_cache_key(db: Any) -> int | None:
    """Return a cache scope key for real SQLAlchemy sessions; None skips caching in fake DB tests."""
    get_bind = getattr(db, "get_bind", None)
    if not callable(get_bind):
        return None
    try:
        bind = get_bind()
    except Exception:
        return None
    return id(bind) if bind is not None else None


public_cache = TTLCache(max_entries=512)
