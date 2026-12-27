# ParaMe Unified Dyadic Brain — Rig & ONNX Contract

> Audited directly against ParaMe repository commit `187149f` on **2026-12-26**.
> Machine-readable single source of truth: [`ml/configs/rig_schema.json`](../configs/rig_schema.json) and [`ml/configs/mel_frontend.json`](../configs/mel_frontend.json).

---

## 1. Audited Avatar Renderers

ParaMe ships **two** frontend 3D avatar backends sharing the `FaceRenderer` interface ([`frontend/lib/twin/renderer.ts`](../../frontend/lib/twin/renderer.ts)):

| Role | Package / Engine | Adapter File | Notes |
| --- | --- | --- | --- |
| Primary (Gaussian Splat) | `gaussian-splat-renderer-for-lam@0.0.9-alpha.2` (`aigc3d/LAM_WebRender`, MIT) | [`frontend/lib/twin/splat-renderer.ts`](../../frontend/lib/twin/splat-renderer.ts) | Reads `getExpressionData(): Record<string, number>` using canonical alphabetical ARKit-52 keys in `[0, 1]`. Does **not** expose direct head-quaternion or eye-bone setters (`viewer.boneRoot` is `hip`), so gaze drives `eyeLook*` ARKit channels. `sharedMemoryForWorkers` is `false` (no COOP/COEP required). |
| Fallback / GLB Mesh | `three@0.171.0` (`GLTFLoader` + `DRACOLoader`) | [`frontend/lib/twin/mesh-renderer.ts`](../../frontend/lib/twin/mesh-renderer.ts) | Supports Avaturn, Ready Player Me, Mixamo, and VRoid GLBs via `TALKING_HEAD_ARKIT_ALIASES` and `TALKING_HEAD_MORPH_CURVES` soft limits. Applies `head` quaternion split (`25%` neck / `75%` head via slerp) and `eyeL`/`eyeR` Euler `YXZ` deltas. |

> **Audit Correction vs. Brief Example:** ParaMe does **not** use `@myned-ai/gsplat-flame-avatar-renderer` or `FlameAnimator`. Its animation engine is the Rust/WASM crate `twin-core` ([`twin-core/src/animator/mod.rs`](../../twin-core/src/animator/mod.rs), [`twin-core/src/timeline.rs`](../../twin-core/src/timeline.rs)), loaded lazily via [`frontend/lib/twin/wasm-loader.ts`](../../frontend/lib/twin/wasm-loader.ts).

---

## 2. Animation Interface & Coordinate Conventions

### 2.1 `FaceFrame` (Renderer Input)

```ts
export interface FaceFrame {
  blendshapes: Float32Array; // length 52, canonical alphabetical Apple ARKit-52, [0, 1]
  head: Float32Array;        // length 4, unit quaternion [x, y, z, w]
  eyeL: Float32Array;        // length 2, [yaw, pitch] radians
  eyeR: Float32Array;        // length 2, [yaw, pitch] radians
}
```

### 2.2 `twin-core::Animator::tick(now_ms, out_60)` (Legacy / Fallback Path)

Writes 60 floats:
- `[0..52]` — Canonical alphabetical ARKit-52 blendshapes in `[0, 1]`
- `[52..56]` — Normalized head quaternion `(x, y, z, w)`
- `[56..58]` — `eyeL (yaw, pitch)` in radians
- `[58..60]` — `eyeR (yaw, pitch)` in radians

Hooks exposed on `AnimatorHandle` in [`frontend/components/twin/TwinStage.tsx`](../../frontend/components/twin/TwinStage.tsx):
- `set_mode(0=idle, 1=listening, 2=thinking, 3=speaking, 4=singing)`
- `set_mood(mood, intensity)` (`neutral|happy|thoughtful|enthusiastic|sad|surprised|warm`)
- `set_gaze_target(x, y)` (NDC `[-1, 1]`)
- `set_glance_override_deg(deg)` (degrees, clamped `[-35, 35]`)
- `set_reduced_motion(enabled)`
- `push_visemes(t_ms, weights_15)` (Oculus-15)
- `push_arkit_override(t_ms, weights_52, blend)` (neural ARKit-52 blend over procedural layer; stochastic blinks remain active on top)
- `push_prosody(t_ms, energy)`
- `push_visitor_audio_features(rms, pitch_slope)`

