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

## 3. `IAHispano/Applio` (RVC v2 Training CLI)

- **Repository:** `https://github.com/IAHispano/Applio.git`
- **Pinned commit SHA:** `f6d1a022940899db60174b05acac7970300cfdee`
- **License:** **MIT**
- **Service module:** `gpu/train_voice.py` (`train_voice` Modal function: `gpu="L4", timeout=5400`)
- **Integration boundary:** Invoked headless via subprocess CLI (`preprocess`, `extract` with `rmvpe`, `train` for 200 epochs, `index`) only when >= 3 minutes of singing takes are uploaded.

## 4. `speechbrain/speechbrain` (`ECAPA-TDNN` Consent Gate)

- **Repository:** `https://github.com/speechbrain/speechbrain.git`
- **Pinned commit SHA:** `c672b6607d195b1fd2bf6e66c4b1eb281798bc02`
- **Model:** `speechbrain/spkrec-ecapa-voxceleb` (cached on Modal Volume `parame-weights`)
- **License:** **Apache-2.0**
- **Service module:** `gpu/train_voice.py` (consent verification gate: aborts with `consent_mismatch` when mean cosine similarity `< 0.65`).

## 5. `OHF-Voice/piper1-gpl` Training Isolation Note

- In `gpu/train_voice.py`, `OHF-Voice/piper1-gpl` (`cb32f9bd2cbb308aa01bb2c5503190654d22641d`, **GPL-3.0-or-later**) is installed into an isolated virtualenv (`/opt/piper-venv`) and invoked solely via subprocess CLI (`piper.train fit` and `piper.train.export_onnx`). It is never imported in-process by `gpu/train_voice.py`, `backend/`, `frontend/`, or `agent/`.

## 6. `aigc3d/LAM` (One-Shot 3D Gaussian Head Builder)

- **Repository:** `https://github.com/aigc3d/LAM.git`
- **Pinned commit SHA:** `339573649dd93df4cba8093a964e85a80d1b61f3` (resolved via `git ls-remote` on **2026-12-20**)
- **Model weights:** `3DAIGC/LAM-20K` (`model.safetensors`) + `3DAIGC/LAM-assets` (cached on Modal Volume `parame-weights`)
- **License:** **Apache-2.0** (verified in upstream `LICENSE` at pinned SHA)
- **Service module:** `gpu/build_face.py` (`build_face` Modal function: `gpu="L4", timeout=600`)
- **Integration boundary:** Invoked headless via an OAC export wrapper mirroring `app_lam.py` (`FlameTrackingSingleImage` -> `ModelLAM.infer_single_view` -> `offset.ply` + Blender `4.0.2` / FBX SDK `skin.glb` + `animation.glb` -> `head.zip` + `preview.png`). `FBX_SDK_WHEEL_URL` must be supplied explicitly for the proprietary Autodesk FBX SDK `cp310` wheel; upstream `aigc3d/LAM` and `aigc3d/LAM_WebRender` do not emit `iris_occlusion.json` (configure `LAM_IRIS_OCCLUSION_EXPORTER` when deploying).

## 7. `@playcanvas/splat-transform` (Gaussian Splat Pruning CLI)

- **Repository:** `https://github.com/playcanvas/splat-transform.git`
- **npm package / version:** `@playcanvas/splat-transform@3.13.1` (resolved via `npm view` on **2026-12-20**; requires `node >= 22.0.0`)
- **Pinned tag commit SHA (`v3.13.1^{}`):** `6a750f9a468ec3560a86a37d137d4132f6167938` (resolved via `git ls-remote` on **2026-12-20**)
- **License:** **MIT** (verified via `npm view @playcanvas/splat-transform license`)
- **Service module:** `gpu/build_face.py` (invoked solely via subprocess CLI `splat-transform <input.ply> [ACTIONS] <output.ply>` when exported `head.zip` strictly exceeds 6 MiB).

## 8. `ACE-Music/ACE-Step-1.5` (Song Composition)

- **Repository:** `https://github.com/ACE-Music/ACE-Step-1.5.git`
- **Pinned commit SHA:** `2e59c9d00d62c86ddb3d3b779203a20663f001f7` (resolved via `git ls-remote` on **2026-12-20**)
- **License:** **MIT** (verified in upstream `LICENSE` at pinned SHA)
- **Service module:** `gpu/sing.py` (`sing` Modal function: `gpu="L4", timeout=600`; duration clamped `20..90` s, resampled to 48 kHz stereo `raw_song.wav`).

## 9. `facebookresearch/demucs` (Vocal / Accompaniment Stem Separation)

- **Repository:** `https://github.com/facebookresearch/demucs.git`
- **Pinned commit SHA:** `e976d93ecc3865e5757426930257e200846a520a` (resolved via `git ls-remote` on **2026-12-20**)
- **License:** **MIT** (verified in upstream `LICENSE` at pinned SHA)
- **Service module:** `gpu/sing.py` (invoked via subprocess CLI `demucs -n htdemucs --two-stems=vocals`).

## 10. `Plachtaa/seed-vc` (Zero-Shot Singing Voice Conversion Fallback)

