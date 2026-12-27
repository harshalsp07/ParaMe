from __future__ import annotations

import sys
from pathlib import Path

import pytest

TOOLS_DIR = Path(__file__).resolve().parent
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))


def test_percentile_and_decision_gate():
    import bench_modal_voice as bmv

    assert bmv.percentile([100.0, 200.0, 300.0, 400.0, 500.0], 50) == pytest.approx(300.0)
    assert bmv.percentile([100.0, 200.0, 300.0, 400.0, 500.0], 95) == pytest.approx(480.0)
    assert bmv.percentile([], 50) is None

    results_fast = [
        bmv.EndpointBenchResult(
            name="speak_qwen3tts",
            class_name="Qwen3TTSL4",
            hardware="GPU `L4`, `scaledown_window=180`",
            license_note="Apache-2.0",
            configured=True,
            cold_ttfb_ms=1800.0,
            warm_samples_ms=[290.0, 310.0, 305.0, 320.0, 340.0],
        ),
        bmv.EndpointBenchResult(
            name="speak_s1mini",
            class_name="S1MiniL4",
            hardware="GPU `L4`, `scaledown_window=300`",
            license_note="Fish Audio Community / Research License",
            configured=True,
            cold_ttfb_ms=2500.0,
            warm_samples_ms=[410.0, 420.0, 430.0, 450.0, 460.0],
        ),
    ]
    decision = bmv.evaluate_routing_gate(results_fast)
    assert "PASS" in decision
    assert "qwen3tts" in decision.lower()

    results_slow = [
        bmv.EndpointBenchResult(
            name="speak_s1mini",
            class_name="S1MiniL4",
            hardware="GPU `L4`, `scaledown_window=300`",
            license_note="Fish Audio Community / Research License",
            configured=True,
            cold_ttfb_ms=2500.0,
            warm_samples_ms=[700.0, 720.0, 750.0, 800.0, 810.0],
        ),
    ]
    decision_slow = bmv.evaluate_routing_gate(results_slow)
    assert "FALLBACK" in decision_slow or "> 600" in decision_slow


def test_build_request_spec_matches_modal_contracts():
    import bench_modal_voice as bmv

    specs = {s.name: s for s in bmv.DEFAULT_ENDPOINTS}
    assert set(specs) == {"speak_qwen3tts", "speak_kokoro", "speak_piper", "speak_s1mini"}

    qwen_body = bmv.build_synth_payload(specs["speak_qwen3tts"], handle="harshal", version=1, text="Hello")
    assert qwen_body["handle"] == "harshal"
    assert qwen_body["version"] == 1
    assert qwen_body["text"] == "Hello"
    assert "mood" in qwen_body

    kokoro_body = bmv.build_synth_payload(specs["speak_kokoro"], handle="harshal", version=1, text="Hello")
    assert kokoro_body["text"] == "Hello"
    assert kokoro_body["voice"] == "af_heart"
    assert kokoro_body["format"] == "opus_json"

    piper_body = bmv.build_synth_payload(specs["speak_piper"], handle="harshal", version=1, text="Hello")
    assert piper_body == {"handle": "harshal", "version": 1, "text": "Hello"}


def test_benchmark_endpoint_measures_cold_and_warm_ttfb():
    import bench_modal_voice as bmv

    calls: list[tuple[str, dict[str, str], dict[str, object]]] = []
    timings = iter([1000.0, 200.0, 210.0, 220.0])

    def fake_post(url: str, headers: dict[str, str], payload: dict[str, object], timeout_s: float):
        calls.append((url, headers, payload))
        return 200, next(timings), ""

    spec = next(s for s in bmv.DEFAULT_ENDPOINTS if s.name == "speak_kokoro")
    res = bmv.benchmark_endpoint(
        spec=spec,
        url="https://example.modal.run",
        internal_secret="test-secret-123",
        handle="harshal",
        version=1,
        text="Hi there.",
        warm_runs=3,
        post_fn=fake_post,
    )
    assert res.configured is True
    assert res.error == ""
    assert res.cold_ttfb_ms == 1000.0
    assert res.warm_samples_ms == [200.0, 210.0, 220.0]
    assert len(calls) == 4  # 1 cold + 3 warm
    assert calls[0][0].endswith("/synth")
    assert calls[0][1]["X-Internal-Secret"] == "test-secret-123"


def test_render_markdown_updates_voice_doc_safely():
    import bench_modal_voice as bmv

    results = [
        bmv.EndpointBenchResult(
            name="speak_qwen3tts",
            class_name="Qwen3TTSL4",
            hardware="GPU `L4`, `scaledown_window=180`",
            license_note="Apache-2.0",
            configured=True,
            cold_ttfb_ms=2100.0,
            warm_samples_ms=[310.0, 320.0, 330.0, 340.0, 350.0],
        ),
        bmv.EndpointBenchResult(
            name="speak_kokoro",
            class_name="KokoroCPU",
            hardware="CPU `2.0`, `1536 MiB`, `scaledown_window=300`",
            license_note="Apache-2.0",
            configured=False,
            cold_ttfb_ms=None,
            warm_samples_ms=[],
        ),
    ]
    md = bmv.render_benchmark_markdown(results, measured_at="2026-12-27T06:00:00Z")
    assert "| `speak_qwen3tts` (`Qwen3TTSL4`) |" in md
    assert "2100" in md
    assert "330" in md
    assert "NOT CONFIGURED" in md or "PENDING" in md
    assert "2026-12-27T06:00:00Z" in md
    assert "Do not treat placeholder cells below as measured data" in md or "Measured" in md
