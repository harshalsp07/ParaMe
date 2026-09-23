"""LiveKit Agents 1.x TTS adapter locked to a single backend tier per session."""

from __future__ import annotations

import array
import asyncio
import contextlib
import io
import logging
import math
import os
import re
import time
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from pathlib import Path

import av
import httpx
from livekit import rtc
from livekit.agents import APIConnectionError, APIStatusError, tts
from livekit.agents.types import DEFAULT_API_CONNECT_OPTIONS, APIConnectOptions
from livekit.agents.utils.audio import AudioByteStream

logger = logging.getLogger(__name__)

# WebRTC Opus operates natively at 48 kHz; decoding directly to 48 kHz avoids
# double resampling (48 -> 24 -> 48) for Fish Audio and improves sibilance clarity.
DEFAULT_SAMPLE_RATE = 48000
DEFAULT_NUM_CHANNELS = 1
DEFAULT_FRAME_MS = 20
DEFAULT_EDGE_VOICE = "en-US-ChristopherNeural"
FILLER_DELAY_S = 0.35
FILLERS_DIR = Path(__file__).resolve().parent / "fillers"
VALID_TIERS = frozenset({"t1", "t2", "t3", "fish_api"})

# -1.0 dBTP headroom ceiling with a smooth tanh knee above 0.85 prevents
# harsh digital clipping crackle on hot MP3/Opus decoder peaks.
SOFT_LIMIT_KNEE = 0.85
SOFT_LIMIT_CEILING = 10.0 ** (-1.0 / 20.0)
EDGE_FADE_MS = 3.0
FRAME_YIELD_MASK = 3  # yield every 4 frames (~80 ms) so VAD/WebRTC pacing never starves
# Fish Audio s2.1-pro-free in `balanced` mode stalls 400-600 ms after the very first chunk
# while generating at ~3.2x real-time. Prebuffering 600 ms (or EOF) eliminates underrun crackle.
DEFAULT_FISH_PREBUFFER_MS = 600
DEFAULT_FISH_CHUNK_LENGTH = 200

try:  # Vectorized numpy fast path avoids pure-Python sample loops on constrained VMs.
    import numpy as _np
except Exception:  # pragma: no cover - numpy is bundled in agent/.venv
    _np = None

_MOOD_STRIP_RE = re.compile(
    r"\[MOOD:\s*[^\]]*\]|<mood\b[^>]*/?>|</mood\s*>",
    re.IGNORECASE,
)

PlayFillerFn = Callable[[str], Awaitable[None]]


def strip_mood_tags(text: str) -> str:
    return _MOOD_STRIP_RE.sub("", text).strip()


def soft_limit_sample(
    value: float,
    *,
    knee: float = SOFT_LIMIT_KNEE,
    ceiling: float = SOFT_LIMIT_CEILING,
) -> float:
    """Softly compress peaks above ``knee`` toward ``ceiling`` using tanh."""
    if not math.isfinite(value):
        return 0.0
    mag = abs(value)
    if mag <= knee:
        return value
    headroom = ceiling - knee
    if headroom <= 0.0:
        return math.copysign(ceiling, value)
    compressed = knee + headroom * math.tanh((mag - knee) / headroom)
    return math.copysign(min(compressed, ceiling), value)


