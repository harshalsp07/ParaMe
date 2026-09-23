"""TDD tests for LiveKit Agents 1.x adapters, tools, worker config, and 1 GB VM infra."""

from __future__ import annotations

import asyncio
import io
import json
import math
import struct
import sys
import uuid
import wave
from pathlib import Path
from typing import Any

import httpx
import pytest
import yaml
from livekit import rtc
from livekit.agents import llm, tts

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))


class _FakeLocalParticipant:
    def __init__(self) -> None:
        self.published: list[dict[str, Any]] = []
        self.published_tracks: list[Any] = []

    async def publish_data(
        self,
        payload: bytes | str,
        *,
        reliable: bool = True,
        destination_identities: list[str] | None = None,
        topic: str = "",
    ) -> None:
        raw = payload.decode("utf-8") if isinstance(payload, bytes) else payload
        self.published.append(
            {
                "data": json.loads(raw),
                "reliable": reliable,
                "topic": topic,
                "destination_identities": destination_identities or [],
            }
        )

    async def publish_track(self, track: Any, options: Any = None) -> Any:
        self.published_tracks.append((track, options))
        return track


class _FakeRoom:
    def __init__(self, name: str = "room_harshal_abc123") -> None:
        self.name = name
        self.local_participant = _FakeLocalParticipant()


def _make_wav_bytes(sample_rate: int = 24000, duration_ms: int = 120) -> bytes:
    """Create valid mono 16-bit PCM WAV bytes for codec-decode testing."""
    num_samples = int(sample_rate * duration_ms / 1000)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        frames = bytearray()
        for i in range(num_samples):
            val = int(12000 * math.sin(2 * math.pi * 440.0 * i / sample_rate))
            frames.extend(struct.pack("<h", val))
        wf.writeframes(bytes(frames))
    return buf.getvalue()


def _make_ogg_opus_bytes(sample_rate: int = 48000, duration_ms: int = 120) -> bytes:
    """Encode a short Ogg/Opus clip using PyAV (already bundled with livekit-agents)."""
    import av

    buf = io.BytesIO()
    with av.open(buf, mode="w", format="ogg") as container:
        stream = container.add_stream("libopus", rate=sample_rate)
        stream.layout = "mono"
        total_samples = int(sample_rate * duration_ms / 1000)
        chunk = 960
        for start in range(0, total_samples, chunk):
            count = min(chunk, total_samples - start)
            pcm = bytearray()
            for i in range(start, start + count):
                val = int(10000 * math.sin(2 * math.pi * 440.0 * i / sample_rate))
                pcm.extend(struct.pack("<h", val))
            frame = av.AudioFrame(format="s16", layout="mono", samples=count)
            frame.sample_rate = sample_rate
            frame.planes[0].update(bytes(pcm))
            for packet in stream.encode(frame):
                container.mux(packet)
        for packet in stream.encode(None):
            container.mux(packet)
    return buf.getvalue()


@pytest.mark.asyncio
async def test_twin_llm_parses_ndjson_and_strips_mood_from_speech():
    from agent.twin_llm import TwinBrainLLM

    captured_requests: list[httpx.Request] = []
    events = [
        {"type": "mood", "mood": "happy", "intensity": 0.85},
        {
            "type": "memory",
            "id": "mem-1",
            "image_url": "https://cdn.example.com/mem1.jpg",
            "caption": "Hackathon win",
            "date": "2025-05-01",
        },
        {"type": "token", "t": "[MOOD: happy] Hey "},
        {"type": "token", "t": "there, <mood name=\"warm\" intensity=\"0.7\">glad</mood> to chat!"},
        {"type": "sentence", "i": 0, "text": "Hey there, glad to chat!"},
        {
            "type": "done",
            "session_id": "sess-1",
            "provider": "gemini",
            "timings_ms": {"llm_ttft_ms": 142.5, "total_ms": 380.0},
        },
    ]
    ndjson_body = "\n".join(json.dumps(e) for e in events) + "\n"

    def handler(request: httpx.Request) -> httpx.Response:
        captured_requests.append(request)
        return httpx.Response(
            200,
            headers={"content-type": "application/x-ndjson"},
            content=ndjson_body.encode("utf-8"),
        )

    room = _FakeRoom()
    memory_cache: dict[str, dict[str, Any]] = {}
    timings_seen: list[dict[str, float]] = []

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        brain_llm = TwinBrainLLM(
            api_base_url="http://backend:8000/",
            internal_secret="super-secret-token",
            persona_handle="harshal",
            session_id="sess-1",
            room=room,
            client=client,
            memory_cache=memory_cache,
            on_timings=timings_seen.append,
        )

        chat_ctx = llm.ChatContext()
        chat_ctx.add_message(role="system", content="Ignored system prompt.")
        chat_ctx.add_message(role="user", content="Previous question")
        chat_ctx.add_message(role="assistant", content="Previous answer")
        chat_ctx.add_message(role="user", content="Tell me about the hackathon!")

        stream = brain_llm.chat(chat_ctx=chat_ctx)
        chunks: list[str] = []
        async for chunk in stream:
            if chunk.delta and chunk.delta.content:
                chunks.append(chunk.delta.content)
        await stream.aclose()

    assert len(captured_requests) == 1
    req = captured_requests[0]
    assert req.method == "POST"
    assert str(req.url) == "http://backend:8000/internal/brain/stream"
    assert req.headers.get("x-internal-secret") == "super-secret-token"
    assert "/api/twin/chat" not in str(req.url)

    payload = json.loads(req.content.decode("utf-8"))
    assert payload == {
        "persona_handle": "harshal",
        "message": "Tell me about the hackathon!",
        "history": [
            {"role": "user", "content": "Previous question"},
            {"role": "assistant", "content": "Previous answer"},
        ],
        "channel": "voice",
        "session_id": "sess-1",
    }

    spoken = "".join(chunks)
    assert "Hey there," in spoken
    assert "glad to chat!" in spoken
    assert "[MOOD:" not in spoken
    assert "<mood" not in spoken
    assert "</mood>" not in spoken

    assert len(room.local_participant.published) == 2
    assert room.local_participant.published[0]["topic"] == "twin.state"
    assert room.local_participant.published[0]["data"] == {
        "type": "mood",
        "mood": "happy",
        "intensity": 0.85,
    }
    assert room.local_participant.published[1]["topic"] == "twin.state"
    assert room.local_participant.published[1]["data"] == {
        "type": "memory",
        "id": "mem-1",
        "image_url": "https://cdn.example.com/mem1.jpg",
        "caption": "Hackathon win",
        "date": "2025-05-01",
    }
    assert "mem-1" in memory_cache
    assert timings_seen == [{"llm_ttft_ms": 142.5, "total_ms": 380.0}]


