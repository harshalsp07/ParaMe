#!/usr/bin/env python3
"""Headless LiveKit voice turn-latency benchmark for ParaMe.

Joins a LiveKit room for a target persona, streams 20 recorded (or synthesized)
spoken turns (50 with --full), measures exact end-of-speech -> first non-silent
agent audio packet latency, prints p50 / p95 / p99, posts the summary to
POST /internal/latency, and exits non-zero when p50 > 1200ms or p95 > 2000ms.
"""

from __future__ import annotations

import argparse
import array
import asyncio
import base64
import json
import math
import os
import sys
import time
import uuid
import wave
from pathlib import Path
from typing import Any, Mapping, Sequence

DEFAULT_API_BASE = "https://api.harshalsp.com"
DEFAULT_HANDLE = "harshal"
DEFAULT_TURNS = 20
FULL_TURNS = 50
DEFAULT_SAMPLE_RATE = 48_000
DEFAULT_CHANNELS = 1
DEFAULT_FRAME_MS = 20
DEFAULT_RMS_THRESHOLD = 500.0
DEFAULT_TRAILING_SILENCE_MS = 600
DEFAULT_COOLDOWN_SILENCE_MS = 800.0
DEFAULT_COOLDOWN_MAX_S = 10.0
MAX_P50_MS = 1200.0
MAX_P95_MS = 2000.0


def percentile(values: Sequence[float], pct: float) -> float:
    """Compute linear-interpolated percentile (0..100) over a non-empty sequence."""
    if not values:
        raise ValueError("percentile() requires at least one sample")
    if pct < 0.0 or pct > 100.0:
        raise ValueError(f"percentile pct must be in [0, 100], got {pct}")
    ordered = sorted(float(v) for v in values)
    if len(ordered) == 1:
        return ordered[0]
    rank = (pct / 100.0) * (len(ordered) - 1)
    low = math.floor(rank)
    high = math.ceil(rank)
    if low == high:
        return ordered[low]
    weight = rank - low
    return ordered[low] * (1.0 - weight) + ordered[high] * weight


def compute_summary(
    samples_ms: Sequence[float],
    timeout_count: int = 0,
) -> dict[str, float | int]:
    """Return latency summary statistics rounded to 1 decimal place."""
    if not samples_ms:
        raise ValueError("compute_summary() requires at least one sample")
    ordered = sorted(float(v) for v in samples_ms)
    return {
        "count": len(ordered),
        "timeout_count": int(timeout_count),
        "min_ms": round(ordered[0], 1),
        "max_ms": round(ordered[-1], 1),
        "mean_ms": round(sum(ordered) / len(ordered), 1),
        "p50_ms": round(percentile(ordered, 50.0), 1),
        "p95_ms": round(percentile(ordered, 95.0), 1),
        "p99_ms": round(percentile(ordered, 99.0), 1),
    }


def evaluate_thresholds(
    summary: Mapping[str, float | int],
    max_p50_ms: float = MAX_P50_MS,
    max_p95_ms: float = MAX_P95_MS,
) -> tuple[bool, list[str]]:
    """Evaluate p50/p95 latency budgets and fail if any turn timed out."""
    reasons: list[str] = []
    timeout_count = int(summary.get("timeout_count", 0))
    if timeout_count > 0:
        reasons.append(f"{timeout_count} turn(s) timed out")
    p50 = float(summary["p50_ms"])
    p95 = float(summary["p95_ms"])
    if p50 > max_p50_ms:
        reasons.append(f"p50 {p50:.1f}ms > {max_p50_ms:.1f}ms")
    if p95 > max_p95_ms:
        reasons.append(f"p95 {p95:.1f}ms > {max_p95_ms:.1f}ms")
    return (len(reasons) == 0, reasons)


