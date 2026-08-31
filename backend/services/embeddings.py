"""Gemini embeddings service using the modern google-genai SDK."""

from __future__ import annotations

import asyncio
import inspect
import logging
import math
import os
from typing import Any, Sequence

from google import genai
from google.genai import types

logger = logging.getLogger(__name__)

EMBEDDING_MODEL = "gemini-embedding-001"
EMBEDDING_DIMENSIONS = 768

_REAL_GENAI_CLIENT = genai.Client
_client_cache: dict[tuple[str, int], Any] = {}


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
) -> list[float] | None:
    """Generate a 768-dim embedding via gemini-embedding-001.

    Returns None when GEMINI_API_KEY is unset, text is empty, the API fails, or
    the returned vector is invalid. Never returns a zero-vector placeholder.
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
        response = await client.aio.models.embed_content(
            model=EMBEDDING_MODEL,
            contents=cleaned,
            config=types.EmbedContentConfig(
                task_type=task_type,
                output_dimensionality=EMBEDDING_DIMENSIONS,
            ),
        )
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
    return validate_embedding(raw_values)
