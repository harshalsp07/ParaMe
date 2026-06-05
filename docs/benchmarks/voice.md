# Voice Endpoint Benchmarks (Pending Live Modal Deploy)

> Status: **PENDING** — no Modal CLI login or GPU credits were available in the local
> development environment. Do not treat placeholder cells below as measured data.

## Post-Credential Deploy Steps

1. Authenticate Modal locally: `modal token new`
2. Create `parame-secrets` in Modal with:
   - `R2_ENDPOINT`
   - `R2_ACCESS_KEY_ID`
   - `R2_SECRET_ACCESS_KEY`
   - `R2_PRIVATE_BUCKET` (optional, defaults to `parame-private`)
   - `R2_PUBLIC_BUCKET` (optional, defaults to `parame-public`)
   - `MODAL_WEBHOOK_SECRET`
   - `INTERNAL_API_SECRET`
3. Verify upstream `LICENSE` files at pinned SHAs in `gpu/THIRD_PARTY.md`.
4. Deploy: `modal deploy gpu/app.py`
5. Record the generated ASGI URLs in backend environment variables:
   - `MODAL_PIPER_URL` (`PiperCPU.api`)
   - `MODAL_S1MINI_URL` (`S1MiniL4.api`)

## Benchmark Matrix

| Service | Hardware | Cold TTFB (ms) | Warm TTFB (ms) | Notes |
| --- | --- | --- | --- | --- |
| `speak_piper` (`PiperCPU`) | CPU `2.0`, `1024 MiB`, `scaledown_window=300` | PENDING | PENDING | Isolated GPL-3.0 service |
| `speak_s1mini` (`S1MiniL4`) | GPU `L4`, `scaledown_window=300` | PENDING | PENDING | Fish Audio Community / Research License |

## Tier Routing Decision Gate

- If measured `speak_s1mini` **warm TTFB > 600 ms**, flip the default voice-call tier to
  `t2` (Piper CPU) and reserve `t1` (`OpenAudio S1-mini`) for async text/Telegram audio.
