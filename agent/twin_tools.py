"""LiveKit Agents 1.x @function_tool definitions (named twin_tools.py to avoid shadowing agent/tools/)."""

from __future__ import annotations

import asyncio
import inspect
import json
import logging
import os
import re
import tempfile
import threading
import time
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any, BinaryIO

import av
import httpx
from livekit import rtc
from livekit.agents import function_tool

from agent.twin_llm import TWIN_STATE_TOPIC
from agent.twin_tts import (
    DEFAULT_FRAME_MS,
    DEFAULT_NUM_CHANNELS,
    DEFAULT_SAMPLE_RATE,
    FILLER_DELAY_S,
    PlayFillerFn,
    run_with_filler,
)

logger = logging.getLogger(__name__)

MAX_SONG_BYTES = 16 * 1024 * 1024
_TOKEN_RE = re.compile(r"[a-z0-9]+")
_SENTINEL = object()

AnnounceFn = Callable[[str], Awaitable[None]]
StreamAudioUrlFn = Callable[[str], Awaitable[None]]


def _is_uuid(value: str) -> bool:
    try:
        uuid.UUID(value)
        return True
    except (ValueError, TypeError, AttributeError):
        return False


async def publish_twin_state(room: rtc.Room | None, payload: dict[str, Any]) -> bool:
    """Publish a JSON event over the LiveKit data channel topic 'twin.state'."""
    if room is None:
        return False
    participant = getattr(room, "local_participant", None)
    if participant is None:
        return False
    try:
        await participant.publish_data(
            json.dumps(payload).encode("utf-8"),
            reliable=True,
            topic=TWIN_STATE_TOPIC,
        )
        return True
    except Exception:
        logger.warning("Failed to publish twin.state payload type=%s", payload.get("type"), exc_info=True)
        return False


