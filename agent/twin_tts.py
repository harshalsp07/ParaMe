"""LiveKit Agents 1.x TTS adapter locked to a single backend tier per session."""

from __future__ import annotations

import asyncio
import contextlib
import io
import logging
import re
import time
import uuid
from collections.abc import Awaitable, Callable
from pathlib import Path

import av
import httpx
from livekit import rtc
from livekit.agents import APIConnectionError, APIStatusError, tts
from livekit.agents.types import DEFAULT_API_CONNECT_OPTIONS, APIConnectOptions

logger = logging.getLogger(__name__)

DEFAULT_SAMPLE_RATE = 24000
DEFAULT_NUM_CHANNELS = 1
DEFAULT_FRAME_MS = 20
DEFAULT_EDGE_VOICE = "en-US-ChristopherNeural"
FILLER_DELAY_S = 0.35
FILLERS_DIR = Path(__file__).resolve().parent / "fillers"
VALID_TIERS = frozenset({"t1", "t2", "t3", "fish_api"})

_MOOD_STRIP_RE = re.compile(
    r"\[MOOD:\s*[^\]]*\]|<mood\b[^>]*/?>|</mood\s*>",
    re.IGNORECASE,
)

PlayFillerFn = Callable[[str], Awaitable[None]]


def strip_mood_tags(text: str) -> str:
    return _MOOD_STRIP_RE.sub("", text).strip()


def _chunk_pcm_to_frames(
    pcm_bytes: bytes,
    *,
    sample_rate: int,
    num_channels: int,
    frame_ms: int = DEFAULT_FRAME_MS,
) -> list[rtc.AudioFrame]:
    bytes_per_sample = 2 * num_channels
    if not pcm_bytes:
        return []
    usable_len = (len(pcm_bytes) // bytes_per_sample) * bytes_per_sample
    if usable_len <= 0:
        return []
    pcm = bytearray(pcm_bytes[:usable_len])

    # Apply a subtle 5 ms linear fade-in/fade-out on utterance boundaries to prevent pops/clicks.
    total_samples = usable_len // bytes_per_sample
    fade_samples = min(max(1, int(sample_rate * 0.005)), total_samples // 4)
    if fade_samples > 1 and total_samples >= 8:
        import array

        samples_arr = array.array("h")
        samples_arr.frombytes(pcm)
        for i in range(fade_samples):
            gain = i / fade_samples
            base_in = i * num_channels
            base_out = (total_samples - 1 - i) * num_channels
            for ch in range(num_channels):
                samples_arr[base_in + ch] = int(samples_arr[base_in + ch] * gain)
                samples_arr[base_out + ch] = int(samples_arr[base_out + ch] * gain)
        pcm = bytearray(samples_arr.tobytes())

    frame_samples = max(1, int(sample_rate * frame_ms / 1000))
    frame_bytes = frame_samples * bytes_per_sample
    frames: list[rtc.AudioFrame] = []
    for offset in range(0, len(pcm), frame_bytes):
        chunk = bytes(pcm[offset : offset + frame_bytes])
        samples = len(chunk) // bytes_per_sample
        if samples <= 0:
            continue
        frames.append(
            rtc.AudioFrame(
                data=chunk,
                sample_rate=sample_rate,
                num_channels=num_channels,
                samples_per_channel=samples,
            )
        )
    return frames


def decode_audio_to_frames(
    audio_bytes: bytes,
    media_type: str = "",
    *,
    sample_rate: int = DEFAULT_SAMPLE_RATE,
    num_channels: int = DEFAULT_NUM_CHANNELS,
    frame_ms: int = DEFAULT_FRAME_MS,
) -> list[rtc.AudioFrame]:
    """Decode Ogg/Opus, MP3, WAV, or raw int16 PCM bytes into real LiveKit AudioFrames."""
    if not audio_bytes:
        return []

    mt = media_type.lower().strip()
    if mt.startswith("audio/pcm") or mt.startswith("audio/raw"):
        return _chunk_pcm_to_frames(
            audio_bytes,
            sample_rate=sample_rate,
            num_channels=num_channels,
            frame_ms=frame_ms,
        )

    layout = "mono" if num_channels == 1 else "stereo"
    resampler = av.AudioResampler(format="s16", layout=layout, rate=sample_rate)
    pcm_out = bytearray()

    with av.open(io.BytesIO(audio_bytes)) as container:
        audio_stream = next((s for s in container.streams if s.type == "audio"), None)
        if audio_stream is None:
            raise APIConnectionError("Audio payload contains no audio stream")

        for frame in container.decode(audio_stream):
            for resampled in resampler.resample(frame):
                pcm_out.extend(bytes(resampled.planes[0]))
        for resampled in resampler.resample(None):
            pcm_out.extend(bytes(resampled.planes[0]))

    return _chunk_pcm_to_frames(
        bytes(pcm_out),
        sample_rate=sample_rate,
        num_channels=num_channels,
        frame_ms=frame_ms,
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
        await play_filler(filler_name)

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
    """TTS adapter calling backend /api/tts using a single tier locked for the session."""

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

            if self._tier_confirmed:
                if raw_used_tier and raw_used_tier != self._locked_tier:
                    raise APIConnectionError(
                        f"TTS tier mismatch mid-call: locked '{self._locked_tier}' but backend returned '{raw_used_tier}'",
                        retryable=False,
                    )
                used_tier = self._locked_tier or tier
            else:
                if raw_used_tier in VALID_TIERS:
                    if raw_used_tier != self._locked_tier:
                        logger.info(
                            "Confirmed TTS tier '%s' on turn 1 (warm-up hint was '%s'); locking for session",
                            raw_used_tier,
                            self._locked_tier,
                        )
                    self._locked_tier = raw_used_tier
                else:
                    self._locked_tier = tier
                self._tier_confirmed = True
                used_tier = self._locked_tier

            cached = resp.headers.get("x-tts-cached", "false").lower() == "true"
            return audio, media_type, used_tier, cached
        except (APIStatusError, APIConnectionError):
            raise
        except httpx.HTTPError as exc:
            raise APIConnectionError(f"TTS HTTP error on locked tier {tier}: {type(exc).__name__}") from exc
        finally:
            if owns_client:
                await client.aclose()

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
    """ChunkedStream that decodes backend TTS audio into real LiveKit AudioFrames."""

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
            if idx & 15 == 15:
                await asyncio.sleep(0)
        output_emitter.flush()
