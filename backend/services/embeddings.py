"""Gemini embeddings service using the modern google-genai SDK."""

from __future__ import annotations

import asyncio
import inspect
import logging
import math
import os
import time
from collections import OrderedDict
from typing import Any, Sequence

from google import genai
from google.genai import types

logger = logging.getLogger(__name__)

EMBEDDING_MODEL = "gemini-embedding-001"
EMBEDDING_DIMENSIONS = 768
EMBED_CACHE_MAX_ENTRIES = 256
EMBED_CACHE_TTL_S = 300.0
DEFAULT_QUERY_EMBED_TIMEOUT_S = 0.6

_REAL_GENAI_CLIENT = genai.Client
_client_cache: dict[tuple[str, int], Any] = {}
_embedding_cache: OrderedDict[tuple[str, str], tuple[float, list[float]]] = OrderedDict()


def reset_embedding_cache() -> None:
    """Clear the in-memory query embedding LRU cache (primarily for tests)."""
    _embedding_cache.clear()


def _cache_get(key: tuple[str, str]) -> list[float] | None:
    entry = _embedding_cache.get(key)
    if entry is None:
        return None
    expires_at, vector = entry
    if time.monotonic() >= expires_at:
        _embedding_cache.pop(key, None)
        return None
    _embedding_cache.move_to_end(key)
    return list(vector)


def _cache_set(key: tuple[str, str], vector: list[float]) -> None:
    _embedding_cache[key] = (time.monotonic() + EMBED_CACHE_TTL_S, list(vector))
    _embedding_cache.move_to_end(key)
    while len(_embedding_cache) > EMBED_CACHE_MAX_ENTRIES:
        _embedding_cache.popitem(last=False)


def validate_embedding(values: Sequence[Any] | None) -> list[float] | None:
    """Validate and coerce an embedding vector to 768 finite floats."""
    if values is None:
        return None
    if len(values) != EMBEDDING_DIMENSIONS:
        logger.warning(
            "Embedding dimension mismatch: expected %d, got %d",
            EMBEDDING_DIMENSIONS,
            len(values),
        )
        return None

    result: list[float] = []
    for item in values:
        if isinstance(item, bool):
            logger.warning("Embedding contains boolean value; rejecting vector")
            return None
        try:
            num = float(item)
        except (TypeError, ValueError):
            logger.warning("Embedding contains non-numeric value; rejecting vector")
            return None
        if not math.isfinite(num):
            logger.warning("Embedding contains non-finite value; rejecting vector")
            return None
        result.append(num)

    return result


async def _maybe_aclose(client: Any) -> None:
    aio = getattr(client, "aio", None)
    aclose = getattr(aio, "aclose", None)
    if callable(aclose):
        try:
            maybe_coro = aclose()
            if inspect.isawaitable(maybe_coro):
                await maybe_coro
        except Exception:
            logger.debug("Failed to close google-genai async client", exc_info=True)


async def embed_text(
    text: str,
    task_type: str = "RETRIEVAL_QUERY",
    *,
    timeout_s: float | None = None,
) -> list[float] | None:
    """Generate a 768-dim embedding via gemini-embedding-001.

    Uses a bounded in-memory LRU+TTL cache for ``RETRIEVAL_QUERY`` lookups and
    optional ``timeout_s`` so live voice turns fall back cleanly to FTS when
    the remote embedding API spikes. Never returns a zero-vector placeholder.
    """
    if not isinstance(text, str):
        return None
    cleaned = text.strip()
    if not cleaned:
        return None

    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not api_key:
        logger.debug("GEMINI_API_KEY not set; skipping embedding generation")
        return None

    factory = genai.Client
    use_cache = factory is _REAL_GENAI_CLIENT
    embed_cache_key: tuple[str, str] | None = None
    if task_type == "RETRIEVAL_QUERY":
        embed_cache_key = (task_type, " ".join(cleaned.lower().split()))
        cached = _cache_get(embed_cache_key)
        if cached is not None:
            return cached

    client: Any = None
    cache_key: tuple[str, int] | None = None
    if use_cache:
        loop = asyncio.get_running_loop()
        cache_key = (api_key, id(loop))
        client = _client_cache.get(cache_key)
    if client is None:
        client = factory(api_key=api_key)
        if use_cache and cache_key is not None:
            _client_cache[cache_key] = client
    try:
        coro = client.aio.models.embed_content(
            model=EMBEDDING_MODEL,
            contents=cleaned,
            config=types.EmbedContentConfig(
                task_type=task_type,
                output_dimensionality=EMBEDDING_DIMENSIONS,
            ),
        )
        if timeout_s is not None and timeout_s > 0:
            response = await asyncio.wait_for(coro, timeout=timeout_s)
        else:
            response = await coro
    except asyncio.TimeoutError:
        logger.warning("Gemini embed_content timed out after %.2fs; degrading to FTS", timeout_s or 0.0)
        return None
    except Exception:
        logger.warning("Gemini embed_content call failed", exc_info=True)
        if use_cache and cache_key is not None:
            _client_cache.pop(cache_key, None)
        await _maybe_aclose(client)
        return None
    finally:
        if not use_cache and client is not None:
            await _maybe_aclose(client)

    embeddings = getattr(response, "embeddings", None)
    if not embeddings:
        logger.warning("Gemini embed_content returned no embeddings")
        return None

    raw_values = getattr(embeddings[0], "values", None)
    validated = validate_embedding(raw_values)
    if validated is not None and embed_cache_key is not None:
        _cache_set(embed_cache_key, validated)
    return validated
