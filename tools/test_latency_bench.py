"""Unit tests for tools/latency_bench.py."""

from __future__ import annotations

import array
import asyncio
import base64
import json
import sys
import time
import uuid
from pathlib import Path

import httpx
import pytest

TOOLS_DIR = Path(__file__).resolve().parent
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

import latency_bench as lb  # noqa: E402


def _make_pcm16(amplitude: int, samples: int = 160) -> bytes:
    buf = array.array("h", [amplitude] * samples)
    if sys.byteorder != "little":
        buf.byteswap()
    return buf.tobytes()


def _make_unsigned_jwt(payload: dict) -> str:
    def _b64(obj: dict) -> str:
        raw = json.dumps(obj).encode("utf-8")
        return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")

    return f"{_b64({'alg': 'HS256', 'typ': 'JWT'})}.{_b64(payload)}.sig"


def test_percentile_and_summary_math():
    values = [100.0, 200.0, 300.0, 400.0, 500.0]
    assert lb.percentile(values, 50.0) == pytest.approx(300.0)
    assert lb.percentile(values, 0.0) == pytest.approx(100.0)
    assert lb.percentile(values, 100.0) == pytest.approx(500.0)
    assert lb.percentile(values, 95.0) == pytest.approx(480.0)
    assert lb.percentile(values, 99.0) == pytest.approx(496.0)

    summary = lb.compute_summary([420.0, 110.0, 980.0, 640.0])
    assert summary["count"] == 4
    assert summary["min_ms"] == pytest.approx(110.0)
    assert summary["max_ms"] == pytest.approx(980.0)
    assert summary["p50_ms"] == pytest.approx(530.0)

    with pytest.raises(ValueError):
        lb.percentile([], 50.0)
    with pytest.raises(ValueError):
        lb.compute_summary([])


def test_pcm16_rms_and_onset_detection():
    silent = _make_pcm16(0, 160)
    loud = _make_pcm16(2000, 160)
    assert lb.pcm16_rms(silent) == 0.0
    assert lb.pcm16_rms(loud) == pytest.approx(2000.0)
    assert lb.pcm16_rms(b"\x00") == 0.0

    # Ignores frames before end_of_speech_ms, rejects single transient when min_consecutive=2
    frames = [
        (900.0, loud),
        (1000.0, silent),
        (1020.0, loud),  # single blip
        (1040.0, silent),
        (1100.0, loud),  # true onset
        (1120.0, loud),
    ]
    assert lb.detect_audio_onset_ms(frames, end_of_speech_ms=1000.0, min_consecutive=2) == pytest.approx(100.0)
    assert lb.detect_audio_onset_ms(frames, end_of_speech_ms=1000.0, min_consecutive=1) == pytest.approx(20.0)
    assert lb.detect_audio_onset_ms([(1000.0, silent), (1020.0, silent)], end_of_speech_ms=1000.0) is None


def test_build_latency_payload_and_post_internal_latency():
    persona_id = str(uuid.uuid4())
    payload = lb.build_latency_payload(persona_id=persona_id, e2e_ms=842.345, tier="bench_livekit")
    assert payload == {
        "persona_id": persona_id,
        "tier": "bench_livekit",
        "e2e_ms": 842.35,
        "stt_ms": None,
        "llm_ttft_ms": None,
        "tts_ttfb_ms": None,
    }

    with pytest.raises(ValueError):
        lb.build_latency_payload(persona_id="not-a-uuid", e2e_ms=100.0)

    captured: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["secret"] = request.headers.get("X-Internal-Secret")
        captured["json"] = json.loads(request.content.decode("utf-8"))
        return httpx.Response(200, json={"status": "recorded", "id": 7})

    transport = httpx.MockTransport(handler)
    with httpx.Client(transport=transport) as client:
        res = lb.post_latency_summary(
            api_base="https://api.example.test",
            internal_secret="super-secret-token",
            payload=payload,
            client=client,
        )

    assert res == {"status": "recorded", "id": 7}
    assert captured["url"] == "https://api.example.test/internal/latency"
    assert captured["secret"] == "super-secret-token"
    assert captured["json"] == payload


def test_extract_persona_id_from_jwt():
    persona_id = str(uuid.uuid4())
    token = _make_unsigned_jwt({"metadata": persona_id})
    assert lb.extract_persona_id_from_jwt(token) == persona_id
    assert lb.extract_persona_id_from_jwt(_make_unsigned_jwt({"metadata": "invalid"})) is None
    assert lb.extract_persona_id_from_jwt("bad-token") is None