### 2.3 Euler Order, Units & Sign Conventions

Verified directly in [`twin-core/src/animator/springs.rs`](../../twin-core/src/animator/springs.rs) (`euler_to_quat`), [`twin-core/src/animator/arkit.rs`](../../twin-core/src/animator/arkit.rs) (`accumulate_eye_look`), and [`frontend/lib/twin/mesh-renderer.ts`](../../frontend/lib/twin/mesh-renderer.ts):

- **Coordinate system:** Right-handed Y-up (`+X` viewer-right / avatar-left, `+Y` up, `+Z` toward camera).
- **Euler rotation order:** Intrinsic **`YXZ`** (`q = q_yaw(Y) * q_pitch(X) * q_roll(Z)`), matching Three.js `Euler(pitch, yaw, roll, 'YXZ')`.
- **Head/neck pose units in ONNX (`neck_pose`):** **radians**, ordered `[yaw, pitch, roll]`:
  - `+yaw`: turns face toward viewer-right (rotation about `+Y`).
  - `+pitch`: tilts crown forward / chin down (right-hand rule around `+X`). Note: in `twin-core`'s `step_head`, listening nods subtract `pitch` while Thinking adds `pitch`; our `rig-adapter.ts` uses standard right-handed `+X` convention consistently between MediaPipe extraction (`ml/data_factory/mediapipe_teacher.py`) and `THREE.Euler(pitch, yaw, roll, 'YXZ')`. We clamp safely to `yaw ∈ [-0.55, 0.55]`, `pitch ∈ [-0.45, 0.45]`, `roll ∈ [-0.35, 0.35]` rad.
  - `+roll`: tilts top of head toward viewer-left / avatar's right shoulder (rotation about `+Z`).
  - Bone split on GLB rigs: `neck` receives `25%` (`NECK_QUAT_SHARE = 0.25`) slerp of `head` delta quaternion; `head` receives `75%` (or `100%` if no neck bone is present).
- **Gaze offset units in ONNX (`gaze_offset`):** **degrees**, ordered `[yawDeg, pitchDeg]`:
  - `+yawDeg`: looks viewer-right (`eyeLookInLeft`, `eyeLookOutRight`).
  - `+pitchDeg`: looks up (`eyeLookUpLeft`, `eyeLookUpRight`).
  - Converted to radians in `rig-adapter.ts`, clamped to `yaw ∈ [-0.45, 0.45]` rad (`±25.8°`), `pitch ∈ [-0.35, 0.35]` rad (`±20.1°`) matching `MeshFaceRenderer`.
  - Also projected onto `eyeLook*` ARKit channels so `SplatFaceRenderer` reflects gaze even without direct bone setters.
- **Blink micro-timing (`blink_micro`):** `[eyeBlinkLeft, eyeBlinkRight]` in `[0, 1]`, fused cleanly with the predicted ARKit blink slots via `max(arkit_blink, blink_micro)` so micro-blinks remain crisp and symmetric/asymmetric as predicted.

---

## 3. Audited Audio Pipelines

### 3.1 TTS / Song / Remote WebRTC Playback (`VoiceBus`)

File: [`frontend/lib/twin/voice-bus.ts`](../../frontend/lib/twin/voice-bus.ts)

- Single `AudioContext` created lazily on user gesture (`unlock()`).
- **TTS sentences & songs:** Routed through a 40 ms `DelayNode` (`SPEAKER_DELAY_SECONDS = 0.04`) so visual lips lead heard audio, then to `AnalyserNode` (`fftSize = 256`), `destination`, and `MediaStreamAudioDestinationNode` (for `ClipRecorder`).
- **LiveKit WebRTC remote voice:** Played through a native `<audio autoplay playsinline>` element so Chromium uses hardware NetEQ jitter buffering and packet-loss concealment (avoids `crbug.com/933677`). A parallel non-destination `MediaStreamAudioSourceNode` taps the remote stream into `AnalyserNode` and optional `@met4citizen/headaudio` worklet.
- **Dyadic Brain Tap (`m = 0` Speaking):** Taps the same non-destination playback stream (`envGain` pre-delay for TTS, `mediaSource` for WebRTC) into the `dyadic-mel-worklet` `AudioWorkletProcessor`.