def soft_limit_s16_pcm(
    pcm_bytes: bytes,
    *,
    num_channels: int = DEFAULT_NUM_CHANNELS,
    knee: float = SOFT_LIMIT_KNEE,
    ceiling: float = SOFT_LIMIT_CEILING,
) -> bytes:
    """Apply soft-knee peak limiting to signed 16-bit little-endian PCM bytes (numpy fast path)."""
    bytes_per_sample = 2 * num_channels
    usable_len = (len(pcm_bytes) // bytes_per_sample) * bytes_per_sample
    if usable_len <= 0:
        return b""
    knee_i16 = int(knee * 32767.0)
    if _np is not None:
        arr = _np.frombuffer(pcm_bytes, dtype="<i2", count=usable_len // 2)
        if arr.size == 0:
            return b""
        # Fast zero-copy exit when no peaks cross the limiter knee.
        if int(_np.max(_np.abs(arr.astype(_np.int32)))) <= knee_i16:
            return pcm_bytes[:usable_len]
        x = arr.astype(_np.float32) / 32767.0
        mag = _np.abs(x)
        headroom = ceiling - knee
        if headroom <= 0.0:
            y = _np.where(mag > knee, _np.copysign(ceiling, x), x)
        else:
            compressed = knee + headroom * _np.tanh((mag - knee) / headroom)
            y = _np.where(mag > knee, _np.copysign(_np.minimum(compressed, ceiling), x), x)
        return _np.clip(_np.rint(y * 32767.0), -32767, 32767).astype("<i2").tobytes()

    samples = array.array("h")
    samples.frombytes(pcm_bytes[:usable_len])
    for i, raw in enumerate(samples):
        if abs(raw) > knee_i16:
            limited = soft_limit_sample(raw / 32767.0, knee=knee, ceiling=ceiling)
            samples[i] = max(-32767, min(32767, int(round(limited * 32767.0))))
    return samples.tobytes()


def _float32_plane_to_limited_s16(
    float_bytes: bytes,
    *,
    knee: float = SOFT_LIMIT_KNEE,
    ceiling: float = SOFT_LIMIT_CEILING,
) -> bytes:
    """Convert packed float32 PCM to int16 PCM with soft-knee peak limiting."""
    usable_len = (len(float_bytes) // 4) * 4
    if usable_len <= 0:
        return b""
    floats = array.array("f")
    floats.frombytes(float_bytes[:usable_len])
    out = array.array("h", [0]) * len(floats)
    for i, val in enumerate(floats):
        limited = soft_limit_sample(val, knee=knee, ceiling=ceiling)
        out[i] = max(-32767, min(32767, int(round(limited * 32767.0))))
    return out.tobytes()


def _apply_edge_fade_s16(
    pcm_bytes: bytes,
    *,
    sample_rate: int,
    num_channels: int,
    fade_ms: float = EDGE_FADE_MS,
) -> bytes:
    """Apply a brief cosine fade-in/out on utterance boundaries to eliminate DC pops."""
    bytes_per_sample = 2 * num_channels
    usable_len = (len(pcm_bytes) // bytes_per_sample) * bytes_per_sample
    total_samples = usable_len // bytes_per_sample
    fade_samples = min(max(1, int(sample_rate * fade_ms / 1000.0)), total_samples // 4)
    if fade_samples <= 1 or total_samples < 8:
        return pcm_bytes[:usable_len]

    samples_arr = array.array("h")
    samples_arr.frombytes(pcm_bytes[:usable_len])
    for i in range(fade_samples):
        gain = 0.5 - 0.5 * math.cos(math.pi * i / fade_samples)
        base_in = i * num_channels
        base_out = (total_samples - 1 - i) * num_channels
        for ch in range(num_channels):
            samples_arr[base_in + ch] = int(round(samples_arr[base_in + ch] * gain))
            samples_arr[base_out + ch] = int(round(samples_arr[base_out + ch] * gain))
    return samples_arr.tobytes()


def _chunk_pcm_to_frames(
    pcm_bytes: bytes,
    *,
    sample_rate: int,
    num_channels: int,
    frame_ms: int = DEFAULT_FRAME_MS,
    apply_edge_fade: bool = True,
    apply_limiter: bool = True,
) -> list[rtc.AudioFrame]:
    bytes_per_sample = 2 * num_channels
    if not pcm_bytes:
        return []
    usable_len = (len(pcm_bytes) // bytes_per_sample) * bytes_per_sample
    if usable_len <= 0:
        return []

    pcm = pcm_bytes[:usable_len]
    if apply_limiter:
        pcm = soft_limit_s16_pcm(pcm, num_channels=num_channels)
    if apply_edge_fade:
        pcm = _apply_edge_fade_s16(
            pcm,
            sample_rate=sample_rate,
            num_channels=num_channels,
        )

    frame_samples = max(1, int(sample_rate * frame_ms / 1000))
    byte_stream = AudioByteStream(
        sample_rate=sample_rate,
        num_channels=num_channels,
        samples_per_channel=frame_samples,
    )
    frames = list(byte_stream.push(pcm))
    frames.extend(byte_stream.flush())
    return frames


def decode_audio_to_frames(
    audio_bytes: bytes,
    media_type: str = "",
    *,
    sample_rate: int = DEFAULT_SAMPLE_RATE,
    num_channels: int = DEFAULT_NUM_CHANNELS,
    frame_ms: int = DEFAULT_FRAME_MS,
    apply_edge_fade: bool = True,
) -> list[rtc.AudioFrame]:
    """Decode Ogg/Opus, MP3, WAV, or raw int16 PCM bytes into uniform LiveKit AudioFrames."""
    if not audio_bytes:
        return []

    mt = media_type.lower().strip()
    if mt.startswith("audio/pcm") or mt.startswith("audio/raw"):
        return _chunk_pcm_to_frames(
            audio_bytes,
            sample_rate=sample_rate,
            num_channels=num_channels,
            frame_ms=frame_ms,
            apply_edge_fade=apply_edge_fade,
            apply_limiter=True,
        )

    layout = "mono" if num_channels == 1 else "stereo"
    # Resample to packed float32 first so hot decoder peaks (>1.0) are softly limited
    # before int16 quantization rather than hard-clipped inside libswresample.
    resampler = av.AudioResampler(format="flt", layout=layout, rate=sample_rate)
    pcm_out = bytearray()

    with av.open(io.BytesIO(audio_bytes)) as container:
        audio_stream = next((s for s in container.streams if s.type == "audio"), None)
        if audio_stream is None:
            raise APIConnectionError("Audio payload contains no audio stream")

        for frame in container.decode(audio_stream):
            for resampled in resampler.resample(frame):
                pcm_out.extend(_float32_plane_to_limited_s16(bytes(resampled.planes[0])))
        for resampled in resampler.resample(None):
            pcm_out.extend(_float32_plane_to_limited_s16(bytes(resampled.planes[0])))

    return _chunk_pcm_to_frames(
        bytes(pcm_out),
        sample_rate=sample_rate,
        num_channels=num_channels,
        frame_ms=frame_ms,
        apply_edge_fade=apply_edge_fade,
        apply_limiter=False,  # already soft-limited during float32 -> s16 conversion
    )


def load_filler_frames(
    name: str,
    *,
    fillers_dir: Path | None = None,
    sample_rate: int = DEFAULT_SAMPLE_RATE,
    num_channels: int = DEFAULT_NUM_CHANNELS,
) -> list[rtc.AudioFrame]:
    """Load and decode a pre-rendered filler clip (e.g. 'hmm', 'let_me_check')."""
    base = fillers_dir or FILLERS_DIR
    clip_path = base / f"{name}.ogg"
    if not clip_path.is_file():
        return []
    try:
        return decode_audio_to_frames(
            clip_path.read_bytes(),
            "audio/ogg; codecs=opus",
            sample_rate=sample_rate,
            num_channels=num_channels,
        )
    except Exception:
        logger.warning("Failed to decode filler clip %s", clip_path, exc_info=True)
        return []


async def run_with_filler(
    awaitable: Awaitable[object],
    *,
    filler_name: str = "let_me_check",
    delay_s: float = FILLER_DELAY_S,
    play_filler: PlayFillerFn | None = None,
) -> object:
    """Play a filler clip if an async tool operation exceeds delay_s (default 350 ms)."""
    if play_filler is None:
        return await awaitable

    triggered = False

    async def _delayed_filler() -> None:
        nonlocal triggered
        await asyncio.sleep(delay_s)
        triggered = True
        try:
            await play_filler(filler_name)
        except Exception:
            logger.warning("Filler clip '%s' playback failed", filler_name, exc_info=True)

    filler_task = asyncio.create_task(_delayed_filler(), name=f"filler-{filler_name}")
    try:
        return await awaitable
    finally:
        if not filler_task.done():
            filler_task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await filler_task
        if triggered:
            logger.debug("Filler clip '%s' triggered after %.0f ms", filler_name, delay_s * 1000)


class TwinTTS(tts.TTS):
    """TTS adapter calling backend /api/tts (or /api/tts/stream) on a locked session tier."""

    def __init__(
        self,
        *,
        api_base_url: str,
        persona_handle: str,
        voice: str = DEFAULT_EDGE_VOICE,
        locked_tier: str | None = None,
        sample_rate: int = DEFAULT_SAMPLE_RATE,
        num_channels: int = DEFAULT_NUM_CHANNELS,
        client: httpx.AsyncClient | None = None,
        on_ttfb: Callable[[float], None] | None = None,
        fillers_dir: Path | None = None,
        stream_enabled: bool | None = None,
    ) -> None:
        super().__init__(
            capabilities=tts.TTSCapabilities(streaming=False, aligned_transcript=False),
            sample_rate=sample_rate,
            num_channels=num_channels,
        )
        self._api_base_url = api_base_url.strip().rstrip("/")
        self._persona_handle = persona_handle.strip().lower()
        self._voice = voice.strip() or DEFAULT_EDGE_VOICE
        self._locked_tier = locked_tier.strip() if locked_tier else None
        # Only an explicitly provided tier or one confirmed by an actual /api/tts response
        # is treated as final; /api/voice/warm may report a warming hint that downgrades on turn 1.
        self._tier_confirmed = bool(self._locked_tier)
        self._tier_lock = asyncio.Lock()
        self._client = client
        self._on_ttfb = on_ttfb
        self._fillers_dir = fillers_dir or FILLERS_DIR
        self._stream_enabled = (
            os.environ.get("TTS_STREAM_ENABLED", "1").strip() == "1"
            if stream_enabled is None
            else bool(stream_enabled)
        )
        self._stream_supported = True

    @property
    def locked_tier(self) -> str | None:
        return self._locked_tier

    @property
    def tier_confirmed(self) -> bool:
        return self._tier_confirmed

    @property
    def model(self) -> str:
        return f"parame-tts:{self._locked_tier or 'unresolved'}"

    @property
    def provider(self) -> str:
        return "parame-backend"

    def load_filler(self, name: str) -> list[rtc.AudioFrame]:
        return load_filler_frames(
            name,
            fillers_dir=self._fillers_dir,
            sample_rate=self.sample_rate,
            num_channels=self.num_channels,
        )

    async def resolve_tier(self) -> str:
        """Fetch an initial TTS tier hint once via /api/voice/warm (locked on first /api/tts reply)."""
        if self._locked_tier is not None:
            return self._locked_tier

        async with self._tier_lock:
            if self._locked_tier is not None:
                return self._locked_tier

            owns_client = self._client is None
            client = self._client or httpx.AsyncClient(timeout=5.0)
            chosen = "t3"
            warming = False
            try:
                resp = await client.post(
                    f"{self._api_base_url}/api/voice/warm",
                    json={"persona_handle": self._persona_handle},
                )
                if resp.status_code == 200:
                    data = resp.json()
                    tier = data.get("tier")
                    warming = bool(data.get("warming", False))
                    if isinstance(tier, str) and tier.strip() in VALID_TIERS:
                        chosen = tier.strip()
            except Exception as exc:
                logger.warning("Tier warm-up failed; hinting t3 for turn 1: %s", type(exc).__name__)
            finally:
                if owns_client:
                    await client.aclose()

            self._locked_tier = chosen
            if warming:
                logger.info(
                    "Initial TTS tier hint '%s' is still warming for '%s'; will lock confirmed X-TTS-Tier on turn 1",
                    chosen,
                    self._persona_handle,
                )
            else:
                logger.info(
                    "Initial TTS tier hint '%s' for persona '%s'; will confirm on turn 1",
                    chosen,
                    self._persona_handle,
                )
            return chosen

    async def synthesize_bytes(self, raw_text: str) -> tuple[bytes, str, str, bool]:
        """Synthesize audio bytes on the confirmed locked tier; fail loudly on mid-call mismatch."""
        clean_text = strip_mood_tags(raw_text)
        if not clean_text:
            return b"", "", self._locked_tier or "t3", False

        tier = await self.resolve_tier()
        owns_client = self._client is None
        client = self._client or httpx.AsyncClient(timeout=15.0)
        payload = {
            "text": clean_text,
            "voice": self._voice,
            "persona_handle": self._persona_handle,
            "tier": tier,
            "cache_ok": True,
        }
        try:
            resp = await client.post(f"{self._api_base_url}/api/tts", json=payload)
            if resp.status_code != 200:
                raise APIStatusError(
                    f"TTS synthesis failed with HTTP {resp.status_code} on tier {tier}",
                    status_code=resp.status_code,
                    body=resp.text[:200],
                )
            audio = resp.content
            if not audio:
                raise APIConnectionError(f"TTS returned empty audio on tier {tier}")
            media_type = resp.headers.get("content-type", "audio/ogg; codecs=opus")
            raw_used_tier = resp.headers.get("x-tts-tier", "").strip()
            used_tier = self._confirm_or_verify_tier(raw_used_tier, tier)

            cached = resp.headers.get("x-tts-cached", "false").lower() == "true"
            return audio, media_type, used_tier, cached
        except (APIStatusError, APIConnectionError):
            raise
        except httpx.HTTPError as exc:
            raise APIConnectionError(f"TTS HTTP error on locked tier {tier}: {type(exc).__name__}") from exc
        finally:
            if owns_client:
                await client.aclose()

    def _confirm_or_verify_tier(self, raw_used_tier: str, requested_tier: str) -> str:
        """Lock X-TTS-Tier on turn 1 and reject mid-call tier switches."""
        if self._tier_confirmed:
            if raw_used_tier and raw_used_tier != self._locked_tier:
                raise APIConnectionError(
                    f"TTS tier mismatch mid-call: locked '{self._locked_tier}' but backend returned '{raw_used_tier}'",
                    retryable=False,
                )
            return self._locked_tier or requested_tier

        if raw_used_tier in VALID_TIERS:
            if raw_used_tier != self._locked_tier:
                logger.info(
                    "Confirmed TTS tier '%s' on turn 1 (warm-up hint was '%s'); locking for session",
                    raw_used_tier,
                    self._locked_tier,
                )
            self._locked_tier = raw_used_tier
        else:
            self._locked_tier = requested_tier
        self._tier_confirmed = True
        return self._locked_tier

    async def stream_audio_bytes(
        self,
        raw_text: str,
    ) -> tuple[str, AsyncIterator[bytes]] | None:
        """Open a streaming TTS request to /api/tts/stream if enabled and supported.

        Returns ``(media_type, byte_chunk_iterator)`` or ``None`` if disabled or if
        the backend returns 404/405 so callers fall back cleanly to ``/api/tts``.
        """
        if not self._stream_enabled or not self._stream_supported:
            return None
        clean_text = strip_mood_tags(raw_text)
        if not clean_text:
            return None

        tier = await self.resolve_tier()
        owns_client = self._client is None
        client = self._client or httpx.AsyncClient(
            timeout=httpx.Timeout(connect=3.0, read=20.0, write=5.0, pool=3.0)
        )
        payload = {
            "text": clean_text,
            "voice": self._voice,
            "persona_handle": self._persona_handle,
            "tier": tier,
            "cache_ok": True,
        }
        try:
            req = client.build_request("POST", f"{self._api_base_url}/api/tts/stream", json=payload)
            resp = await client.send(req, stream=True)
        except httpx.HTTPError as exc:
            if owns_client:
                await client.aclose()
            raise APIConnectionError(
                f"TTS stream HTTP error on locked tier {tier}: {type(exc).__name__}"
            ) from exc

        if resp.status_code in (404, 405):
            await resp.aclose()
            if owns_client:
                await client.aclose()
            self._stream_supported = False
            return None

        if resp.status_code != 200:
            body = (await resp.aread()).decode("utf-8", errors="replace")[:200]
            await resp.aclose()
            if owns_client:
                await client.aclose()
            raise APIStatusError(
                f"TTS stream failed with HTTP {resp.status_code} on tier {tier}",
                status_code=resp.status_code,
                body=body,
            )

        media_type = resp.headers.get("content-type", "audio/mpeg")
        raw_used_tier = resp.headers.get("x-tts-tier", "").strip()
        try:
            self._confirm_or_verify_tier(raw_used_tier, tier)
        except Exception:
            await resp.aclose()
            if owns_client:
                await client.aclose()
            raise

        async def _iter_chunks() -> AsyncIterator[bytes]:
            try:
                async for chunk in resp.aiter_bytes():
                    if chunk:
                        yield chunk
            finally:
                await resp.aclose()
                if owns_client:
                    await client.aclose()

        return media_type, _iter_chunks()

    def synthesize(
        self,
        text: str,
        *,
        conn_options: APIConnectOptions = DEFAULT_API_CONNECT_OPTIONS,
    ) -> TwinTTSChunkedStream:
        return TwinTTSChunkedStream(
            tts_adapter=self,
            input_text=text,
            conn_options=conn_options,
        )


class TwinTTSChunkedStream(tts.ChunkedStream):
    """ChunkedStream that decodes backend TTS audio into uniform LiveKit AudioFrames."""

    def __init__(
        self,
        *,
        tts_adapter: TwinTTS,
        input_text: str,
        conn_options: APIConnectOptions,
    ) -> None:
        super().__init__(tts=tts_adapter, input_text=input_text, conn_options=conn_options)
        self._tts_adapter = tts_adapter

    async def _run(self, output_emitter: tts.AudioEmitter) -> None:
        started = time.perf_counter()
        streamed = await self._tts_adapter.stream_audio_bytes(self._input_text)
        if streamed is not None:
            media_type, chunk_iter = streamed
            mt = media_type.lower().strip()
            segment_id = f"seg-{uuid.uuid4().hex[:12]}"
            output_emitter.initialize(
                request_id=f"tts-{uuid.uuid4().hex[:12]}",
                sample_rate=self._tts_adapter.sample_rate,
                num_channels=self._tts_adapter.num_channels,
                mime_type="audio/pcm",
                stream=True,
            )
            output_emitter.start_segment(segment_id=segment_id)
            ttfb_recorded = False
            try:
                if mt.startswith("audio/pcm") or mt.startswith("audio/raw"):
                    frame_samples = max(1, int(self._tts_adapter.sample_rate * DEFAULT_FRAME_MS / 1000))
                    byte_stream = AudioByteStream(
                        sample_rate=self._tts_adapter.sample_rate,
                        num_channels=self._tts_adapter.num_channels,
                        samples_per_channel=frame_samples,
                    )
                    frame_idx = 0
                    pending = bytearray()
                    async for chunk in chunk_iter:
                        if not ttfb_recorded:
                            ttfb_recorded = True
                            if self._tts_adapter._on_ttfb is not None:
                                self._tts_adapter._on_ttfb((time.perf_counter() - started) * 1000.0)
                        pending.extend(chunk)
                        usable = len(pending) - (len(pending) % (2 * self._tts_adapter.num_channels))
                        if usable <= 0:
                            continue
                        pcm_bytes = bytes(pending[:usable])
                        del pending[:usable]
                        limited = soft_limit_s16_pcm(pcm_bytes, num_channels=self._tts_adapter.num_channels)
                        for frame in byte_stream.push(limited):
                            output_emitter.push_frame(frame)
                            frame_idx += 1
                            if frame_idx & FRAME_YIELD_MASK == 0:
                                await asyncio.sleep(0)
                    for frame in byte_stream.flush():
                        output_emitter.push_frame(frame)
                    output_emitter.flush()
                    return

                # Compressed stream (MP3/Opus): collect chunks and emit TTFB on first byte.
                buf = bytearray()
                async for chunk in chunk_iter:
                    if not ttfb_recorded:
                        ttfb_recorded = True
                        if self._tts_adapter._on_ttfb is not None:
                            self._tts_adapter._on_ttfb((time.perf_counter() - started) * 1000.0)
                    buf.extend(chunk)
                if not buf:
                    output_emitter.flush()
                    return
                frames = await asyncio.to_thread(
                    decode_audio_to_frames,
                    bytes(buf),
                    media_type,
                    sample_rate=self._tts_adapter.sample_rate,
                    num_channels=self._tts_adapter.num_channels,
                )
                if not frames:
                    raise APIConnectionError("Decoded TTS audio produced zero frames")
                for idx, frame in enumerate(frames):
                    output_emitter.push_frame(frame)
                    if idx & FRAME_YIELD_MASK == FRAME_YIELD_MASK:
                        await asyncio.sleep(0)
                output_emitter.flush()
                return
            finally:
                output_emitter.end_segment()

        audio_bytes, media_type, _tier, _cached = await self._tts_adapter.synthesize_bytes(
            self._input_text
        )
        ttfb_ms = (time.perf_counter() - started) * 1000.0
        if self._tts_adapter._on_ttfb is not None:
            self._tts_adapter._on_ttfb(ttfb_ms)

        output_emitter.initialize(
            request_id=f"tts-{uuid.uuid4().hex[:12]}",
            sample_rate=self._tts_adapter.sample_rate,
            num_channels=self._tts_adapter.num_channels,
            mime_type="audio/pcm",
            stream=False,
        )
        if not audio_bytes:
            output_emitter.flush()
            return

        frames = await asyncio.to_thread(
            decode_audio_to_frames,
            audio_bytes,
            media_type,
            sample_rate=self._tts_adapter.sample_rate,
            num_channels=self._tts_adapter.num_channels,
        )
        if not frames:
            raise APIConnectionError("Decoded TTS audio produced zero frames")

        for idx, frame in enumerate(frames):
            output_emitter.push_frame(frame)
            if idx & FRAME_YIELD_MASK == FRAME_YIELD_MASK:
                await asyncio.sleep(0)
        output_emitter.flush()


FISH_DEFAULT_BASE_URL = "https://api.fish.audio"
FISH_DEFAULT_MODEL = "s2.1-pro-free"
FISH_PCM_SAMPLE_RATE = 24000


def is_direct_fish_enabled() -> bool:
    """Return True when Fish Audio direct PCM streaming is configured for the agent."""
    provider = os.environ.get("VOICE_T1_PROVIDER", "").strip().lower()
    api_key = os.environ.get("FISH_AUDIO_API_KEY", "").strip()
    return provider == "fish_api" and bool(api_key)


class DirectFishTTS(tts.TTS):
    """Direct Fish Audio HTTP streaming TTS emitting raw 24 kHz s16le PCM.

    Bypasses the backend HTTP hop and PyAV decoding completely (zero decoder CPU
    on constrained VMs; benchmarked ~650 ms TTFB on ``s2.1-pro-free``).
    """

    def __init__(
        self,
        *,
        api_key: str | None = None,
        model: str | None = None,
        reference_id: str | None = None,
        base_url: str | None = None,
        latency_mode: str | None = None,
        sample_rate: int = FISH_PCM_SAMPLE_RATE,
        num_channels: int = DEFAULT_NUM_CHANNELS,
        client: httpx.AsyncClient | None = None,
        on_ttfb: Callable[[float], None] | None = None,
        fillers_dir: Path | None = None,
    ) -> None:
        super().__init__(
            capabilities=tts.TTSCapabilities(streaming=False, aligned_transcript=False),
            sample_rate=sample_rate,
            num_channels=num_channels,
        )
        self._api_key = (api_key if api_key is not None else os.environ.get("FISH_AUDIO_API_KEY", "")).strip()
        self._model = (model if model is not None else os.environ.get("FISH_AUDIO_MODEL", FISH_DEFAULT_MODEL)).strip() or FISH_DEFAULT_MODEL
        self._reference_id = (
            reference_id if reference_id is not None else os.environ.get("FISH_AUDIO_REFERENCE_ID", "")
        ).strip() or None
        self._base_url = (
            base_url if base_url is not None else os.environ.get("FISH_AUDIO_BASE_URL", FISH_DEFAULT_BASE_URL)
        ).strip().rstrip("/") or FISH_DEFAULT_BASE_URL
        raw_latency = (
            latency_mode if latency_mode is not None else os.environ.get("FISH_AUDIO_LATENCY_MODE", "balanced")
        ).strip().lower()
        self._latency_mode = raw_latency if raw_latency in ("normal", "balanced") else "balanced"
        raw_prebuf = os.environ.get("FISH_PREBUFFER_MS", str(DEFAULT_FISH_PREBUFFER_MS)).strip()
        try:
            self._prebuffer_ms = max(0, min(1200, int(raw_prebuf)))
        except ValueError:
            self._prebuffer_ms = DEFAULT_FISH_PREBUFFER_MS
        raw_chunk_len = os.environ.get("FISH_CHUNK_LENGTH", str(DEFAULT_FISH_CHUNK_LENGTH)).strip()
        try:
            self._chunk_length = max(100, min(300, int(raw_chunk_len)))
        except ValueError:
            self._chunk_length = DEFAULT_FISH_CHUNK_LENGTH
        self._client = client
        self._on_ttfb = on_ttfb
        self._fillers_dir = fillers_dir or FILLERS_DIR

    @property
    def locked_tier(self) -> str:
        return "fish_api"

    @property
    def tier_confirmed(self) -> bool:
        return True

    @property
    def model(self) -> str:
        return f"fish:{self._model}"

    @property
    def provider(self) -> str:
        return "fish-audio"

    def load_filler(self, name: str) -> list[rtc.AudioFrame]:
        return load_filler_frames(
            name,
            fillers_dir=self._fillers_dir,
            sample_rate=self.sample_rate,
            num_channels=self.num_channels,
        )

    async def resolve_tier(self) -> str:
        return "fish_api"

    def synthesize(
        self,
        text: str,
        *,
        conn_options: APIConnectOptions = DEFAULT_API_CONNECT_OPTIONS,
    ) -> _DirectFishChunkedStream:
        return _DirectFishChunkedStream(
            tts_adapter=self,
            input_text=text,
            conn_options=conn_options,
        )


class _DirectFishChunkedStream(tts.ChunkedStream):
    def __init__(
        self,
        *,
        tts_adapter: DirectFishTTS,
        input_text: str,
        conn_options: APIConnectOptions,
    ) -> None:
        super().__init__(tts=tts_adapter, input_text=input_text, conn_options=conn_options)
        self._tts_adapter = tts_adapter

    async def _run(self, output_emitter: tts.AudioEmitter) -> None:
        clean_text = strip_mood_tags(self._input_text)
        output_emitter.initialize(
            request_id=f"fish-{uuid.uuid4().hex[:12]}",
            sample_rate=self._tts_adapter.sample_rate,
            num_channels=self._tts_adapter.num_channels,
            mime_type="audio/pcm",
            stream=True,
        )
        segment_id = f"seg-{uuid.uuid4().hex[:12]}"
        output_emitter.start_segment(segment_id=segment_id)
        if not clean_text:
            output_emitter.flush()
            output_emitter.end_segment()
            return

        payload: dict[str, object] = {
            "text": clean_text,
            "format": "pcm",
            "sample_rate": self._tts_adapter.sample_rate,
            "latency": self._tts_adapter._latency_mode,
            "chunk_length": self._tts_adapter._chunk_length,
        }
        if self._tts_adapter._reference_id:
            payload["reference_id"] = self._tts_adapter._reference_id

        headers = {
            "Authorization": f"Bearer {self._tts_adapter._api_key}",
            "Content-Type": "application/json",
            "model": self._tts_adapter._model,
        }
        url = f"{self._tts_adapter._base_url}/v1/tts"
        owns_client = self._tts_adapter._client is None
        client = self._tts_adapter._client or httpx.AsyncClient(
            timeout=httpx.Timeout(connect=3.0, read=20.0, write=5.0, pool=3.0)
        )
        started = time.perf_counter()
        ttfb_recorded = False
        frame_samples = max(1, int(self._tts_adapter.sample_rate * DEFAULT_FRAME_MS / 1000))
        byte_stream = AudioByteStream(
            sample_rate=self._tts_adapter.sample_rate,
            num_channels=self._tts_adapter.num_channels,
            samples_per_channel=frame_samples,
        )
        # Retain any odd trailing byte across network chunks so s16le samples stay aligned.
        pending = bytearray()
        # Buffer initial audio cushion (default 600 ms) before pushing to WebRTC so
        # mid-sentence Fish `balanced` generation bursts never cause underrun crackling.
        prebuffer_bytes = int(
            self._tts_adapter.sample_rate * 2 * self._tts_adapter.num_channels * (self._tts_adapter._prebuffer_ms / 1000.0)
        )
        prebuffer = bytearray()
        started_emitting = False
        fade_in_samples = max(1, int(self._tts_adapter.sample_rate * EDGE_FADE_MS / 1000.0))
        fade_in_applied = False
        frame_idx = 0

        def _apply_fade_in(pcm: bytes) -> bytes:
            nonlocal fade_in_applied
            if fade_in_applied or not pcm:
                return pcm
            fade_in_applied = True
            total = len(pcm) // 2
            n = min(fade_in_samples, total)
            if n <= 1:
                return pcm
            if _np is not None:
                arr = _np.frombuffer(pcm, dtype="<i2", count=total).copy()
                ramp = 0.5 - 0.5 * _np.cos(_np.pi * _np.arange(n, dtype=_np.float32) / n)
                arr[:n] = _np.rint(arr[:n].astype(_np.float32) * ramp).astype("<i2")
                return arr.tobytes()
            samples_arr = array.array("h")
            samples_arr.frombytes(pcm[: total * 2])
            for i in range(n):
                gain = 0.5 - 0.5 * math.cos(math.pi * i / n)
                samples_arr[i] = int(round(samples_arr[i] * gain))
            return samples_arr.tobytes()

        async def _emit_pcm(pcm: bytes) -> None:
            nonlocal frame_idx
            if not pcm:
                return
            limited = soft_limit_s16_pcm(pcm, num_channels=self._tts_adapter.num_channels)
            limited = _apply_fade_in(limited)
            for frame in byte_stream.push(limited):
                output_emitter.push_frame(frame)
                frame_idx += 1
                if frame_idx & FRAME_YIELD_MASK == 0:
                    await asyncio.sleep(0)

        try:
            async with client.stream("POST", url, headers=headers, json=payload) as resp:
                if resp.status_code != 200:
                    body = (await resp.aread()).decode("utf-8", errors="replace")[:200]
                    raise APIStatusError(
                        f"Fish Audio TTS failed with HTTP {resp.status_code}",
                        status_code=resp.status_code,
                        body=body,
                    )
                async for chunk in resp.aiter_bytes():
                    if not chunk:
                        continue
                    pending.extend(chunk)
                    usable = len(pending) - (len(pending) % 2)
                    if usable <= 0:
                        continue
                    pcm_bytes = bytes(pending[:usable])
                    del pending[:usable]

                    if not started_emitting:
                        prebuffer.extend(pcm_bytes)
                        if len(prebuffer) >= prebuffer_bytes:
                            started_emitting = True
                            if not ttfb_recorded:
                                ttfb_recorded = True
                                if self._tts_adapter._on_ttfb is not None:
                                    self._tts_adapter._on_ttfb((time.perf_counter() - started) * 1000.0)
                            await _emit_pcm(bytes(prebuffer))
                            prebuffer.clear()
                    else:
                        await _emit_pcm(pcm_bytes)

            if not started_emitting and prebuffer:
                started_emitting = True
                if not ttfb_recorded:
                    ttfb_recorded = True
                    if self._tts_adapter._on_ttfb is not None:
                        self._tts_adapter._on_ttfb((time.perf_counter() - started) * 1000.0)
                await _emit_pcm(bytes(prebuffer))
                prebuffer.clear()
            for frame in byte_stream.flush():
                output_emitter.push_frame(frame)
            output_emitter.flush()
        except (APIStatusError, APIConnectionError):
            raise
        except httpx.HTTPError as exc:
            raise APIConnectionError(f"Fish Audio HTTP error: {type(exc).__name__}") from exc
        finally:
            output_emitter.end_segment()
            if owns_client:
                await client.aclose()