@pytest.mark.asyncio
async def test_twin_tts_locks_single_tier_per_session(tmp_path: Path):
    from agent.twin_tts import TwinTTS, run_with_filler

    opus_audio = _make_ogg_opus_bytes(sample_rate=48000, duration_ms=100)
    calls: list[tuple[str, dict[str, Any]]] = []
    warm_count = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal warm_count
        body = json.loads(request.content.decode("utf-8"))
        calls.append((request.url.path, body))
        if request.url.path == "/api/voice/warm":
            warm_count += 1
            return httpx.Response(200, json={"tier": "t1", "warming": False})
        if request.url.path == "/api/tts":
            assert body["tier"] == "t1"
            if body["text"] == "fail please":
                return httpx.Response(502, json={"detail": "TTS synthesis failed"})
            return httpx.Response(
                200,
                content=opus_audio,
                headers={
                    "content-type": "audio/ogg; codecs=opus",
                    "X-TTS-Tier": "t1",
                    "X-TTS-Cached": "false",
                },
            )
        return httpx.Response(404)

    ttfb_samples: list[float] = []
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        twin_tts = TwinTTS(
            api_base_url="http://backend:8000",
            persona_handle="harshal",
            client=client,
            on_ttfb=ttfb_samples.append,
        )

        # Tier resolved exactly once and locked for the whole session.
        assert await twin_tts.resolve_tier() == "t1"
        assert await twin_tts.resolve_tier() == "t1"
        assert warm_count == 1
        assert twin_tts.locked_tier == "t1"

        stream1 = twin_tts.synthesize("[MOOD: happy] Hello world.")
        frames: list[rtc.AudioFrame] = []
        async for ev in stream1:
            frames.append(ev.frame)
        await stream1.aclose()

        assert len(frames) > 0
        assert all(isinstance(f, rtc.AudioFrame) for f in frames)
        assert all(f.sample_rate == twin_tts.sample_rate for f in frames)
        assert all(f.num_channels == 1 for f in frames)
        assert sum(f.samples_per_channel for f in frames) > 0
        assert len(ttfb_samples) == 1 and ttfb_samples[0] >= 0.0

        # A second turn must stay on t1 even after a failure (never switch tiers mid-call).
        from livekit.agents.types import APIConnectOptions

        stream2 = twin_tts.synthesize("fail please", conn_options=APIConnectOptions(max_retry=0))
        with pytest.raises(Exception):
            async for _ in stream2:
                pass
        await stream2.aclose()
        assert twin_tts.locked_tier == "t1"

    tts_calls = [body for path, body in calls if path == "/api/tts"]
    assert len(tts_calls) == 2
    assert all(c["tier"] == "t1" for c in tts_calls)
    assert tts_calls[0]["text"] == "Hello world."
    assert tts_calls[0]["persona_handle"] == "harshal"
    assert tts_calls[0]["tier"] == "t1"
    assert tts_calls[1]["tier"] == "t1"
    assert warm_count == 1

    # Filler clip plays when a tool call takes > 350 ms, and does NOT play when fast.
    filler_dir = tmp_path / "fillers"
    filler_dir.mkdir()
    (filler_dir / "hmm.ogg").write_bytes(opus_audio)
    played: list[str] = []

    async def slow_tool() -> str:
        await asyncio.sleep(0.45)
        return "done"

    async def fast_tool() -> str:
        await asyncio.sleep(0.05)
        return "quick"

    async def record_filler(name: str) -> None:
        played.append(name)

    assert await run_with_filler(fast_tool(), filler_name="hmm", delay_s=0.35, play_filler=record_filler) == "quick"
    assert played == []
    assert await run_with_filler(slow_tool(), filler_name="hmm", delay_s=0.35, play_filler=record_filler) == "done"
    assert played == ["hmm"]