- **Repository:** `https://github.com/Plachtaa/seed-vc.git` (archived late 2025)
- **Pinned commit SHA:** `51383efd921027683c89e5348211d93ff12ac2a8` (resolved via `git ls-remote` on **2026-12-20**)
- **License:** **GPL-3.0** (verified in upstream `LICENSE` at pinned SHA)
- **Service module:** `gpu/sing.py` (fallback only when `rvc_key` is absent or missing in R2 while `seed_vc_ref_key` is available; primary converter reuses MIT `IAHispano/Applio` at pinned SHA `f6d1a022940899db60174b05acac7970300cfdee` via headless `infer` CLI).
- **Isolation boundary:**
  - Installed into an isolated virtualenv (`/opt/seed-vc-venv`) and invoked solely as a subprocess (`inference.py --f0-condition true --auto-f0-adjust true`).
  - Never imported in-process by `gpu/sing.py`, `backend/`, `frontend/`, or `agent/`.

## 11. `aigc3d/LAM_Audio2Expression` (Neural Audio-to-ARKit-52 Facial Animation)

- **Repository:** `https://github.com/aigc3d/LAM_Audio2Expression.git`
- **Pinned commit SHA:** `02a703c3ea7d8e360eb43098eca85ee98a083529` (resolved via `git ls-remote` on **2026-12-20**)
- **Model weights:** `3DAIGC/LAM_audio2exp` (`lam_audio2exp_streaming.tar`, cached on Modal Volume `parame-weights` or default path)
- **License:** **Apache-2.0** (verified in upstream `LICENSE` at pinned SHA)
- **Service module:** `gpu/sing.py` (invoked headless via `inference.py`; output remapped and quantized to compact 30 fps ARKit-52 `expressions.json` compatible with `twin-core::ExpressionTimeline`).

## 12. `SYSTRAN/faster-whisper` (Lyric Word Alignment)

- **Repository:** `https://github.com/SYSTRAN/faster-whisper.git`
- **Pinned commit SHA:** `a2c9cae2717c23cc62daf01c0975b9b8e4ce4445` (resolved via `git ls-remote` on **2026-12-20**)
- **Model:** `small` (word timestamps enabled)
- **License:** **MIT** (verified in upstream `LICENSE` at pinned SHA)
- **Service module:** `gpu/sing.py` (lazily imported in `aligning` stage to align word timestamps back onto original lyrics lines).

## 13. `QwenLM/Qwen3-TTS` (Zero-Shot Streaming Voice Cloning)

- **Repository:** `https://github.com/QwenLM/Qwen3-TTS.git`
- **Pinned commit SHA:** `022e286b98fbec7e1e916cb940cdf532cd9f488e` (resolved via `git ls-remote` on **2026-12-25**)
- **Model:** `Qwen/Qwen3-TTS-12Hz-1.7B-Base` (configurable via `QWEN3_TTS_MODEL_ID`, cached on Modal Volume `parame-weights`)
- **License:** **Apache-2.0**
- **Service module:** `gpu/speak_qwen3tts.py` (`Qwen3TTSL4` Modal class: `gpu="L4"`, authenticated `/synth`, `/warm`, `/health` via `X-Internal-Secret`, 24 kHz Opus + residual-add AudioSeal).

## 14. `hexgrad/Kokoro-82M` (CPU Fallback TTS)

- **Repository:** `https://github.com/hexgrad/kokoro.git`
- **Pinned commit SHA:** `dfb907a02bba8152ca444717ca5d78747ccb4bec` (resolved via `git ls-remote` on **2026-12-25**)
- **Model:** `hexgrad/Kokoro-82M`
- **License:** **Apache-2.0**
- **Service module:** `gpu/speak_kokoro.py` (`KokoroCPU` Modal class: `cpu=2.0, memory=1536`, authenticated `/synth`, `/warm`, `/health` via `X-Internal-Secret`). Replaces GPL Piper in the default commercial ladder.

## 15. `facebookresearch/audioseal` (`audioseal>=0.2.0`, Streaming Watermarking)

- **Repository:** `https://github.com/facebookresearch/audioseal.git`
- **Pinned commit SHA:** `704b86e554506736f9b0a77fe7613f6dfd785e5b` (resolved via `git ls-remote` on **2026-12-25**)
- **Model:** `audioseal_wm_streaming` (`frame_size = 320` @ 16 kHz)
- **License:** **MIT**
- **Integration:** Residual-add watermarking at 24 kHz with EOS zero-pad + trim in `gpu/speak_qwen3tts.py` and optional marking in `gpu/speak_kokoro.py`.

## 16. `nianticlabs/spz` (Gaussian Splat Compression)

- **Repository:** `https://github.com/nianticlabs/spz.git`
- **Pinned commit SHA:** `467602e5fb483717f1b83a7cc3b63a11d1f1b6ab` (resolved via `git ls-remote` on **2026-12-25**)
- **License:** **MIT**
- **Target:** `< 5 MiB` `.spz` alongside LAM `head.zip` in `gpu/build_face.py` (optional compression step; not yet invoked by default `run_build_face_pipeline`).

## 17. Optional Adapters (`NVIDIA Audio2Face-3D v3.0`, `HeartMuLa`)

- **`HeartMuLa`:** **Apache-2.0** pluggable alternative to `ACE-Step-1.5` via `MUSIC_PROVIDER=heartmula`.
- **`Audio2Face-3D`:** Optional facial-animation adapter gated by license verification before enabling.
