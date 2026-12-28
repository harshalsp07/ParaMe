"""Tiered TTSRouter with Fish Audio S2 gating, budget checks, and R2 phrase caching."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import io
import logging
import os
import re
import time
import unicodedata
from collections import OrderedDict
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass
from typing import Any, Literal

import httpx
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from services import budget, fish_api
from services.ttl_cache import bind_cache_key, public_cache
from services.storage import (
    PUBLIC_IMMUTABLE_CACHE_CONTROL,
    R2Storage,
    _validate_segment,
    sanitize_key,
)

logger = logging.getLogger(__name__)

Tier = Literal["t1", "t2", "t3", "fish_api"]
VALID_TIERS = frozenset({"t1", "t2", "t3", "fish_api"})
CACHE_MAX_TEXT_LEN = 220
RAM_CACHE_MAX_TEXT_LEN = 280
RAM_CACHE_TTL_S = 3600.0
DEFAULT_RAM_CACHE_MAX_BYTES = 16 * 1024 * 1024
MODAL_MAX_TEXT_LEN = 2000
T1_EST_COST_CENTS = 0.5
T1_WARM_TIMEOUT_S = 1.8
DEFAULT_EDGE_VOICE = "en-US-ChristopherNeural"
OPUS_MEDIA_TYPE = "audio/ogg; codecs=opus"
MP3_MEDIA_TYPE = "audio/mpeg"

_WS_COLLAPSE_RE = re.compile(r"\s+")
_MODAL_T1_TIMEOUT = httpx.Timeout(connect=1.8, read=25.0, write=3.0, pool=1.8)
_MODAL_T2_TIMEOUT = httpx.Timeout(connect=2.0, read=20.0, write=3.0, pool=2.0)
_WARM_TRIGGER_TIMEOUT = httpx.Timeout(connect=1.5, read=2.5, write=1.5, pool=1.5)

_modal_clients: dict[tuple[str, int], httpx.AsyncClient] = {}


def resolve_voice_ladder() -> list[str]:
    """Return the session-locked Apache-2.0-first TTS provider ladder from env."""
    ladder: list[str] = []
    t1_pref = os.environ.get("VOICE_T1_PROVIDER", "").strip().lower()
    if t1_pref == "cartesia" and os.environ.get("CARTESIA_API_KEY", "").strip():
        ladder.append("cartesia")
    if fish_api.is_fish_api_enabled():
        ladder.append("fish_api")
    if os.environ.get("ELEVENLABS_API_KEY", "").strip():
        ladder.append("elevenlabs")
    if os.environ.get("MODAL_QWEN3TTS_URL", "").strip():
        ladder.append("modal_qwen3tts")
    t2_pref = os.environ.get("VOICE_T2_PROVIDER", "kokoro").strip().lower()
    if t2_pref == "kokoro" and os.environ.get("MODAL_KOKORO_URL", "").strip():
        ladder.append("kokoro")
    elif os.environ.get("MODAL_PIPER_URL", "").strip():
        ladder.append("modal_piper")
    if "cartesia" not in ladder and os.environ.get("CARTESIA_API_KEY", "").strip():
        ladder.append("cartesia")
    ladder.append("edge")
    return ladder


def _get_modal_client(label: str, timeout: httpx.Timeout) -> httpx.AsyncClient:
    loop = asyncio.get_running_loop()
    key = (label, id(loop))
    client = _modal_clients.get(key)
    if client is None or client.is_closed:
        client = httpx.AsyncClient(timeout=timeout)
        _modal_clients[key] = client
    return client


def _split_long_tts_text(clean_text: str, max_len: int = MODAL_MAX_TEXT_LEN) -> list[str]:
    """Split text exceeding ``max_len`` cleanly on sentence/whitespace boundaries."""
    if len(clean_text) <= max_len:
        return [clean_text]
    chunks: list[str] = []
    remaining = clean_text
    while remaining:
        if len(remaining) <= max_len:
            chunks.append(remaining)
            break
        window = remaining[:max_len]
        split_at = max(window.rfind(". "), window.rfind("? "), window.rfind("! "), window.rfind("\n"))
        if split_at >= max_len // 3:
            cut = split_at + 1
        else:
            ws = window.rfind(" ")
            cut = ws if ws >= max_len // 3 else max_len
        part = remaining[:cut].strip()
        if part:
            chunks.append(part)
        remaining = remaining[cut:].strip()
    return chunks or [clean_text[:max_len]]


class _ByteBudgetLRUCache:
    """Bounded in-memory byte-budgeted TTL cache for hot repeated TTS phrases."""

    def __init__(self, max_bytes: int = DEFAULT_RAM_CACHE_MAX_BYTES) -> None:
        self._max_bytes = max(0, int(max_bytes))
        self._used_bytes = 0
        self._items: OrderedDict[str, tuple[float, bytes, str]] = OrderedDict()

    def get(self, key: str) -> tuple[bytes, str] | None:
        entry = self._items.get(key)
        if entry is None:
            return None
        expires_at, audio, media_type = entry
        if time.monotonic() >= expires_at:
            self._items.pop(key, None)
            self._used_bytes -= len(audio)
            return None
        self._items.move_to_end(key)
        return audio, media_type

    def set(self, key: str, audio: bytes, media_type: str, ttl_s: float = RAM_CACHE_TTL_S) -> None:
        if self._max_bytes <= 0 or not audio or len(audio) > self._max_bytes:
            return
        prev = self._items.pop(key, None)
        if prev is not None:
            self._used_bytes -= len(prev[1])
        while self._used_bytes + len(audio) > self._max_bytes and self._items:
            _old_key, (_exp, old_audio, _mt) = self._items.popitem(last=False)
            self._used_bytes -= len(old_audio)
        self._items[key] = (time.monotonic() + ttl_s, audio, media_type)
        self._used_bytes += len(audio)

    def clear(self) -> None:
        self._items.clear()
        self._used_bytes = 0


def _ram_cache_max_bytes() -> int:
    raw = os.environ.get("VOICE_TTS_RAM_CACHE_MB", "").strip()
    if not raw:
        return DEFAULT_RAM_CACHE_MAX_BYTES
    try:
        mb = float(raw)
    except ValueError:
        return DEFAULT_RAM_CACHE_MAX_BYTES
    return max(0, int(mb * 1024 * 1024))


_ram_phrase_cache = _ByteBudgetLRUCache()


def reset_ram_tts_cache() -> None:
    """Clear the in-memory TTS phrase cache (primarily for tests)."""
    _ram_phrase_cache.clear()


class TTSError(RuntimeError):
    """Sanitized error raised when TTS synthesis fails for the selected tier."""


@dataclass(frozen=True)
class TTSResult:
    audio: bytes
    media_type: str
    tier: Tier
    phonemes: list[dict[str, Any]] | None = None
    cached: bool = False


@dataclass(frozen=True)
class VoiceModelSnapshot:
    fish_ref_id: str | None = None
    fish_version: int | None = None
    t1_ref_version: int | None = None
    t2_piper_version: int | None = None


def validate_tier(tier: str) -> Tier:
    clean = tier.strip() if isinstance(tier, str) else ""
    if clean not in VALID_TIERS:
        raise ValueError(f"Unsupported TTS tier: {tier!r}")
    return clean  # type: ignore[return-value]


def default_media_type_for_tier(tier: Tier) -> str:
    return MP3_MEDIA_TYPE if tier == "t3" else OPUS_MEDIA_TYPE


def normalize_cache_text(raw_text: str) -> str:
    """Trim and collapse whitespace while preserving case for acronym accuracy."""
    return unicodedata.normalize("NFC", _WS_COLLAPSE_RE.sub(" ", raw_text.strip()))


def build_cache_key(
    persona_handle: str,
    voice_version: int,
    tier: str,
    raw_text: str,
) -> str:
    """Build a traversal-safe R2 key under ``parame-public``."""
    clean_tier = validate_tier(tier)
    clean_handle = _validate_segment(
        persona_handle,
        "persona_handle",
        allow_internal_slash=False,
    ).lower()
    if (
        isinstance(voice_version, bool)
        or not isinstance(voice_version, int)
        or voice_version < 0
    ):
        raise ValueError("voice_version must be a non-negative integer")
    normalized = normalize_cache_text(raw_text)
    digest = hashlib.sha256(normalized.encode("utf-8")).hexdigest()
    return sanitize_key(
        f"tts-cache/{clean_handle}/{voice_version}",
        clean_tier,
        f"{digest}.opus",
    )


def _persona_attr(persona: Any, name: str, default: Any = None) -> Any:
    if isinstance(persona, dict):
        return persona.get(name, default)
    return getattr(persona, name, default)


def _internal_headers() -> dict[str, str]:
    secret = os.environ.get("INTERNAL_API_SECRET", "").strip()
    return {"X-Internal-Secret": secret} if secret else {}


def _active_t1_env_var() -> str:
    """Return the env var holding the active Modal T1 endpoint URL."""
    t1_pref = os.environ.get("VOICE_T1_PROVIDER", "").strip().lower()
    if t1_pref in ("qwen3tts", "modal_qwen3tts") or (
        not os.environ.get("MODAL_S1MINI_URL", "").strip()
        and os.environ.get("MODAL_QWEN3TTS_URL", "").strip()
    ):
        return "MODAL_QWEN3TTS_URL"
    return "MODAL_S1MINI_URL"


async def t1_endpoint_warm(
    timeout_s: float = T1_WARM_TIMEOUT_S,
    *,
    client: httpx.AsyncClient | None = None,
) -> bool:
    """Return True if the active Modal T1 endpoint responds healthy within timeout."""
    base_url = os.environ.get(_active_t1_env_var(), "").strip().rstrip("/")
    if not base_url:
        return False

    owns_client = client is None
    http_client = client or httpx.AsyncClient(timeout=timeout_s)
    try:
        resp = await http_client.get(
            f"{base_url}/health",
            headers=_internal_headers(),
            timeout=timeout_s,
        )
        if resp.status_code != 200:
            return False
        try:
            payload = resp.json()
        except ValueError:
            return True
        if isinstance(payload, dict) and payload.get("ready") is False:
            return False
        return True
    except httpx.HTTPError as exc:
        logger.debug("Modal T1 health probe failed: %s", type(exc).__name__)
        return False
    finally:
        if owns_client:
            await http_client.aclose()


async def _default_trigger_warm(tier: Tier) -> bool:
    if tier == "t1":
        base_url = os.environ.get(_active_t1_env_var(), "").strip().rstrip("/")
    elif tier == "t2":
        use_kokoro = (
            os.environ.get("VOICE_T2_PROVIDER", "").strip().lower() == "kokoro"
            and bool(os.environ.get("MODAL_KOKORO_URL", "").strip())
        )
        base_url = os.environ.get(
            "MODAL_KOKORO_URL" if use_kokoro else "MODAL_PIPER_URL", ""
        ).strip().rstrip("/")
    else:
        return False

    if not base_url:
        return False

    async with httpx.AsyncClient(timeout=_WARM_TRIGGER_TIMEOUT) as client:
        try:
            resp = await client.post(
                f"{base_url}/warm",
                headers=_internal_headers(),
                json={},
            )
            return resp.status_code in (200, 202, 204)
        except httpx.ReadTimeout:
            # Cold Modal containers frequently accept the wake request and exceed read timeout.
            return True
        except httpx.HTTPError as exc:
            logger.warning("Modal warm trigger failed for tier=%s: %s", tier, type(exc).__name__)
            return False


async def _default_synth_modal(
    env_var: str,
    handle: str,
    version: int,
    clean_text: str,
    timeout: httpx.Timeout,
    tier_label: str,
    *,
    extra_payload: dict[str, Any] | None = None,
) -> tuple[bytes, str, list[dict[str, Any]] | None]:
    base_url = os.environ.get(env_var, "").strip().rstrip("/")
    if not base_url:
        raise TTSError(f"TTS tier {tier_label} is not configured")

    payload: dict[str, Any] = {"handle": handle, "version": version, "text": clean_text}
    if extra_payload:
        payload.update(extra_payload)
    client = _get_modal_client(f"modal:{tier_label}", timeout)
    try:
        resp = await client.post(
            f"{base_url}/synth",
            headers=_internal_headers(),
            json=payload,
        )
    except httpx.HTTPError as exc:
        logger.warning("Modal TTS error tier=%s: %s", tier_label, type(exc).__name__)
        raise TTSError(f"TTS tier {tier_label} synthesis failed") from exc

    if resp.status_code != 200:
        logger.warning("Modal TTS status=%s tier=%s", resp.status_code, tier_label)
        raise TTSError(f"TTS tier {tier_label} synthesis failed")

    try:
        data = resp.json()
        audio_bytes = base64.b64decode(data["audio_b64"])
    except (ValueError, KeyError, TypeError) as exc:
        logger.warning("Modal TTS returned invalid payload tier=%s", tier_label)
        raise TTSError(f"TTS tier {tier_label} returned invalid audio") from exc

    if not audio_bytes:
        raise TTSError(f"TTS tier {tier_label} returned empty audio")

    media_type = data.get("media_type") or OPUS_MEDIA_TYPE
    phonemes = data.get("phonemes")
    if phonemes is not None and not isinstance(phonemes, list):
        phonemes = None
    return audio_bytes, str(media_type), phonemes


async def _default_stream_t3(
    clean_text: str,
    voice: str | None = None,
) -> AsyncIterator[bytes]:
    try:
        import edge_tts
    except ImportError as exc:
        raise TTSError("Edge-TTS is not available") from exc

    selected_voice = (voice or DEFAULT_EDGE_VOICE).strip() or DEFAULT_EDGE_VOICE
    emitted = False
    try:
        communicate = edge_tts.Communicate(clean_text, selected_voice)
        async for chunk in communicate.stream():
            if chunk.get("type") == "audio":
                data = chunk.get("data")
                if data:
                    emitted = True
                    yield data
    except Exception as exc:
        logger.warning("Edge-TTS synthesis error: %s", type(exc).__name__)
        raise TTSError("TTS tier t3 synthesis failed") from exc

    if not emitted:
        raise TTSError("TTS tier t3 returned empty audio")


async def _default_synth_t3(
    clean_text: str,
    voice: str | None = None,
) -> tuple[bytes, str]:
    audio_stream = io.BytesIO()
    async for data in _default_stream_t3(clean_text, voice=voice):
        audio_stream.write(data)
    audio_bytes = audio_stream.getvalue()
    if not audio_bytes:
        raise TTSError("TTS tier t3 returned empty audio")
    return audio_bytes, MP3_MEDIA_TYPE


def _extract_voice_version(persona: Any) -> int:
    raw = _persona_attr(persona, "active_voice_version", 0)
    if raw is None or isinstance(raw, bool):
        return 0
    try:
        val = int(raw)
    except (TypeError, ValueError):
        return 0
    return val if val > 0 else 0


async def _query_voice_models(
    db: AsyncSession,
    persona_id: Any,
    *,
    active_voice_version: int = 0,
) -> VoiceModelSnapshot:
    result = await db.execute(
        text(
            """
            SELECT tier, provider, version, ref_id, status
            FROM voice_models
            WHERE persona_id = :persona_id
              AND (status IS NULL OR status = 'ready')
            ORDER BY version DESC, created_at DESC
            """
        ),
        {"persona_id": persona_id},
    )
    rows = result.fetchall()
    if active_voice_version > 0:
        rows = [
            row
            for row in rows
            if getattr(row, "version", None) == active_voice_version
        ]

    fish_ref_id: str | None = None
    fish_version: int | None = None
    t1_ref_version: int | None = None
    t2_piper_version: int | None = None

    for row in rows:
        row_tier = getattr(row, "tier", None)
        row_provider = (getattr(row, "provider", "") or "").strip()
        row_version = int(getattr(row, "version", 0) or 0)
        row_ref_id = (getattr(row, "ref_id", None) or "").strip()

        if row_provider == "fish_api" and row_ref_id and fish_ref_id is None:
            fish_ref_id = row_ref_id
            fish_version = row_version
        elif row_tier == "t1_ref" and row_provider != "fish_api" and t1_ref_version is None:
            t1_ref_version = row_version
        elif row_tier == "t2_piper" and t2_piper_version is None:
            t2_piper_version = row_version

    return VoiceModelSnapshot(
        fish_ref_id=fish_ref_id,
        fish_version=fish_version,
        t1_ref_version=t1_ref_version,
        t2_piper_version=t2_piper_version,
    )


def _version_for_tier(
    active_voice_version: int,
    tier: Tier,
    snapshot: VoiceModelSnapshot | None,
) -> int:
    if active_voice_version > 0:
        return active_voice_version
    if snapshot is not None:
        if tier == "fish_api" and snapshot.fish_version is not None:
            return snapshot.fish_version
        if tier == "t1" and snapshot.t1_ref_version is not None:
            return snapshot.t1_ref_version
        if tier == "t2" and snapshot.t2_piper_version is not None:
            return snapshot.t2_piper_version
    return 0


class TTSRouter:
    """Routes speech synthesis across fish_api, t1, t2, and t3 with R2 phrase caching."""

    def __init__(
        self,
        *,
        storage: Any | None = None,
        fish_synth_fn: Callable[[str, str], Awaitable[bytes]] | None = None,
        t1_synth_fn: Callable[[str, int, str], Awaitable[tuple[bytes, str, list[dict[str, Any]] | None]]] | None = None,
        t2_synth_fn: Callable[[str, int, str], Awaitable[tuple[bytes, str, list[dict[str, Any]] | None]]] | None = None,
        t3_synth_fn: Callable[[str, str | None], Awaitable[tuple[bytes, str]]] | None = None,
        warm_check_fn: Callable[[], Awaitable[bool]] | None = None,
        warm_trigger_fn: Callable[[Tier], Awaitable[bool]] | None = None,
    ) -> None:
        self._storage = storage
        self._fish_synth_fn = fish_synth_fn
        self._t1_synth_fn = t1_synth_fn
        self._t2_synth_fn = t2_synth_fn
        self._t3_synth_fn = t3_synth_fn
        self._warm_check_fn = warm_check_fn
        self._warm_trigger_fn = warm_trigger_fn

    def _get_storage(self) -> Any:
        if self._storage is None:
            self._storage = R2Storage()
        return self._storage

    async def _is_t1_warm(self) -> bool:
        if self._warm_check_fn is not None:
            return await self._warm_check_fn()
        return await t1_endpoint_warm()

    async def load_voice_models(
        self,
        db: AsyncSession,
        persona_id: Any,
        *,
        active_voice_version: int = 0,
    ) -> VoiceModelSnapshot:
        bind_id = bind_cache_key(db)
        cache_key = (
            ("voice_models", bind_id, str(persona_id), active_voice_version)
            if bind_id is not None
            else None
        )
        if cache_key is not None:
            hit, cached = public_cache.get(cache_key)
            if hit:
                return cached
        snapshot = await _query_voice_models(
            db,
            persona_id,
            active_voice_version=active_voice_version,
        )
        if cache_key is not None:
            public_cache.set(cache_key, snapshot, ttl_s=30.0)
        return snapshot

    async def resolve_session_tier(
        self,
        db: AsyncSession,
        persona: Any,
        hint: str | None = None,
        *,
        voice_models: VoiceModelSnapshot | None = None,
    ) -> Tier:
        """Select a single voice tier for the session/turn without mid-call switching."""
        if hint == "t3":
            return "t3"

        active_ver = _extract_voice_version(persona)
        persona_id = _persona_attr(persona, "id")
        snapshot = voice_models
        if snapshot is None:
            if persona_id is None:
                return "t3"
            snapshot = await self.load_voice_models(
                db,
                persona_id,
                active_voice_version=active_ver,
            )

        allow_fish = hint in (None, "fish_api")
        allow_t1 = hint in (None, "fish_api", "t1")

        if allow_fish and fish_api.is_fish_api_enabled() and snapshot.fish_ref_id:
            return "fish_api"

        if allow_t1 and snapshot.t1_ref_version is not None:
            allowed, _pct = await budget.allow(db, "modal", T1_EST_COST_CENTS)
            if allowed and await self._is_t1_warm():
                return "t1"

        if snapshot.t2_piper_version is not None:
            return "t2"

        return "t3"

    async def trigger_warm(self, tier: Tier) -> bool:
        """Trigger a warm request for a Modal-backed tier."""
        if self._warm_trigger_fn is not None:
            return await self._warm_trigger_fn(tier)
        return await _default_trigger_warm(tier)

    async def synth_t3(self, raw_text: str, voice: str | None = None) -> TTSResult:
        """Synthesize directly via Edge-TTS without DB or R2 phrase caching."""
        clean_text = raw_text.strip()
        if not clean_text:
            raise ValueError("text must be non-empty")
        if self._t3_synth_fn is not None:
            try:
                audio, media_type = await self._t3_synth_fn(clean_text, voice)
            except TTSError:
                raise
            except Exception as exc:
                logger.warning("Injected t3 TTS error: %s", type(exc).__name__)
                raise TTSError("TTS tier t3 synthesis failed") from exc
        else:
            audio, media_type = await _default_synth_t3(clean_text, voice=voice)
        return TTSResult(
            audio=audio,
            media_type=media_type,
            tier="t3",
            phonemes=None,
            cached=False,
        )

    async def synth(
        self,
        db: AsyncSession | None,
        raw_text: str,
        persona: Any,
        tier: str,
        cache_ok: bool = True,
        *,
        voice: str | None = None,
        voice_models: VoiceModelSnapshot | None = None,
    ) -> TTSResult:
        """Synthesize speech on the locked tier, checking and populating R2 cache.

        Never switches tiers mid-call if the requested tier fails.
        """
        selected_tier = validate_tier(tier)
        clean_text = raw_text.strip()
        if not clean_text:
            raise ValueError("text must be non-empty")

        handle = str(_persona_attr(persona, "handle", "")).strip().lower()
        active_ver = _extract_voice_version(persona)
        persona_id = _persona_attr(persona, "id")

        snapshot = voice_models
        needs_models = selected_tier in ("fish_api", "t1", "t2") and snapshot is None
        if needs_models and db is not None and persona_id is not None:
            snapshot = await self.load_voice_models(
                db,
                persona_id,
                active_voice_version=active_ver,
            )

        voice_version = _version_for_tier(active_ver, selected_tier, snapshot)
        selected_t3_voice = (voice or DEFAULT_EDGE_VOICE).strip() or DEFAULT_EDGE_VOICE
        non_default_t3_voice = (
            selected_tier == "t3" and selected_t3_voice != DEFAULT_EDGE_VOICE
        )
        ram_cache_key = (
            f"ram:{handle}:{voice_version}:{selected_tier}:{selected_t3_voice if selected_tier == 't3' else ''}:"
            f"{hashlib.sha256(normalize_cache_text(raw_text).encode('utf-8')).hexdigest()}"
        )
        if cache_ok and len(raw_text) <= RAM_CACHE_MAX_TEXT_LEN:
            ram_hit = _ram_phrase_cache.get(ram_cache_key)
            if ram_hit is not None:
                return TTSResult(
                    audio=ram_hit[0],
                    media_type=ram_hit[1],
                    tier=selected_tier,
                    phonemes=None,
                    cached=True,
                )

        should_cache = (
            cache_ok
            and len(raw_text) <= CACHE_MAX_TEXT_LEN
            and not non_default_t3_voice
        )
        cache_key: str | None = None
        if should_cache:
            cache_key = build_cache_key(handle, voice_version, selected_tier, raw_text)
            cached_bytes = await asyncio.to_thread(self._read_cache, cache_key)
            if cached_bytes:
                mt = default_media_type_for_tier(selected_tier)
                if len(raw_text) <= RAM_CACHE_MAX_TEXT_LEN:
                    _ram_phrase_cache.set(ram_cache_key, cached_bytes, mt)
                return TTSResult(
                    audio=cached_bytes,
                    media_type=mt,
                    tier=selected_tier,
                    phonemes=None,
                    cached=True,
                )

        if selected_tier in ("t1", "t2") and len(clean_text) > MODAL_MAX_TEXT_LEN:
            # Auto-chunk long replies cleanly so Modal's MAX_TEXT_LEN safety limit never rejects them.
            parts = _split_long_tts_text(clean_text, MODAL_MAX_TEXT_LEN)
            audio_parts: list[bytes] = []
            media_type = OPUS_MEDIA_TYPE
            phonemes: list[dict[str, Any]] | None = None
            for part in parts:
                part_audio, part_mt, _part_ph = await self._synthesize_locked_tier(
                    selected_tier,
                    handle,
                    voice_version,
                    part,
                    snapshot=snapshot,
                    voice=voice,
                )
                audio_parts.append(part_audio)
                media_type = part_mt
            audio = b"".join(audio_parts)
        else:
            audio, media_type, phonemes = await self._synthesize_locked_tier(
                selected_tier,
                handle,
                voice_version,
                clean_text,
                snapshot=snapshot,
                voice=voice,
            )

        if cache_ok and len(raw_text) <= RAM_CACHE_MAX_TEXT_LEN:
            _ram_phrase_cache.set(ram_cache_key, audio, media_type)

        if should_cache and cache_key is not None:
            await asyncio.to_thread(self._write_cache, cache_key, audio, media_type)

        return TTSResult(
            audio=audio,
            media_type=media_type,
            tier=selected_tier,
            phonemes=phonemes,
            cached=False,
        )

    async def synth_stream(
        self,
        db: AsyncSession | None,
        raw_text: str,
        persona: Any,
        tier: str,
        *,
        voice: str | None = None,
        voice_models: VoiceModelSnapshot | None = None,
        cache_ok: bool = True,
    ) -> tuple[str, Tier, AsyncIterator[bytes]]:
        """Stream audio bytes incrementally for low TTFB on live voice calls."""
        selected_tier = validate_tier(tier)
        clean_text = raw_text.strip()
        if not clean_text:
            raise ValueError("text must be non-empty")

        handle = str(_persona_attr(persona, "handle", "")).strip().lower()
        active_ver = _extract_voice_version(persona)
        persona_id = _persona_attr(persona, "id")
        snapshot = voice_models
        if selected_tier in ("fish_api", "t1", "t2") and snapshot is None and db is not None and persona_id is not None:
            snapshot = await self.load_voice_models(db, persona_id, active_voice_version=active_ver)

        voice_version = _version_for_tier(active_ver, selected_tier, snapshot)
        selected_t3_voice = (voice or DEFAULT_EDGE_VOICE).strip() or DEFAULT_EDGE_VOICE
        ram_cache_key = (
            f"ram:{handle}:{voice_version}:{selected_tier}:{selected_t3_voice if selected_tier == 't3' else ''}:"
            f"{hashlib.sha256(normalize_cache_text(raw_text).encode('utf-8')).hexdigest()}"
        )
        if cache_ok and len(raw_text) <= RAM_CACHE_MAX_TEXT_LEN:
            ram_hit = _ram_phrase_cache.get(ram_cache_key)
            if ram_hit is not None:
                async def _cached_iter() -> AsyncIterator[bytes]:
                    yield ram_hit[0]

                return ram_hit[1], selected_tier, _cached_iter()

        if selected_tier == "t3" and self._t3_synth_fn is None:
            media_type = MP3_MEDIA_TYPE

            async def _edge_iter() -> AsyncIterator[bytes]:
                collected = bytearray() if cache_ok and len(raw_text) <= RAM_CACHE_MAX_TEXT_LEN else None
                async for chunk in _default_stream_t3(clean_text, voice=voice):
                    if collected is not None:
                        collected.extend(chunk)
                    yield chunk
                if collected is not None and collected:
                    _ram_phrase_cache.set(ram_cache_key, bytes(collected), media_type)

            return media_type, selected_tier, _edge_iter()

        if selected_tier == "fish_api" and self._fish_synth_fn is None:
            if not fish_api.is_fish_api_enabled():
                raise TTSError("Fish Audio API is disabled")
            ref_id = snapshot.fish_ref_id if snapshot is not None else None
            if not ref_id:
                raise TTSError("Persona has no Fish Audio reference voice")
            media_type = OPUS_MEDIA_TYPE

            async def _fish_iter() -> AsyncIterator[bytes]:
                collected = bytearray() if cache_ok and len(raw_text) <= RAM_CACHE_MAX_TEXT_LEN else None
                async for chunk in fish_api.stream_fish_s2(clean_text, ref_id):
                    if collected is not None:
                        collected.extend(chunk)
                    yield chunk
                if collected is not None and collected:
                    _ram_phrase_cache.set(ram_cache_key, bytes(collected), media_type)

            return media_type, selected_tier, _fish_iter()

        # Fallback for Modal t1/t2 or injected test synth_fn: synthesize once and yield.
        res = await self.synth(
            db,
            raw_text,
            persona,
            selected_tier,
            cache_ok=cache_ok,
            voice=voice,
            voice_models=snapshot,
        )

        async def _single_iter() -> AsyncIterator[bytes]:
            yield res.audio

        return res.media_type, res.tier, _single_iter()

    def _read_cache(self, key: str) -> bytes | None:
        try:
            return self._get_storage().get_bytes("public", key)
        except Exception as exc:
            logger.debug("R2 TTS cache read skipped: %s", type(exc).__name__)
            return None

    def _write_cache(self, key: str, audio: bytes, media_type: str) -> None:
        try:
            self._get_storage().put_bytes(
                "public",
                key,
                audio,
                content_type=media_type,
                cache_control=PUBLIC_IMMUTABLE_CACHE_CONTROL,
            )
        except Exception as exc:
            logger.warning("R2 TTS cache write failed: %s", type(exc).__name__)

    async def _synthesize_locked_tier(
        self,
        tier: Tier,
        handle: str,
        version: int,
        clean_text: str,
        *,
        snapshot: VoiceModelSnapshot | None,
        voice: str | None,
    ) -> tuple[bytes, str, list[dict[str, Any]] | None]:
        try:
            if tier == "fish_api":
                if not fish_api.is_fish_api_enabled():
                    raise TTSError("Fish Audio API is disabled")
                ref_id = snapshot.fish_ref_id if snapshot is not None else None
                if not ref_id:
                    raise TTSError("Persona has no Fish Audio reference voice")
                if self._fish_synth_fn is not None:
                    audio = await self._fish_synth_fn(clean_text, ref_id)
                else:
                    audio = await fish_api.synth_fish_s2(clean_text, ref_id)
                return audio, OPUS_MEDIA_TYPE, None

            if tier == "t1":
                if self._t1_synth_fn is not None:
                    return await self._t1_synth_fn(handle, version, clean_text)
                return await _default_synth_modal(
                    _active_t1_env_var(),
                    handle,
                    version,
                    clean_text,
                    _MODAL_T1_TIMEOUT,
                    "t1",
                )

            if tier == "t2":
                if self._t2_synth_fn is not None:
                    return await self._t2_synth_fn(handle, version, clean_text)
                use_kokoro = (
                    os.environ.get("VOICE_T2_PROVIDER", "").strip().lower() == "kokoro"
                    and bool(os.environ.get("MODAL_KOKORO_URL", "").strip())
                )
                return await _default_synth_modal(
                    "MODAL_KOKORO_URL" if use_kokoro else "MODAL_PIPER_URL",
                    handle,
                    version,
                    clean_text,
                    _MODAL_T2_TIMEOUT,
                    "t2",
                    extra_payload={"format": "opus_json"} if use_kokoro else None,
                )

            t3_res = await self.synth_t3(clean_text, voice=voice)
            return t3_res.audio, t3_res.media_type, None
        except TTSError:
            raise
        except Exception as exc:
            logger.warning("TTS synthesis failed tier=%s: %s", tier, type(exc).__name__)
            raise TTSError(f"TTS tier {tier} synthesis failed") from exc


_default_router = TTSRouter()


async def resolve_session_tier(
    db: AsyncSession,
    persona: Any,
    hint: str | None = None,
) -> Tier:
    """Resolve the session voice tier via the default TTSRouter."""
    return await _default_router.resolve_session_tier(db, persona, hint=hint)


async def synth(
    db: AsyncSession | None,
    raw_text: str,
    persona: Any,
    tier: str,
    cache_ok: bool = True,
) -> TTSResult:
    """Synthesize speech via the default TTSRouter."""
    return await _default_router.synth(db, raw_text, persona, tier, cache_ok=cache_ok)