@pytest.mark.asyncio
async def test_log_turn_posts_to_internal_logs_never_chat():
    from agent.main import log_turn

    captured: list[httpx.Request] = []
    persona_id = str(uuid.uuid4())

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(request)
        return httpx.Response(200, json={"status": "logged", "id": str(uuid.uuid4())})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        ok = await log_turn(
            "http://backend:8000",
            "secret-xyz",
            persona_id=persona_id,
            session_id="sess-42",
            sender_type="persona",
            message_text="Hey there!",
            channel="voice",
            is_audio=True,
            client=client,
        )

    assert ok is True
    assert len(captured) == 1
    req = captured[0]
    assert str(req.url) == "http://backend:8000/internal/logs"
    assert "/api/twin/chat" not in str(req.url)
    assert req.headers.get("x-internal-secret") == "secret-xyz"
    assert json.loads(req.content.decode("utf-8")) == {
        "persona_id": persona_id,
        "channel": "voice",
        "session_id": "sess-42",
        "sender_type": "persona",
        "message_text": "Hey there!",
        "is_audio": True,
        "audio_url": None,
    }


def _parse_mem_limit_mb(raw: str) -> float:
    text = str(raw).strip().lower()
    if text.endswith("g") or text.endswith("gb"):
        return float(text.rstrip("gb")) * 1024.0
    if text.endswith("m") or text.endswith("mb"):
        return float(text.rstrip("mb"))
    if text.endswith("k") or text.endswith("kb"):
        return float(text.rstrip("kb")) / 1024.0
    return float(text) / (1024.0 * 1024.0)


def test_compose_has_no_db_or_livekit_by_default_and_memory_limits_under_560m():
    compose_path = REPO_ROOT / "infra" / "docker-compose.yml"
    selfhost_path = REPO_ROOT / "infra" / "docker-compose.selfhost-lk.yml"
    prod_path = REPO_ROOT / "infra" / "docker-compose.prod.yml"

    compose = yaml.safe_load(compose_path.read_text(encoding="utf-8"))
    services = compose["services"]

    assert set(services.keys()) == {"caddy", "backend", "agent"}
    assert "db" not in services
    assert "livekit" not in services

    assert _parse_mem_limit_mb(services["caddy"]["mem_limit"]) == 64.0
    assert _parse_mem_limit_mb(services["backend"]["mem_limit"]) == 200.0
    assert _parse_mem_limit_mb(services["agent"]["mem_limit"]) == 280.0
    total_mb = sum(_parse_mem_limit_mb(s["mem_limit"]) for s in services.values())
    assert total_mb <= 550.0
    assert total_mb < 560.0

    # Ensure local turn-detector preload is disabled in container env.
    agent_env = services["agent"].get("environment", {})
    if isinstance(agent_env, list):
        assert any("LIVEKIT_AGENTS_PRELOAD_LOCAL_INFERENCE=0" in item for item in agent_env)
    else:
        assert str(agent_env.get("LIVEKIT_AGENTS_PRELOAD_LOCAL_INFERENCE")) == "0"

    selfhost = yaml.safe_load(selfhost_path.read_text(encoding="utf-8"))
    assert "livekit" in selfhost["services"]
    assert _parse_mem_limit_mb(selfhost["services"]["livekit"]["mem_limit"]) == 128.0
    volumes = selfhost["services"]["livekit"].get("volumes", [])
    assert any("livekit.yaml" in v for v in volumes)

    prod = yaml.safe_load(prod_path.read_text(encoding="utf-8"))
    assert set(prod["services"].keys()) == {"caddy", "backend", "agent"}


def test_turn_handling_cloud_vs_selfhosted_never_loads_local_model(monkeypatch):
    from livekit.agents import inference

    from agent.main import build_turn_handling, parse_dispatch_metadata

    monkeypatch.setenv("LIVEKIT_API_KEY", "lk-test-key")
    monkeypatch.setenv("LIVEKIT_API_SECRET", "s" * 36)
    cloud_cfg = build_turn_handling("cloud")
    assert isinstance(cloud_cfg["turn_detection"], inference.TurnDetector)
    assert cloud_cfg["turn_detection"]._model == "turn-detector-v1"
    assert cloud_cfg["turn_detection"]._local_fallback is False
    assert cloud_cfg["turn_detection"]._cloud_opts is not None

    monkeypatch.delenv("LIVEKIT_API_KEY", raising=False)
    monkeypatch.delenv("LIVEKIT_API_SECRET", raising=False)
    monkeypatch.delenv("LIVEKIT_INFERENCE_API_KEY", raising=False)
    monkeypatch.delenv("LIVEKIT_INFERENCE_API_SECRET", raising=False)
    cloud_no_creds = build_turn_handling("cloud")
    assert cloud_no_creds["turn_detection"] == "vad"
    assert cloud_no_creds["min_endpointing_delay"] == 0.55

    selfhosted_cfg = build_turn_handling("selfhosted")
    assert selfhosted_cfg["turn_detection"] == "vad"
    assert selfhosted_cfg["min_endpointing_delay"] == 0.55

    assert parse_dispatch_metadata(
        json.dumps({"persona_handle": "alice", "session_id": "sess-99"}),
        default_handle="harshal",
        default_session_id="room-1",
    ) == ("alice", "sess-99")
    assert parse_dispatch_metadata(
        "bob",
        default_handle="harshal",
        default_session_id="room-1",
    ) == ("bob", "room-1")