def pcm16_rms(pcm_bytes: bytes) -> float:
    """Compute RMS amplitude for little-endian signed 16-bit PCM bytes."""
    usable_len = len(pcm_bytes) - (len(pcm_bytes) % 2)
    if usable_len == 0:
        return 0.0
    samples = array.array("h")
    samples.frombytes(pcm_bytes[:usable_len])
    if sys.byteorder != "little":
        samples.byteswap()
    total_sq = sum(float(s) * float(s) for s in samples)
    return math.sqrt(total_sq / len(samples))


def detect_audio_onset_ms(
    frames: Sequence[tuple[float, bytes]],
    end_of_speech_ms: float,
    rms_threshold: float = DEFAULT_RMS_THRESHOLD,
    min_consecutive: int = 1,
) -> float | None:
    """Find first non-silent agent frame timestamp relative to end_of_speech_ms."""
    if min_consecutive < 1:
        raise ValueError("min_consecutive must be >= 1")
    consecutive = 0
    onset_ts: float | None = None
    for ts_ms, pcm_bytes in frames:
        if ts_ms < end_of_speech_ms:
            continue
        if pcm16_rms(pcm_bytes) >= rms_threshold:
            if consecutive == 0:
                onset_ts = ts_ms
            consecutive += 1
            if consecutive >= min_consecutive:
                return round((onset_ts or ts_ms) - end_of_speech_ms, 3)
        else:
            consecutive = 0
            onset_ts = None
    return None


def extract_persona_id_from_jwt(token: str) -> str | None:
    """Extract UUID persona_id from LiveKit JWT `metadata` claim if present."""
    parts = token.split(".")
    if len(parts) < 2:
        return None
    payload_b64 = parts[1]
    padding = "=" * (-len(payload_b64) % 4)
    try:
        decoded = json.loads(base64.urlsafe_b64decode(payload_b64 + padding).decode("utf-8"))
    except Exception:
        return None
    candidate = decoded.get("metadata")
    if not isinstance(candidate, str) or not candidate.strip():
        return None
    try:
        return str(uuid.UUID(candidate.strip()))
    except ValueError:
        return None


def build_latency_payload(
    persona_id: str,
    e2e_ms: float,
    tier: str = "bench_livekit",
    stt_ms: float | None = None,
    llm_ttft_ms: float | None = None,
    tts_ttfb_ms: float | None = None,
) -> dict[str, Any]:
    """Build payload matching backend InternalLatencyRequest exactly."""
    validated_id = str(uuid.UUID(str(persona_id)))
    return {
        "persona_id": validated_id,
        "tier": tier,
        "e2e_ms": round(float(e2e_ms), 2),
        "stt_ms": round(float(stt_ms), 2) if stt_ms is not None else None,
        "llm_ttft_ms": round(float(llm_ttft_ms), 2) if llm_ttft_ms is not None else None,
        "tts_ttfb_ms": round(float(tts_ttfb_ms), 2) if tts_ttfb_ms is not None else None,
    }


def load_wav_pcm16(path: Path) -> tuple[bytes, int, int]:
    """Load uncompressed 16-bit PCM WAV file into (pcm_bytes, sample_rate, channels)."""
    with wave.open(str(path), "rb") as wf:
        if wf.getsampwidth() != 2:
            raise ValueError(f"{path} must be 16-bit PCM WAV (got sampwidth={wf.getsampwidth()})")
        return wf.readframes(wf.getnframes()), wf.getframerate(), wf.getnchannels()


def synthesize_question_pcm16(
    duration_s: float = 1.2,
    sample_rate: int = DEFAULT_SAMPLE_RATE,
    freq_hz: float = 220.0,
    amplitude: float = 0.25,
) -> bytes:
    """Generate deterministic speech-band PCM16 test clip when no WAV fixtures are passed."""
    num_samples = max(1, int(duration_s * sample_rate))
    samples = array.array("h")
    peak = max(0.0, min(1.0, amplitude)) * 32767.0
    for i in range(num_samples):
        t = i / sample_rate
        # Gentle envelope + 2nd harmonic so VAD detects clear speech onset and tail silence.
        env = math.sin(math.pi * min(1.0, t / duration_s))
        val = env * (0.75 * math.sin(2.0 * math.pi * freq_hz * t) + 0.25 * math.sin(4.0 * math.pi * freq_hz * t))
        samples.append(int(max(-32767, min(32767, val * peak))))
    if sys.byteorder != "little":
        samples.byteswap()
    return samples.tobytes()


