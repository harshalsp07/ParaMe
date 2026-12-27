#!/usr/bin/env python3
"""Probe Modal voice endpoints (Cold + Warm TTFB) and update docs/benchmarks/voice.md.

Usage:
    python tools/bench_modal_voice.py --write
    python tools/bench_modal_voice.py --warm-runs 5 --handle harshal --version 1 --write

Reads endpoint URLs from environment variables:
    MODAL_QWEN3TTS_URL, MODAL_KOKORO_URL, MODAL_PIPER_URL, MODAL_S1MINI_URL
and authenticates with:
    INTERNAL_API_SECRET
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

DEFAULT_TEXT = "Hey, great to meet you! Let me quickly test how fast my voice sounds today."
DEFAULT_DOC_PATH = Path(__file__).resolve().parent.parent / "docs" / "benchmarks" / "voice.md"
WARM_TTFB_GATE_MS = 600.0


@dataclass(frozen=True)
class EndpointSpec:
    name: str
    class_name: str
    env_url_key: str
    hardware: str
    license_note: str
    kokoro_voice: str = "af_heart"


DEFAULT_ENDPOINTS: tuple[EndpointSpec, ...] = (
    EndpointSpec(
        name="speak_qwen3tts",
        class_name="Qwen3TTSL4",
        env_url_key="MODAL_QWEN3TTS_URL",
        hardware="GPU `L4`, `scaledown_window=180`",
        license_note="Apache-2.0",
    ),
    EndpointSpec(
        name="speak_kokoro",
        class_name="KokoroCPU",
        env_url_key="MODAL_KOKORO_URL",
        hardware="CPU `2.0`, `1536 MiB`, `scaledown_window=300`",
        license_note="Apache-2.0",
    ),
    EndpointSpec(
        name="speak_piper",
        class_name="PiperCPU",
        env_url_key="MODAL_PIPER_URL",
        hardware="CPU `2.0`, `1024 MiB`, `scaledown_window=300`",
        license_note="Isolated GPL-3.0-or-later service",
    ),
    EndpointSpec(
        name="speak_s1mini",
        class_name="S1MiniL4",
        env_url_key="MODAL_S1MINI_URL",
        hardware="GPU `L4`, `scaledown_window=300`",
        license_note="Fish Audio Community / Research License",
    ),
)


@dataclass
class EndpointBenchResult:
    name: str
    class_name: str
    hardware: str
    license_note: str
    configured: bool
    cold_ttfb_ms: float | None
    warm_samples_ms: list[float] = field(default_factory=list)
    error: str = ""

    @property
    def warm_p50_ms(self) -> float | None:
        return percentile(self.warm_samples_ms, 50)

    @property
    def warm_p95_ms(self) -> float | None:
        return percentile(self.warm_samples_ms, 95)


PostFn = Callable[[str, dict[str, str], dict[str, Any], float], tuple[int, float, str]]


def percentile(values: list[float], pct: float) -> float | None:
    if not values:
        return None
    ordered = sorted(float(v) for v in values)
    if len(ordered) == 1:
        return ordered[0]
    rank = (max(0.0, min(100.0, pct)) / 100.0) * (len(ordered) - 1)
    lo = int(rank)
    hi = min(lo + 1, len(ordered) - 1)
    frac = rank - lo
    return ordered[lo] + (ordered[hi] - ordered[lo]) * frac


def build_synth_payload(
    spec: EndpointSpec,
    *,
    handle: str,
    version: int,
    text: str,
) -> dict[str, Any]:
    if spec.name == "speak_kokoro":
        return {"text": text, "voice": spec.kokoro_voice, "format": "opus_json"}
    if spec.name == "speak_qwen3tts":
        return {
            "handle": handle,
            "version": version,
            "text": text,
            "mood": "neutral",
            "language": "English",
        }
    return {"handle": handle, "version": version, "text": text}


def _default_post(
    url: str,
    headers: dict[str, str],
    payload: dict[str, Any],
    timeout_s: float,
) -> tuple[int, float, str]:
    body = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=body,
        headers={**headers, "Content-Type": "application/json"},
        method="POST",
    )
    t0 = time.perf_counter()
    try:
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:
            # Read first byte as TTFB proxy, then drain bounded response.
            resp.read(1)
            ttfb_ms = (time.perf_counter() - t0) * 1000.0
            resp.read(1024 * 1024)
            return int(resp.status), ttfb_ms, ""
    except urllib.error.HTTPError as exc:
        ttfb_ms = (time.perf_counter() - t0) * 1000.0
        detail = exc.read(512).decode("utf-8", errors="replace")
        return int(exc.code), ttfb_ms, detail
    except Exception as exc:
        ttfb_ms = (time.perf_counter() - t0) * 1000.0
        return 0, ttfb_ms, str(exc)


def benchmark_endpoint(
    *,
    spec: EndpointSpec,
    url: str,
    internal_secret: str,
    handle: str = "harshal",
    version: int = 1,
    text: str = DEFAULT_TEXT,
    warm_runs: int = 5,
    timeout_s: float = 90.0,
    post_fn: PostFn = _default_post,
) -> EndpointBenchResult:
    clean_url = url.strip().rstrip("/")
    if not clean_url:
        return EndpointBenchResult(
            name=spec.name,
            class_name=spec.class_name,
            hardware=spec.hardware,
            license_note=spec.license_note,
            configured=False,
            cold_ttfb_ms=None,
        )
    if not internal_secret.strip():
        return EndpointBenchResult(
            name=spec.name,
            class_name=spec.class_name,
            hardware=spec.hardware,
            license_note=spec.license_note,
            configured=True,
            cold_ttfb_ms=None,
            error="INTERNAL_API_SECRET is not set",
        )

    synth_url = clean_url if clean_url.endswith("/synth") else f"{clean_url}/synth"
    headers = {"X-Internal-Secret": internal_secret.strip()}
    payload = build_synth_payload(spec, handle=handle, version=version, text=text)

    status, cold_ms, err = post_fn(synth_url, headers, payload, timeout_s)
    if status != 200:
        return EndpointBenchResult(
            name=spec.name,
            class_name=spec.class_name,
            hardware=spec.hardware,
            license_note=spec.license_note,
            configured=True,
            cold_ttfb_ms=None,
            error=f"cold probe HTTP {status}: {err[:160]}",
        )

    warm_samples: list[float] = []
    for _ in range(max(0, warm_runs)):
        w_status, w_ms, w_err = post_fn(synth_url, headers, payload, min(timeout_s, 30.0))
        if w_status != 200:
            return EndpointBenchResult(
                name=spec.name,
                class_name=spec.class_name,
                hardware=spec.hardware,
                license_note=spec.license_note,
                configured=True,
                cold_ttfb_ms=cold_ms,
                warm_samples_ms=warm_samples,
                error=f"warm probe HTTP {w_status}: {w_err[:160]}",
            )
        warm_samples.append(w_ms)

    return EndpointBenchResult(
        name=spec.name,
        class_name=spec.class_name,
        hardware=spec.hardware,
        license_note=spec.license_note,
        configured=True,
        cold_ttfb_ms=cold_ms,
        warm_samples_ms=warm_samples,
    )


def evaluate_routing_gate(results: list[EndpointBenchResult]) -> str:
    passing: list[tuple[float, str]] = []
    slow: list[tuple[float, str]] = []
    for r in results:
        p50 = r.warm_p50_ms
        if p50 is None:
            continue
        if p50 <= WARM_TTFB_GATE_MS:
            passing.append((p50, r.name))
        else:
            slow.append((p50, r.name))

    if passing:
        passing.sort()
        best_p50, best_name = passing[0]
        return (
            f"PASS: `{best_name}` warm p50 is {best_p50:.0f} ms "
            f"(<= {WARM_TTFB_GATE_MS:.0f} ms gate)."
        )
    if slow:
        slow.sort()
        best_p50, best_name = slow[0]
        return (
            f"FALLBACK: fastest measured endpoint `{best_name}` warm p50 is {best_p50:.0f} ms "
            f"(> {WARM_TTFB_GATE_MS:.0f} ms gate); prefer `fish_api` / `cartesia` / CPU fallback "
            "for live calls and reserve L4 TTS for async audio."
        )
    return (
        f"PENDING: no live Modal voice endpoints were measured against the "
        f"<= {WARM_TTFB_GATE_MS:.0f} ms warm TTFB gate."
    )


def _fmt_ms(value: float | None, *, configured: bool, error: str) -> str:
    if value is not None:
        return f"{value:.0f} ms"
    if not configured:
        return "PENDING (NOT CONFIGURED)"
    if error:
        return "ERROR"
    return "PENDING"


def render_benchmark_markdown(
    results: list[EndpointBenchResult],
    *,
    measured_at: str | None = None,
) -> str:
    stamp = measured_at or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    any_measured = any(r.warm_p50_ms is not None for r in results)
    status_line = (
        f"> Status: **Measured** at `{stamp}` via `tools/bench_modal_voice.py`."
        if any_measured
        else (
            f"> Status: **PENDING** (last probe attempt `{stamp}`) — no live Modal URLs/"
            "credentials were available in the environment. Do not treat placeholder cells "
            "below as measured data."
        )
    )

    rows = []
    for r in results:
        cold = _fmt_ms(r.cold_ttfb_ms, configured=r.configured, error=r.error)
        warm_p50 = _fmt_ms(r.warm_p50_ms, configured=r.configured, error=r.error)
        warm_p95 = _fmt_ms(r.warm_p95_ms, configured=r.configured, error=r.error)
        note = r.license_note if not r.error else f"{r.license_note} — {r.error}"
        rows.append(
            f"| `{r.name}` (`{r.class_name}`) | {r.hardware} | {cold} | {warm_p50} | {warm_p95} | {note} |"
        )

    gate = evaluate_routing_gate(results)
    lines = [
        "# Voice Endpoint Benchmarks",
        "",
        status_line,
        "",
        "## Post-Credential Deploy & Probe Steps",
        "",
        "1. Authenticate Modal locally: `modal token new`",
        "2. Create `parame-secrets` in Modal with R2 creds, `MODAL_WEBHOOK_SECRET`, and `INTERNAL_API_SECRET`.",
        "3. Verify upstream `LICENSE` files at pinned SHAs in `gpu/THIRD_PARTY.md`.",
        "4. Deploy: `modal deploy gpu/app.py`",
        "5. Set `MODAL_QWEN3TTS_URL`, `MODAL_KOKORO_URL`, `MODAL_PIPER_URL`, `MODAL_S1MINI_URL`, and `INTERNAL_API_SECRET`.",
        "6. Run: `python tools/bench_modal_voice.py --warm-runs 5 --write`",
        "",
        "## Benchmark Matrix",
        "",
        "| Service | Hardware | Cold TTFB (ms) | Warm p50 TTFB (ms) | Warm p95 TTFB (ms) | Notes |",
        "| --- | --- | --- | --- | --- | --- |",
        *rows,
        "",
        "## Tier Routing Decision Gate",
        "",
        f"- {gate}",
        "- If measured GPU warm TTFB > 600 ms, route live calls to `fish_api` / `cartesia` / `kokoro` CPU",
        "  and reserve heavy L4 models for async synthesis.",
        "",
    ]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Benchmark Modal voice endpoint TTFB.")
    parser.add_argument("--handle", default="harshal")
    parser.add_argument("--version", type=int, default=1)
    parser.add_argument("--text", default=DEFAULT_TEXT)
    parser.add_argument("--warm-runs", type=int, default=5)
    parser.add_argument("--timeout-s", type=float, default=90.0)
    parser.add_argument("--output", type=Path, default=DEFAULT_DOC_PATH)
    parser.add_argument("--write", action="store_true", help="Write rendered Markdown to --output.")
    args = parser.parse_args(argv)

    secret = os.environ.get("INTERNAL_API_SECRET", "")
    results = [
        benchmark_endpoint(
            spec=spec,
            url=os.environ.get(spec.env_url_key, ""),
            internal_secret=secret,
            handle=args.handle,
            version=args.version,
            text=args.text,
            warm_runs=args.warm_runs,
            timeout_s=args.timeout_s,
        )
        for spec in DEFAULT_ENDPOINTS
    ]
    markdown = render_benchmark_markdown(results)
    if args.write:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(markdown, encoding="utf-8")
        print(f"Wrote {args.output}")
    else:
        print(markdown)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