def test_synthesize_question_pcm16():
    clip = lb.synthesize_question_pcm16(duration_s=0.1, sample_rate=16000)
    assert len(clip) == 3200
    assert lb.pcm16_rms(clip) > 1000.0


def test_threshold_evaluation_and_cli_exit_codes(monkeypatch):
    ok, reasons = lb.evaluate_thresholds({"p50_ms": 1200.0, "p95_ms": 2000.0})
    assert ok is True
    assert reasons == []

    ok, reasons = lb.evaluate_thresholds({"p50_ms": 1200.1, "p95_ms": 1900.0})
    assert ok is False
    assert len(reasons) == 1
    assert "p50" in reasons[0]

    ok, reasons = lb.evaluate_thresholds({"p50_ms": 950.0, "p95_ms": 2000.5})
    assert ok is False
    assert len(reasons) == 1
    assert "p95" in reasons[0]

    async def fake_pass(_args):
        return ({"count": 20, "p50_ms": 800.0, "p95_ms": 1400.0, "p99_ms": 1700.0}, True, [])

    async def fake_fail(_args):
        return (
            {"count": 20, "p50_ms": 1350.0, "p95_ms": 2250.0, "p99_ms": 2500.0},
            False,
            ["p50 1350.0ms > 1200.0ms", "p95 2250.0ms > 2000.0ms"],
        )

    monkeypatch.setattr(lb, "run_live_benchmark", fake_pass)
    assert lb.main(["--handle", "harshal", "--turns", "20", "--no-post"]) == 0

    monkeypatch.setattr(lb, "run_live_benchmark", fake_fail)
    assert lb.main(["--handle", "harshal", "--full", "--no-post"]) == 1


def test_partial_timeouts_fail_threshold_gate():
    summary = lb.compute_summary([800.0], timeout_count=19)
    assert summary["count"] == 1
    assert summary["timeout_count"] == 19
    ok, reasons = lb.evaluate_thresholds(summary)
    assert ok is False
    assert any("19 turn(s) timed out" in r for r in reasons)

    clean = lb.compute_summary([800.0, 900.0], timeout_count=0)
    ok, reasons = lb.evaluate_thresholds(clean)
    assert ok is True
    assert reasons == []


def test_push_paced_silence_uses_monotonic_schedule():
    timestamps: list[float] = []

    class FakeSource:
        async def capture_frame(self, _frame):
            timestamps.append(time.perf_counter())

    async def _run():
        return await lb.push_paced_silence(FakeSource(), object(), num_frames=4, frame_ms=20.0)

    sent = asyncio.run(_run())
    assert sent == 4
    assert len(timestamps) == 4
    # 4 frames spaced at 20ms => total span >= ~50ms (never dumped back-to-back in <10ms)
    span_ms = (timestamps[-1] - timestamps[0]) * 1000.0
    assert span_ms >= 45.0


def test_wait_for_agent_silence_drains_loud_tail_and_respects_cap():
    silent = _make_pcm16(0, 160)
    loud = _make_pcm16(2000, 160)

    async def _run_returns_quiet():
        q: asyncio.Queue[tuple[float, bytes]] = asyncio.Queue()

        async def _producer():
            # Emit 2 loud frames then stop so sustained silence completes quickly
            await q.put((0.0, loud))
            await asyncio.sleep(0.03)
            await q.put((30.0, loud))
            await asyncio.sleep(0.02)
            await q.put((50.0, silent))

        prod = asyncio.create_task(_producer())
        quiet, drained = await lb.wait_for_agent_silence(
            q, rms_threshold=500.0, silence_ms=100.0, max_wait_s=1.0, poll_s=0.02
        )
        await prod
        return quiet, drained

    quiet, drained = asyncio.run(_run_returns_quiet())
    assert quiet is True
    assert drained == 3

    async def _run_cap_timeout():
        q: asyncio.Queue[tuple[float, bytes]] = asyncio.Queue()
        stop = asyncio.Event()

        async def _loud_loop():
            while not stop.is_set():
                await q.put((time.perf_counter() * 1000.0, loud))
                await asyncio.sleep(0.015)

        prod = asyncio.create_task(_loud_loop())
        quiet, drained = await lb.wait_for_agent_silence(
            q, rms_threshold=500.0, silence_ms=120.0, max_wait_s=0.12, poll_s=0.02
        )
        stop.set()
        await prod
        return quiet, drained

    quiet_cap, drained_cap = asyncio.run(_run_cap_timeout())
    assert quiet_cap is False
    assert drained_cap >= 1