@pytest.mark.asyncio
async def test_twin_tools_execute_expected_contracts():
    from agent.twin_tools import TwinToolContext, build_twin_tools

    room = _FakeRoom()
    announcements: list[str] = []
    streamed_urls: list[str] = []
    requests_seen: list[httpx.Request] = []
    persona_id = str(uuid.uuid4())
    song_id = str(uuid.uuid4())
    poll_calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal poll_calls
        requests_seen.append(request)
        if request.url.path == "/api/spotify/now-playing":
            return httpx.Response(200, json={"track": "Nights", "artist": "Frank Ocean", "isPlaying": True})
        if request.url.path == "/api/songs" and request.method == "POST":
            return httpx.Response(
                200,
                json={"song": {"id": song_id, "status": "queued", "mix_url": None}, "cached": False},
            )
        if request.url.path == f"/api/songs/{song_id}" and request.method == "GET":
            poll_calls += 1
            if poll_calls < 2:
                return httpx.Response(200, json={"id": song_id, "status": "running", "mix_url": None})
            return httpx.Response(
                200,
                json={"id": song_id, "status": "ready", "mix_url": "https://cdn.example.com/mix.opus"},
            )
        if request.url.path == "/internal/logs":
            return httpx.Response(200, json={"status": "logged", "id": str(uuid.uuid4())})
        return httpx.Response(404)

    async def announce(msg: str) -> None:
        announcements.append(msg)

    async def stream_url(url: str) -> None:
        streamed_urls.append(url)

    memory_cache = {
        "mem-42": {
            "id": "mem-42",
            "image_url": "https://cdn.example.com/trip.jpg",
            "caption": "Tokyo ramen late night",
            "date": "2025-11-12",
        }
    }

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        ctx = TwinToolContext(
            api_base_url="http://backend:8000",
            persona_handle="harshal",
            persona_id=persona_id,
            session_id="sess-tools",
            internal_secret="sec",
            memory_cache=memory_cache,
            room=room,
            http_client=client,
            announce_fn=announce,
            stream_audio_url_fn=stream_url,
            poll_interval_s=0.01,
            song_timeout_s=1.0,
        )
        tools = {t.info.name: t for t in build_twin_tools(ctx)}
        assert set(tools.keys()) == {
            "recall_memory",
            "show_photo",
            "show_card",
            "now_playing",
            "set_scene",
            "book_meeting",
            "sing",
            "request_human",
        }

        recalled = await tools["recall_memory"]("Tokyo ramen")
        assert "mem-42" in recalled and "Tokyo ramen" in recalled

        photo_res = await tools["show_photo"]("mem-42")
        assert "mem-42" in photo_res
        assert room.local_participant.published[-1] == {
            "data": {
                "type": "photo",
                "id": "mem-42",
                "image_url": "https://cdn.example.com/trip.jpg",
                "caption": "Tokyo ramen late night",
                "date": "2025-11-12",
            },
            "reliable": True,
            "topic": "twin.state",
            "destination_identities": [],
        }

        playing = await tools["now_playing"]()
        assert "Nights" in playing and "Frank Ocean" in playing

        sing_res = await tools["sing"](topic="midnight coding", genre="synthwave")
        assert "ready" in sing_res.lower() or "playing" in sing_res.lower()
        assert announcements == ["Give me a minute, warming up!"]
        assert streamed_urls == ["https://cdn.example.com/mix.opus"]

        human_res = await tools["request_human"]("Wants to hire for consulting")
        assert "notified" in human_res.lower() or "requested" in human_res.lower()
        assert room.local_participant.published[-1]["data"]["type"] == "human_takeover_requested"
        log_req = [r for r in requests_seen if r.url.path == "/internal/logs"][-1]
        assert log_req.headers.get("x-internal-secret") == "sec"


@pytest.mark.asyncio
async def test_twin_tts_cold_start_locks_confirmed_tier_and_rejects_mid_call_change():
    from livekit.agents import APIConnectionError
    from livekit.agents.types import APIConnectOptions

    from agent.twin_tts import TwinTTS

    opus_audio = _make_ogg_opus_bytes(sample_rate=48000, duration_ms=60)
    tts_requests: list[dict[str, Any]] = []
    turn_idx = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal turn_idx
        body = json.loads(request.content.decode("utf-8"))
        if request.url.path == "/api/voice/warm":
            # Cold-start hint: t1 is still warming.
            return httpx.Response(200, json={"tier": "t1", "warming": True})
        if request.url.path == "/api/tts":
            turn_idx += 1
            tts_requests.append(body)
            # Turn 1 actually falls back to t2; turn 2 maliciously/erroneously returns t1.
            returned_tier = "t2" if turn_idx == 1 else "t1"
            return httpx.Response(
                200,
                content=opus_audio,
                headers={"content-type": "audio/ogg; codecs=opus", "X-TTS-Tier": returned_tier},
            )
        return httpx.Response(404)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        twin_tts = TwinTTS(
            api_base_url="http://backend:8000",
            persona_handle="harshal",
            client=client,
        )
        # Hint is not confirmed until turn 1 returns X-TTS-Tier.
        assert await twin_tts.resolve_tier() == "t1"
        assert twin_tts.tier_confirmed is False

        stream1 = twin_tts.synthesize("First turn", conn_options=APIConnectOptions(max_retry=0))
        frames = [ev.frame async for ev in stream1]
        await stream1.aclose()
        assert len(frames) > 0
        assert tts_requests[0]["tier"] == "t1"
        assert twin_tts.locked_tier == "t2"
        assert twin_tts.tier_confirmed is True

        # Turn 2 must request confirmed tier t2, and fail loudly when backend returns t1.
        stream2 = twin_tts.synthesize("Second turn", conn_options=APIConnectOptions(max_retry=0))
        with pytest.raises(APIConnectionError, match="tier mismatch"):
            async for _ in stream2:
                pass
        await stream2.aclose()
        assert tts_requests[1]["tier"] == "t2"
        assert twin_tts.locked_tier == "t2"