def load_audio_clips(audio_dir: Path | None, turns: int) -> list[tuple[bytes, int, int]]:
    """Load WAV clips from directory (cycling to fill `turns`) or synthesize test tones."""
    if audio_dir is not None:
        wav_paths = sorted(p for p in audio_dir.glob("*.wav") if p.is_file())
        if not wav_paths:
            raise FileNotFoundError(f"No .wav files found in {audio_dir}")
        loaded = [load_wav_pcm16(p) for p in wav_paths]
        return [loaded[i % len(loaded)] for i in range(turns)]
    return [
        (synthesize_question_pcm16(freq_hz=190.0 + (i % 7) * 28.0), DEFAULT_SAMPLE_RATE, DEFAULT_CHANNELS)
        for i in range(turns)
    ]


def fetch_livekit_token(
    api_base: str,
    handle: str,
    room_name: str | None = None,
    client: Any | None = None,
) -> dict[str, Any]:
    """Mint a LiveKit token from POST /api/livekit/token."""
    import httpx

    payload: dict[str, Any] = {
        "handle": handle.strip().lower(),
        "participant_name": f"bench_{uuid.uuid4().hex[:6]}",
    }
    if room_name:
        payload["room_name"] = room_name

    url = f"{api_base.rstrip('/')}/api/livekit/token"
    if client is not None:
        res = client.post(url, json=payload)
        res.raise_for_status()
        return res.json()

    with httpx.Client(timeout=20.0) as http:
        res = http.post(url, json=payload)
        res.raise_for_status()
        return res.json()


def resolve_persona_id(
    api_base: str,
    handle: str,
    token: str,
    client: Any | None = None,
) -> str:
    """Resolve persona UUID from JWT metadata claim, falling back to GET /api/personas/{handle}."""
    from_jwt = extract_persona_id_from_jwt(token)
    if from_jwt:
        return from_jwt

    import httpx

    url = f"{api_base.rstrip('/')}/api/personas/{handle.strip().lower()}"
    if client is not None:
        res = client.get(url)
        res.raise_for_status()
        return str(uuid.UUID(res.json()["id"]))

    with httpx.Client(timeout=15.0) as http:
        res = http.get(url)
        res.raise_for_status()
        return str(uuid.UUID(res.json()["id"]))


def post_latency_summary(
    api_base: str,
    internal_secret: str,
    payload: Mapping[str, Any],
    client: Any | None = None,
) -> dict[str, Any]:
    """Post summary row to POST /internal/latency with X-Internal-Secret header."""
    import httpx

    if not internal_secret.strip():
        raise ValueError("INTERNAL_API_SECRET is required to post to /internal/latency")

    url = f"{api_base.rstrip('/')}/internal/latency"
    headers = {
        "X-Internal-Secret": internal_secret.strip(),
        "Content-Type": "application/json",
    }
    if client is not None:
        res = client.post(url, json=dict(payload), headers=headers)
        res.raise_for_status()
        return res.json()

    with httpx.Client(timeout=15.0) as http:
        res = http.post(url, json=dict(payload), headers=headers)
        res.raise_for_status()
        return res.json()


async def push_paced_silence(
    source: Any,
    silence_frame: Any,
    num_frames: int,
    frame_ms: float = DEFAULT_FRAME_MS,
    start_at: float | None = None,
) -> int:
    """Capture silence frames on a monotonic `frame_ms` schedule."""
    if num_frames <= 0:
        return 0
    interval_s = frame_ms / 1000.0
    next_frame_at = time.perf_counter() if start_at is None else start_at
    sent = 0
    for _ in range(num_frames):
        now = time.perf_counter()
        wait_s = next_frame_at - now
        if wait_s > 0:
            await asyncio.sleep(wait_s)
        await source.capture_frame(silence_frame)
        sent += 1
        next_frame_at += interval_s
    return sent