### 3.2 Local Visitor Microphone Capture

File: [`frontend/components/PublicTwinClient.tsx`](../../frontend/components/PublicTwinClient.tsx) & [`frontend/lib/audio/room-calibration.ts`](../../frontend/lib/audio/room-calibration.ts)

- LiveKit publishes local mic via `room.localParticipant.setMicrophoneEnabled(true, buildMicConstraints({ cloudBvcActive: true }))`.
  - `echoCancellation: true`
  - `noiseSuppression: !cloudBvcActive` (avoids double denoising)
  - `autoGainControl: !isMobile`
- Existing worklet pattern: [`frontend/public/worklets/pcm-capture-worklet.js`](../../frontend/public/worklets/pcm-capture-worklet.js) (transfers Float32 PCM buffers off the audio thread).
- **Dyadic Brain Tap (`m = 1` Listening):** Attaches a non-destination `MediaStreamAudioSourceNode` from the mic `MediaStreamTrack` into the listener `dyadic-mel-worklet` processor (and feeds the optional Tiny User-Emotion + EoT/Backchannel model).

### 3.3 Backend Acoustic Shield

File: [`agent/acoustic_shield.py`](../../agent/acoustic_shield.py)

- Modes: `auto`, `noisy_room`, `push_to_talk`
- Echo cooldown: `0.40 s`, speaker lock, LiveKit TurnDetector v1 / Deepgram Flux/Nova-3.

### 3.4 Browser Threading & COOP/COEP Note

[`frontend/next.config.mjs`](../../frontend/next.config.mjs) intentionally does **not** set `Cross-Origin-Opener-Policy` / `Cross-Origin-Embedder-Policy` headers (so external assets and `gaussian-splat-renderer-for-lam` work without `SharedArrayBuffer`). Therefore, `onnxruntime-web` inside `dyadic.worker.ts` MUST:
1. Prefer `'webgpu'` execution provider when `navigator.gpu` adapter acquisition succeeds.
2. Fall back automatically to `'wasm'` with `ort.env.wasm.numThreads = globalThis.crossOriginIsolated ? 2 : 1` and `simd = true`.

---

## 4. Exact 52 ARKit Blendshapes Order

Identical across [`twin-core/src/timeline.rs`](../../twin-core/src/timeline.rs), [`frontend/lib/twin/wasm-loader.ts`](../../frontend/lib/twin/wasm-loader.ts), and [`ml/configs/rig_schema.json`](../configs/rig_schema.json). Every weight is clamped to `[0.0, 1.0]`:

| Idx | Name | Idx | Name | Idx | Name | Idx | Name |
| --: | --- | --: | --- | --: | --- | --: | --- |
| 0 | `browDownLeft` | 13 | `eyeLookInRight` | 26 | `mouthClose` | 39 | `mouthRollLower` |
| 1 | `browDownRight` | 14 | `eyeLookOutLeft` | 27 | `mouthDimpleLeft` | 40 | `mouthRollUpper` |
| 2 | `browInnerUp` | 15 | `eyeLookOutRight` | 28 | `mouthDimpleRight` | 41 | `mouthShrugLower` |
| 3 | `browOuterUpLeft` | 16 | `eyeLookUpLeft` | 29 | `mouthFrownLeft` | 42 | `mouthShrugUpper` |
| 4 | `browOuterUpRight` | 17 | `eyeLookUpRight` | 30 | `mouthFrownRight` | 43 | `mouthSmileLeft` |
| 5 | `cheekPuff` | 18 | `eyeSquintLeft` | 31 | `mouthFunnel` | 44 | `mouthSmileRight` |
| 6 | `cheekSquintLeft` | 19 | `eyeSquintRight` | 32 | `mouthLeft` | 45 | `mouthStretchLeft` |
| 7 | `cheekSquintRight` | 20 | `eyeWideLeft` | 33 | `mouthLowerDownLeft` | 46 | `mouthStretchRight` |
| 8 | `eyeBlinkLeft` | 21 | `eyeWideRight` | 34 | `mouthLowerDownRight` | 47 | `mouthUpperUpLeft` |
| 9 | `eyeBlinkRight` | 22 | `jawForward` | 35 | `mouthPressLeft` | 48 | `mouthUpperUpRight` |
| 10 | `eyeLookDownLeft` | 23 | `jawLeft` | 36 | `mouthPressRight` | 49 | `noseSneerLeft` |
| 11 | `eyeLookDownRight` | 24 | `jawOpen` | 37 | `mouthPucker` | 50 | `noseSneerRight` |
| 12 | `eyeLookInLeft` | 25 | `jawRight` | 38 | `mouthRight` | 51 | `tongueOut` |