def test_brain_timings_key_and_zero_preserved():
    from agent.main import extract_brain_ttft_ms, merge_turn_timings

    assert extract_brain_ttft_ms({"llm_ttft_ms": 0.0}) == 0.0
    assert extract_brain_ttft_ms({"llm_ttft_ms": 142.5}) == 142.5
    assert extract_brain_ttft_ms({"ttft_ms": 99.0}) is None

    e2e, stt, llm_ttft, tts_ttfb = merge_turn_timings(
        {"e2e_latency": 0.0, "llm_node_ttft": 0.0, "tts_node_ttfb": 0.0},
        {"llm_ttft_ms": 250.0, "tts_ttfb_ms": 300.0},
    )
    assert e2e == 0.0
    assert stt is None
    assert llm_ttft == 0.0
    assert tts_ttfb == 0.0

    e2e2, stt2, llm_ttft2, tts_ttfb2 = merge_turn_timings(
        {},
        {"llm_ttft_ms": 0.0, "tts_ttfb_ms": 12.3},
    )
    assert (e2e2, stt2, llm_ttft2, tts_ttfb2) == (None, None, 0.0, 12.3)


@pytest.mark.asyncio
async def test_sing_skips_announce_on_errors_cleans_track_and_caps_size(monkeypatch):
    import agent.twin_tools as twin_tools
    from agent.twin_tools import TwinToolContext, build_twin_tools, stream_audio_url_to_room

    # (a) 402/429/400 never trigger announce_fn.
    for status_code in (402, 429, 400):
        announcements: list[str] = []

        def err_handler(request: httpx.Request, code: int = status_code) -> httpx.Response:
            return httpx.Response(code, json={"detail": "nope"})

        async def _announce(msg: str, store: list[str] = announcements) -> None:
            store.append(msg)

        async with httpx.AsyncClient(transport=httpx.MockTransport(err_handler)) as client:
            ctx = TwinToolContext(
                api_base_url="http://backend:8000",
                persona_handle="harshal",
                persona_id=str(uuid.uuid4()),
                session_id="sess-err",
                internal_secret="sec",
                http_client=client,
                announce_fn=_announce,
            )
            tools = {t.info.name: t for t in build_twin_tools(ctx)}
            await tools["sing"](topic="rain", genre="lofi")
        assert announcements == [], f"Unexpected announce on HTTP {status_code}"

    # (b) unpublish_track and source.aclose always run even if capture_frame fails mid-stream.
    opus_audio = _make_ogg_opus_bytes(sample_rate=48000, duration_ms=120)
    unpublished: list[str] = []
    closed_sources: list[bool] = []

    class _Pub:
        sid = "TR_song_123"

    class _FailingSource:
        def __init__(self, sample_rate: int, num_channels: int) -> None:
            self.calls = 0

        async def capture_frame(self, frame: rtc.AudioFrame) -> None:
            self.calls += 1
            if self.calls >= 2:
                raise RuntimeError("boom mid-stream")

        async def wait_for_playout(self) -> None:
            pass

        async def aclose(self) -> None:
            closed_sources.append(True)

    class _CleanupParticipant:
        async def publish_track(self, track: Any, options: Any = None) -> Any:
            return _Pub()

        async def unpublish_track(self, sid: str) -> None:
            unpublished.append(sid)

    class _CleanupRoom:
        local_participant = _CleanupParticipant()

    monkeypatch.setattr(twin_tools.rtc, "AudioSource", _FailingSource)
    monkeypatch.setattr(twin_tools.rtc.LocalAudioTrack, "create_audio_track", lambda name, src: object())

    def audio_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=opus_audio, headers={"content-type": "audio/ogg; codecs=opus"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(audio_handler)) as client:
        with pytest.raises(RuntimeError, match="boom mid-stream"):
            await stream_audio_url_to_room(
                "https://cdn.example.com/mix.opus",
                _CleanupRoom(),
                client=client,
            )

    assert unpublished == ["TR_song_123"]
    assert closed_sources == [True]

    # (c) oversized song payload is rejected cleanly (both Content-Length and streamed bytes).
    def huge_header_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=b"1234", headers={"content-length": "9999"})

    class _NoLenStream(httpx.AsyncByteStream):
        async def __aiter__(self):
            yield b"x" * 700
            yield b"y" * 700

        async def aclose(self) -> None:
            pass

    def huge_stream_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, stream=_NoLenStream())

    async with httpx.AsyncClient(transport=httpx.MockTransport(huge_header_handler)) as client:
        with pytest.raises(ValueError, match="exceeds"):
            await stream_audio_url_to_room(
                "https://cdn.example.com/huge.opus",
                _CleanupRoom(),
                client=client,
                max_bytes=1024,
            )

    async with httpx.AsyncClient(transport=httpx.MockTransport(huge_stream_handler)) as client:
        with pytest.raises(ValueError, match="exceeds"):
            await stream_audio_url_to_room(
                "https://cdn.example.com/huge-no-hdr.opus",
                _CleanupRoom(),
                client=client,
                max_bytes=1024,
            )


