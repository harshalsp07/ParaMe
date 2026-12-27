# Voice Endpoint Benchmarks

> Status: **PENDING** (last probe attempt `2026-12-27T05:59:54Z`) — no live Modal URLs/credentials were available in the environment. Do not treat placeholder cells below as measured data.

## Post-Credential Deploy & Probe Steps

1. Authenticate Modal locally: `modal token new`
2. Create `parame-secrets` in Modal with R2 creds, `MODAL_WEBHOOK_SECRET`, and `INTERNAL_API_SECRET`.
3. Verify upstream `LICENSE` files at pinned SHAs in `gpu/THIRD_PARTY.md`.
4. Deploy: `modal deploy gpu/app.py`
5. Set `MODAL_QWEN3TTS_URL`, `MODAL_KOKORO_URL`, `MODAL_PIPER_URL`, `MODAL_S1MINI_URL`, and `INTERNAL_API_SECRET`.
6. Run: `python tools/bench_modal_voice.py --warm-runs 5 --write`

## Benchmark Matrix

| Service | Hardware | Cold TTFB (ms) | Warm p50 TTFB (ms) | Warm p95 TTFB (ms) | Notes |
| --- | --- | --- | --- | --- | --- |
| `speak_qwen3tts` (`Qwen3TTSL4`) | GPU `L4`, `scaledown_window=180` | PENDING (NOT CONFIGURED) | PENDING (NOT CONFIGURED) | PENDING (NOT CONFIGURED) | Apache-2.0 |
| `speak_kokoro` (`KokoroCPU`) | CPU `2.0`, `1536 MiB`, `scaledown_window=300` | PENDING (NOT CONFIGURED) | PENDING (NOT CONFIGURED) | PENDING (NOT CONFIGURED) | Apache-2.0 |
| `speak_piper` (`PiperCPU`) | CPU `2.0`, `1024 MiB`, `scaledown_window=300` | PENDING (NOT CONFIGURED) | PENDING (NOT CONFIGURED) | PENDING (NOT CONFIGURED) | Isolated GPL-3.0-or-later service |
| `speak_s1mini` (`S1MiniL4`) | GPU `L4`, `scaledown_window=300` | PENDING (NOT CONFIGURED) | PENDING (NOT CONFIGURED) | PENDING (NOT CONFIGURED) | Fish Audio Community / Research License |

## Tier Routing Decision Gate

- PENDING: no live Modal voice endpoints were measured against the <= 600 ms warm TTFB gate.
- If measured GPU warm TTFB > 600 ms, route live calls to `fish_api` / `cartesia` / `kokoro` CPU
  and reserve heavy L4 models for async synthesis.