async def wait_for_agent_silence(
    queue: asyncio.Queue[tuple[float, bytes]],
    rms_threshold: float = DEFAULT_RMS_THRESHOLD,
    silence_ms: float = DEFAULT_COOLDOWN_SILENCE_MS,
    max_wait_s: float = DEFAULT_COOLDOWN_MAX_S,
    poll_s: float = 0.05,
) -> tuple[bool, int]:
    """Drain queued agent audio until sustained silence holds for `silence_ms`."""
    start = time.perf_counter()
    deadline = start + max_wait_s
    last_loud_at = start
    drained = 0

    while True:
        now = time.perf_counter()
        if (now - last_loud_at) * 1000.0 >= silence_ms:
            return (True, drained)
        remaining = deadline - now
        if remaining <= 0:
            return (False, drained)

        try:
            _ts_ms, pcm = await asyncio.wait_for(queue.get(), timeout=min(poll_s, remaining))
        except asyncio.TimeoutError:
            continue

        drained += 1
        if pcm16_rms(pcm) >= rms_threshold:
            last_loud_at = time.perf_counter()


async def run_live_benchmark(args: argparse.Namespace) -> tuple[dict[str, float | int], bool, list[str]]:
    """Connect headless LiveKit client, execute spoken turns, and collect e2e latencies."""
    from livekit import rtc

    turns = FULL_TURNS if args.full else args.turns
    clips = load_audio_clips(Path(args.audio_dir) if args.audio_dir else None, turns)
    token_data = fetch_livekit_token(args.api_base, args.handle, args.room_name)
    token = token_data["token"]
    livekit_url = token_data["livekit_url"]
    room_name = token_data["room_name"]
    persona_id = resolve_persona_id(args.api_base, args.handle, token)

    room = rtc.Room()
    agent_audio_queue: asyncio.Queue[tuple[float, bytes]] = asyncio.Queue()
    stream_tasks: list[asyncio.Task[None]] = []
    agent_connected = asyncio.Event()

    async def _pump_remote_audio(track: Any) -> None:
        audio_stream = rtc.AudioStream(track, sample_rate=DEFAULT_SAMPLE_RATE, num_channels=1)
        async for event in audio_stream:
            ts_ms = time.perf_counter() * 1000.0
            raw = bytes(event.frame.data)
            await agent_audio_queue.put((ts_ms, raw))

    @room.on("track_subscribed")
    def _on_track_subscribed(track: Any, publication: Any, participant: Any) -> None:
        if track.kind == rtc.TrackKind.KIND_AUDIO:
            agent_connected.set()
            stream_tasks.append(asyncio.create_task(_pump_remote_audio(track)))

    samples_ms: list[float] = []
    timeout_count = 0
    try:
        print(f"Connecting to LiveKit room '{room_name}' at {livekit_url} for @{args.handle}...")
        await room.connect(livekit_url, token)

        source = rtc.AudioSource(DEFAULT_SAMPLE_RATE, DEFAULT_CHANNELS)
        local_track = rtc.LocalAudioTrack.create_audio_track("bench-mic", source)
        await room.local_participant.publish_track(local_track)

        # Wait briefly for agent audio track dispatch before running turns.
        try:
            await asyncio.wait_for(agent_connected.wait(), timeout=20.0)
        except asyncio.TimeoutError:
            print("Warning: agent audio track did not publish within 20s; continuing.", file=sys.stderr)

        frame_samples = (DEFAULT_SAMPLE_RATE * DEFAULT_FRAME_MS) // 1000
        frame_bytes = frame_samples * 2
        silence_frame = rtc.AudioFrame(
            data=bytes(frame_bytes),
            sample_rate=DEFAULT_SAMPLE_RATE,
            num_channels=DEFAULT_CHANNELS,
            samples_per_channel=frame_samples,
        )

        for idx, (pcm, sample_rate, channels) in enumerate(clips, start=1):
            # Drain stale buffered packets before starting this turn.
            while not agent_audio_queue.empty():
                try:
                    agent_audio_queue.get_nowait()
                except asyncio.QueueEmpty:
                    break

            if sample_rate != DEFAULT_SAMPLE_RATE or channels != DEFAULT_CHANNELS:
                raise ValueError(
                    f"Clip {idx} must be {DEFAULT_SAMPLE_RATE}Hz mono PCM16 "
                    f"(got {sample_rate}Hz, {channels}ch)"
                )

            # Stream recorded/synthesized question frame-by-frame on a monotonic 20ms schedule.
            next_frame_at = time.perf_counter()
            for offset in range(0, len(pcm), frame_bytes):
                chunk = pcm[offset : offset + frame_bytes]
                if len(chunk) < frame_bytes:
                    chunk = chunk + bytes(frame_bytes - len(chunk))
                frame = rtc.AudioFrame(
                    data=chunk,
                    sample_rate=DEFAULT_SAMPLE_RATE,
                    num_channels=DEFAULT_CHANNELS,
                    samples_per_channel=frame_samples,
                )
                wait_s = next_frame_at - time.perf_counter()
                if wait_s > 0:
                    await asyncio.sleep(wait_s)
                await source.capture_frame(frame)
                next_frame_at += DEFAULT_FRAME_MS / 1000.0

            end_of_speech_ms = time.perf_counter() * 1000.0

            # Pace trailing silence (600 ms) independently of agent_audio_queue reads.
            turn_frames: list[tuple[float, bytes]] = []
            deadline = time.perf_counter() + args.timeout_s
            onset_ms: float | None = None
            max_silence_frames = int(DEFAULT_TRAILING_SILENCE_MS / DEFAULT_FRAME_MS)
            silence_task = asyncio.create_task(
                push_paced_silence(
                    source,
                    silence_frame,
                    num_frames=max_silence_frames,
                    frame_ms=DEFAULT_FRAME_MS,
                    start_at=next_frame_at,
                )
            )
            try:
                while time.perf_counter() < deadline:
                    remaining = deadline - time.perf_counter()
                    try:
                        item = await asyncio.wait_for(
                            agent_audio_queue.get(),
                            timeout=min(0.05, max(0.001, remaining)),
                        )
                    except asyncio.TimeoutError:
                        continue
                    turn_frames.append(item)
                    onset_ms = detect_audio_onset_ms(
                        turn_frames,
                        end_of_speech_ms=end_of_speech_ms,
                        rms_threshold=args.rms_threshold,
                        min_consecutive=args.min_consecutive_frames,
                    )
                    if onset_ms is not None:
                        break
            finally:
                if not silence_task.done():
                    silence_task.cancel()
                await asyncio.gather(silence_task, return_exceptions=True)

            if onset_ms is None:
                timeout_count += 1
                print(f"Turn {idx}/{turns}: TIMEOUT (> {args.timeout_s:.1f}s)", file=sys.stderr)
                continue

            samples_ms.append(onset_ms)
            print(f"Turn {idx}/{turns}: {onset_ms:.1f}ms")

            # Wait for sustained agent silence so Turn i tail never triggers Turn i+1.
            if idx < turns:
                quiet, _drained = await wait_for_agent_silence(
                    agent_audio_queue,
                    rms_threshold=args.rms_threshold,
                    silence_ms=args.cooldown_silence_ms,
                    max_wait_s=args.cooldown_max_s,
                )
                if not quiet:
                    print(
                        f"Warning: agent did not return to silence within {args.cooldown_max_s:.1f}s after turn {idx}.",
                        file=sys.stderr,
                    )
    finally:
        for task in stream_tasks:
            task.cancel()
        if stream_tasks:
            await asyncio.gather(*stream_tasks, return_exceptions=True)
        await room.disconnect()

    if not samples_ms:
        raise RuntimeError(
            f"No valid latency samples collected from LiveKit room ({timeout_count} timeout(s))"
        )

    summary = compute_summary(samples_ms, timeout_count=timeout_count)
    passed, reasons = evaluate_thresholds(summary)

    print(
        f"\nLatency summary ({summary['count']}/{turns} turns, {summary['timeout_count']} timeout(s)): "
        f"p50={summary['p50_ms']:.1f}ms  p95={summary['p95_ms']:.1f}ms  p99={summary['p99_ms']:.1f}ms  "
        f"(min={summary['min_ms']:.1f}ms, max={summary['max_ms']:.1f}ms)"
    )

    if not args.no_post:
        secret = args.internal_secret or os.environ.get("INTERNAL_API_SECRET", "")
        if secret.strip():
            payload = build_latency_payload(
                persona_id=persona_id,
                e2e_ms=float(summary["p50_ms"]),
                tier="bench_livekit",
            )
            post_latency_summary(args.api_base, secret, payload)
            print(f"Posted summary to {args.api_base.rstrip('/')}/internal/latency")
        else:
            print(
                "Skipping POST /internal/latency: INTERNAL_API_SECRET not set.",
                file=sys.stderr,
            )

    return summary, passed, reasons


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Headless LiveKit end-to-end voice latency benchmark."
    )
    parser.add_argument("--handle", default=DEFAULT_HANDLE, help="Persona handle (default: harshal)")
    parser.add_argument(
        "--turns",
        type=int,
        default=DEFAULT_TURNS,
        help="Number of spoken turns to stream (default: 20)",
    )
    parser.add_argument(
        "--full",
        action="store_true",
        help="Run full 50-turn benchmark (overrides --turns)",
    )
    parser.add_argument(
        "--api-base",
        default=os.environ.get("API_BASE_URL", DEFAULT_API_BASE),
        help="Backend API base URL (env: API_BASE_URL)",
    )
    parser.add_argument(
        "--internal-secret",
        default=os.environ.get("INTERNAL_API_SECRET", ""),
        help="X-Internal-Secret for POST /internal/latency (env: INTERNAL_API_SECRET)",
    )
    parser.add_argument(
        "--room-name",
        default=None,
        help="Optional explicit LiveKit room name",
    )
    parser.add_argument(
        "--audio-dir",
        default=None,
        help="Optional directory of 48kHz mono PCM16 .wav spoken questions",
    )
    parser.add_argument(
        "--timeout-s",
        type=float,
        default=15.0,
        help="Per-turn timeout waiting for first non-silent agent packet (default: 15s)",
    )
    parser.add_argument(
        "--rms-threshold",
        type=float,
        default=DEFAULT_RMS_THRESHOLD,
        help="PCM16 RMS threshold for agent audio onset detection (default: 500.0)",
    )
    parser.add_argument(
        "--min-consecutive-frames",
        type=int,
        default=2,
        help="Consecutive non-silent frames required to trigger onset (default: 2)",
    )
    parser.add_argument(
        "--cooldown-silence-ms",
        type=float,
        default=DEFAULT_COOLDOWN_SILENCE_MS,
        help="Sustained agent silence required between turns in ms (default: 800)",
    )
    parser.add_argument(
        "--cooldown-max-s",
        type=float,
        default=DEFAULT_COOLDOWN_MAX_S,
        help="Max seconds to wait for agent silence between turns (default: 10)",
    )
    parser.add_argument(
        "--no-post",
        action="store_true",
        help="Do not post benchmark summary to /internal/latency",
    )
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    args = parse_args(argv)
    if args.turns < 1 and not args.full:
        print("--turns must be >= 1", file=sys.stderr)
        return 2
    try:
        _summary, passed, reasons = asyncio.run(run_live_benchmark(args))
    except Exception as exc:
        print(f"Benchmark failed: {exc}", file=sys.stderr)
        return 1

    if not passed:
        print(f"FAIL: latency budget exceeded ({'; '.join(reasons)})", file=sys.stderr)
        return 1
    print("PASS: latency within budget (p50 <= 1200ms, p95 <= 2000ms)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