@pytest.mark.asyncio
async def test_twin_llm_forwards_tools_without_unsupported_warning(caplog):
    import logging

    from agent.twin_llm import TwinBrainLLM

    seen: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(json.loads(request.content.decode("utf-8")))
        return httpx.Response(200, content=b"")

    def dummy_tool() -> str:
        """Dummy tool."""
        return "ok"

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        brain_llm = TwinBrainLLM(
            api_base_url="http://backend:8000",
            internal_secret="sec",
            persona_handle="harshal",
            session_id="sess-tools",
            client=client,
        )
        chat_ctx = llm.ChatContext()
        chat_ctx.add_message(role="user", content="hello")
        with caplog.at_level(logging.WARNING, logger="agent.twin_llm"):
            s1 = brain_llm.chat(chat_ctx=chat_ctx, tools=[dummy_tool])
            async for _ in s1:
                pass
            await s1.aclose()

    tool_warnings = [r for r in caplog.records if "does not yet forward tool calls" in r.message]
    assert len(tool_warnings) == 0
    assert seen[0]["tools"][0]["name"] == "dummy_tool"




@pytest.mark.asyncio
async def test_build_stt_selects_deepgram_nova3_and_groq_fallback(monkeypatch):
    import types

    import agent.main as main_mod

    captured: dict[str, Any] = {}

    class _FakeDeepgram:
        def __init__(self, **kwargs: Any) -> None:
            captured.update(kwargs)

    monkeypatch.setattr(main_mod, "deepgram", types.SimpleNamespace(STT=_FakeDeepgram))
    monkeypatch.setenv("STT_PROVIDER", "auto")
    monkeypatch.setenv("STT_LANGUAGE", "multi")
    monkeypatch.setenv("DEEPGRAM_API_KEY", "dg-test")
    persona = {"handle": "harshal", "bio": "Harshal builds ParaMe in Mumbai."}
    stt = main_mod.build_stt(persona, "Harshal")
    assert getattr(stt, "_parame_provider") == "deepgram"
    assert captured["model"] == "nova-3"
    assert captured["language"] == "multi"
    assert captured["interim_results"] is True
    assert captured["smart_format"] is True
    assert captured["no_delay"] is True
    assert captured["endpointing_ms"] == 350
    assert "Harshal" in captured["keyterm"]
    assert any("ParaMe" == k for k in captured["keyterm"])

    captured.clear()
    monkeypatch.delenv("DEEPGRAM_API_KEY", raising=False)

    class _FakeGroq:
        def __init__(self, **kwargs: Any) -> None:
            captured.update(kwargs)

    monkeypatch.setattr(main_mod, "groq", types.SimpleNamespace(STT=_FakeGroq))
    groq_stt = main_mod.build_stt(persona, "Harshal")
    assert getattr(groq_stt, "_parame_provider") == "groq"
    assert captured["model"] == "whisper-large-v3-turbo"
    assert captured["detect_language"] is True
    assert captured["prompt"].startswith("Vocabulary:")
    assert "Context:" not in captured["prompt"]


@pytest.mark.asyncio
async def test_report_latency_includes_rag_and_stt_provider():
    from agent.main import report_latency

    captured: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(json.loads(request.content.decode("utf-8")))
        return httpx.Response(200, json={"status": "recorded", "id": 1})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        ok = await report_latency(
            "http://backend:8000",
            "secret",
            persona_id=str(uuid.uuid4()),
            tier="t3",
            e2e_ms=900.0,
            stt_ms=120.0,
            rag_ms=42.0,
            llm_ttft_ms=210.0,
            tts_ttfb_ms=180.0,
            stt_provider="deepgram",
            client=client,
        )
    assert ok is True
    assert captured[0]["rag_ms"] == 42.0
    assert captured[0]["stt_provider"] == "deepgram"


def test_twin_tts_48khz_uniform_frames_and_soft_limiter():
    from agent.twin_tts import (
        DEFAULT_SAMPLE_RATE,
        SOFT_LIMIT_CEILING,
        decode_audio_to_frames,
        soft_limit_s16_pcm,
    )

    assert DEFAULT_SAMPLE_RATE == 48000
    # Overdriven s16 PCM peaks must be compressed under -1 dBTP without wrap/clipping.
    hot = struct.pack("<6h", 0, 16000, 32767, -32768, 30000, -30000)
    limited = soft_limit_s16_pcm(hot, num_channels=1)
    vals = struct.unpack("<6h", limited)
    ceiling_i16 = int(round(SOFT_LIMIT_CEILING * 32767.0))
    assert vals[0] == 0
    assert vals[1] == 16000
    assert all(abs(v) <= ceiling_i16 for v in vals)
    assert vals[2] > vals[4] > vals[1]

    # 55 ms @ 48 kHz = 2640 samples -> two uniform 960-sample (20 ms) frames + 720-sample flush frame.
    pcm = struct.pack("<2640h", *([12000] * 2640))
    frames = decode_audio_to_frames(pcm, "audio/pcm", sample_rate=48000, num_channels=1)
    assert [f.sample_rate for f in frames] == [48000, 48000, 48000]
    assert [f.samples_per_channel for f in frames] == [960, 960, 720]


