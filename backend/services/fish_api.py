"""Fish Audio S2 cloud TTS adapter (disabled unless VOICE_T1_PROVIDER=fish_api)."""

from __future__ import annotations

import logging
import os

import httpx

logger = logging.getLogger(__name__)

DEFAULT_FISH_BASE_URL = "https://api.fish.audio"
DEFAULT_FISH_MODEL = "s2.1-pro-free"
FISH_OPUS_SAMPLE_RATE = 48000
FISH_OPUS_BITRATE = 32000
_FISH_TIMEOUT = httpx.Timeout(connect=3.0, read=15.0, write=5.0, pool=3.0)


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

    base_url = (
        os.environ.get("FISH_AUDIO_BASE_URL", DEFAULT_FISH_BASE_URL).strip()
        or DEFAULT_FISH_BASE_URL
    ).rstrip("/")
    url = f"{base_url}/v1/tts"
    resolved_model = _resolve_model(model)
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
        "model": resolved_model,
    }
    payload = {
        "text": clean_text,
        "reference_id": clean_ref_id,
        "format": "opus",
        "sample_rate": FISH_OPUS_SAMPLE_RATE,
        "opus_bitrate": FISH_OPUS_BITRATE,
    }

    owns_client = client is None
    http_client = client or httpx.AsyncClient(timeout=_FISH_TIMEOUT)
    try:
        async with http_client.stream("POST", url, headers=headers, json=payload) as resp:
            if resp.status_code != 200:
                logger.warning("Fish Audio TTS failed with status=%s", resp.status_code)
                raise FishAPIError(
                    f"Fish Audio synthesis failed (status {resp.status_code})"
                )
            audio = bytearray()
            async for chunk in resp.aiter_bytes():
                audio.extend(chunk)
            if not audio:
                raise FishAPIError("Fish Audio returned empty audio")
            return bytes(audio)
    except FishAPIError:
        raise
    except httpx.HTTPError as exc:
        logger.warning("Fish Audio TTS request error: %s", type(exc).__name__)
        raise FishAPIError("Fish Audio synthesis request failed") from exc
    finally:
        if owns_client:
            await http_client.aclose()