---

## 5. 59-Dim Output Head Layout & Stateful ONNX Contract

### 5.1 Heads (59 dims total)

| Head | Output Tensor | Dims | Units / Range |
| --- | --- | --: | --- |
| `arkit_blendshapes` | `blendshapes` | 52 | `[0, 1]` (sigmoid) |
| `neck_pose_yxz` | `neck_pose` | 3 | `[yaw, pitch, roll]` radians, intrinsic YXZ deltas |
| `gaze_offset` | `gaze_offset` | 2 | `[yawDeg, pitchDeg]` degrees |
| `blink_micro` | `blink_micro` | 2 | `[eyeBlinkLeft, eyeBlinkRight]` in `[0, 1]` (sigmoid) |

### 5.2 Emotion Vector Order (6-D)

| Idx | Label | Description |
| --: | --- | --- |
| 0 | `neutral` | Calm baseline |
| 1 | `happy` | Warm smile / joyful |
| 2 | `sad` | Empathetic low valence |
| 3 | `angry` | Tense brows / firm jaw |
| 4 | `surprised` | Raised brows / wide eyes |
| 5 | `empathetic` | Curious / attentive listening / warm micro-expression |

### 5.3 Stateful ONNX I/O Tensors (`opset >= 17`, `float32`)

**Inputs:**
- `mel_chunk`: `[1, T, 80]` — causal 80-bin log-Mel frames at exact 60.000 FPS (rational hop cycle `[267, 267, 266]` at 16 kHz = 800 samples per 3 frames = 50 ms)
- `emotion`: `[1, 6]` — normalized 6-D emotion conditioning vector
- `mode`: `[1, 1]` — `0.0` = Speaking ($m = 0$), `1.0` = Listening ($m = 1$)
- `hidden_in`: `[L, 1, H]` — explicit recurrent + causal-conv ring cache state (`L = num_gru_layers + num_conv_state_slots`, `H = hidden_dim`; initialized to zeros on stream start). Packing the exact causal conv cache into rows `[num_gru_layers:L, 1, H]` keeps the public tensor signature exact while guaranteeing **streaming vs. batch numerical equivalence (< 1e-4)**.

**Outputs:**
- `blendshapes`: `[1, T, 52]`
- `neck_pose`: `[1, T, 3]`
- `gaze_offset`: `[1, T, 2]`
- `blink_micro`: `[1, T, 2]`
- `hidden_out`: `[L, 1, H]`

### 5.4 Companion Model ONNX I/O Tensors (`TinyUserEmotionEoT`, `< 3 MB`)

**Inputs:**
- `mel_chunk`: `[1, T, 80]`
- `hidden_in`: `[L_c, 1, H_c]`

**Outputs:**
- `emotion_probs`: `[1, T, 6]` (softmax over standardized 6-D emotions)
- `vad_prob`: `[1, T, 1]` (sigmoid voice activity probability)
- `eot_prob`: `[1, T, 1]` (sigmoid end-of-turn probability)
- `backchannel_prob`: `[1, T, 1]` (sigmoid listener backchannel cue probability)
- `hidden_out`: `[L_c, 1, H_c]`

---

## 6. Path Mapping Note

The brief references `src/lib/dyadic-brain/`, while ParaMe's Next.js app lives in `frontend/`. All frontend integration files follow repository conventions:
- `frontend/public/worklets/dyadic-mel-worklet.js`
- `frontend/lib/dyadic-brain/` (`config.ts`, `mel-frontend.ts`, `rig-adapter.ts`, `dyadic.worker.ts`, `controller.ts`)
- `frontend/components/twin/DyadicDebugHud.tsx`
- `frontend/__tests__/dyadic-*.test.{ts,tsx}`
- Feature flag: `NEXT_PUBLIC_DYADIC_BRAIN=true`