@pytest.mark.asyncio
async def test_twin_tts_streams_pcm_and_falls_back_on_404():
    from agent.twin_tts import TwinTTS

    seen_paths: list[str] = []
    opus_audio = _make_ogg_opus_bytes(sample_rate=48000, duration_ms=60)
    pcm_chunk_a = struct.pack("<1000h", *([8000] * 1000))
    pcm_chunk_b = struct.pack("<1000h", *([9000] * 1000))

    async def _pcm_stream():
        yield pcm_chunk_a
        yield pcm_chunk_b

    def handler_stream(request: httpx.Request) -> httpx.Response:
        seen_paths.append(request.url.path)
        if request.url.path == "/api/tts/stream":
            return httpx.Response(
                200,
                headers={"content-type": "audio/pcm; rate=48000", "X-TTS-Tier": "t3"},
                content=pcm_chunk_a + pcm_chunk_b,
            )
        return httpx.Response(404)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler_stream)) as client:
        adapter = TwinTTS(
            api_base_url="http://backend:8000",
            persona_handle="harshal",
            locked_tier="t3",
            client=client,
            stream_enabled=True,
        )
        s = adapter.synthesize("Streaming test.")
        frames = [ev.frame async for ev in s]
        await s.aclose()
        assert len(frames) >= 2
        assert all(f.sample_rate == 48000 for f in frames)
        assert seen_paths == ["/api/tts/stream"]

    fallback_paths: list[str] = []

    def handler_fallback(request: httpx.Request) -> httpx.Response:
        fallback_paths.append(request.url.path)
        if request.url.path == "/api/tts/stream":
            return httpx.Response(404)
        if request.url.path == "/api/tts":
            return httpx.Response(
                200,
                content=opus_audio,
                headers={"content-type": "audio/ogg; codecs=opus", "X-TTS-Tier": "t3"},
            )
        return httpx.Response(404)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler_fallback)) as client:
        adapter = TwinTTS(
            api_base_url="http://backend:8000",
            persona_handle="harshal",
            locked_tier="t3",
            client=client,
            stream_enabled=True,
        )
        s1 = adapter.synthesize("First fallback.")
        frames1 = [ev.frame async for ev in s1]
        await s1.aclose()
        s2 = adapter.synthesize("Second skips stream.")
        frames2 = [ev.frame async for ev in s2]
        await s2.aclose()
        assert len(frames1) > 0 and len(frames2) > 0
        assert fallback_paths == ["/api/tts/stream", "/api/tts", "/api/tts"]


@pytest.mark.asyncio
async def test_direct_fish_tts_streams_raw_24k_pcm_and_handles_odd_bytes():
    from agent.twin_tts import DirectFishTTS

    seen: dict[str, Any] = {}
    raw_pcm = struct.pack("<960h", *([10000] * 960))
    # Split mid-sample to verify odd-byte carry across HTTP chunks.
    part1, part2 = raw_pcm[:501], raw_pcm[501:]

    class _OddChunkStream(httpx.AsyncByteStream):
        async def __aiter__(self):
            yield part1
            yield part2

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        seen["model"] = request.headers.get("model")
        seen["body"] = json.loads(request.content.decode("utf-8"))
        return httpx.Response(200, headers={"content-type": "audio/pcm"}, stream=_OddChunkStream())

    ttfb_seen: list[float] = []
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        fish = DirectFishTTS(
            api_key="fk-test",
            model="s2.1-pro-free",
            client=client,
            on_ttfb=ttfb_seen.append,
        )
        stream = fish.synthesize("<mood name=\"warm\" intensity=\"0.7\" /> Hello from Fish!")
        frames = [ev.frame async for ev in stream]
        await stream.aclose()

    assert seen["url"] == "https://api.fish.audio/v1/tts"
    assert seen["model"] == "s2.1-pro-free"
    assert seen["body"]["format"] == "pcm"
    assert seen["body"]["sample_rate"] == 24000
    assert seen["body"]["latency"] == "balanced"
    assert seen["body"]["text"] == "Hello from Fish!"
    assert "reference_id" not in seen["body"]
    # LiveKit AudioEmitter appends a 10 ms (240-sample) silence tail frame on end_segment().
    assert sum(f.samples_per_channel for f in frames) >= 960
    assert all(f.sample_rate == 24000 for f in frames)
    all_samples = struct.unpack(f"<{sum(f.samples_per_channel for f in frames)}h", b"".join(bytes(f.data) for f in frames))
    # First 72 samples (3 ms @ 24 kHz) apply cosine fade-in to prevent DC start pops.
    assert all_samples[0] == 0
    assert all_samples[1] < all_samples[36] < all_samples[72]
    assert all_samples[72:960] == (10000,) * (960 - 72)
    assert all(s == 0 for s in all_samples[960:])
    assert len(ttfb_seen) == 1 and ttfb_seen[0] >= 0.0


def test_should_use_local_vad_skips_silero_for_deepgram(monkeypatch):
    from agent.main import _should_use_local_vad

    monkeypatch.delenv("USE_LOCAL_VAD", raising=False)
    assert _should_use_local_vad(True) is False
    assert _should_use_local_vad(False) is True
    monkeypatch.setenv("USE_LOCAL_VAD", "1")
    assert _should_use_local_vad(True) is True


