"""Reusable bounded exponential backoff with jitter for transient side-effect retries."""

from __future__ import annotations

import asyncio
import random
from collections.abc import Awaitable, Callable
from typing import TypeVar

T = TypeVar("T")


async def async_retry_with_backoff(
    operation: Callable[[], Awaitable[T]],
    *,
    attempts: int = 3,
    base_delay_s: float = 0.05,
    max_delay_s: float = 1.0,
    jitter_ratio: float = 0.2,
    retryable: tuple[type[BaseException], ...] = (Exception,),
    sleep_fn: Callable[[float], Awaitable[None]] = asyncio.sleep,
) -> T:
    """Run an async operation up to ``attempts`` times with capped exponential backoff + jitter."""
    max_attempts = max(1, int(attempts))
    last_exc: BaseException | None = None
    for attempt in range(1, max_attempts + 1):
        try:
            return await operation()
        except retryable as exc:
            last_exc = exc
            if attempt >= max_attempts:
                break
            delay = min(max_delay_s, base_delay_s * (2 ** (attempt - 1)))
            jitter = delay * jitter_ratio * random.random() if jitter_ratio > 0 else 0.0
            await sleep_fn(delay + jitter)
    assert last_exc is not None
    raise last_exc
