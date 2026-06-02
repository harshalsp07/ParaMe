# Third-Party Components in `gpu/`

Commit SHAs below were resolved directly via `git ls-remote` on **2026-12-19**.
Re-verify upstream `LICENSE` files at each pinned commit SHA before any public or
commercial deployment.

## 1. `OHF-Voice/piper1-gpl`

- **Repository:** `https://github.com/OHF-Voice/piper1-gpl.git`
- **Pinned commit SHA:** `cb32f9bd2cbb308aa01bb2c5503190654d22641d`
- **License:** **GPL-3.0-or-later**
- **Service module:** `gpu/speak_piper.py` (`PiperCPU` Modal class: `cpu=2.0, memory=1024, scaledown_window=300`)
- **Isolation boundary:**
  - Built into its own standalone Modal CPU container image.
  - Never imported by `backend/`, `frontend/`, `agent/`, or `gpu/speak_s1mini.py`.
  - Communicates exclusively over authenticated HTTP JSON (`/synth`, `/warm`, `/health` using `X-Internal-Secret`).

## 2. `fishaudio/fish-speech` (`OpenAudio S1-mini`)

- **Repository:** `https://github.com/fishaudio/fish-speech.git`
- **Pinned commit SHA:** `0f8a12e8a651062fdee9c33a894bdccd3a8513f1`
- **Model:** `fishaudio/openaudio-s1-mini` (0.5B distilled, cached on Modal Volume `parame-weights`)
- **License:** **Fish Audio Community / Research License**
- **Service module:** `gpu/speak_s1mini.py` (`S1MiniL4` Modal class: `gpu="L4", scaledown_window=300`)
- **Commercial licensing note:**
  - `OpenAudio S1-mini` is intended for **personal / non-commercial** digital twin use only.
  - For commercial SaaS deployments, set `VOICE_T1_PROVIDER=fish_api` so `backend/services/tts.py` routes T1 speech through the hosted Fish Audio API instead of self-hosted weights.