@pytest.mark.asyncio
async def test_twin_tts_stream_pcm_handles_odd_byte_chunks():
    from agent.twin_tts import TwinTTS

    raw_pcm = struct.pack("<1920h", *([9000] * 1920))
    # Split mid-sample across HTTP chunks so byte alignment must be preserved.
    parts = [raw_pcm[:333], raw_pcm[333:1100], raw_pcm[1100:]]

    class _OddPcmStream(httpx.AsyncByteStream):
        async def __aiter__(self):
            for p in parts:
                yield p

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/tts/stream":
            return httpx.Response(
                200,
                headers={"content-type": "audio/pcm; rate=48000", "X-TTS-Tier": "t3"},
                stream=_OddPcmStream(),
            )
        return httpx.Response(404)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        adapter = TwinTTS(
            api_base_url="http://backend:8000",
            persona_handle="harshal",
            locked_tier="t3",
            client=client,
            stream_enabled=True,
        )
        stream = adapter.synthesize("Odd byte streaming test.")
        frames = [ev.frame async for ev in stream]
        await stream.aclose()

    total_samples = sum(f.samples_per_channel for f in frames)
    assert total_samples >= 1920
    pcm_out = b"".join(bytes(f.data) for f in frames)
    samples = struct.unpack(f"<{total_samples}h", pcm_out)
    assert samples[:1920] == (9000,) * 1920


@pytest.mark.asyncio
async def test_run_with_filler_swallows_filler_playback_errors():
    from agent.twin_tts import run_with_filler

    async def slow_tool() -> str:
        await asyncio.sleep(0.08)
        return "tool-ok"

    async def broken_filler(_name: str) -> None:
        raise RuntimeError("missing clip")

    res = await run_with_filler(
        slow_tool(),
        filler_name="hmm",
        delay_s=0.01,
        play_filler=broken_filler,
    )
    assert res == "tool-ok"


@pytest.mark.asyncio
async def test_sing_tool_forwards_internal_secret_header():
    from agent.twin_tools import TwinToolContext, build_twin_tools

    seen_headers: list[httpx.Headers] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/songs" and request.method == "POST":
            seen_headers.append(request.headers)
            return httpx.Response(402, json={"detail": "budget reached"})
        return httpx.Response(404)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        ctx = TwinToolContext(
            api_base_url="http://backend:8000",
            persona_handle="harshal",
            persona_id=str(uuid.uuid4()),
            session_id="sess-auth",
            internal_secret="internal-song-sec",
            http_client=client,
        )
        tools = {t.info.name: t for t in build_twin_tools(ctx)}
        await tools["sing"](topic="rain", genre="lofi")

    assert len(seen_headers) == 1
    assert seen_headers[0].get("x-internal-secret") == "internal-song-sec"


def test_build_stt_supports_flux_mode_in_main(monkeypatch):
    import types

    import agent.main as main_mod

    captured: dict[str, Any] = {}

    class _FakeSTTv2:
        def __init__(self, **kwargs: Any) -> None:
            captured.update(kwargs)

    class _FakeNova:
        def __init__(self, **kwargs: Any) -> None:
            raise AssertionError("Nova should not be called when STTv2 succeeds")

    monkeypatch.setattr(main_mod, "deepgram", types.SimpleNamespace(STTv2=_FakeSTTv2, STT=_FakeNova))
    monkeypatch.setenv("STT_PROVIDER", "deepgram")
    monkeypatch.setenv("STT_MODE", "flux")
    monkeypatch.setenv("STT_LANGUAGE", "multi")
    monkeypatch.setenv("DEEPGRAM_API_KEY", "dg-test")

    stt = main_mod.build_stt({"handle": "harshal", "bio": "Harshal builds ParaMe."}, "Harshal")
    assert getattr(stt, "_parame_provider") == "deepgram"
    assert captured["model"] == "flux-general-multi"
    assert captured["language_hint"] == ["en", "hi"]


def test_caddyfiles_block_internal_and_metrics_and_flush_tts_stream():
    for rel in ("infra/Caddyfile", "config/Caddyfile"):
        text = (REPO_ROOT / rel).read_text(encoding="utf-8")
        assert "path /internal/* /metrics" in text, rel
        assert "not path /internal/jobs/*" in text, rel
        assert "/api/tts/stream" in text, rel
        assert "respond 404" in text, rel


def test_root_compose_has_no_hardcoded_postgres_password():
    for rel in ("docker-compose.yml", "docker-compose.prod.yml"):
        text = (REPO_ROOT / rel).read_text(encoding="utf-8")
        assert "postgres_password_123" not in text, rel


def test_compose_scopes_forwarded_allow_ips_to_loopback_and_docker_bridge():
    for rel in ("infra/docker-compose.yml", "docker-compose.yml"):
        compose = yaml.safe_load((REPO_ROOT / rel).read_text(encoding="utf-8"))
        backend_env = compose["services"]["backend"].get("environment", [])
        val = (
            next((item.split("=", 1)[1] for item in backend_env if item.startswith("FORWARDED_ALLOW_IPS=")), "")
            if isinstance(backend_env, list)
            else str(backend_env.get("FORWARDED_ALLOW_IPS", ""))
        )
        assert "127.0.0.1" in val and "172.16.0.0/12" in val, f"{rel}: {val}"
        assert "*" not in val, f"{rel}: {val}"
