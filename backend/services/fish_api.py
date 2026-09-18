"""Fish Audio S2 cloud TTS adapter (disabled unless VOICE_T1_PROVIDER=fish_api)."""

from __future__ import annotations

import asyncio
import logging
import os
from collections.abc import AsyncIterator

import httpx

logger = logging.getLogger(__name__)

DEFAULT_FISH_BASE_URL = "https://api.fish.audio"
DEFAULT_FISH_MODEL = "s2.1-pro-free"
DEFAULT_FISH_LATENCY_MODE = "balanced"
FISH_OPUS_SAMPLE_RATE = 48000
FISH_OPUS_BITRATE = 64000
_FISH_TIMEOUT = httpx.Timeout(connect=3.0, read=15.0, write=5.0, pool=3.0)

_client_cache: dict[tuple[str, int], httpx.AsyncClient] = {}


class FishAPIError(RuntimeError):
    """Sanitized error raised when Fish Audio S2 synthesis cannot proceed."""


def is_fish_api_enabled() -> bool:
    """Return True only when VOICE_T1_PROVIDER is fish_api and an API key is set."""
    provider = os.environ.get("VOICE_T1_PROVIDER", "").strip()
    api_key = os.environ.get("FISH_AUDIO_API_KEY", "").strip()
    return provider == "fish_api" and bool(api_key)


def _resolve_model(model: str) -> str:
    clean = model.strip()
    if not clean or clean == DEFAULT_FISH_MODEL:
        return os.environ.get("FISH_AUDIO_MODEL", "").strip() or DEFAULT_FISH_MODEL
    return clean


def _resolve_latency_mode() -> str:
    raw = os.environ.get("FISH_AUDIO_LATENCY_MODE", DEFAULT_FISH_LATENCY_MODE).strip().lower()
    return raw if raw in ("normal", "balanced") else DEFAULT_FISH_LATENCY_MODE


def _get_shared_client(base_url: str) -> httpx.AsyncClient:
    loop = asyncio.get_running_loop()
    key = (base_url, id(loop))
    client = _client_cache.get(key)
    if client is None or client.is_closed:
        client = httpx.AsyncClient(timeout=_FISH_TIMEOUT)
        _client_cache[key] = client
    return client


def _build_fish_request(
    text: str,
    ref_id: str,
    model: str,
) -> tuple[str, str, dict[str, str], dict[str, object]]:
    if os.environ.get("VOICE_T1_PROVIDER", "").strip() != "fish_api":
        raise FishAPIError("Fish Audio API is disabled")

    api_key = os.environ.get("FISH_AUDIO_API_KEY", "").strip()
    if not api_key:
        raise FishAPIError("Fish Audio API key is not configured")

    clean_text = text.strip()
    clean_ref_id = ref_id.strip()
    if not clean_text:
        raise ValueError("text must be non-empty")
    if not clean_ref_id:
        raise ValueError("ref_id must be non-empty")

    gateway_url = os.environ.get("CLOUDFLARE_AI_GATEWAY_URL", "").strip().rstrip("/")
    default_base = f"{gateway_url}/fish-audio" if gateway_url else DEFAULT_FISH_BASE_URL
    base_url = (
        os.environ.get("FISH_AUDIO_BASE_URL", default_base).strip()
        or default_base
    ).rstrip("/")
    url = f"{base_url}/v1/tts"
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
        "model": _resolve_model(model),
    }
    payload: dict[str, object] = {
        "text": clean_text,
        "reference_id": clean_ref_id,
        "format": "opus",
        "sample_rate": FISH_OPUS_SAMPLE_RATE,
        "opus_bitrate": FISH_OPUS_BITRATE,
        "latency": _resolve_latency_mode(),
    }
    return base_url, url, headers, payload


async def stream_fish_s2(
    text: str,
    ref_id: str,
    model: str = DEFAULT_FISH_MODEL,
    *,
    client: httpx.AsyncClient | None = None,
) -> AsyncIterator[bytes]:
    """Stream Ogg/Opus chunks from Fish Audio S2 as soon as they arrive."""
    base_url, url, headers, payload = _build_fish_request(text, ref_id, model)
    http_client = client if client is not None else _get_shared_client(base_url)
    emitted = False
    try:
        async with http_client.stream("POST", url, headers=headers, json=payload) as resp:
            if resp.status_code != 200:
                logger.warning("Fish Audio TTS failed with status=%s", resp.status_code)
                raise FishAPIError(
                    f"Fish Audio synthesis failed (status {resp.status_code})"
                )
            async for chunk in resp.aiter_bytes():
                if chunk:
                    emitted = True
                    yield chunk
        if not emitted:
            raise FishAPIError("Fish Audio returned empty audio")
    except FishAPIError:
        raise
    except httpx.HTTPError as exc:
        logger.warning("Fish Audio TTS request error: %s", type(exc).__name__)
        raise FishAPIError("Fish Audio synthesis request failed") from exc


async def synth_fish_s2(
    text: str,
    ref_id: str,
    model: str = DEFAULT_FISH_MODEL,
    *,
    client: httpx.AsyncClient | None = None,
) -> bytes:
    """Synthesize Ogg/Opus audio via the Fish Audio S2 streaming HTTP API.

    Strictly disabled unless ``VOICE_T1_PROVIDER == "fish_api"`` and
    ``FISH_AUDIO_API_KEY`` is configured. Never exposes keys or raw provider
    response bodies in raised exceptions or logs.
    """
    audio = bytearray()
    async for chunk in stream_fish_s2(text, ref_id, model=model, client=client):
        audio.extend(chunk)
    return bytes(audio)