def _produce_frames_from_file(
    file_obj: BinaryIO,
    *,
    loop: asyncio.AbstractEventLoop,
    queue: asyncio.Queue[Any],
    stop_event: threading.Event,
    sample_rate: int,
    num_channels: int,
    frame_ms: int = DEFAULT_FRAME_MS,
) -> None:
    """Decode audio incrementally on one thread and push bounded 20 ms AudioFrames to queue."""
    bytes_per_sample = 2 * num_channels
    frame_samples = max(1, int(sample_rate * frame_ms / 1000))
    frame_bytes = frame_samples * bytes_per_sample
    layout = "mono" if num_channels == 1 else "stereo"
    resampler = av.AudioResampler(format="s16", layout=layout, rate=sample_rate)
    pending = bytearray()

    def _enqueue(item: Any) -> bool:
        while not stop_event.is_set():
            fut = asyncio.run_coroutine_threadsafe(queue.put(item), loop)
            while not stop_event.is_set():
                try:
                    fut.result(timeout=0.05)
                    return True
                except TimeoutError:
                    continue
                except Exception:
                    return False
            fut.cancel()
        return False

    try:
        file_obj.seek(0)
        with av.open(file_obj) as container:
            audio_stream = next((s for s in container.streams if s.type == "audio"), None)
            if audio_stream is None:
                raise ValueError("Song audio contains no audio stream")

            def _drain_resampled(resampled_frames: Any) -> bool:
                for resampled in resampled_frames:
                    pending.extend(bytes(resampled.planes[0]))
                    while len(pending) >= frame_bytes:
                        chunk = bytes(pending[:frame_bytes])
                        del pending[:frame_bytes]
                        frame = rtc.AudioFrame(
                            data=chunk,
                            sample_rate=sample_rate,
                            num_channels=num_channels,
                            samples_per_channel=frame_samples,
                        )
                        if not _enqueue(frame):
                            return False
                return True

            for decoded in container.decode(audio_stream):
                if stop_event.is_set() or not _drain_resampled(resampler.resample(decoded)):
                    return
            if not stop_event.is_set():
                _drain_resampled(resampler.resample(None))
            if not stop_event.is_set() and pending:
                usable_len = (len(pending) // bytes_per_sample) * bytes_per_sample
                if usable_len > 0:
                    chunk = bytes(pending[:usable_len])
                    frame = rtc.AudioFrame(
                        data=chunk,
                        sample_rate=sample_rate,
                        num_channels=num_channels,
                        samples_per_channel=usable_len // bytes_per_sample,
                    )
                    _enqueue(frame)
    except Exception as exc:
        _enqueue(exc)
    finally:
        _enqueue(_SENTINEL)


async def stream_audio_url_to_room(
    url: str,
    room: rtc.Room | None,
    *,
    client: httpx.AsyncClient | None = None,
    sample_rate: int = DEFAULT_SAMPLE_RATE,
    num_channels: int = DEFAULT_NUM_CHANNELS,
    max_bytes: int = MAX_SONG_BYTES,
) -> None:
    """Stream-download a finished song mix (bounded by max_bytes) and decode incrementally."""
    if room is None or getattr(room, "local_participant", None) is None:
        return

    owns_client = client is None
    http_client = client or httpx.AsyncClient(timeout=30.0)
    tmp_file = tempfile.TemporaryFile()
    total_bytes = 0
    try:
        async with http_client.stream("GET", url) as resp:
            resp.raise_for_status()
            content_length = resp.headers.get("content-length")
            if content_length:
                try:
                    if int(content_length) > max_bytes:
                        raise ValueError(f"Song download exceeds {max_bytes} byte limit")
                except ValueError as exc:
                    if "exceeds" in str(exc):
                        raise
            async for chunk in resp.aiter_bytes():
                if not chunk:
                    continue
                total_bytes += len(chunk)
                if total_bytes > max_bytes:
                    raise ValueError(f"Song download exceeds {max_bytes} byte limit")
                tmp_file.write(chunk)
        if total_bytes == 0:
            return

        loop = asyncio.get_running_loop()
        queue: asyncio.Queue[Any] = asyncio.Queue(maxsize=8)
        stop_event = threading.Event()
        producer = threading.Thread(
            target=_produce_frames_from_file,
            kwargs={
                "file_obj": tmp_file,
                "loop": loop,
                "queue": queue,
                "stop_event": stop_event,
                "sample_rate": sample_rate,
                "num_channels": num_channels,
            },
            daemon=True,
        )
        producer.start()

        source: rtc.AudioSource | None = None
        pub_sid: str | None = None
        try:
            first_item = await queue.get()
            if first_item is _SENTINEL:
                return
            if isinstance(first_item, Exception):
                raise first_item

            source = rtc.AudioSource(sample_rate, num_channels)
            track = rtc.LocalAudioTrack.create_audio_track("twin-song", source)
            publication = await room.local_participant.publish_track(track)
            raw_sid = getattr(publication, "sid", None)
            if isinstance(raw_sid, str) and raw_sid:
                pub_sid = raw_sid

            await source.capture_frame(first_item)
            while True:
                item = await queue.get()
                if item is _SENTINEL:
                    break
                if isinstance(item, Exception):
                    raise item
                await source.capture_frame(item)
            await source.wait_for_playout()
        finally:
            stop_event.set()
            producer.join(timeout=2.0)
            if pub_sid is not None:
                unpublish = getattr(room.local_participant, "unpublish_track", None)
                if callable(unpublish):
                    try:
                        res = unpublish(pub_sid)
                        if inspect.isawaitable(res):
                            await res
                    except Exception:
                        logger.warning("Failed to unpublish song track %s", pub_sid, exc_info=True)
            if source is not None:
                aclose = getattr(source, "aclose", None)
                if callable(aclose):
                    try:
                        res = aclose()
                        if inspect.isawaitable(res):
                            await res
                    except Exception:
                        logger.warning("Failed to close song audio source", exc_info=True)
    finally:
        tmp_file.close()
        if owns_client:
            await http_client.aclose()


@dataclass
class TwinToolContext:
    api_base_url: str
    persona_handle: str
    persona_id: str
    session_id: str
    internal_secret: str
    memory_cache: dict[str, dict[str, Any]] = field(default_factory=dict)
    room: rtc.Room | None = None
    http_client: httpx.AsyncClient | None = None
    play_filler: PlayFillerFn | None = None
    announce_fn: AnnounceFn | None = None
    stream_audio_url_fn: StreamAudioUrlFn | None = None
    poll_interval_s: float = 2.0
    song_timeout_s: float = 180.0
    filler_delay_s: float = FILLER_DELAY_S

    def _base(self) -> str:
        return self.api_base_url.strip().rstrip("/")

    async def _request(self, method: str, path: str, **kwargs: Any) -> httpx.Response:
        owns = self.http_client is None
        client = self.http_client or httpx.AsyncClient(timeout=15.0)
        try:
            return await client.request(method, f"{self._base()}{path}", **kwargs)
        finally:
            if owns:
                await client.aclose()


def build_twin_tools(ctx: TwinToolContext) -> list[Any]:
    """Create the 8 LiveKit @function_tool handlers bound to a TwinToolContext."""

    @function_tool(name="recall_memory")
    async def recall_memory(query: str) -> str:
        """Recall relevant public memories from Memory OS v2 (with in-call cache fallback)."""

        async def _lookup() -> str:
            remote_items: list[dict[str, Any]] = []
            if ctx.internal_secret and _is_uuid(ctx.persona_id):
                try:
                    resp = await ctx._request(
                        "POST",
                        "/internal/memories/recall",
                        headers={"X-Internal-Secret": ctx.internal_secret},
                        json={
                            "persona_id": ctx.persona_id,
                            "query": query.strip(),
                            "limit": 4,
                        },
                    )
                    if resp.status_code == 200:
                        data = resp.json()
                        raw_items = data.get("memories") if isinstance(data, dict) else None
                        if isinstance(raw_items, list):
                            remote_items = [m for m in raw_items if isinstance(m, dict)]
                            for m in remote_items:
                                mem_id = str(m.get("id") or "").strip()
                                if mem_id:
                                    ctx.memory_cache[mem_id] = m
                except Exception:
                    logger.debug("Remote Memory OS recall failed; falling back to cache", exc_info=True)

            if remote_items:
                lines = [
                    f"{m.get('id')}: {m.get('caption') or m.get('narrative_text') or 'memory'}"
                    + (f" ({m['date']})" if m.get("date") else "")
                    for m in remote_items[:3]
                ]
                return "Recalled memories: " + "; ".join(lines)

            query_tokens = set(_TOKEN_RE.findall(query.lower()))
            if not ctx.memory_cache:
                return f"No recalled memories match '{query}' yet."
            scored: list[tuple[int, dict[str, Any]]] = []
            for mem in ctx.memory_cache.values():
                haystack = " ".join(
                    str(mem.get(k) or "") for k in ("id", "caption", "narrative_text", "date")
                ).lower()
                mem_tokens = set(_TOKEN_RE.findall(haystack))
                overlap = len(query_tokens & mem_tokens)
                if overlap > 0:
                    scored.append((overlap, mem))
            if not scored:
                return f"No recalled memories match '{query}'."
            scored.sort(key=lambda pair: pair[0], reverse=True)
            lines = [
                f"{m.get('id')}: {m.get('caption') or m.get('narrative_text') or 'memory'}"
                + (f" ({m['date']})" if m.get("date") else "")
                for _score, m in scored[:3]
            ]
            return "Recalled memories: " + "; ".join(lines)

        result = await run_with_filler(
            _lookup(),
            filler_name="hmm",
            delay_s=ctx.filler_delay_s,
            play_filler=ctx.play_filler,
        )
        return str(result)

    @function_tool(name="show_photo")
    async def show_photo(memory_id: str) -> str:
        """Display a recalled memory's photo card to the visitor via the twin.state data channel."""
        mem = ctx.memory_cache.get(memory_id.strip())
        if not mem or not mem.get("image_url"):
            return f"No photo found for memory '{memory_id}'."
        card = {
            "type": "photo",
            "id": str(mem.get("id") or memory_id),
            "image_url": mem["image_url"],
            "caption": mem.get("caption", ""),
            "date": mem.get("date"),
        }
        await publish_twin_state(ctx.room, card)
        return f"Showing photo card for memory {card['id']}."

    @function_tool(name="now_playing")
    async def now_playing() -> str:
        """Check the track currently playing on Spotify."""

        async def _fetch() -> str:
            resp = await ctx._request("GET", "/api/spotify/now-playing")
            if resp.status_code != 200:
                return "Could not check Spotify right now."
            data = resp.json()
            if not data.get("isPlaying") or not data.get("track"):
                return "Nothing is playing on Spotify right now."
            artist = data.get("artist") or "unknown artist"
            return f"Currently playing {data['track']} by {artist}."

        result = await run_with_filler(
            _fetch(),
            filler_name="let_me_check",
            delay_s=ctx.filler_delay_s,
            play_filler=ctx.play_filler,
        )
        return str(result)

    @function_tool(name="sing")
    async def sing(topic: str, genre: str = "indie pop") -> str:
        """Generate an original song via POST /api/songs and stream mix.opus into the call."""
        headers = {"X-Internal-Secret": ctx.internal_secret} if ctx.internal_secret else None
        resp = await ctx._request(
            "POST",
            "/api/songs",
            headers=headers,
            json={
                "persona_handle": ctx.persona_handle,
                "mood": "warm",
                "genre": genre,
                "topic": topic,
            },
        )
        if resp.status_code == 402:
            return "The studio GPU budget is reached for this month."
        if resp.status_code == 429:
            return "Daily song limit reached — try again tomorrow."
        if resp.status_code != 200:
            return f"Couldn't start the song right now (HTTP {resp.status_code})."

        body = resp.json()
        song = body.get("song") if isinstance(body, dict) else None
        if not isinstance(song, dict) or not song.get("id"):
            return "Song request did not return a song ID."

        song_id = str(song["id"])
        status = str(song.get("status") or "")
        mix_url = song.get("mix_url")

        if status != "ready" and ctx.announce_fn is not None:
            await ctx.announce_fn("Give me a minute, warming up!")

        deadline = time.monotonic() + ctx.song_timeout_s
        while status not in ("ready", "failed") or (status == "ready" and not mix_url):
            if time.monotonic() >= deadline:
                return f"Song {song_id} is still rendering; check the gallery in a moment."
            await asyncio.sleep(ctx.poll_interval_s)
            poll = await ctx._request("GET", f"/api/songs/{song_id}")
            if poll.status_code != 200:
                continue
            polled = poll.json()
            if isinstance(polled, dict):
                status = str(polled.get("status") or "")
                mix_url = polled.get("mix_url")

        if status == "failed" or not mix_url:
            return f"Song {song_id} failed to render."

        if ctx.stream_audio_url_fn is not None:
            await ctx.stream_audio_url_fn(str(mix_url))
        else:
            await stream_audio_url_to_room(str(mix_url), ctx.room, client=ctx.http_client)
        return f"Song {song_id} is ready and playing now."

    @function_tool(name="request_human")
    async def request_human(reason: str) -> str:
        """Flag the session for human takeover via twin.state and /internal/logs."""

        async def _notify() -> str:
            await publish_twin_state(
                ctx.room,
                {
                    "type": "human_takeover_requested",
                    "reason": reason,
                    "session_id": ctx.session_id,
                },
            )
            if ctx.internal_secret and _is_uuid(ctx.persona_id):
                await ctx._request(
                    "POST",
                    "/internal/logs",
                    headers={"X-Internal-Secret": ctx.internal_secret},
                    json={
                        "persona_id": ctx.persona_id,
                        "channel": "voice",
                        "session_id": ctx.session_id,
                        "sender_type": "user",
                        "message_text": f"[REQUEST_HUMAN] {reason}",
                        "is_audio": False,
                        "audio_url": None,
                    },
                )
            return "Human takeover requested — the creator has been notified."

        result = await run_with_filler(
            _notify(),
            filler_name="let_me_check",
            delay_s=ctx.filler_delay_s,
            play_filler=ctx.play_filler,
        )
        return str(result)

    @function_tool(name="show_card")
    async def show_card(card_type: str, title: str, url: str = "", summary: str = "") -> str:
        """Display a rich context card (photo, repo, code, booking, spotify, link) beside the avatar."""
        card_id = f"card_{uuid.uuid4().hex[:10]}"
        await publish_twin_state(
            ctx.room,
            {
                "type": "show_card",
                "card_id": card_id,
                "card_type": card_type,
                "payload": {"title": title, "url": url, "summary": summary},
                "glance_deg": 12,
            },
        )
        return f"Showing {card_type} card '{title}'."

    @function_tool(name="set_scene")
    async def set_scene(scene_id: str, transition_ms: int = 1200) -> str:
        """Switch the visitor's dynamic studio scene (warm_atelier, monsoon_studio, golden_rooftop, live_local_mirror)."""
        allowed = {"warm_atelier", "monsoon_studio", "golden_rooftop", "live_local_mirror"}
        clean_id = scene_id.strip().lower()
        if clean_id not in allowed:
            return f"Unknown scene '{scene_id}'. Available: {', '.join(sorted(allowed))}."
        await publish_twin_state(
            ctx.room,
            {
                "type": "scene_switch",
                "scene_id": clean_id,
                "transition_ms": max(200, min(4000, int(transition_ms))),
            },
        )
        return f"Switched scene to {clean_id}."

    @function_tool(name="book_meeting")
    async def book_meeting(topic: str = "Intro chat") -> str:
        """Share the creator's booking link card so the visitor can schedule time."""
        booking_url = os.environ.get("CALCOM_BOOKING_URL", "").strip()
        if not booking_url:
            return "No booking link is configured yet — ask the creator directly."
        await publish_twin_state(
            ctx.room,
            {
                "type": "show_card",
                "card_id": f"book_{uuid.uuid4().hex[:8]}",
                "card_type": "booking",
                "payload": {"title": topic, "url": booking_url},
                "glance_deg": 12,
            },
        )
        return f"Shared booking link for '{topic}'."

    return [
        recall_memory,
        show_photo,
        show_card,
        now_playing,
        set_scene,
        book_meeting,
        sing,
        request_human,
    ]
