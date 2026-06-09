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
