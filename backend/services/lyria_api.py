"""Optional Google Lyria 4 adapter (disabled unless MUSIC_PROVIDER=lyria_api)."""

from __future__ import annotations

import base64
import inspect
import logging
import math
import os
from dataclasses import dataclass
from typing import Any

from google import genai
from google.genai import errors as genai_errors
from google.genai import types

logger = logging.getLogger(__name__)

DEFAULT_LYRIA_MODEL = "lyria-4"
LYRIA_API_VERSION = "v1beta"
LYRIA_TIMEOUT_MS = 300_000
LYRIA_EST_COST_CENTS = 10.0  # $0.10 per request
SUPPORTED_MIME_TYPES = frozenset({"audio/mp3", "audio/mpeg", "audio/wav", "audio/ogg"})


class LyriaAPIError(RuntimeError):
    """Sanitized error raised when Google Lyria 4 music generation cannot proceed."""


@dataclass(slots=True)
class LyriaGenerationResult:
    """Audio + optional generated lyrics returned by Google Lyria 4."""

    audio_bytes: bytes
    mime_type: str
    lyrics: str | None = None
    model: str = DEFAULT_LYRIA_MODEL


def _get_api_key() -> str:
    return (
        os.environ.get("GEMINI_API_KEY", "").strip()
        or os.environ.get("GOOGLE_API_KEY", "").strip()
    )


def _resolve_model(model: str | None) -> str:
    if model and model.strip():
        return model.strip()
    return os.environ.get("LYRIA_MODEL", "").strip() or DEFAULT_LYRIA_MODEL


def is_lyria_enabled() -> bool:
    """Return True only when MUSIC_PROVIDER=lyria_api and a Gemini/Google API key is set."""
    provider = os.environ.get("MUSIC_PROVIDER", "").strip()
    return provider == "lyria_api" and bool(_get_api_key())


async def _maybe_aclose(obj: Any) -> None:
    if obj is None:
        return
    for method_name in ("aclose", "close"):
        closer = getattr(obj, method_name, None)
        if callable(closer):
            try:
                res = closer()
                if inspect.isawaitable(res):
                    await res
            except Exception:
                logger.debug("Error closing async resource", exc_info=True)
            return


def _extract_interaction_output(interaction: Any) -> tuple[bytes, str | None]:
    steps = getattr(interaction, "steps", None) or []
    audio_bytes: bytes | None = None
    text_parts: list[str] = []

    for step in steps:
        if getattr(step, "type", None) != "model_output":
            continue
        for block in getattr(step, "content", None) or []:
            block_type = getattr(block, "type", None)
            if block_type == "audio" and audio_bytes is None:
                raw_data = getattr(block, "data", None)
                if isinstance(raw_data, (bytes, bytearray)):
                    audio_bytes = bytes(raw_data)
                elif isinstance(raw_data, str) and raw_data.strip():
                    try:
                        audio_bytes = base64.b64decode(raw_data)
                    except ValueError as exc:
                        raise LyriaAPIError("Google Lyria 4 returned malformed audio data") from exc
            elif block_type == "text":
                text_val = getattr(block, "text", None)
                if isinstance(text_val, str) and text_val.strip():
                    text_parts.append(text_val.strip())

    if not audio_bytes:
        raise LyriaAPIError("Google Lyria 4 returned empty audio")

    lyrics = "\n".join(text_parts) if text_parts else None
    return audio_bytes, lyrics


async def generate_lyria_song(
    prompt: str,
    *,
    duration_s: int = 60,
    model: str | None = None,
    mime_type: str = "audio/mp3",
    client: Any | None = None,
) -> LyriaGenerationResult:
    """Generate a full song via Google Lyria 4 (`client.aio.interactions.create`).

    Strictly disabled unless ``MUSIC_PROVIDER == "lyria_api"`` and
    ``GEMINI_API_KEY`` (or ``GOOGLE_API_KEY``) is configured. Never exposes API keys
    or raw provider response bodies in exceptions or logs.
    """
    if os.environ.get("MUSIC_PROVIDER", "").strip() != "lyria_api":
        raise LyriaAPIError("Google Lyria 4 API is disabled")

    api_key = _get_api_key()
    if not api_key:
        raise LyriaAPIError("Google Lyria 4 API key is not configured")

    clean_prompt = prompt.strip()
    if not clean_prompt:
        raise ValueError("prompt must be non-empty")

    if isinstance(duration_s, bool) or not isinstance(duration_s, (int, float)):
        raise ValueError("duration_s must be a finite number")
    if not math.isfinite(float(duration_s)):
        raise ValueError("duration_s must be a finite number")
    clamped_duration = max(20, min(90, int(round(float(duration_s)))))

    clean_mime = mime_type.strip().lower()
    if clean_mime not in SUPPORTED_MIME_TYPES:
        raise ValueError(f"Unsupported mime_type: {mime_type!r}")

    resolved_model = _resolve_model(model)
    full_prompt = f"{clean_prompt}\nTarget duration: approximately {clamped_duration} seconds."

    owns_client = client is None
    api_client = client
    if api_client is None:
        api_client = genai.Client(
            api_key=api_key,
            http_options=types.HttpOptions(
                api_version=LYRIA_API_VERSION,
                timeout=LYRIA_TIMEOUT_MS,
            ),
        )

    try:
        interaction = await api_client.aio.interactions.create(
            model=resolved_model,
            input=full_prompt,
            response_format={
                "type": "audio",
                "mime_type": clean_mime,
            },
        )
        audio_bytes, lyrics = _extract_interaction_output(interaction)
        return LyriaGenerationResult(
            audio_bytes=audio_bytes,
            mime_type=clean_mime,
            lyrics=lyrics,
            model=resolved_model,
        )
    except LyriaAPIError:
        raise
    except genai_errors.APIError as exc:
        code = getattr(exc, "code", None)
        logger.warning("Google Lyria 4 API error (code=%s)", code)
        raise LyriaAPIError(f"Google Lyria 4 generation failed (status {code})") from exc
    except Exception as exc:
        logger.warning("Google Lyria 4 generation error: %s", type(exc).__name__)
        raise LyriaAPIError("Google Lyria 4 generation failed") from exc
    finally:
        if owns_client:
            await _maybe_aclose(getattr(api_client, "aio", None))
