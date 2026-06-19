"""LiveKit Agents 1.x @function_tool definitions (named twin_tools.py to avoid shadowing agent/tools/)."""

from __future__ import annotations

import asyncio
import json
import logging
import re
import time
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

import httpx
from livekit import rtc
from livekit.agents import function_tool

from agent.twin_llm import TWIN_STATE_TOPIC
from agent.twin_tts import (
    DEFAULT_NUM_CHANNELS,
    DEFAULT_SAMPLE_RATE,
    FILLER_DELAY_S,
    PlayFillerFn,
    decode_audio_to_frames,
    run_with_filler,
)

logger = logging.getLogger(__name__)

_TOKEN_RE = re.compile(r"[a-z0-9]+")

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


async def stream_audio_url_to_room(
    url: str,
    room: rtc.Room | None,
    *,
    client: httpx.AsyncClient | None = None,
    sample_rate: int = DEFAULT_SAMPLE_RATE,
    num_channels: int = DEFAULT_NUM_CHANNELS,
) -> None:
    """Download a finished song mix (e.g. mix.opus) and stream PCM AudioFrames to the room."""
    if room is None or getattr(room, "local_participant", None) is None:
        return

    owns_client = client is None
    http_client = client or httpx.AsyncClient(timeout=30.0)
    try:
        resp = await http_client.get(url)
        resp.raise_for_status()
        media_type = resp.headers.get("content-type", "audio/ogg; codecs=opus")
        frames = await asyncio.to_thread(
            decode_audio_to_frames,
            resp.content,
            media_type,
            sample_rate=sample_rate,
            num_channels=num_channels,
        )
    finally:
        if owns_client:
            await http_client.aclose()

    if not frames:
        return

    source = rtc.AudioSource(sample_rate, num_channels)
    track = rtc.LocalAudioTrack.create_audio_track("twin-song", source)
    await room.local_participant.publish_track(track)
    for frame in frames:
        await source.capture_frame(frame)
    await source.wait_for_playout()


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
    """Create the 5 LiveKit @function_tool handlers bound to a TwinToolContext."""

    @function_tool(name="recall_memory")
    async def recall_memory(query: str) -> str:
        """Recall relevant memories already surfaced during this conversation."""

        async def _lookup() -> str:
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
        if ctx.announce_fn is not None:
            await ctx.announce_fn("Give me a minute, warming up!")

        resp = await ctx._request(
            "POST",
            "/api/songs",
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

    return [recall_memory, show_photo, now_playing, sing, request_human]
