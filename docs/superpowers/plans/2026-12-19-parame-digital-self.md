# ParaMe 2.0 ("Digital You") — Complete Engineering Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use `subagent-driven-development` (recommended) or `executing-plans` to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Rebuild ParaMe into a photoreal, low-latency, interactive digital twin of Harshal (`/u/harshal`, multi-user preserved) that looks like Harshal (3D Gaussian-splat head with automatic mesh fallback), speaks in Harshal's cloned voice, remembers life events via hybrid RAG, sings original songs in Harshal's voice with karaoke lyrics, and runs at **$0/month** with the backend hosted on the existing **1 OCPU / 1 GB RAM Oracle AMD micro VM**.

**Architecture:** Rather than reinventing solved ML, lip-sync, audio-conversion, or WebGL splat engines, ParaMe **directly integrates verified open-source GitHub repositories** (`aigc3d/LAM`, `aigc3d/LAM_WebRender`, `aigc3d/LAM_Audio2Expression`, `@met4citizen/headaudio`, `met4citizen/TalkingHead`, `@playcanvas/splat-transform`, `fishaudio/fish-speech`, `OHF-Voice/piper1-gpl`, `IAHispano/Applio`, `Plachtaa/seed-vc`, `ACE-Music/ACE-Step-1.5`, `facebookresearch/demucs`, `SYSTRAN/faster-whisper`, `speechbrain/speechbrain`, `@mediapipe/tasks-vision`, `livekit/agents`) with thin glue code. Real-time 3D rendering runs in the **visitor's browser** (`gaussian-splat-renderer-for-lam` + Three.js mesh fallback), live lip-sync runs inside `@met4citizen/headaudio`'s AudioWorklet, and a lean single-threaded **Rust → WASM core (`twin-core`)** owns deterministic 60 Hz ARKit-52 animation blending, springs, blinks, saccades, gaze, and exact neural/phoneme expression playback (`expressions.json` from `LAM_Audio2Expression` or Piper alignments). The **1 GB Oracle AMD micro VM** runs only lightweight I/O services (Caddy + single-worker FastAPI + outbound LiveKit Agents worker with zero local ML models; steady-state **~465 MB used / ~490 MB free**). Postgres moves to **Neon** (`pgvector` `halfvec(768)` + FTS), WebRTC + turn-detection move to **LiveKit Cloud Build ($0)**, media/models live in **Cloudflare R2** ($0 egress), the frontend runs on **Cloudflare Workers** (OpenNext), and GPU/ML workloads run **scale-to-zero on Modal** ($30/mo free Starter credits). Optional paid cloud APIs (**Fish Audio S2**, **Google Lyria 4**) ship behind disabled-by-default adapters.

**Tech Stack:** Rust (`wasm32-unknown-unknown`, `wasm-bindgen`, `serde_json` — ≤ 120 KB gz) · Next.js 15 / React 19 / TypeScript / Tailwind CSS 3 / `@opennextjs/cloudflare` · `gaussian-splat-renderer-for-lam` (`aigc3d/LAM_WebRender`) + `@met4citizen/headaudio` + Three.js 0.171 (`met4citizen/TalkingHead` viseme curves) + `@mediapipe/tasks-vision` · FastAPI / SQLAlchemy async / `asyncpg` / `google-genai` / `groq` · `livekit-agents` 1.x + LiveKit Cloud Build + `silero` VAD · Neon Postgres + `pgvector` · Cloudflare R2 · Modal (L4 + CPU scale-to-zero): `aigc3d/LAM`, `aigc3d/LAM_Audio2Expression`, `fishaudio/fish-speech` (`OpenAudio S1-mini`), `OHF-Voice/piper1-gpl`, `ACE-Music/ACE-Step-1.5`, `facebookresearch/demucs`, `IAHispano/Applio` (RVC v2 CLI), `Plachtaa/seed-vc` (pinned), `SYSTRAN/faster-whisper`, `speechbrain`.

**Spec:** This document serves as both the locked architectural specification and the dependency-ordered task plan (superseding the earlier phase-based draft).

---

## Urgent Pre-Flight Security Action (Do Before Task 1)

> [!CAUTION]
> **Rotate the exposed Clerk secret key now.** `CLERK_SECRET_KEY` is committed in plaintext inside [wrangler.jsonc:17](file:///run/media/harshal/Windows/work/fun/pavtar/frontend/wrangler.jsonc#L17) and exists in git history. Revoke it in the Clerk Dashboard immediately, generate a replacement, and store the new key exclusively via `wrangler secret put CLERK_SECRET_KEY`. Also rotate any `LIVEKIT_API_SECRET` / DB password previously reused outside local dev.

---

## Explicit Narrowings vs Original Request

| Request item | Decision & reason |
|---|---|
| **AWS / backend rendering** | **No server-side 3D video rendering.** Lambda has no GPUs; streaming photoreal video (MuseTalk/LivePortrait) burns GPU-minutes per visitor-minute (impossible at $0) and adds 150–300 ms video encode/decode latency. Rendering stays **100% in the browser** ($0/visitor, 1-frame reaction); serverless GPUs (Modal) run only face builds, voice training, singing synthesis, and TTS inference. |
| **Main app in Rust/C/C++ WASM** | **Lean 60 Hz animation & expression-timeline core in Rust→WASM (`twin-core`), UI shell in Next.js/React, OSS packages for DSP/WebGL.** Rewriting DOM/routing/Clerk/OAuth/forms in Rust breaks integrations (`@clerk/nextjs`, `livekit-client`, OpenNext). Direct OSS (`@met4citizen/headaudio` + `gaussian-splat-renderer-for-lam`) eliminates reinventing viseme MLP training and WebGL splatting on Day 1, while Rust `twin-core` handles deterministic allocation-free 60 Hz ARKit-52 blending, springs, blinks, saccades, gaze, and neural/phoneme curve resampling (plus optional SIMD splat deformation/sorting in Task 27). |
| **Fish Audio S2 & Google Lyria APIs** | **Implemented as pluggable adapters, switched off by default (`VOICE_T1_PROVIDER=modal_s1mini`, `MUSIC_PROVIDER=modal_acestep`).** Default $0 path uses open weights on Modal credits (`OpenAudio S1-mini` + fine-tuned `Piper`; `ACE-Step` + `Demucs` + `RVC v2`/`Seed-VC`). Fish Audio S2 (including its `s2.1-pro-free` prototyping API tier if a key is supplied) and Google Lyria 4 ($0.10/req on paid Gemini API) flip on with one env var each. |
| **1 GB AMD micro VM constraint** | **Zero databases, zero SFUs, and zero local ML inference models on the VM.** Because the user does not have an Ampere A1 (4 OCPU / 24 GB), Postgres moves to Neon, LiveKit SFU + `TurnDetector` move to LiveKit Cloud Build ($0), and Piper CPU TTS moves to a scale-to-zero Modal CPU function. |

---

## Global Constraints

Every task implicitly satisfies these invariants:

- **1 GB VM ceiling:** Total steady-state RAM across OS + all Docker containers on the Oracle AMD micro VM must stay **≤ 550 MB** (leaving ≥ 400 MB headroom on 956 MB usable RAM, zero active swap during calls). No PyTorch, ONNX Runtime turn-detector (`MultilingualModel` takes ~500 MB alone), Piper ONNX, Postgres, or default LiveKit SFU on the VM.
- **No COOP/COEP headers:** `twin-core.wasm` must compile single-threaded (no `std::thread`, no `SharedArrayBuffer`, no `+atomics`) so Clerk popups, Avaturn iframes, and cross-origin R2 assets work without `Cross-Origin-Embedder-Policy: require-corp`.
- **Single audio-to-face path:** Every sound the twin produces (WebRTC call, streamed chat TTS, song vocal stem, human takeover audio) routes through `VoiceBus` → `@met4citizen/headaudio` AudioWorklet (live acoustic visemes) + `twin-core::Animator` (overridden by exact `LAM_Audio2Expression` `expressions.json` for songs or Piper phoneme timelines for T2 speech) so lip-sync never drifts from heard audio.
- **No mid-call timbre switching:** Voice tier (`t1` / `t2` / `t3` / `fish_api`) is resolved **once per session** at call start (or per message turn in text chat) and held for that session/turn.
- **Anti-AI-slop visual rule (CALIPER design system):** Zero blue, zero indigo, zero violet, zero purple, zero cyan accents/gradients/shadows/glows anywhere in CSS, Tailwind config, SVGs, emails, or `widget.js`. No dark-glass neon orbs, no pulsing radar rings, no fabricated testimonials or unverified latency claims.
- **Auth & secrets:** Zero secrets in `wrangler.jsonc` `vars`, `next.config.mjs`, `livekit.yaml`, or git history. Every creator-mutating backend route (`/api/personas/{handle}` PUT, `/api/avatars/*`, `/api/voice/*`, `/api/memories/*`, `/api/takeover/*`, `/api/jobs/{id}` admin actions) requires a valid Clerk JWT whose `sub` matches `personas.clerk_user_id` (or first-time onboarding claim). Internal VM↔Modal webhooks verify HMAC-SHA256 (`X-ParaMe-Signature`) using `hmac.compare_digest`.
- **Consent & safety:** Multi-user voice/face creation requires a recorded spoken consent phrase that passes speaker-similarity verification against the uploaded speech samples before training starts. Song lyrics forbid imitating real named artists or reproducing copyrighted lyrics. Public twin UI always visibly discloses it is an AI digital twin.
- **Licensing honesty & GPL isolation:** `fishaudio/fish-speech` weights use the **Fish Audio Community / Research License** (verify commercial terms; acceptable for Harshal's personal twin, swap to `VOICE_T1_PROVIDER=fish_api` before charging multi-user subscribers). `OHF-Voice/piper1-gpl` (**GPL-3.0-or-later**) and `Plachtaa/seed-vc` (**GPL-3.0**, archived late 2025 — pin commit SHA) run strictly as **isolated standalone Modal HTTP/worker services**, never linked into or bundled with the MIT/proprietary frontend; document repo URLs + commit SHAs in `gpu/THIRD_PARTY.md`. Primary singing converter uses permissive **MIT** `IAHispano/Applio`.
- **Performance budgets (enforced in CI / harnesses):**
  - LCP on `/u/[handle]` (4G, mid phone): **≤ 2.0 s** (poster WebP is LCP; 3D streams asynchronously)
  - Initial JS on `/u/[handle]` (excl. lazy 3D & WASM): **≤ 180 KB gz**
  - `twin-core_bg.wasm`: **≤ 120 KB gz** (expands to ≤ 300 KB gz only if gated Task 27 SIMD splat engine runs)
  - LAM splat head asset (`.zip` / optimized splat): **≤ 6 MB** immutable-cached (`Cache-Control: public, max-age=31536000, immutable`)
  - Rendering frame rate: **≥ 45 fps desktop / ≥ 30 fps mid Android** (adaptive DPR + automatic fallback below 24 fps for 3 s)
  - Measured voice end-of-speech → first audio: **≤ 1.2 s p50 / ≤ 2.0 s p95** (T1 warm or T2 warm on Modal CPU; honest copy displays measured numbers from `tools/latency_bench.py`, never hardcoded `"sub-450ms"`)
- **Database safety:** Behind Neon PgBouncer pooled URL, SQLAlchemy asyncpg must set `connect_args={"statement_cache_size": 0}` and `pool_size=5, max_overflow=3`. Use `halfvec(768)` if `pgvector >= 0.7.0`, else `vector(768)`. All JSONB params explicitly cast via `CAST(:param AS jsonb)` with `json.dumps(...)`.
- **Repo hygiene:** Zero build outputs (`.open-next/`, `.wrangler/`, `*.tsbuildinfo`, `.env.example.save`) tracked in git.

---

## Direct Open-Source Integration Manifest (Zero Reinvented Wheels)

Every row below is directly installed, cloned at a pinned commit SHA, or invoked via CLI/HTTP — never reimplemented from scratch:

| Component | GitHub Repo / Package | License | Integration Method | Custom Glue Kept |
|---|---|---|---|---|
| **3D Gaussian head builder** | `aigc3d/LAM` | Apache-2.0 | Modal L4 image git clone (pinned SHA) | Upload/crop + HMAC webhook (`gpu/build_face.py`) |
| **WebGL LAM splat renderer** | `aigc3d/LAM_WebRender` (`npm i gaussian-splat-renderer-for-lam`) *(alt: `@myned-ai/gsplat-flame-avatar-renderer`)* | MIT | Lazy `import()` inside `splat-renderer.ts` | `FaceRenderer` adapter (~120 LOC) |
| **Splat inspection & pruning** | `playcanvas/splat-transform` (`@playcanvas/splat-transform`) | MIT | CLI invoked inside Modal `build_face` only if raw zip > 6 MB | Single subprocess call |
| **Neural audio → ARKit-52** | `aigc3d/LAM_Audio2Expression` (Wav2Vec2 → 52 ARKit JSON) | Apache-2.0 | Modal L4 step inside `sing.py` (and optional TTS preview) | Emits `expressions.json` for exact singing faces |
| **Live browser audio lip-sync** | `met4citizen/HeadAudio` (`npm i @met4citizen/headaudio`) | MIT | AudioWorklet loaded by `VoiceBus` for real-time WebRTC & chat audio | 40 ms delay wrapper + frame forwarder |
| **ARKit/Oculus viseme curves & mesh avatar reference** | `met4citizen/TalkingHead` (`@met4citizen/talkinghead`) | MIT | Reference/direct import of Oculus→ARKit morph map for `mesh-renderer.ts` | Thin Three.js `FaceRenderer` wrapper |
| **Face QA landmarking** | `@mediapipe/tasks-vision` (Face Landmarker) | Apache-2.0 | Lazy npm import in `/dashboard/face` | Threshold checks (`yaw/pitch/roll < 10°`, sharpness) |
| **HD zero-shot voice clone (T1)** | `fishaudio/fish-speech` (`OpenAudio S1-mini`, 0.5B) | Fish Audio Community / Research | Modal L4 cloned at pinned SHA, cached on Volume | FastAPI `/synth` + `/warm` wrapper |
| **Fine-tuned CPU voice clone (T2)** | `OHF-Voice/piper1-gpl` *(replaces archived MIT `rhasspy/piper`)* | GPL-3.0-or-later | **Isolated** Modal CPU container & training job | HTTP wrapper returning audio + phoneme timings |
| **RVC v2 training & singing conversion** | `IAHispano/Applio` (headless CLI `train` + `infer`) | MIT | Modal L4 image invoking Applio CLI directly | Orchestration + R2 upload (~80 LOC) |
| **Zero-shot singing conversion fallback** | `Plachtaa/seed-vc` *(archived late 2025 — pin SHA)* | GPL-3.0 | **Isolated** subprocess inside Modal `sing` worker | Fallback when user has no trained RVC model |
| **Text-to-song generation** | `ACE-Music/ACE-Step-1.5` | MIT | Modal L4 cloned at pinned SHA | Prompt/lyrics wrapper + progress webhook |
| **Vocal stem separation** | `facebookresearch/demucs` (`htdemucs`) | MIT | `demucs --two-stems=vocals` CLI in Modal `sing` | None (1 CLI call) |
| **Word-level lyric alignment** | `SYSTRAN/faster-whisper` (`small`) | MIT | Pip package in Modal `sing` | Merge word timestamps onto original lyrics |
| **Consent speaker verification** | `speechbrain/speechbrain` (`ECAPA-TDNN`) | Apache-2.0 | Pip package in Modal `train_voice` | Cosine ≥ 0.65 gate |
| **Voice agent & UI protocol patterns** | `livekit/agents` (1.x) · ref: `livekit-examples/agent-starter-react`, `HumanAIGC-Engineering/OpenAvatarChat` | Apache-2.0 / MIT | Pip/npm deps + copy proven data-channel/transcript patterns | `TwinBrainLLM`, `TwinTTS`, persona tools |

*Note on custom repos:* Record exact pinned commit SHAs / versions in `gpu/THIRD_PARTY.md` and `frontend/package-lock.json` during Tasks 11–14 and 18–19 so upstream churn can never silently break builds.

---

## Verified Codebase Defect Inventory

Every defect below was verified directly in this repository:

| ID | Verified Defect | File & Line | Resolved By |
|---|---|---|---|
| **F1** | Voice agent synthesizes Edge-TTS audio into `audio_data` and **never publishes an audio track** — calls are completely silent. | [agent/main.py:209-215](file:///run/media/harshal/Windows/work/fun/pavtar/agent/main.py#L209-L215) | Task 17 |
| **F2** | `log_conversation()` POSTs to `/api/twin/chat`, triggering an extra full Gemini LLM call per log line and storing user utterances as `sender_type='persona'`. | [agent/main.py:107-118](file:///run/media/harshal/Windows/work/fun/pavtar/agent/main.py#L107-L118), [chat.py:85-96](file:///run/media/harshal/Windows/work/fun/pavtar/backend/routers/chat.py#L85-L96) | Task 8 |
| **F3** | `vad.is_speech()` is not a Silero / `livekit-agents` API; `requirements.txt` pins obsolete `livekit-agents>=0.8.0`. | [agent/main.py:163](file:///run/media/harshal/Windows/work/fun/pavtar/agent/main.py#L163), [agent/requirements.txt](file:///run/media/harshal/Windows/work/fun/pavtar/agent/requirements.txt) | Task 17 |
| **F4** | `AvatarStage` `useEffect` depends on `[avatarUrl, isCalling, currentMood]`, destroying WebGL and re-downloading the GLB on every mood toggle. | [AvatarStage.jsx:205](file:///run/media/harshal/Windows/work/fun/pavtar/frontend/components/AvatarStage.jsx#L205) | Task 19 |
| **F5** | Lip-sync uses `sin(t*12)` when `isCalling` is true instead of audio analysis. | [AvatarStage.jsx:154](file:///run/media/harshal/Windows/work/fun/pavtar/frontend/components/AvatarStage.jsx#L154) | Task 5, 18 |
| **F6** | Text chat is blocking (no streaming), replies are silent, and `startVoiceCall()` only `console.log`s the LiveKit token without connecting. | [PublicTwinClient.tsx:86-150](file:///run/media/harshal/Windows/work/fun/pavtar/frontend/components/PublicTwinClient.tsx#L86-L150) | Task 18, 21 |
| **F7** | `CLERK_SECRET_KEY` committed in plaintext; hardcoded VM IP `140.245.199.17` and duplicate `/api/*` proxy in both `next.config.mjs` and `middleware.js`. | [wrangler.jsonc:17](file:///run/media/harshal/Windows/work/fun/pavtar/frontend/wrangler.jsonc#L17), [next.config.mjs:19](file:///run/media/harshal/Windows/work/fun/pavtar/frontend/next.config.mjs#L19), [middleware.js:23](file:///run/media/harshal/Windows/work/fun/pavtar/frontend/middleware.js#L23) | Task 1 |
| **F8** | 78 build artifacts (`.open-next/`, `.wrangler/`, `tsconfig.tsbuildinfo`, `.env.example.save`) committed in git. | repo root | Task 1 |
| **F9** | Landing page ships fabricated testimonials and unverified claims (`"sub-450ms"`, `"15-second clone"`). Seed data also repeats `"sub-450ms"` and inserts `NULL` embeddings (RAG returns 0 rows). | [page.jsx:24-49](file:///run/media/harshal/Windows/work/fun/pavtar/frontend/app/page.jsx#L24-L49), [seed.sql](file:///run/media/harshal/Windows/work/fun/pavtar/backend/db/seed.sql) | Task 3, 22 |
| **F10** | Self-hosted Postgres + LiveKit SFU + FastAPI + Agent compete inside **1 GB RAM** (`docker-compose.yml`). | [docker-compose.yml](file:///run/media/harshal/Windows/work/fun/pavtar/docker-compose.yml) | Task 2, 17 |
| **F11** | Deprecated `google-generativeai` SDK and sunset `text-embedding-004` used across backend & agent. | [requirements.txt](file:///run/media/harshal/Windows/work/fun/pavtar/backend/requirements.txt), [rag_engine.py](file:///run/media/harshal/Windows/work/fun/pavtar/backend/services/rag_engine.py) | Task 7 |
| **F12** | `PUT /api/personas/{handle}` has **zero authentication**, raw dict→JSONB params break asyncpg without `CAST(:k AS jsonb)`, and `omnichannel.py` passes literal `"default"` into `WHERE id = :id` (UUID cast crash). | [personas.py:72-129](file:///run/media/harshal/Windows/work/fun/pavtar/backend/routers/personas.py#L72-L129), [omnichannel.py:42-50](file:///run/media/harshal/Windows/work/fun/pavtar/backend/routers/omnichannel.py#L42-L50) | Task 4, 24 |
| **F13** | Telegram webhook calls `/getFile` twice, has hardcoded `"harshal"`, and lacks `X-Telegram-Bot-Api-Secret-Token` check; WhatsApp/Discord lack signature checks. | [omnichannel.py:130-243](file:///run/media/harshal/Windows/work/fun/pavtar/backend/routers/omnichannel.py#L130-L243) | Task 24 |
| **F14** | `VoiceRecorder.jsx` labels MediaRecorder output (WebM/Opus in Chromium) as `audio/wav`. | [VoiceRecorder.jsx:29](file:///run/media/harshal/Windows/work/fun/pavtar/frontend/components/VoiceRecorder.jsx#L29) | Task 23 |
| **F15** | `livekit_token.py` ships hardcoded `"devkey"` / `"secret98765432101234567890abcdef"` fallback and `config/livekit.yaml` commits static dev keys. | [livekit_token.py:12-13](file:///run/media/harshal/Windows/work/fun/pavtar/backend/routers/livekit_token.py#L12-L13), [livekit.yaml](file:///run/media/harshal/Windows/work/fun/pavtar/config/livekit.yaml) | Task 1, 17 |
| **F16** | `TakeoverPage` never connects `livekit-client` or sends messages — it only pushes to local React state. | [takeover/[sessionId]/page.tsx](file:///run/media/harshal/Windows/work/fun/pavtar/frontend/app/dashboard/takeover/[sessionId]/page.tsx) | Task 24 |

---

## 1 GB AMD Micro VM Memory Budget & Topology

Because the Oracle Always-Free VM is **1 OCPU / 1 GB RAM (956 MB usable)**, nothing heavy executes on it:

```mermaid
flowchart LR
  subgraph Browser["Visitor Browser (zero server GPU cost)"]
    UI["Next.js 15 UI (CALIPER)"]
    WASM["twin-core.wasm (Rust, <=120KB)\nAnimator + Timeline Mixer"]
    AW["@met4citizen/headaudio\nAudioWorklet + 40ms Delay"]
    R["FaceRenderer\nLAM_WebRender / TalkingHead GLB"]
    AW --> WASM --> R
    UI <--> AW
  end

  subgraph CF["Cloudflare ($0)"]
    WK["Workers (OpenNext)\nedge-cached persona SSR"]
    R2P[("R2 parame-public\nassets.harshalsp.com")]
    R2S[("R2 parame-private\npresigned only")]
  end

  subgraph VM["Oracle 1 GB AMD Micro (~465 MB steady)"]
    CADDY["caddy:2-alpine (~25 MB)"]
    API["FastAPI 1 worker (~110 MB)"]
    AG["livekit-agents 1.x\nSilero VAD only (~160 MB)"]
  end

  subgraph CloudFree["Managed $0 Services"]
    LK["LiveKit Cloud Build\nSFU + TURN + TurnDetector\n(1,000 agent min/mo)"]
    NEON[("Neon Postgres\n1 GB + pgvector halfvec(768)")]
    LLM["Gemini 2.5 Flash (free)\n+ Groq Llama/Whisper (free)"]
  end

  subgraph Modal["Modal Serverless ($30/mo free credits)"]
    T1["speak_s1mini (L4)\nOpenAudio S1-mini"]
    T2["speak_piper (CPU 2vCPU/1GB)\nfine-tuned voice + phonemes"]
    BF["build_face (L4)\naigc3d/LAM + splat-transform"]
    TV["train_voice (L4)\nPiper + Applio + speechbrain"]
    SG["sing (L4)\nACE-Step-1.5 + Demucs\n+ Applio/Seed-VC + LAM-A2E"]
  end

  subgraph OptPaid["Optional Adapters (OFF by default)"]
    FISH["Fish Audio S2 API"]
    LYR["Google Lyria 4 API"]
  end

  UI <-->|WebRTC| LK <--> AG
  UI <-->|SSE stream| CADDY --> API
  UI -->|presigned PUT/GET| R2P & R2S
  WK --> API
  AG -->|HTTP stream| API
  API --> NEON & LLM & R2P & R2S
  API -.-> T1 & T2 & BF & TV & SG
  API -.->|opt| FISH & LYR
  BF & TV & SG --> R2P & R2S
```

### Steady-State RAM Allocation on Oracle 1 GB AMD Micro

| Component | Expected RSS | Container Limit (`mem_limit`) | Why it fits |
|---|---|---|---|
| Linux kernel + Docker daemon + SSH | ~170 MB | host | Ubuntu minimal, journald capped at 32 MB |
| `caddy:2-alpine` | ~25 MB | `64m` | Reverse proxy + auto-TLS only |
| `backend` (FastAPI, `--workers 1`, no PyTorch/scipy/numpy) | ~105 MB | `200m` | Pure async HTTP, Neon pooled, R2 presign, SSE relay |
| `agent` (`livekit-agents` 1.x, `silero` VAD, outbound WS) | ~165 MB | `280m` | **No** local turn detector, **no** local STT, **no** local TTS, **no** local LLM |
| **Total steady state** | **~465 MB** | **544 MB capped** | **~490 MB free buffer**, 1 GB emergency swap (`swappiness=10`) |

*What is explicitly NOT on this VM:* Postgres (~280 MB saved), self-hosted LiveKit SFU (~100 MB saved + eliminates Oracle NAT/UDP issues), `MultilingualModel` turn detector (~500 MB saved), Piper ONNX (~180 MB saved). *Emergency toggle:* `infra/docker-compose.selfhost-lk.yml` lets you spin up `livekit/livekit-server` (`mem_limit: 128m`) only if you exhaust LiveKit Cloud Build's 1,000 agent min/month.

---

## Visual Design Specification — **CALIPER** (Futuristic, Zero Blue / Violet)

Replaces the Kinpaku gold-on-black theme completely. Aesthetic anchor: **precision optical & acoustic hardware** (Leica M11 Monochrom × Braun ET66 × Teenage Engineering OP-1 Field × architectural concrete). Futuristic through **machine tolerance, tabular live telemetry, reticle framing, crisp detent motion, and photoreal 3D lighting** — never through neon cyan/blue/violet glow.

### Color Tokens (WCAG AA Verified)

| Token | Obsidian Matte (default dark) | Ceramic Lab (`[data-theme="ceramic"]`) | Usage | Contrast vs surface |
|---|---|---|---|---|
| `--bg-void` | `#0B0B0A` | `#EFEDE6` | App background (warm neutral carbon / drafting bone) | — |
| `--bg-chassis` | `#131311` | `#E6E3DA` | Cards, panels, studio chassis | — |
| `--bg-well` | `#1B1B18` | `#DCD8CD` | Recessed dock well, inputs, audio meter troughs | — |
| `--bg-raised` | `#24231F` | `#F6F4EE` | Popovers, keycap hover, selected tab | — |
| `--border-hairline` | `rgba(242,239,230,0.09)` | `rgba(22,22,20,0.11)` | 1px machined edges | — |
| `--border-strong` | `rgba(242,239,230,0.18)` | `rgba(22,22,20,0.22)` | Focused inputs, active module edge | — |
| `--ink-primary` | `#F2EFE6` | `#161614` | Headlines, captions, primary body | `17.13:1` / `15.47:1` |
| `--ink-secondary` | `#A3A096` | `#4A4842` | Subcopy, metadata, nav links | `7.53:1` / `7.8:1` |
| `--ink-muted` | `#8A877D` | `#5F5C55` | Engraved micro-labels, placeholders | `5.48:1` (void), `4.80:1` (well) |
| `--accent-signal` | `#FF4A1C` | `#B82B0B` | **Single signature accent:** Talk/Record LED, primary CTA, active waveform, cursor focus | `5.86:1` / `5.53:1` (text on dark) |
| `--accent-signal-ink` | `#0B0B0A` | `#F6F4EE` | Label inside solid Signal button | `5.86:1` |
| `--state-live` | `#78C864` | `#2E6F22` | WebRTC connected, mic healthy, budget OK | `9.61:1` |
| `--state-warn` | `#F0B429` | `#8C5E00` | GPU warming, budget ≥ 75%, slight clip | `10.56:1` |
| `--state-error` | `#FF5C5C` | `#B42318` | Mic denied, budget cap hit, build failed | `6.50:1` |
| `--accent-oxide` | `#C8A27A` | `#7A5634` | Singing/vinyl progress bar & memory timestamp hairline ONLY | `8.35:1` |

**Explicitly banned:** `#0000ff–#8b5cf6`, Tailwind `blue-*`, `sky-*`, `cyan-*`, `indigo-*`, `violet-*`, `purple-*`, `fuchsia-*`, `slate-*`, multi-stop neon gradients, colored drop-shadows other than subtle `rgba(255,74,28,0.18)` on the active Call/Record hardware button, and `backdrop-blur-2xl` soup.

### Typography, Geometry & Motion

- **Fonts** (self-hosted via `next/font/google` in `frontend/app/layout.tsx`, zero external `@import`):
  - `--font-sans`: `Archivo` (`400, 500, 600, 700`) — tight display tracking `-0.035em`, clean neo-grotesk at UI sizes.
  - `--font-mono`: `IBM Plex Mono` (`400, 500, 600`) — `font-variant-numeric: tabular-nums` for latencies, dB meters, lyrics timecodes, ARKit readouts, budgets.
- **Radii:** `6px` badges/readouts · `10px` inputs/buttons · `14px` cards/dock modules · `9999px` circular physical buttons (Talk, Record, Play/Pause).
- **Surface grammar:** `1px solid var(--border-hairline)` + `inset 0 1px 0 rgba(242,239,230,0.05)` top specular edge. Subtle 24px-pitch micro-dot backdrop on studio canvases (`opacity: 0.04`).
- **Signature futuristic motifs:**
  1. **Optical Corner Reticles** (`10px` L-brackets in `--border-strong`, tinting `--accent-signal` on active call/recording) framing the 3D face viewport.
  2. **Hardware VU / Energy Ribbon** directly under the face, driven by `twin-core`'s real RMS output (`24` crisp vertical ticks: bone at idle, Signal Vermilion speaking/singing, Oxide Sage listening).
  3. **Discreet Live Telemetry Strip** (tabular mono, `11px`, `--ink-muted`): `SPLAT · 58 FPS · T1 WARM 340 MS` (links to `/lab/bench`).
  4. **Detent Motion:** `140ms cubic-bezier(0.2, 0, 0, 1)` press/hover transitions; `prefers-reduced-motion: reduce` disables idle head sway & transitions (lip-sync remains active).

### Surface Wireframes

**`/u/[username]` (Experience mode — face leads, UI recedes):**
```
┌─────────────────────────────────────────────────────────────────────────┐
│ PARAME / HARSHAL          ● LIVE · AI TWIN        [58 FPS · T2]  [⤴]   │
│                                                                         │
│     ┌                                                   ┐  ┌──────────┐ │
│       (full-bleed 3D splat/mesh head, neutral warm key)    │ KYOTO '25│ │
│                  tracks cursor & reacts                    │ [photo]  │ │
│     └                                                   ┘  └──────────┘ │
│                    |||||||||||||||||||||||| (VU ribbon)                 │
│        "I actually built the first prototype on a train..."             │
│                                                                         │
│    ┌──────────────────────────────────────────────────────────────┐     │
│    │ [● TALK]   [TYPE]   [SING]   [MEMORIES]     [CC ON]  [STOP] │     │
│    └──────────────────────────────────────────────────────────────┘     │
└─────────────────────────────────────────────────────────────────────────┘
```
*Mobile (< 768px):* full-screen portrait head, captions overlaid cleanly above a thumb-zone bottom dock; Type / Sing / Memories slide up as a crisp anodized bottom sheet (opaque `--bg-chassis`, never transparent blur soup).

**`/` (Persuade mode):** Asymmetric split hero — left: crisp bold `Archivo` headline ("Your face. Your voice. Always awake."), honest measured latency readout pulled from `/api/metrics/public`, primary Signal Vermilion CTA **"Talk to Harshal"** + ghost **"Build yours"**; right: **live embedded idle twin** (poster LCP → lazy splat/mesh tracking cursor). Below: 3 machined chapters (`01 FACE · LAM`, `02 VOICE · S1/PIPER`, `03 SING · ACE+RVC`), real playable Song Gallery strip, real latency histogram, zero fake testimonials.

**`/dashboard` (Operate mode):** Left rail navigation (`Overview · Face Studio · Voice Studio · Memory Vault · Personality · Songs · Channels · Billing/Budget`) with crisp single-column workspaces and live hardware meters (Modal $ credit burn bar turning warn at 75%, error at 90%).

---

## Voice Recording Corpus Spec (User Actionable — 20–30 min speech + 5 min singing)

Because you can record **20–30 min of speech + 5 min of singing/humming**, Voice Studio (`/dashboard/voice`) guides you through **exact raw 48 kHz / 16-bit mono WAV** takes uploaded directly to `parame-private`:

1. **Consent take (1 take, ~10 s):** Fixed verification sentence containing your handle and today's date (e.g., *"I am Harshal, owner of ParaMe handle harshal, and I consent to creating my digital voice twin on <date>."*). Stored at `voice/{handle}/consent.wav`; used for speaker-embedding similarity (`ECAPA-TDNN` cosine ≥ 0.65) against speech takes.
2. **Phonetic speech script (240 sentences ≈ 22–28 min total):** Harvard-style phonetically balanced prompts + conversational filler/question intonation prompts (statements, questions, dry humor, technical terms, numbers, Indian-English & US-English phoneme coverage). Each take 4–8 s, redoable independently.
   - **Auto-selected for T1 zero-shot (`OpenAudio S1-mini` / `Fish S2`):** top 3 cleanest 10–15 s slices by SNR & neutral pitch variance → `voice/{handle}/refs/ref_{1..3}.wav` + exact transcripts.
   - **Dataset for T2 `Piper` fine-tune:** all passing speech takes normalized to `-20 LUFS`, trimmed silence (`< -45 dBFS`), resampled to `22050 Hz` → `voice/{handle}/piper_dataset.tar`.
3. **Singing / humming script (12 clips ≈ 5–6 min total):** Sustained vowels (`ah`, `oh`, `ee` across chest/head register), ascending/descending scales, 4 short a-cappella melodies covering quiet/mid/loud dynamics, and rhythmic phrasing — dry room, **no backing music, no reverb**.
   - **Dataset for `RVC v2` singing model:** sliced at 3–8 s, denoised lightly (no gating artifacts), `40 kHz` → `voice/{handle}/rvc_dataset.tar`.
   - **Auto-selected for `Seed-VC` zero-shot fallback:** single cleanest 20 s sung phrase → `voice/{handle}/refs/sing_ref.wav`.
4. **In-browser recording gates (hard/soft):** peak clipping > `-0.5 dBFS` (reject take), RMS too quiet `< -35 dBFS` (warn), ambient noise floor > `-42 dBFS` (warn with "move away from fan" tip), duration `< 1.5 s` (reject).

---

## Repository Target Layout & Dependency Graph

```
/run/media/harshal/Windows/work/fun/pavtar
├── .github/workflows/ci.yml              # lint, typecheck, jest, pytest, cargo, wasm-pack
├── docs/superpowers/plans/               # this plan
├── twin-core/                            # Lean Rust crate -> wasm32 (no threads, <= 120 KB gz)
│   ├── Cargo.toml
│   ├── src/{lib,timeline,animator/{mod,arkit,springs}}.rs
│   └── tests/{timeline,animator}.rs
├── backend/                              # FastAPI (lean, 0 ML models, 1 worker)
│   ├── db/{migrations/0001..0004.sql, migrate.py, session.py, seed.py}
│   ├── services/{auth,storage,budget,jobs,brain,rag,tts,fish_api,lyria_api,takeover,photos,notion}.py
│   ├── routers/{personas,chat,internal,avatars,voice_studio,songs,jobs,memories,livekit_token,omnichannel,metrics,spotify_status,email,photos,notion}.py
│   └── tests/
├── agent/                                # LiveKit Agents 1.x worker (outbound to LiveKit Cloud)
│   ├── {main.py, twin_llm.py, twin_tts.py, tools.py, fillers/, requirements.txt, Dockerfile}
│   └── tests/
├── gpu/                                  # Modal serverless app (scale-to-zero)
│   ├── {app.py, common.py, build_face.py, train_voice.py, speak_s1mini.py, speak_piper.py, sing.py}
│   └── tests/
├── frontend/                             # Next.js 15 + OpenNext (Cloudflare Workers)
│   ├── app/{layout.tsx, globals.css, page.jsx, u/[username]/{page.tsx, songs/[id]/page.tsx}}
│   ├── app/dashboard/{page.tsx, onboarding/page.tsx, face/page.tsx, voice/page.tsx, memories/page.tsx, songs/page.tsx, takeover/[sessionId]/page.tsx}
│   ├── app/lab/bench/page.tsx
│   ├── components/twin/{TwinStage,Captions,Dock,ChatPanel,SingPanel,SongPlayer,MemoryCard,VuRibbon,TelemetryStrip}.tsx
│   ├── lib/twin/{wasm-loader,audio-worklet,voice-bus,renderer,mesh-renderer,splat-renderer,capabilities,wav-encoder,face-qa,visitor}.ts
│   └── public/widget.js
├── infra/                                # 1 GB AMD micro deployment configs
│   ├── {docker-compose.yml, docker-compose.prod.yml, docker-compose.selfhost-lk.yml, Caddyfile, livekit.yaml, setup_vm.sh}
└── tools/{latency_bench.py, seed_embeddings.py}
```

```mermaid
flowchart TD
  T1["T1 Secrets, Hygiene & CI"] --> T2["T2 Neon Schema & Migrations"]
  T1 --> T3["T3 CALIPER Tokens & Layout"]
  T2 --> T4["T4 R2 Storage, Clerk Auth & Personas Fix"]
  T1 --> T5["T5 twin-core: Timeline & Expression Mixer"]
  T5 --> T6["T6 twin-core: 60Hz ARKit Animator"]
  T2 --> T7["T7 Hybrid RAG & Embedding Backfill"]
  T4 --> T7
  T7 --> T8["T8 TwinBrain, SSE Chat & Internal Logs"]
  T4 --> T9["T9 Budget Ledger & Async Jobs/HMAC"]
  T9 --> T10["T10 TTS Router + Fish S2 & Edge-TTS"]
  T9 --> T11["T11 Modal: speak_piper (CPU) & speak_s1mini (L4)"]
  T10 --> T11
  T4 --> T12["T12 Modal: train_voice (Piper + RVC + refs + consent)"]
  T11 --> T12
  T6 --> T13["T13 Modal: build_face (aigc3d/LAM)"]
  T9 --> T13
  T12 --> T14["T14 Modal: sing (ACE-Step + Demucs + Applio + LAM-A2E)"]
  T9 --> T14
  T14 --> T15["T15 Songs API + Lyria 4 Adapter"]
  T13 --> T16["T16 Avatars API & Presign Flow"]
  T8 --> T17["T17 LiveKit Agents 1.x Worker + 1 GB Infra"]
  T10 --> T17
  T5 --> T18["T18 AudioWorklet & VoiceBus"]
  T6 --> T19["T19 FaceRenderer, Mesh & Splat Renderers"]
  T18 --> T20["T20 TwinStage, Capabilities & Fallback"]
  T19 --> T20
  T3 --> T21["T21 /u/[username] Twin Experience UI"]
  T8 --> T21
  T15 --> T21
  T17 --> T21
  T20 --> T21
  T21 --> T22["T22 Landing, Song Share Page & Widget"]
  T12 --> T23["T23 Voice Studio & Face Studio"]
  T16 --> T23
  T3 --> T23
  T8 --> T24["T24 Omnichannel, Memories & Live Takeover"]
  T10 --> T24
  T21 --> T25["T25 Dashboard Rebuild & Onboarding"]
  T23 --> T25
  T17 --> T26["T26 Benchmarks, CI Budgets & Acceptance"]
  T22 --> T26
  T24 --> T26
  T25 --> T26
  T26 -. "only if fps < target" .-> T27["T27 Optional Custom WebGPU Splat Renderer"]
```

---

## Detailed Task-by-Task Implementation Plan

### Layer A — Foundations, Security, Data & Design Tokens

#### Task 1: Secrets Removal, Repo Hygiene, Single Proxy & CI Skeleton

**Depends on:** none
**Files:**
- Modify: `frontend/wrangler.jsonc`, `frontend/next.config.mjs`, `frontend/middleware.js`, `.gitignore`, `.env.example`, `backend/routers/livekit_token.py`
- Move: `config/livekit.yaml` → `infra/livekit.yaml`
- Create: `.github/workflows/ci.yml`
- Test: `frontend/__tests__/middleware.test.ts`

**Interfaces:**
- Produces: clean env contract in `.env.example`: `DATABASE_URL`, `CLERK_JWKS_URL`, `CLERK_SECRET_KEY`, `LIVEKIT_MODE` (`cloud|selfhosted`), `LIVEKIT_URL`, `NEXT_PUBLIC_LIVEKIT_URL`, `LIVEKIT_API_KEY`, `LIVEKIT_API_SECRET`, `INTERNAL_API_SECRET`, `MODAL_WEBHOOK_SECRET`, `MODAL_BUDGET_CENTS` (`2500`), `VOICE_T1_PROVIDER` (`modal_s1mini|fish_api`), `FISH_AUDIO_API_KEY`, `MUSIC_PROVIDER` (`modal_acestep|lyria_api`), `R2_ENDPOINT`, `R2_ACCESS_KEY_ID`, `R2_SECRET_ACCESS_KEY`, `R2_PUBLIC_BUCKET`, `R2_PRIVATE_BUCKET`, `R2_PUBLIC_DOMAIN`, `GEMINI_API_KEY`, `GEMINI_MODEL` (`gemini-2.5-flash`), `GROQ_API_KEY`, `TELEGRAM_WEBHOOK_SECRET`, `VISITOR_COOKIE_SECRET`.

- [ ] **Step 1: Write failing test for proxy env enforcement & missing `140.245.199.17`**
  - In `frontend/__tests__/middleware.test.ts`, assert `middleware` rewrites `/api/personas/harshal` using `process.env.API_BASE_URL` and returns HTTP `503` JSON `{ error: "API_BASE_URL_NOT_CONFIGURED" }` when unset (never falls back to an IP literal). Also assert `next.config.mjs` defines no `rewrites` for `/api/:path*`.
- [ ] **Step 2: Run test to verify failure** — `cd frontend && npm test -- middleware.test.ts` (FAIL: falls back to `140.245.199.17`).
- [ ] **Step 3: Clean configs & git index**
  - Remove `CLERK_SECRET_KEY` from `frontend/wrangler.jsonc` `vars` (document `wrangler secret put CLERK_SECRET_KEY` in README note).
  - Remove `rewrites()` from `frontend/next.config.mjs`; remove hardcoded `140.245.199.17` from `frontend/middleware.js` and enforce `API_BASE_URL`.
  - Remove hardcoded `"devkey"` / `"secret98765432101234567890abcdef"` defaults in `backend/routers/livekit_token.py` (raise `RuntimeError` at token creation if unset).
  - Replace static keys in `infra/livekit.yaml` with placeholder comment documenting `LIVEKIT_KEYS` env var.
  - Append `.open-next/`, `.wrangler/`, `*.tsbuildinfo`, `.env.example.save`, `twin-core/target/`, `twin-core/pkg/` to `.gitignore`; run `git rm -r --cached frontend/.open-next frontend/.wrangler frontend/tsconfig.tsbuildinfo .env.example.save`.
  - Add `.github/workflows/ci.yml` running jobs for `frontend` (`lint`, `typecheck`, `test`), `backend` (`pytest`), `agent` (`pytest`), and `twin-core` (`cargo test` once `Cargo.toml` exists).
- [ ] **Step 4: Run tests & grep verification** — `cd frontend && npm test -- middleware.test.ts` PASS; `git grep -n "140\.245\.199\.17\|sk_test_\|secret98765432"` returns zero hits.
- [ ] **Step 5: Commit** — `git commit -m "chore(security): strip leaked secrets, tracked build artifacts, and hardcoded VM IP"`

---

#### Task 2: Neon Serverless Postgres Schema & Migration Runner

**Depends on:** Task 1
**Files:**
- Create: `backend/db/migrations/0001_init.sql`, `backend/db/migrations/0002_digital_self.sql`, `backend/db/migrate.py`
- Modify: `backend/db/session.py`, `backend/requirements.txt`
- Delete: `db` service from root `docker-compose.yml` (moved in Task 17)
- Test: `backend/tests/test_migrations.py`

**Interfaces:**
- Produces: `python -m db.migrate` CLI (idempotent, tracks `schema_migrations(version text PK, applied_at timestamptz)`); `AsyncSessionLocal` configured for Neon PgBouncer (`pool_size=5`, `max_overflow=3`, `pool_pre_ping=True`, `pool_recycle=300`, `connect_args={"statement_cache_size": 0}`).
- Schema (`0002_digital_self.sql`):
  - `persona_memories`: add `fts tsvector GENERATED ALWAYS AS (to_tsvector('english', narrative_text)) STORED` + `GIN(fts)` index; upgrade `embedding` to `halfvec(768)` + `HNSW (embedding halfvec_cosine_ops)` when `pgvector >= 0.7.0` (else keep `vector(768)`).
  - `personas`: add `active_avatar_id uuid NULL`, `active_voice_version int DEFAULT 0`, `consent_verified_at timestamptz NULL`, `consent_embedding_key text NULL`.
  - `avatars(id uuid PK, persona_id uuid FK, kind text CHECK IN ('splat','glb'), r2_key text NOT NULL, preview_key text, version int NOT NULL, status text CHECK IN ('queued','building','ready','failed'), metrics jsonb DEFAULT '{}', created_at timestamptz)` with `UNIQUE(persona_id, version)`.
  - `voice_models(id uuid PK, persona_id uuid FK, tier text CHECK IN ('t1_ref','t2_piper','rvc','seed_vc_ref'), provider text NOT NULL, version int NOT NULL, r2_key text NOT NULL, transcript text, ref_id text, status text, metrics jsonb DEFAULT '{}', created_at timestamptz)`.
  - `songs(id uuid PK, persona_id uuid FK, prompt jsonb NOT NULL, title text NOT NULL, lyrics text NOT NULL, lyric_timings jsonb DEFAULT '[]', mix_key text, vocals_key text, expressions_key text, cover_key text, duration_s real, provider text, status text CHECK IN ('queued','lyrics','composing','separating','converting','mixing','animating','ready','failed'), plays int DEFAULT 0, prompt_hash text UNIQUE NOT NULL, visitor_id text, created_at timestamptz)`.
  - `jobs(id uuid PK, persona_id uuid FK, type text NOT NULL, status text NOT NULL, progress real DEFAULT 0, stage text, payload jsonb DEFAULT '{}', result jsonb, error text, modal_call_id text, created_at timestamptz, updated_at timestamptz)`.
  - `usage_ledger(id bigserial PK, provider text NOT NULL, job_id uuid NULL, units real NOT NULL, est_cost_cents real NOT NULL, month date NOT NULL, created_at timestamptz)` + index `(month, provider)`.
  - `latency_samples(id bigserial PK, persona_id uuid FK, tier text, e2e_ms real, stt_ms real, llm_ttft_ms real, tts_ttfb_ms real, created_at timestamptz)` — feeds honest landing-page metrics.
  - `voice_takes(id uuid PK, persona_id uuid FK, prompt_id text NOT NULL, kind text CHECK IN ('consent','speech','singing'), r2_key text NOT NULL, duration_s real, rms_db real, peak_db real, noise_floor_db real, accepted bool DEFAULT true, created_at timestamptz)`.

- [ ] **Step 1: Write failing test** — `test_migrations_idempotent_and_pgbouncer_args()` verifying `engine.url` normalizes `postgres://`/`postgresql://` → `postgresql+asyncpg://`, `statement_cache_size == 0`, and `discover_migrations()` returns `["0001_init.sql", "0002_digital_self.sql"]` sorted. Add SQL lint test asserting no unguarded `vector(768)` regressions and every new table uses `IF NOT EXISTS`.
- [ ] **Step 2: Run test to verify failure** — `cd backend && pytest tests/test_migrations.py -v`.
- [ ] **Step 3: Implement `0001_init.sql`, `0002_digital_self.sql`, `migrate.py`, and update `session.py`** (use `pgvector` version check block `DO $$ ... END $$` for `halfvec` support; wrap each migration in its own transaction). Also update `backend/requirements.txt`: swap `google-generativeai` → `google-genai>=1.10.0`, add `pyjwt[crypto]>=2.9.0`, `pytest-asyncio>=0.24.0`, and **remove unused heavy packages** if any to keep container RSS ≤ 110 MB.
- [ ] **Step 4: Run test & apply against Neon dev branch** — `pytest tests/test_migrations.py -v` PASS; `python -m db.migrate && python -m db.migrate` (second run applies 0 migrations).
- [ ] **Step 5: Commit** — `git commit -m "feat(db): add Neon pgvector migrations and PgBouncer-safe session pool"`

---

#### Task 3: CALIPER Design System Tokens, Self-Hosted Fonts & Anti-Blue/Violet Guard

**Depends on:** Task 1
**Files:**
- Modify: `frontend/tailwind.config.js`, `frontend/app/globals.css`, `frontend/app/layout.jsx` → rename to `frontend/app/layout.tsx`, `frontend/public/widget.js`, `frontend/app/icon.svg`, `frontend/public/favicon.svg`
- Create: `frontend/app/DESIGN.md` (canonical token doc), `frontend/components/ui/reticle-frame.tsx`, `frontend/__tests__/design-tokens.test.ts`

**Interfaces:**
- Produces: CSS custom properties (`--bg-void`, `--bg-chassis`, `--bg-well`, `--bg-raised`, `--border-hairline`, `--border-strong`, `--ink-primary`, `--ink-secondary`, `--ink-muted`, `--accent-signal`, `--accent-signal-ink`, `--state-live`, `--state-warn`, `--state-error`, `--accent-oxide`), `[data-theme="ceramic"]` override set, Tailwind color keys (`void`, `chassis`, `well`, `raised`, `ink.*`, `signal`, `oxide`, `state.*`), `Archivo` + `IBM Plex Mono` font variables (`--font-sans`, `--font-mono`), `<ReticleFrame active={boolean} className? />`.

- [ ] **Step 1: Write failing guard test** — `frontend/__tests__/design-tokens.test.ts` scans `frontend/tailwind.config.js`, `frontend/app/globals.css`, `frontend/app/layout.tsx`, and `frontend/public/widget.js` and asserts: (a) zero occurrences of `d4af37`, `f5d77f`, `amber-`, `gold`, `blue-`, `indigo-`, `violet-`, `purple-`, `cyan-`, `fuchsia-`, `@import url`; (b) `--accent-signal` equals `#FF4A1C`; (c) `[data-theme="ceramic"]` defines `--bg-void: #EFEDE6`.
- [ ] **Step 2: Run test to verify failure** — `cd frontend && npm test -- design-tokens.test.ts`.
- [ ] **Step 3: Implement tokens, fonts, layout & Clerk theme**
  - Replace `tailwind.config.js` palette & `fontFamily` with CALIPER tokens, `transitionTimingFunction: { detent: 'cubic-bezier(0.2, 0, 0, 1)' }`.
  - Rewrite `globals.css`: delete `.ks-gold-text`, `.plinth-card`, `.grain-overlay` film fog; add `.caliper-panel`, `.caliper-dot-grid`, `.caliper-btn-signal`, `.caliper-btn-ghost`, `.caliper-label` (`11px` uppercase tracked mono), reduced-motion rules, focus-visible Signal ring (`2px solid var(--accent-signal)`).
  - Replace `layout.jsx` with `layout.tsx` loading `Archivo` and `IBM_Plex_Mono` via `next/font/google`; update Clerk `appearance` to Obsidian Matte + Signal Vermilion (`colorPrimary: '#FF4A1C'`, `colorBackground: '#131311'`).
  - Restyle `widget.js` launcher to matte `#131311` with `1px` bone edge and `#FF4A1C` live dot; update `icon.svg` & `favicon.svg` to geometric caliper reticle mark.
  - Create `<ReticleFrame />` rendering the four 10px L-bracket corner ticks.
- [ ] **Step 4: Run test & typecheck** — `cd frontend && npm test -- design-tokens.test.ts && npm run typecheck`.
- [ ] **Step 5: Commit** — `git commit -m "feat(ui): establish CALIPER obsidian/vermilion design system and self-hosted fonts"`

---

#### Task 4: Cloudflare R2 Storage Service, Clerk JWT Auth & Personas Bug Fixes

**Depends on:** Task 2
**Files:**
- Create: `backend/services/storage.py`, `backend/services/auth.py`
- Modify: `backend/routers/personas.py`, `backend/routers/voice_upload.py`
- Test: `backend/tests/test_storage_auth_personas.py`

**Interfaces:**
- `backend/services/storage.py`:
  - `class R2Storage`:
    - `presign_put(bucket: Literal["public","private"], key: str, content_type: str, expires_s: int = 900) -> str`
    - `presign_get(bucket: Literal["public","private"], key: str, expires_s: int = 900) -> str`
    - `put_bytes(bucket: Literal["public","private"], key: str, data: bytes, content_type: str, cache_control: str | None = None) -> str`
    - `head_object(bucket: Literal["public","private"], key: str) -> dict | None`
    - `public_url(key: str) -> str` (uses `R2_PUBLIC_DOMAIN`)
    - Key helper `sanitize_key(prefix: str, handle: str, filename: str) -> str` (rejects `..`, leading `/`, whitespace).
- `backend/services/auth.py`:
  - `async def require_clerk_user(authorization: str | None = Header(None)) -> ClerkUser(sub: str, email: str | None)` (verifies RS256 JWT against `CLERK_JWKS_URL`, cached 1 h; rejects missing/expired/wrong-issuer with `401`).
  - `async def require_persona_owner(db, handle: str, user: ClerkUser) -> PersonaRow` (404 if missing, 403 if `clerk_user_id != user.sub`; onboarding creation sets `clerk_user_id = user.sub`).
- `backend/routers/personas.py`:
  - `PUT /api/personas/{handle}` protected by `require_clerk_user` + owner check; fixes JSONB updates with `json.dumps(value)` + `CAST(:key AS jsonb)`. Adds `POST /api/personas` for onboarding creation and `Cache-Control: public, s-maxage=60, stale-while-revalidate=300` on public `GET /api/personas/{handle}`.

- [ ] **Step 1: Write failing tests** — `test_sanitize_key_rejects_traversal()`, `test_put_persona_requires_jwt_401()`, `test_put_persona_wrong_owner_403()`, `test_put_persona_jsonb_cast_sql()`, `test_presign_put_public_sets_immutable_cache_hint()`, `test_get_persona_hides_private_fields()` (never returns `clerk_user_id` or `consent_embedding_key`).
- [ ] **Step 2: Run tests to verify failure** — `cd backend && pytest tests/test_storage_auth_personas.py -v`.
- [ ] **Step 3: Implement `storage.py`, `auth.py`, update `personas.py` and replace ad-hoc boto3 in `voice_upload.py` with `R2Storage`**.
- [ ] **Step 4: Run tests** — `pytest tests/test_storage_auth_personas.py -v` PASS.
- [ ] **Step 5: Commit** — `git commit -m "feat(backend): add R2 presign storage, Clerk JWKS auth, and fix persona JSONB updates"`

---

### Layer B — Lean Rust → WASM Core Engine (`twin-core`)

*Direct OSS simplification:* live microphone/WebRTC acoustic viseme extraction is delegated directly to **`@met4citizen/headaudio`** (MIT, AudioWorklet MFCC) in Task 18, and offline neural singing/speech ARKit-52 curves come from **`aigc3d/LAM_Audio2Expression`** (Apache-2.0) in Task 14. That frees `twin-core` from hand-rolling an MLP trainer or `.twin` packer upfront and keeps the WASM binary **≤ 120 KB gz**.

#### Task 5: `twin-core` Crate Scaffold & Expression / Phoneme Timeline Mixer

**Depends on:** Task 1
**Files:**
- Create: `twin-core/Cargo.toml`, `twin-core/src/lib.rs`, `twin-core/src/timeline.rs`
- Test: `twin-core/tests/timeline.rs`

**Interfaces:**
- Produces (exported via `wasm_bindgen` + Rust `rlib`):
  - `pub const VISEME_COUNT: usize = 15;` (Oculus order matching `@met4citizen/headaudio` / `TalkingHead`: `sil, PP, FF, TH, DD, kk, CH, SS, nn, RR, aa, E, ih, oh, ou`)
  - `pub const ARKIT_COUNT: usize = 52;` (exact Apple ARKit 52 order matching `aigc3d/LAM_Audio2Expression` and `gaussian-splat-renderer-for-lam`)
  - `#[wasm_bindgen] pub struct ExpressionTimeline`:
    - `pub fn new() -> ExpressionTimeline`
    - `pub fn load_phonemes_json(&mut self, json: &str) -> Result<(), JsValue>` (Piper output: `[{"t_ms":0,"dur_ms":90,"viseme":"aa"},...]`)
    - `pub fn load_arkit_frames_json(&mut self, json: &str) -> Result<(), JsValue>` (`LAM_Audio2Expression` output: `{fps:30, names:[...], frames:[[52 floats],...]}` — re-indexes onto canonical Apple order automatically if `names` order differs!)
    - `pub fn sample_visemes(&self, t_ms: f64, out_15: &mut [f32]) -> bool` (linear cross-fade across phoneme boundaries)
    - `pub fn sample_arkit(&self, t_ms: f64, out_52: &mut [f32]) -> bool` (Catmull-Rom / linear interpolation clamped `[0, 1]`)
    - `pub fn clear(&mut self)`
- Build config: `crate-type = ["cdylib", "rlib"]`, deps `wasm-bindgen = "0.2"`, `serde`, `serde_json`. Release profile: `opt-level = "s"`, `lto = true`, `codegen-units = 1`, `panic = "abort"`. **NO threads, NO `SharedArrayBuffer`, NO atomics.**

- [ ] **Step 1: Write failing tests** in `twin-core/tests/timeline.rs`:
  - `phoneme_timeline_interpolates_and_ends`: loads `[{"t_ms":0,"dur_ms":100,"viseme":"aa"},{"t_ms":100,"dur_ms":100,"viseme":"PP"}]`, verifies `t=50` returns `aa > 0.9`, `t=100` blends smoothly, `t=250` returns `false`.
  - `arkit_timeline_remaps_non_canonical_name_order`: passes swapped `names` (`["jawOpen","eyeBlinkLeft"]`) and verifies output lands at canonical Apple indices.
  - `rejects_malformed_json_and_clamps_out_of_range_weights`.
- [ ] **Step 2: Run tests to verify failure** — `cd twin-core && cargo test --test timeline`.
- [ ] **Step 3: Implement `timeline.rs` and `lib.rs`**.
- [ ] **Step 4: Run tests + WASM size gate** — `cargo test --test timeline` PASS; `wasm-pack build --target web --release` produces `pkg/twin_core_bg.wasm` gzipped **≤ 120 KB**.
- [ ] **Step 5: Commit** — `git commit -m "feat(twin-core): scaffold lean Rust/WASM crate with phoneme and LAM ARKit timeline mixer"`

---

#### Task 6: `twin-core` Layered 60 Hz ARKit-52 Animator

**Depends on:** Task 5
**Files:**
- Create: `twin-core/src/animator/mod.rs`, `twin-core/src/animator/arkit.rs`, `twin-core/src/animator/springs.rs`
- Modify: `twin-core/src/lib.rs`, `.github/workflows/ci.yml`
- Test: `twin-core/tests/animator.rs`

**Interfaces:**
- Produces:
  - `#[wasm_bindgen] pub enum Mode { Idle, Listening, Thinking, Speaking, Singing }`
  - `#[wasm_bindgen] pub struct Animator`:
    - `pub fn new(seed: u32) -> Animator`
    - `pub fn set_mode(&mut self, mode: Mode)`
    - `pub fn set_mood(&mut self, mood: &str, intensity: f32)` (`happy|thoughtful|enthusiastic|neutral|sad|surprised|warm`)
    - `pub fn set_gaze_target(&mut self, x: f32, y: f32)` (clamped NDC `-1..1`)
    - `pub fn set_reduced_motion(&mut self, enabled: bool)` (zeros head sway/breathing, preserves lip-sync & blinks)
    - `pub fn push_visemes(&mut self, t_ms: f64, weights_15: &[f32])` (fed by `@met4citizen/headaudio` or `ExpressionTimeline::sample_visemes`)
    - `pub fn push_arkit_override(&mut self, t_ms: f64, weights_52: &[f32], blend: f32)` (fed by `LAM_Audio2Expression` neural curves during singing!)
    - `pub fn push_prosody(&mut self, t_ms: f64, energy: f32)` (drives subtle brow raises & head nods + feeds `<VuRibbon />`)
    - `pub fn tick(&mut self, now_ms: f64, out_60: &mut [f32])` → writes **60 floats**: `[0..52]` Apple ARKit blendshapes (exact Apple order), `[52..56]` head quaternion `(x,y,z,w)`, `[56..58]` `eyeL(yaw,pitch)`, `[58..60]` `eyeR(yaw,pitch)`.

- [ ] **Step 1: Write failing tests** in `twin-core/tests/animator.rs`:
  - `blinks_in_human_cadence_over_60s` (seeded, 8–28 full blinks, intervals mostly 2–7 s).
  - `arkit_override_blends_cleanly_over_procedural_mood` (`blend=1.0` matches neural `jawOpen` within `0.02`, while blink layer still closes eyes).
  - `viseme_aa_opens_jaw_wider_in_singing_mode` (`Singing` jaw scale ≥ `1.25×` `Speaking`).
  - `reduced_motion_zeros_head_sway_keeps_lipsync`.
  - `outputs_clamped_and_nan_free_1m_ticks` (1,000,000 calls at 16.667 ms steps, unit quaternion norm within `1e-4`, all blendshapes in `[0.0, 1.0]`).
- [ ] **Step 2: Run tests to verify failure** — `cd twin-core && cargo test --test animator`.
- [ ] **Step 3: Implement `animator/`** (critically damped springs, seeded RNG, Perlin drift, stochastic blinks biased to speech pauses, saccades, gaze follow, Oculus 15→ARKit 52 mapping aligned to `met4citizen/TalkingHead`, prosody brow-raise/nods, Listening nods, Thinking gaze-aside).
- [ ] **Step 4: Run tests + update CI** — `cargo test && wasm-pack build --target web --release` + verify `gzip -c pkg/twin_core_bg.wasm | wc -c` ≤ `122880`. Enable `twin-core` job in `.github/workflows/ci.yml`.
- [ ] **Step 5: Commit** — `git commit -m "feat(twin-core): implement deterministic 60Hz ARKit-52 spring animator"`

---

### Layer C — Backend Brain, Hybrid RAG, Jobs & Budget Guard

#### Task 7: Modern `google-genai` Embeddings, Hybrid RRF RAG & Seed Backfill

**Depends on:** Task 2, Task 4
**Files:**
- Create: `backend/services/embeddings.py`, `backend/services/rag.py`, `tools/seed_embeddings.py`
- Modify: `backend/services/rag_engine.py` (thin re-export shim for compatibility until callers migrate, then deleted in Task 24)
- Test: `backend/tests/test_rag.py`

**Interfaces:**
- `embeddings.py`: `async def embed_text(text: str, task_type: str = "RETRIEVAL_QUERY") -> list[float] | None` using `google.genai.Client()` → model `gemini-embedding-001` with `output_dimensionality=768`. Returns `None` on API error (never returns zero-vector `[0.0]*768` which silently corrupts cosine ranking!).
- `rag.py`:
  - `def rrf_fuse(vector_ids: list[str], fts_ids: list[str], k: int = 60, limit: int = 4) -> list[tuple[str, float]]`
  - `async def search_memories(db: AsyncSession, persona_id: str, query: str, limit: int = 4) -> list[MemoryHit]` (runs pgvector top-20 + Postgres `websearch_to_tsquery('english', :q)` FTS top-20 → RRF; gracefully degrades to FTS-only when `embed_text` returns `None`).
- `tools/seed_embeddings.py`: idempotent CLI replacing `"sub-450ms"` copy in `seed.sql` facts and backfilling real 768-dim embeddings for every `persona_memories WHERE embedding IS NULL`.

- [ ] **Step 1: Write failing tests** — `test_rrf_ranks_doc_in_both_lists_first`, `test_embed_failure_returns_none_not_zero_vector`, `test_search_memories_falls_back_to_fts_when_embedding_fails`, `test_search_memories_filters_by_persona_id`.
- [ ] **Step 2: Run tests to verify failure** — `cd backend && pytest tests/test_rag.py -v`.
- [ ] **Step 3: Implement `embeddings.py`, `rag.py`, and `tools/seed_embeddings.py`** (update `backend/db/seed.sql` copy to remove `"sub-450ms"` claim).
- [ ] **Step 4: Run tests** — `pytest tests/test_rag.py -v` PASS.
- [ ] **Step 5: Commit** — `git commit -m "feat(rag): migrate to google-genai gemini-embedding-001 with hybrid vector+FTS RRF"`

---

#### Task 8: Unified `TwinBrain`, Streaming SSE Chat Endpoint & Internal Agent Routes

**Depends on:** Task 7
**Files:**
- Create: `backend/services/brain.py`, `backend/services/sentence_splitter.py`, `backend/routers/internal.py`
- Modify: `backend/routers/chat.py`, `backend/main.py`
- Test: `backend/tests/test_brain_chat.py`

**Interfaces:**
- `sentence_splitter.py`: `class SentenceBuffer`: `push(token: str) -> list[str]`, `flush() -> str | None` (handles abbreviations `e.g.`, `Dr.`, `Mr.`, decimals `2.5`, URLs, ellipses; flushes cleanly on `.?!\n` once buffered ≥ 18 chars so first TTS sentence starts fast).
- `brain.py`:
  - `BrainEvent = TokenEvent(t) | SentenceEvent(i, text) | MoodEvent(mood, intensity) | MemoryEvent(id, image_url, caption, date) | DoneEvent(session_id, provider, timings_ms)`
  - `class TwinBrain`: `async def respond(db, persona, history: list[dict], user_text: str, channel: str, session_id: str) -> AsyncIterator[BrainEvent]`
  - Calls `search_memories` (top 4), injects `traits` + `system_prompt` + AI-disclosure guardrail + concise spoken-turn rule for voice channel. Primary LLM: `google-genai` `client.aio.models.generate_content_stream(model=GEMINI_MODEL)` (`gemini-2.5-flash` default). Fallback on `429`/`5xx`/timeout (> 4 s to first token): **Groq `llama-3.3-70b-versatile` streaming**. Parses leading `<mood name="happy" intensity="0.6" />` (and legacy `[MOOD: happy]`) and **strips it before emitting display tokens or TTS text**.
- `chat.py`:
  - `POST /api/twin/chat/stream` → `text/event-stream` emitting `token`, `mood`, `memory`, `sentence` (with `audio_b64` + `phonemes` when `speak=true` and Task 10 `TTSRouter` is wired), `done`. Logs **both** user message (`sender_type='user'`) and final assistant message (`sender_type='persona'`) once. Checks `request.is_disconnected()` to cancel LLM stream immediately.
  - Preserves non-streaming `POST /api/twin/chat` (same `TwinBrain`, collects final text).
- `internal.py` (authenticated via `X-Internal-Secret` == `INTERNAL_API_SECRET` using `hmac.compare_digest`):
  - `POST /internal/brain/stream` (NDJSON stream consumed by `agent/twin_llm.py`)
  - `POST /internal/logs` (pure DB insert into `conversation_logs` — fixes **F2**!)
  - `POST /internal/latency` (records `latency_samples` rows).

- [ ] **Step 1: Write failing tests** — `test_sentence_buffer_respects_abbreviations_and_decimals`, `test_mood_tag_stripped_from_tokens_and_sentences`, `test_gemini_429_falls_back_to_groq_stream`, `test_chat_stream_sse_event_order_and_disconnect_cancels`, `test_internal_logs_rejects_bad_secret_and_runs_no_llm`, `test_chat_logs_user_and_persona_separately`.
- [ ] **Step 2: Run tests to verify failure** — `cd backend && pytest tests/test_brain_chat.py -v`.
- [ ] **Step 3: Implement `sentence_splitter.py`, `brain.py`, `internal.py`, update `chat.py` and register router in `main.py`**. Also enforce CORS origins from env (no `*` with credentials) and add `GET /api/metrics/public` returning aggregate p50/p95 from `latency_samples` (returns `null` if `< 10` samples so UI shows honest "measuring..." instead of fake numbers).
- [ ] **Step 4: Run tests** — `pytest tests/test_brain_chat.py -v` PASS.
- [ ] **Step 5: Commit** — `git commit -m "feat(brain): add unified TwinBrain, SSE streaming chat, Groq fallback, and internal log API"`

---

#### Task 9: Monthly Modal Budget Guard & Async Job Engine with HMAC Webhooks

**Depends on:** Task 2, Task 4
**Files:**
- Create: `backend/services/budget.py`, `backend/services/jobs.py`, `backend/routers/jobs.py`
- Modify: `backend/main.py`
- Test: `backend/tests/test_budget_jobs.py`

**Interfaces:**
- `budget.py`:
  - `async def monthly_spend_cents(db, provider: str = "modal") -> float`
  - `async def allow(db, provider: str, est_cost_cents: float) -> tuple[bool, float]` (reads `MODAL_BUDGET_CENTS`, default `2500` = $25 of $30 cap; returns `(False, pct)` once `spent + est > cap * 0.90` for optional/HD operations like `speak_s1mini` and `sing`; logs warnings at 75%).
  - `async def record(db, provider: str, units: float, est_cost_cents: float, job_id: str | None = None) -> None`
- `jobs.py`:
  - `def sign_payload(secret: str, body: bytes) -> str` (hex HMAC-SHA256)
  - `def verify_signature(secret: str, body: bytes, header_sig: str) -> bool` (`hmac.compare_digest`)
  - `class JobManager`: `spawn(db, persona_id, job_type, payload, modal_fn_ref) -> str` (inserts `jobs` row, invokes Modal `.spawn()` or HTTP webhook trigger, stores `modal_call_id`), `update_progress(db, job_id, stage, progress, partial=None)`, `complete(db, job_id, result)`, `fail(db, job_id, error)`.
  - In-process `asyncio.Queue` hub fanning out live job progress events to SSE subscribers (fine for single-worker backend on 1 GB VM; falls back to polling DB every 1 s if worker restarted).
- Router `routers/jobs.py`:
  - `GET /api/jobs/{job_id}` (owner or public song job status)
  - `GET /api/jobs/{job_id}/events` (SSE stream: `stage`, `progress`, `done`, `error`)
  - `POST /internal/jobs/{job_id}/progress` & `POST /internal/jobs/{job_id}/complete` (HMAC-verified via `X-ParaMe-Signature`).

- [ ] **Step 1: Write failing tests** — `test_budget_allows_under_90pct_blocks_at_90pct`, `test_hmac_invalid_webhook_returns_401`, `test_hmac_tampered_body_returns_401`, `test_job_progress_sse_replays_terminal_state_from_db`, `test_job_complete_records_usage_ledger`.
- [ ] **Step 2: Run tests to verify failure** — `cd backend && pytest tests/test_budget_jobs.py -v`.
- [ ] **Step 3: Implement `budget.py`, `jobs.py`, `routers/jobs.py` and mount in `main.py`**.
- [ ] **Step 4: Run tests** — `pytest tests/test_budget_jobs.py -v` PASS.
- [ ] **Step 5: Commit** — `git commit -m "feat(jobs): add Modal budget ledger and HMAC-verified async job SSE relay"`

---

### Layer D — Voice Ladder (Modal + Fish Audio S2 + Edge-TTS)

#### Task 10: `TTSRouter`, Fish Audio S2 Adapter & R2 Phrase Cache

**Depends on:** Task 4, Task 9
**Files:**
- Create: `backend/services/tts.py`, `backend/services/fish_api.py`
- Modify: `backend/routers/tts.py`, `backend/routers/chat.py` (attach sentence audio when `speak=true`)
- Test: `backend/tests/test_tts_router.py`

**Interfaces:**
- `TTSResult`: `audio: bytes`, `media_type: str` (`"audio/ogg; codecs=opus"` or `"audio/mpeg"`), `tier: Literal["t1","t2","t3","fish_api"]`, `phonemes: list[dict] | None`, `cached: bool`
- `backend/services/tts.py`:
  - `async def resolve_session_tier(db, persona, hint: str | None = None) -> Literal["t1","t2","t3","fish_api"]`
    - Order: if `VOICE_T1_PROVIDER == "fish_api"` and `FISH_AUDIO_API_KEY` set and persona has `fish_api` `ref_id` → `"fish_api"`; else if persona has `t1_ref` and `budget.allow("modal", 0.5)` and `t1_endpoint_warm()` → `"t1"`; else if persona has `t2_piper` → `"t2"`; else `"t3"` (Edge-TTS).
  - `async def synth(db, text: str, persona, tier: str, cache_ok: bool = True) -> TTSResult`
  - R2 cache key: `tts-cache/{persona_handle}/{voice_version}/{tier}/{sha256(normalized_text)}.opus` (served from `parame-public`, skipped for long unique text > 220 chars).
- `backend/services/fish_api.py`:
  - `async def synth_fish_s2(text: str, ref_id: str, model: str = "s2.1-pro-free") -> bytes` (HTTP/streaming adapter to Fish Audio S2 API, env `FISH_AUDIO_MODEL`, disabled unless `VOICE_T1_PROVIDER=fish_api`).
- `POST /api/voice/warm` (debounced per persona, triggers `POST` to Modal `speak_s1mini` / `speak_piper` warm endpoints, returns `{ tier, warming: bool }`, respects budget guard).

- [ ] **Step 1: Write failing tests** — `test_tier_selection_budget_exhausted_picks_t2_not_t1`, `test_tier_selection_no_voice_model_picks_t3`, `test_tier_selection_fish_api_only_when_env_enabled`, `test_r2_cache_hit_skips_provider_call`, `test_fish_api_adapter_sends_auth_and_model_headers`.
- [ ] **Step 2: Run tests to verify failure** — `cd backend && pytest tests/test_tts_router.py -v`.
- [ ] **Step 3: Implement `fish_api.py`, `tts.py`, wire `routers/tts.py` (with `POST /api/voice/warm`) and wire per-sentence audio in `routers/chat.py` SSE stream**.
- [ ] **Step 4: Run tests** — `pytest tests/test_tts_router.py -v` PASS.
- [ ] **Step 5: Commit** — `git commit -m "feat(voice): add tiered TTSRouter, R2 phrase cache, and Fish Audio S2 adapter"`

---

#### Task 11: Modal Serverless Voice Endpoints (`speak_piper` CPU + `speak_s1mini` L4)

**Depends on:** Task 9, Task 10
**Files:**
- Create: `gpu/app.py`, `gpu/common.py`, `gpu/speak_piper.py`, `gpu/speak_s1mini.py`
- Test: `gpu/tests/test_voice_contracts.py`

**Interfaces:**
- `gpu/common.py`: Modal Volume `parame-weights` (caches HuggingFace checkpoints across cold starts), `parame-secrets` (R2 creds, `MODAL_WEBHOOK_SECRET`, `INTERNAL_API_SECRET`), HMAC webhook poster, R2 S3 helper.
- `gpu/speak_piper.py`: `@app.cls(cpu=2.0, memory=1024, scaledown_window=300)` — **isolated GPL-3.0 service wrapping `OHF-Voice/piper1-gpl` directly; ZERO GPU cost, ZERO 1 GB VM RAM cost!**
  - Loads active Piper `model.onnx` + `model.onnx.json` from `parame-private` (`voice/{handle}/piper/v{n}/`) into memory on `@modal.enter()`, keyed by `(handle, version)`.
  - `@modal.fastapi_endpoint(method="POST")` `/synth`: input `{handle, version, text}` → runs Piper ONNX + captures **exact espeak/phoneme durations** → encodes Ogg/Opus → returns JSON `{audio_b64, media_type, phonemes: [{t_ms, dur_ms, viseme}], duration_ms}` (phoneme→15 Oculus viseme lookup table embedded in `speak_piper.py`).
  - `/warm`: lightweight health ping returning `{"ready": true, "cold_ms": ...}`.
  - Cost estimate: `~$0.00003/s` while active; scales to **0** after 5 min idle.
- `gpu/speak_s1mini.py`: `@app.cls(gpu="L4", scaledown_window=300)` — clones **`fishaudio/fish-speech`** at pinned commit SHA (**`OpenAudio S1-mini`**, 0.5B distilled, cached on `parame-weights` Volume).
  - `/synth`: streams or returns Ogg/Opus zero-shot cloned from `voice/{handle}/refs/ref_{1..3}.wav` + transcripts cached on container startup. Authenticated by `X-Internal-Secret`.
  - `/warm`: returns warm status.
  - Note in `gpu/THIRD_PARTY.md`: Fish Audio Community / Research License (personal/non-commercial twin; swap to `VOICE_T1_PROVIDER=fish_api` for commercial SaaS).
- Wire URLs (`MODAL_PIPER_URL`, `MODAL_S1MINI_URL`) into `backend/services/tts.py`.

- [ ] **Step 1: Write failing contract tests** — `test_phoneme_to_viseme_maps_all_ipa_classes()`, `test_piper_response_schema_valid()`, `test_s1mini_auth_rejects_missing_secret()`.
- [ ] **Step 2: Run tests to verify failure** — `pytest gpu/tests/test_voice_contracts.py -v`.
- [ ] **Step 3: Implement `gpu/app.py`, `common.py`, `speak_piper.py`, `speak_s1mini.py` and connect HTTP client calls in `backend/services/tts.py`** (including 1.8 s timeout on T1 falling back cleanly before speech starts if cold).
- [ ] **Step 4: Run contract tests + deploy & benchmark spike on Modal**
  - `pytest gpu/tests/test_voice_contracts.py -v` PASS.
  - `modal deploy gpu/app.py`; record measured cold/warm TTFB for both `speak_piper` and `speak_s1mini` in `docs/benchmarks/voice.md` (if `s1mini` warm TTFB > 600 ms, flip default call tier to `t2` Piper and reserve `t1` for text/Telegram!).
- [ ] **Step 5: Commit** — `git commit -m "feat(gpu): add Modal scale-to-zero Piper CPU (with phonemes) and OpenAudio S1-mini endpoints"`

---

#### Task 12: Modal Voice Training Pipeline (`train_voice`: Consent + Piper + RVC v2 + Refs)

**Depends on:** Task 4, Task 11
**Files:**
- Create: `gpu/train_voice.py`, `backend/routers/voice_studio.py`
- Modify: `backend/main.py`
- Test: `backend/tests/test_voice_studio.py`

**Interfaces:**
- `backend/routers/voice_studio.py` (Clerk owner auth required):
  - `GET /api/voice/script` → returns the 240 speech prompts + 12 singing prompts + 1 consent sentence template.
  - `POST /api/voice/takes/presign` `{handle, prompt_id, kind}` → presigned PUT URL to `parame-private` `voice/{handle}/takes/{kind}/{prompt_id}.wav`.
  - `POST /api/voice/takes/confirm` `{handle, prompt_id, kind, r2_key, duration_s, rms_db, peak_db, noise_floor_db}` → stores `voice_takes` row (rejects `peak_db > -0.5` or `duration_s < 1.5` with `422`).
  - `POST /api/voice/train` `{handle}` → verifies ≥ 1 consent take + ≥ 5 min speech takes (recommends 20–30 min); spawns `train_voice` job via `JobManager`, returns `{job_id}`.
  - `GET /api/voice/models/{handle}` → lists versions (`t1_ref`, `t2_piper`, `rvc`, `seed_vc_ref`) + presigned A/B preview clip URLs.
  - `POST /api/voice/activate/{model_id}` → sets `personas.active_voice_version`.
- `gpu/train_voice.py`: `@app.function(gpu="L4", timeout=5400)` — **orchestrates OSS trainers directly (zero custom PyTorch training loops!)**:
  1. **Consent verification gate (`speechbrain/speechbrain`, Apache-2.0):** extracts `ECAPA-TDNN` speaker embedding from `consent.wav` and computes mean cosine similarity against 5 random speech takes; aborts with `consent_mismatch` if cosine `< 0.65`.
  2. **Reference selection:** ranks speech takes by SNR + neutral pitch variance → uploads top 3 (10–15 s each) + transcripts to `voice/{handle}/refs/` (`t1_ref`). Ranks singing takes → uploads cleanest 20 s to `voice/{handle}/refs/sing_ref.wav` (`seed_vc_ref`).
  3. **Piper fine-tune (`OHF-Voice/piper1-gpl` official training CLI, isolated GPL-3.0 worker):** resamples speech to 22.05 kHz, trims silence, `-20 LUFS`, invokes Piper's built-in Lightning/fine-tune CLI from a base English checkpoint (≤ 120 epochs adaptive), exports `model.onnx` + `model.onnx.json` → uploads to `voice/{handle}/piper/v{n}/`.
  4. **RVC v2 training (`IAHispano/Applio`, MIT headless CLI):** if ≥ 3 min singing takes uploaded, invokes Applio's CLI (`preprocess → extract (rmvpe) → train (200 epochs) → index`) directly → uploads `model.pth` + `added.index` to `voice/{handle}/rvc/v{n}/`.
  5. Reports progress stages via HMAC webhook (`consent_check → picking_refs → training_piper → training_rvc → uploading → done`). Also records estimated Modal GPU cents in completion webhook.

- [ ] **Step 1: Write failing tests** — `test_confirm_take_rejects_clipped_audio_422`, `test_train_requires_consent_and_min_speech_duration`, `test_train_requires_owner_jwt`, `test_activate_voice_updates_active_version`.
- [ ] **Step 2: Run tests to verify failure** — `cd backend && pytest tests/test_voice_studio.py -v`.
- [ ] **Step 3: Implement `backend/routers/voice_studio.py` and `gpu/train_voice.py`**.
- [ ] **Step 4: Run tests** — `pytest tests/test_voice_studio.py -v` PASS.
- [ ] **Step 5: Commit** — `git commit -m "feat(voice): add Voice Studio presigned take API and Modal consent/Piper/RVC trainer"`

---

### Layer E — 3D Face Build & Singing Pipelines

#### Task 13: Modal 3D Face Build Pipeline (`build_face`: `aigc3d/LAM` + `@playcanvas/splat-transform`)

**Depends on:** Task 9
**Files:**
- Create: `gpu/build_face.py`, `gpu/THIRD_PARTY.md`
- Modify: `gpu/app.py`
- Test: `gpu/tests/test_face_pipeline.py`

**Interfaces:**
- `build_face(job_id: str, handle: str, photo_key: str, version: int)`: `@app.function(gpu="L4", timeout=600)` — clones **`aigc3d/LAM`** (Apache-2.0, pinned SHA) directly so its output plugs straight into **`gaussian-splat-renderer-for-lam`** with zero custom binary format!
  1. Downloads user's frontal photo from `parame-private` (`photo_key`), runs face crop/alignment check.
  2. Runs `aigc3d/LAM` single-forward-pass inference (weights cached on `parame-weights` Volume) → exports native LAM `.zip` asset (compatible with `aigc3d/LAM_WebRender`) + `iris_occlusion.json`.
  3. If raw exported zip exceeds **6 MB**, invokes **`@playcanvas/splat-transform`** CLI (MIT) to prune low-opacity/excess SH bands and repack cleanly within budget.
  4. Renders a sharp 512×640 neutral studio-lit `preview.webp` (used as LCP poster on `/u/[handle]` and OG cover for songs!).
  5. Uploads `avatars/{handle}/v{version}/head.zip`, `iris_occlusion.json`, and `preview.webp` to **`parame-public`** with `Cache-Control: public, max-age=31536000, immutable`.
  6. Posts HMAC webhook with metrics (`n_splats`, `bytes`, `build_s`, `est_cost_cents`).

- [ ] **Step 1: Write failing tests** — `test_build_face_runs_splat_transform_only_when_over_6mb()`, `test_upload_headers_are_immutable()`, `test_webhook_payload_contains_metrics_and_r2_keys()`.
- [ ] **Step 2: Run tests to verify failure** — `pytest gpu/tests/test_face_pipeline.py -v`.
- [ ] **Step 3: Implement `gpu/build_face.py`** and record pinned commit SHAs in `gpu/THIRD_PARTY.md`.
- [ ] **Step 4: Run tests + single real test build on your front-facing photo** — record likeness verdict + `.zip` size in `docs/benchmarks/face.md`.
- [ ] **Step 5: Commit** — `git commit -m "feat(gpu): integrate aigc3d/LAM face builder with PlayCanvas splat-transform sizing guard"`

---

#### Task 14: Modal Singing Pipeline (`ACE-Step-1.5` + `demucs` + `Applio`/`seed-vc` + `LAM_Audio2Expression`)

**Depends on:** Task 9, Task 12
**Files:**
- Create: `gpu/sing.py`
- Modify: `gpu/app.py`, `gpu/THIRD_PARTY.md`
- Test: `gpu/tests/test_sing_pipeline.py`

**Interfaces:**
- `sing(job_id: str, song_id: str, handle: str, lyrics: str, style_tags: str, duration_s: int, rvc_key: str | None, seed_vc_ref_key: str | None)`: `@app.function(gpu="L4", timeout=600)` — **six battle-tested OSS tools chained via CLI/API**:
  1. `composing`: **`ACE-Music/ACE-Step-1.5`** (MIT, pinned SHA; `duration_s` clamped `20..90` s) → `raw_song.wav` (48 kHz stereo).
  2. `separating`: **`facebookresearch/demucs`** CLI (`demucs -n htdemucs --two-stems=vocals`) → `vocals.wav` + `no_vocals.wav`.
  3. `converting`: if `rvc_key` exists, invokes **`IAHispano/Applio`** headless CLI (`infer`, MIT, `rmvpe`, auto pitch-shift matching target median f0 ± octave); otherwise runs isolated **`Plachtaa/seed-vc`** subprocess (GPL-3.0, archived late 2025 — pinned SHA) using `seed_vc_ref_key`.
  4. `mixing`: time-aligns & mixes `converted_vocals + no_vocals` with light vocal compression & `-14 LUFS` `ffmpeg loudnorm`; encodes `mix.opus` (128 kbps stereo) and `vocals.opus` (64 kbps mono).
  5. `animating`: runs **`aigc3d/LAM_Audio2Expression`** (Apache-2.0, Wav2Vec2 → 52 ARKit coefficients!) directly on `converted_vocals.wav` → emits compact **`expressions.json`** (30 fps quantized to 3 decimals, brotli/gzipped ~40–90 KB for a 60 s song) so the singing face uses **neural ARKit-52 micro-expressions**, not approximate lip flaps!
  6. `aligning`: runs **`SYSTRAN/faster-whisper`** (`small`, MIT, word timestamps) on `converted_vocals.wav` merged back onto original `lyrics` lines → `lyric_timings`.
  7. Uploads `songs/{handle}/{song_id}/{mix.opus, vocals.opus, expressions.json}` to `parame-public` immutable; posts HMAC completion webhook.

- [ ] **Step 1: Write failing tests** — `test_duration_clamped_20_to_90`, `test_prefers_applio_rvc_falls_back_to_seed_vc`, `test_expressions_json_has_52_canonical_arkit_channels`, `test_lyric_alignment_merges_word_timestamps_with_original_lines`, `test_webhook_reports_all_stages`.
- [ ] **Step 2: Run tests to verify failure** — `pytest gpu/tests/test_sing_pipeline.py -v`.
- [ ] **Step 3: Implement `gpu/sing.py` and register in `gpu/app.py`**.
- [ ] **Step 4: Run unit tests + deploy & time one real 60 s song** — record end-to-end time + audio/face check in `docs/benchmarks/sing.md` (target ≤ 90 s on L4).
- [ ] **Step 5: Commit** — `git commit -m "feat(gpu): chain ACE-Step-1.5, Demucs, Applio/Seed-VC, LAM_Audio2Expression, and faster-whisper"`

---

#### Task 15: Songs API, Lyrics Guardrails, Caching & Optional Google Lyria 4 Adapter

**Depends on:** Task 8, Task 9, Task 14
**Files:**
- Create: `backend/services/lyria_api.py`, `backend/routers/songs.py`
- Modify: `backend/main.py`
- Test: `backend/tests/test_songs_api.py`

**Interfaces:**
- `POST /api/songs` `{persona_handle, mood, genre, topic, duration_s?}`:
  - Visitor identity via signed HttpOnly cookie `parame_vid` (falls back to IP hash). Rate limit: **3 new songs/visitor/day** (`429`).
  - `prompt_hash = sha256(handle|mood|genre|normalized_topic|voice_version)`: cache hit returns `200 {song, cached: true}` without spending Modal credits!
  - Budget check: `budget.allow(db, "modal", 8.0)` → `402` `{code: "STUDIO_CLOSED", message: "Monthly GPU studio budget reached — try listening to the gallery!"}`.
  - Generates original lyrics via Gemini (`[Verse]`/`[Chorus]`, ≤ 90 s, strict system rule: **no real artist names, no copyrighted lyrics reproduction**, refuses artist-imitation topic with `400`).
  - Provider switch: `MUSIC_PROVIDER=modal_acestep` (default) spawns `gpu/sing.py`; `MUSIC_PROVIDER=lyria_api` calls `lyria_api.py` (**Google Lyria 4**, paid Gemini API $0.10/req, off by default).
- `GET /api/songs?persona={handle}&limit=20` (public gallery, ordered newest/most played).
- `GET /api/songs/{song_id}` (full song + `mix_url`, `vocals_url`, `expressions_url`, `lyric_timings`; increments `plays` on `POST /api/songs/{song_id}/play`).

- [ ] **Step 1: Write failing tests** — `test_same_prompt_hash_returns_cached_song`, `test_fourth_song_per_visitor_returns_429`, `test_budget_exhausted_returns_402_studio_closed`, `test_rejects_in_the_style_of_artist_prompt`, `test_lyria_adapter_disabled_by_default`.
- [ ] **Step 2: Run tests to verify failure** — `cd backend && pytest tests/test_songs_api.py -v`.
- [ ] **Step 3: Implement `lyria_api.py`, `routers/songs.py`, register in `main.py`**.
- [ ] **Step 4: Run tests** — `pytest tests/test_songs_api.py -v` PASS.
- [ ] **Step 5: Commit** — `git commit -m "feat(songs): add cached, rate-limited Songs API with safety guardrails and Lyria 4 adapter"`

---

#### Task 16: Avatars API (Presign, Build Trigger, Versioning & Rollback)

**Depends on:** Task 4, Task 9, Task 13
**Files:**
- Create: `backend/routers/avatars.py`
- Modify: `backend/main.py`
- Test: `backend/tests/test_avatars_api.py`

**Interfaces:**
- `POST /api/avatars/uploads` (Clerk owner auth) `{handle, content_type}` → `{photo_key, upload_url}` (presigned PUT to `parame-private`, image/jpeg|png|webp only, max 10 MB enforced).
- `POST /api/avatars/build` (Clerk owner auth) `{handle, photo_key}` → creates `avatars` row (`version = max + 1`, `status = 'queued'`), spawns `build_face` job → `{job_id, avatar_id, version}`.
- `POST /api/avatars/{avatar_id}/publish` (Clerk owner auth) → sets `personas.active_avatar_id = avatar_id` (allows instant rollback to any prior `ready` version!).
- `GET /api/avatars/{handle}` (public, edge-cached 60 s) → `{active: {kind, url, iris_url, preview_url, version} | null, fallback_glb_url, versions_count}`.

- [ ] **Step 1: Write failing tests** — `test_upload_rejects_non_image_content_type`, `test_build_and_publish_require_owner_jwt`, `test_get_avatars_returns_active_and_fallback_glb`, `test_publish_allows_rollback_to_older_ready_version`.
- [ ] **Step 2: Run tests to verify failure** — `cd backend && pytest tests/test_avatars_api.py -v`.
- [ ] **Step 3: Implement `backend/routers/avatars.py` and mount in `main.py`**.
- [ ] **Step 4: Run tests** — `pytest tests/test_avatars_api.py -v` PASS.
- [ ] **Step 5: Commit** — `git commit -m "feat(avatars): add versioned face upload, build trigger, and publish/rollback API"`

---

### Layer F — Real-Time Voice Agent & 1 GB Micro Infrastructure

#### Task 17: LiveKit Agents 1.x Worker Rewrite & 1 GB AMD Micro Deployment Configs

**Depends on:** Task 1, Task 8, Task 10
**Files:**
- Rewrite: `agent/main.py`, `agent/requirements.txt`, `agent/Dockerfile`
- Create: `agent/twin_llm.py`, `agent/twin_tts.py`, `agent/tools.py`, `agent/fillers/README.md`
- Create/Move: `infra/docker-compose.yml`, `infra/docker-compose.prod.yml`, `infra/docker-compose.selfhost-lk.yml`, `infra/Caddyfile`, `infra/setup_vm.sh` (replaces root `docker-compose*.yml`, `config/Caddyfile`, `scripts/setup_vm.sh`)
- Test: `agent/tests/test_agent_adapters.py`

**Interfaces:**
- `agent/twin_llm.py`: subclasses `livekit.agents.llm.LLM` / `LLMStream`, streams NDJSON from `POST {API_BASE_URL}/internal/brain/stream` with `X-Internal-Secret`, emits `ChatChunk` tokens, publishes `mood` & `memory` side-events via LiveKit data channel topic `twin.state`. **Zero local LLM, zero duplicate `/api/twin/chat` calls (fixes F2).**
- `agent/twin_tts.py`: subclasses `livekit.agents.tts.TTS` / `ChunkedStream`, calls backend `/api/tts` (or Modal endpoints directly via signed URL) using the **single voice tier chosen at session start**, decodes Ogg/Opus or PCM → pushes real `AudioFrame`s into the room (fixes **F1**!). Plays pre-rendered filler clips (`agent/fillers/{hmm,let_me_check}.ogg`) during tool calls > 350 ms.
- `agent/tools.py`: `@function_tool` functions: `recall_memory(query)`, `show_photo(memory_id)` (publishes `twin.state` photo card), `now_playing()` (calls `/api/spotify/now-playing`), `sing(topic, genre)` (triggers `POST /api/songs`, announces "give me a minute, warming up", streams finished `mix.opus` into the room audio track!), `request_human(reason)` (calls existing takeover alert).
- `agent/main.py`: uses **`AgentSession`**, `silero.VAD.load()`, **`groq.STT(model="whisper-large-v3-turbo")`**, `TwinBrainLLM`, `TwinTTS`, and LiveKit Cloud **`inference.TurnDetector()`** when `LIVEKIT_MODE=cloud` (falls back to VAD endpointing `min_endpointing_delay=0.55` when `selfhosted` — **zero 500 MB local turn-detector RAM on the 1 GB VM!**). Fixes **F3**. Logs turns solely via `POST /internal/logs`. Captures `e2e_ms` / `stt_ms` / `llm_ttft_ms` / `tts_ttfb_ms` and posts to `/internal/latency`.
- `infra/docker-compose.yml`: ONLY `caddy` (`mem_limit: 64m`), `backend` (`mem_limit: 200m`), `agent` (`mem_limit: 280m`). **No `db`, no `livekit` by default.** `infra/docker-compose.selfhost-lk.yml` adds `livekit` (`mem_limit: 128m`) as an opt-in override. `infra/setup_vm.sh` sets 1 GB emergency swap (`vm.swappiness=10`), caps journald `32M`, configures firewall (80, 443; +7881/7882-udp only if selfhost flag passed), starts compose, waits for `/health`.
- Also update `backend/routers/livekit_token.py` to support both LiveKit Cloud & self-hosted URLs and attach explicit agent dispatch metadata (`RoomConfiguration` with `persona_handle`, `session_id`).

- [ ] **Step 1: Write failing tests** in `agent/tests/test_agent_adapters.py`:
  - `test_twin_llm_parses_ndjson_and_strips_mood_from_speech`
  - `test_twin_tts_locks_single_tier_per_session`
  - `test_log_turn_posts_to_internal_logs_never_chat`
  - `test_compose_has_no_db_or_livekit_by_default_and_memory_limits_under_560m`
- [ ] **Step 2: Run tests to verify failure** — `cd agent && pytest -v`.
- [ ] **Step 3: Implement `twin_llm.py`, `twin_tts.py`, `tools.py`, rewrite `main.py` & `requirements.txt` (`livekit-agents~=1.2`, `livekit-plugins-silero`, `livekit-plugins-groq`, drop `google-generativeai`), create `infra/*` files**.
- [ ] **Step 4: Run tests + verify container RSS locally with `docker stats --no-stream`** (assert `backend + agent + caddy` RSS sum `< 400 MB` idle, `< 500 MB` during a live call!).
- [ ] **Step 5: Commit** — `git commit -m "feat(agent,infra): rewrite voice agent on livekit-agents 1.x for LiveKit Cloud and 1GB VM"`

---

### Layer G — Browser Audio/WASM Runtime & Dual 3D Renderers

#### Task 18: `@met4citizen/headaudio` Integration, `twin-core` Loader & Unified `VoiceBus`

**Depends on:** Task 5, Task 6
**Files:**
- Create: `frontend/lib/twin/wasm-loader.ts`, `frontend/lib/twin/voice-bus.ts`, `frontend/scripts/copy-wasm.mjs`
- Test: `frontend/__tests__/voice-bus.test.ts`

**Interfaces:**
- Installs **`@met4citizen/headaudio`** (MIT) — directly reuses its battle-tested MFCC AudioWorklet viseme detector instead of writing a custom FFT/MLP worklet from scratch!
- `wasm-loader.ts`: `loadTwinCore(): Promise<TwinCoreExports>` (singleton lazy fetch of `/wasm/twin_core_bg.wasm` ≤ 120 KB gz, copied from `twin-core/pkg/` in `prebuild`).
- `voice-bus.ts`:
  - `class VoiceBus`:
    - `unlock(): Promise<void>` (resumes `AudioContext` on first user gesture; registers `HeadAudio` AudioWorklet once)
    - `playSentence(audio: ArrayBuffer, mimeType: string, phonemes?: PhonemeEvent[]): Promise<void>` (queues gaplessly, loads `phonemes` into `ExpressionTimeline` when T2 Piper provides them, otherwise lets `HeadAudio` drive visemes with a **40 ms speaker DelayNode** so visual lips lead heard sound!)
    - `attachRemoteTrack(track: MediaStreamTrack): void` (routes LiveKit WebRTC remote audio through `HeadAudio` → 40 ms delay → speakers!)
    - `detachRemoteTrack(): void`
    - `playSong(mixUrl: string, vocalsUrl: string, expressionsUrl?: string): Promise<SongHandle>` (`SongHandle = { play, pause, seek, getCurrentTimeMs, durationMs, dispose }`; **mix** plays through speakers, **`expressions.json`** from `LAM_Audio2Expression` drives exact neural ARKit-52 frames synced to `ctx.currentTime`, falling back to silent `vocalsUrl` → `HeadAudio` if `expressionsUrl` is absent!)
    - `interrupt(): void` (aborts queued sentence playback immediately)
    - `onFrame(cb: (f: LipSyncFrame) => void): () => void`
    - `onPlaybackState(cb: (state: "idle"|"speaking"|"singing") => void): () => void`

- [ ] **Step 1: Write failing tests** — `test_play_sentence_queues_and_interrupt_clears_queue`, `test_song_prefers_expressions_json_falls_back_to_silent_vocals`, `test_delay_node_set_to_40ms`.
- [ ] **Step 2: Run tests to verify failure** — `cd frontend && npm test -- voice-bus.test.ts`.
- [ ] **Step 3: Install `@met4citizen/headaudio` and implement `wasm-loader.ts`, `voice-bus.ts`, and `copy-wasm.mjs`**.
- [ ] **Step 4: Run tests & verify typecheck** — `npm test -- voice-bus.test.ts && npm run typecheck`.
- [ ] **Step 5: Commit** — `git commit -m "feat(frontend): integrate @met4citizen/headaudio with VoiceBus and twin-core timeline loader"`

---

#### Task 19: `FaceRenderer` Interface, `TalkingHead`-Mapped Mesh Renderer & `LAM_WebRender` Splat Renderer

**Depends on:** Task 6
**Files:**
- Create: `frontend/lib/twin/renderer.ts`, `frontend/lib/twin/mesh-renderer.ts`, `frontend/lib/twin/splat-renderer.ts`
- Test: `frontend/__tests__/renderers.test.ts`

**Interfaces:**
- `renderer.ts`:
  - `export interface FaceFrame { blendshapes: Float32Array; /*52*/ head: Float32Array; /*4 quat*/ eyeL: Float32Array; /*2*/ eyeR: Float32Array; /*2*/ }`
  - `export interface AvatarAsset { kind: "splat" | "glb"; url: string; irisUrl?: string; previewUrl?: string; }`
  - `export interface FaceRenderer { load(asset: AvatarAsset, signal: AbortSignal): Promise<void>; apply(frame: FaceFrame): void; resize(w: number, h: number, dpr: number): void; render(): void; stats(): { fps: number; drawMs: number; splats?: number }; dispose(): void; }`
- `mesh-renderer.ts`: Three.js GLB renderer refactored from `AvatarStage.jsx` (**fixes F4!** — created once, zero teardown on mood/call changes!), reusing **`met4citizen/TalkingHead`'s MIT morph-target name/curve mapping** for ARKit-52 compatibility across Avaturn & Ready Player Me GLBs. Warm neutral studio key/rim/fill lighting, `PMREMGenerator` neutral softbox env, ACES Filmic tone mapping.
- `splat-renderer.ts`: lazy-loaded (`import()`) thin wrapper directly over **`gaussian-splat-renderer-for-lam`** (**`aigc3d/LAM_WebRender`**, MIT — also benchmarkable against `@myned-ai/gsplat-flame-avatar-renderer` if needed). Loads the native LAM `.zip` + `iris_occlusion.json` exported by Task 13 straight into `GaussianSplatRenderer.getInstance(el, url)` and feeds `FaceFrame` 52 ARKit weights + head/eye rotations every frame.

- [ ] **Step 1: Write failing tests** — `test_mesh_renderer_maps_all_52_arkit_names_without_throw`, `test_mesh_renderer_apply_does_not_recreate_webgl_context`, `test_splat_renderer_is_lazy_imported_not_in_main_bundle`, `test_abort_signal_cancels_asset_fetch_and_disposes`.
- [ ] **Step 2: Run tests to verify failure** — `cd frontend && npm test -- renderers.test.ts`.
- [ ] **Step 3: Install `gaussian-splat-renderer-for-lam` (pinned) and implement `renderer.ts`, `mesh-renderer.ts`, `splat-renderer.ts`**.
- [ ] **Step 4: Run tests & typecheck** — `npm test -- renderers.test.ts && npm run typecheck`.
- [ ] **Step 5: Commit** — `git commit -m "feat(3d): wrap gaussian-splat-renderer-for-lam and persistent TalkingHead-mapped mesh renderer"`

---

#### Task 20: Capabilities Probe, Adaptive DPR & `<TwinStage />` Component

**Depends on:** Task 3, Task 18, Task 19
**Files:**
- Create: `frontend/lib/twin/capabilities.ts`, `frontend/components/twin/TwinStage.tsx`, `frontend/components/twin/VuRibbon.tsx`, `frontend/components/twin/TelemetryStrip.tsx`
- Delete: `frontend/components/AvatarStage.jsx`
- Test: `frontend/__tests__/capabilities.test.ts`

**Interfaces:**
- `capabilities.ts`:
  - `pickRendererKind(hasSplatAsset: boolean, opts?: { force?: "splat"|"mesh" }): "splat" | "mesh"`
  - Checks WebGL2 availability, `navigator.deviceMemory` (`< 3` → mesh), `navigator.connection?.saveData` (true → mesh), cached probe result in `localStorage("parame:renderer")`, and respects URL `?renderer=mesh|splat`.
- `TwinStage.tsx` props: `{ asset: AvatarAsset; fallbackGlbUrl: string; animator: AnimatorHandle; energy: number; mode: ModeName; showTelemetry?: boolean; onRendererStats?: (s) => void; className?: string }`:
  - Immediately renders `previewUrl` WebP `<img>` (`priority`, `fetchPriority="high"`) as LCP element inside `<ReticleFrame />`.
  - Streams WASM + chosen `FaceRenderer` asynchronously; cross-fades cleanly (`180ms`) once first frame renders.
  - Runs single `requestAnimationFrame` loop: `animator.tick(now, frameBuf) → renderer.apply(frame) → renderer.render()`.
  - Adaptive DPR: drops DPR down to `1.0` if rolling 60-frame avg > `22 ms`; triggers **mid-session automatic fallback to `mesh-renderer`** if rolling fps `< 24` for `3.0 s` continuously.
  - Cursor/touch gaze tracking (throttled), `prefers-reduced-motion` forwarded to `animator.setReducedMotion`.
  - Renders `<VuRibbon energy={energy} mode={mode} />` directly beneath the reticle.

- [ ] **Step 1: Write failing tests** — `test_no_webgl2_forces_mesh`, `test_save_data_forces_mesh`, `test_low_fps_3s_triggers_fallback_callback`, `test_mood_and_mode_changes_never_remount_canvas`.
- [ ] **Step 2: Run tests to verify failure** — `cd frontend && npm test -- capabilities.test.ts`.
- [ ] **Step 3: Implement `capabilities.ts`, `TwinStage.tsx`, `VuRibbon.tsx`, `TelemetryStrip.tsx`, delete `AvatarStage.jsx`**.
- [ ] **Step 4: Run tests & typecheck** — `npm test -- capabilities.test.ts && npm run typecheck`.
- [ ] **Step 5: Commit** — `git commit -m "feat(twin): add TwinStage with LCP poster, adaptive DPR, live VU ribbon, and mesh fallback"`

---

### Layer H — Surfaces, Studios & Omnichannel Flows

#### Task 21: Rebuild `/u/[username]` Twin Experience Page (Talk · Type · Sing · Memories)

**Depends on:** Task 3, Task 8, Task 15, Task 17, Task 20
**Files:**
- Modify: `frontend/app/u/[username]/page.tsx` (edge-cached Server Component SSR fetching public persona + active avatar metadata), `frontend/lib/api.ts` (add `chatStream`, `avatars`, `songs`, `voiceWarm`, `memories`), `frontend/components/PublicTwinClient.tsx` (thin orchestrator composing twin components)
- Create: `frontend/components/twin/{Captions,Dock,ChatPanel,SingPanel,SongPlayer,MemoryCard,MemoryDrawer}.tsx`, `frontend/lib/twin/visitor.ts`
- Test: `frontend/__tests__/public-twin.test.tsx`

**Interfaces:**
- `api.chatStream(req, onEvent: (ev: StreamEvent) => void, signal: AbortSignal): Promise<void>` (incremental SSE parser handling chunk boundaries, `token`, `mood`, `memory`, `sentence`, `done`, `error`).
- `PublicTwinClient` behaviors:
  - **Talk:** calls `api.getLivekitToken(username)` → connects real `livekit-client` `Room` (fixes **F6**!; borrows room/transcription hook patterns from **`livekit-examples/agent-starter-react`**, MIT), publishes microphone track, attaches remote agent audio track via `voiceBus.attachRemoteTrack()`, subscribes to `twin.state` data channel (`mode`, `mood`, `intensity`, `photo`) and LiveKit transcription stream for live captions. Debounced `api.voiceWarm(username)` fires once on page mount / Dock Talk hover (max once per 5 min).
  - **Type:** streams tokens into `ChatPanel` + live bottom `Captions`; auto-plays each sentence's audio through `voiceBus.playSentence` when user has interacted ("Speak replies" toggle on by default after first click). Twin looks slightly down-right toward the chat input while you type (`Mode::Listening`).
  - **Sing:** `SingPanel` (mood/genre chips + topic field + duration slider `30–90 s`), opens SSE `/api/jobs/{id}/events` with real staged narrative (`writing lyrics → composing → splitting stems → finding my voice → animating → mixing`), then `SongPlayer` runs `voiceBus.playSong(mixUrl, vocalsUrl, expressionsUrl)` with `Mode::Singing` neural `LAM_Audio2Expression` ARKit-52 playback and word-level karaoke highlighting + share link copy. Handles `402 STUDIO_CLOSED` gracefully.
  - **Memories:** `MemoryCard` pops smoothly beside the reticle when RAG returns a photo; hovering it offers a prompt chip ("Ask about Kyoto '25"). `MemoryDrawer` lets visitors browse public memories.
  - **Presence & honesty:** discreet `AI TWIN` chip in header; signed returning-visitor cookie (`parame_vid`) greets returning visitors once ("Back again — want to pick up where we left off?"); 20 s idle gentle prompt nudge. Full keyboard navigation (`T` talk, `M` mute, `Space` stop/interrupt, `Esc` close panel).

- [ ] **Step 1: Write failing tests** — `test_chat_stream_parser_handles_split_chunks`, `test_talk_connects_livekit_room_and_attaches_track`, `test_stop_button_interrupts_voicebus_and_aborts_sse`, `test_studio_closed_402_renders_friendly_notice`, `test_ai_disclosure_always_visible`.
- [ ] **Step 2: Run tests to verify failure** — `cd frontend && npm test -- public-twin.test.tsx`.
- [ ] **Step 3: Implement `api.ts` additions, `visitor.ts`, modular twin components, SSR `u/[username]/page.tsx`, and refactor `PublicTwinClient.tsx`**.
- [ ] **Step 4: Run tests, typecheck & lint** — `npm test && npm run typecheck && npm run lint`.
- [ ] **Step 5: Commit** — `git commit -m "feat(twin-ui): rebuild /u/[username] with real LiveKit calls, SSE voice chat, singing, and CALIPER UI"`

---

#### Task 22: Landing Page Redesign, Shareable Song Page & Honest Metrics

**Depends on:** Task 3, Task 8, Task 15, Task 21
**Files:**
- Modify: `frontend/app/page.jsx` → `frontend/app/page.tsx`, `frontend/app/about/page.tsx`, `frontend/app/docs/page.tsx`
- Create: `frontend/app/u/[username]/songs/[id]/page.tsx` (SSR shareable song page with OG metadata + cover image)
- Test: `frontend/__tests__/landing-honesty.test.tsx`

**Interfaces:**
- Landing page (`/`):
  - Asymmetric split hero: headline + live measured p50/p95 from `GET /api/metrics/public` (shows `"LIVE BENCHMARK COLLECTING"` if `< 10` samples — **never hardcoded fake numbers**) + Signal CTA **"Talk to Harshal"** (`/u/harshal?action=talk`) + ghost **"Build yours"** (`/dashboard/onboarding`) + embedded live idle `TwinStage` (poster LCP → lazy splat/mesh).
  - Three machined technical chapters (`01 FACE / LAM`, `02 VOICE / S1·PIPER`, `03 SING / ACE+RVC`) using real repo artifacts & real playable gallery songs from `GET /api/songs?persona=harshal&limit=4`.
  - Removes ALL fabricated testimonials (Alex Rivera, Elena Rostova, Marcus Chen, David Kim) and `"sub-450ms"` / `"15-second clone"` claims (**fixes F9**).
- `/u/[username]/songs/[id]/page.tsx`: OpenGraph card (preview face + song title + duration), full `SongPlayer` + optional mini twin singing along, Play counter increment.

- [ ] **Step 1: Write failing test** asserting landing page contains zero occurrences of `"Alex Rivera"`, `"Elena Rostova"`, `"sub-450ms"`, `"15-second"`, and zero blue/violet classes; verifies `songs/[id]/page.tsx` emits `og:title` and `og:audio`.
- [ ] **Step 2: Run test to verify failure** — `cd frontend && npm test -- landing-honesty.test.tsx`.
- [ ] **Step 3: Implement `page.tsx`, update `about/page.tsx` & `docs/page.tsx` to CALIPER, create `songs/[id]/page.tsx`**.
- [ ] **Step 4: Run test, typecheck & build** — `npm test -- landing-honesty.test.tsx && npm run typecheck`.
- [ ] **Step 5: Commit** — `git commit -m "feat(pages): redesign landing with live twin and honest metrics; add shareable song pages"`

---

#### Task 23: Voice Studio (`/dashboard/voice`) & Face Studio (`/dashboard/face`)

**Depends on:** Task 3, Task 12, Task 16, Task 20
**Files:**
- Create: `frontend/lib/twin/wav-encoder.ts`, `frontend/lib/twin/face-qa.ts`, `frontend/app/dashboard/voice/page.tsx`, `frontend/app/dashboard/face/page.tsx`
- Modify: `frontend/components/VoiceRecorder.jsx` (deprecate/remove after migration), `frontend/components/AvaturnCreator.jsx` (restyled as fallback mesh builder tab inside Face Studio)
- Test: `frontend/__tests__/wav-encoder-and-qa.test.ts`

**Interfaces:**
- `wav-encoder.ts`:
  - `encodeMonoWav16(samples: Float32Array, sampleRate: number): Blob` (writes valid 44-byte RIFF/WAVE header, PCM16 LE — **fixes F14**!)
  - `analyzeTake(samples: Float32Array, sampleRate: number): { durationS: number; rmsDb: number; peakDb: number; noiseFloorDb: number; clipped: boolean; tooQuiet: boolean; noisyRoom: boolean }`
- `face-qa.ts`:
  - Runs MediaPipe Face Landmarker (`@mediapipe/tasks-vision`, lazy-imported only on `/dashboard/face`) in-browser + Laplacian sharpness variance on face crop + mean luma check.
  - Returns `{ ok: boolean; checks: { singleFace, yawDeg, pitchDeg, rollDeg, sharpness, exposure, eyeOpenness }; warnings: string[] }`. Gate thresholds: `|yaw|,|pitch|,|roll| < 10°`, `sharpness >= 80`, `exposure in [70, 210]`, single face detected.
- `/dashboard/voice`: teleprompter (Consent → 240 Speech → 12 Singing), live Hardware VU + clipping LED (`#FF5C5C`) + noise-floor warning (`#F0B429`), per-take redo, direct R2 PUT progress, **Train Voice** trigger + SSE job stages, **A/B Player** comparing Real vs T1 vs T2, version history + Activate.
- `/dashboard/face`: camera capture OR file upload → live MediaPipe reticle overlay turning green (`#78C864`) when all 6 checks pass → presigned PUT → SSE build progress → interactive live `TwinStage` preview with ARKit expression sliders (`jawOpen`, `smile`, `blink`, `browUp`) → **Publish** / rollback older version; secondary tab keeps Avaturn GLB mesh builder as fallback.

- [ ] **Step 1: Write failing tests** — `test_encode_mono_wav16_writes_valid_riff_header`, `test_analyze_take_flags_clipping_and_quiet_audio`, `test_face_qa_rejects_turned_head_and_blur`.
- [ ] **Step 2: Run tests to verify failure** — `cd frontend && npm test -- wav-encoder-and-qa.test.ts`.
- [ ] **Step 3: Implement `wav-encoder.ts`, `face-qa.ts`, `/dashboard/voice/page.tsx`, `/dashboard/face/page.tsx`, restyle `AvaturnCreator.jsx`**.
- [ ] **Step 4: Run tests & typecheck** — `npm test -- wav-encoder-and-qa.test.ts && npm run typecheck`.
- [ ] **Step 5: Commit** — `git commit -m "feat(studios): build Voice Studio (real WAV + teleprompter + A/B) and Face Studio (MediaPipe QA + publish)"`

---

#### Task 24: Omnichannel Hardening, Memory Vault CRUD & Functional Live Takeover

**Depends on:** Task 4, Task 8, Task 10
**Files:**
- Create: `backend/routers/memories.py`, `backend/routers/takeover.py`
- Modify: `backend/routers/omnichannel.py`, `backend/routers/email.py`, `backend/main.py`, `frontend/app/dashboard/takeover/[sessionId]/page.tsx`
- Delete: `backend/services/rag_engine.py` (shim no longer needed)
- Test: `backend/tests/test_omnichannel_memories_takeover.py`

**Interfaces:**
- `omnichannel.py` (**fixes F12, F13**):
  - Verifies Telegram `X-Telegram-Bot-Api-Secret-Token`, WhatsApp HMAC `X-Hub-Signature-256`, Discord Ed25519 signature (`401` on invalid when configured).
  - Resolves persona per bot/phone mapping (`social_links->>'telegram_bot_username'` / env default, never passing `"default"` string into UUID `id` column!).
  - Fixes duplicate Telegram `getFile` call; generates voice note replies via `TTSRouter` (your cloned voice!) instead of hardcoded Edge-TTS; uses `TwinBrain` instead of inline `gemini-2.0-flash`.
- `memories.py` (Clerk owner auth for writes, public read filtered by `is_public`):
  - `GET /api/memories?handle=&q=`, `POST /api/memories` (uploads optional photo to R2 `parame-public`, computes real `gemini-embedding-001` 768-dim vector), `DELETE /api/memories/{id}`.
- `takeover.py` + `takeover/[sessionId]/page.tsx` (**fixes F16**):
  - `GET /api/takeover/{session_id}` (owner auth, returns session + conversation history), `POST /api/takeover/{session_id}/message` (sends human reply + logs `sender_type='human_takeover'` + pushes to web/Telegram/WhatsApp channel), `POST /api/takeover/{session_id}/release` (resumes AI autopilot).
  - Frontend page actually joins LiveKit room via `livekit-client`, publishes human mic (driving visitor's twin face via the same `VoiceBus` AudioWorklet!), and sends real text replies.

- [ ] **Step 1: Write failing tests** — `test_telegram_bad_secret_401`, `test_telegram_voice_fetches_getfile_once`, `test_resolve_persona_never_queries_uuid_with_default_string`, `test_memory_create_embeds_and_stores`, `test_takeover_release_requires_owner_jwt`.
- [ ] **Step 2: Run tests to verify failure** — `cd backend && pytest tests/test_omnichannel_memories_takeover.py -v`.
- [ ] **Step 3: Implement `memories.py`, `takeover.py`, harden `omnichannel.py` & `email.py`, remove `rag_engine.py`, wire `takeover/[sessionId]/page.tsx`**.
- [ ] **Step 4: Run tests** — `pytest tests/test_omnichannel_memories_takeover.py -v` PASS.
- [ ] **Step 5: Commit** — `git commit -m "feat(omnichannel): verify webhook signatures, route replies via TwinBrain/TTSRouter, wire Memory Vault & Takeover"`

---

#### Task 25: Dashboard Rebuild, Onboarding Flow & Personality Lab

**Depends on:** Task 3, Task 23, Task 24
**Files:**
- Modify: `frontend/app/dashboard/page.tsx`, `frontend/app/dashboard/onboarding/page.tsx`
- Create: `frontend/app/dashboard/memories/page.tsx`, `frontend/app/dashboard/songs/page.tsx`, `frontend/components/dashboard/Sidebar.tsx`, `frontend/components/dashboard/BudgetMeter.tsx`
- Test: `frontend/__tests__/dashboard-budget.test.tsx`

**Interfaces:**
- `Sidebar`: crisp 220px obsidian rail (`Overview · Face Studio · Voice Studio · Memory Vault · Personality · Songs · Channels`). Mobile collapses to top segmented drawer.
- `Overview`: real counts (conversations, songs, memories), active face/voice versions, live measured latency card, **`BudgetMeter`** (Modal spend vs `MODAL_BUDGET_CENTS`, `--state-live` < 75%, `--state-warn` 75–89%, `--state-error` ≥ 90% with explicit "HD voice & singing paused; T2/T3 calls stay online").
- `Personality` tab: trait sliders (`humor`, `formality`, `verbosity`), system prompt editor, **Live Sample Preview** hitting `POST /api/twin/chat` with unsaved draft traits so creators feel changes immediately.
- `Onboarding`: connects directly to the real `POST /api/personas` (Clerk-authenticated), links smoothly into Face Studio & Voice Studio (skip allowed — starts on default GLB + T3 Edge-TTS immediately).
- Restyles all `components/ui/*` primitives (`button`, `card`, `input`, `badge`, `tabs`, `slider`, `modal`) to CALIPER tokens (no rounded-full SaaS defaults, no amber/gold leftovers).

- [ ] **Step 1: Write failing test** — `test_budget_meter_color_states_74_75_90_percent`, `test_onboarding_calls_post_personas`.
- [ ] **Step 2: Run test to verify failure** — `cd frontend && npm test -- dashboard-budget.test.tsx`.
- [ ] **Step 3: Implement dashboard sidebar, budget meter, overview, memories, songs, personality preview, onboarding, and `components/ui/*` CALIPER restyle**.
- [ ] **Step 4: Run tests, lint, typecheck & OpenNext build** — `cd frontend && npm test && npm run lint && npm run typecheck && npm run build:cloudflare`.
- [ ] **Step 5: Commit** — `git commit -m "feat(dashboard): rebuild Operate dashboard, onboarding, budget meter, and CALIPER UI primitives"`

---

### Layer I — Telemetry, Benchmarking & Gated Custom Renderer

#### Task 26: Bench Lab Page, Headless Voice Latency Harness, Lighthouse Budgets & Full Acceptance

**Depends on:** Task 17, Task 22, Task 24, Task 25
**Files:**
- Create: `frontend/app/lab/bench/page.tsx`, `tools/latency_bench.py`, `frontend/playwright/twin.spec.ts`, `frontend/lighthouserc.json`
- Modify: `.github/workflows/ci.yml`
- Test: Playwright E2E + `tools/latency_bench.py`

**Interfaces:**
- `/lab/bench`: renders current active avatar for 20 s running a deterministic scripted ARKit expression sweep; displays device UA, WebGL2 info, chosen renderer (`splat` vs `mesh`), `fps` p50/p10, `drawMs` p50/p95, LAM `.zip` byte size, WASM gzipped size, and lets you force `?renderer=mesh|splat` for A/B checks.
- `tools/latency_bench.py`: headless LiveKit client joins a test room, streams 20 recorded spoken questions (or 50 with `--full`), records exact end-of-speech → first non-silent agent audio packet, prints `p50 / p95 / p99`, posts summary to `/internal/latency`, exits non-zero if `p50 > 1200` or `p95 > 2000`.
- `frontend/playwright/twin.spec.ts`: smoke verifies `/`, `/u/harshal` (AI disclosure present, Dock Talk/Type/Sing/Memories interactive, Type streams SSE response mocked, no console errors, no `blue|violet|purple` computed accent colors).
- `frontend/lighthouserc.json`: asserts LCP `<= 2000ms` and initial script transfer `<= 184320` bytes gz on `/u/harshal`.

- [ ] **Step 1: Write `twin.spec.ts` and `lighthouserc.json`** (asserting budgets from Global Constraints).
- [ ] **Step 2: Run Playwright against dev server** to confirm baseline gaps, then fix any regressions uncovered.
- [ ] **Step 3: Implement `/lab/bench/page.tsx` and `tools/latency_bench.py`**.
- [ ] **Step 4: Run complete automated suite + real harnesses:**
  ```bash
  cd twin-core && cargo test && wasm-pack build --target web --release
  cd ../backend && pytest -q
  cd ../agent && pytest -q
  cd ../frontend && npm run lint && npm run typecheck && npm test && npx playwright test
  python tools/latency_bench.py --handle harshal --turns 20
  ```
- [ ] **Step 5: Commit** — `git commit -m "test(perf): add /lab/bench, LiveKit latency harness, Playwright E2E, and Lighthouse budgets"`

---

#### Task 27 (Gated — Execute ONLY If Task 26 `/lab/bench` Misses ≥ 45 fps Desktop or ≥ 30 fps Mid Android)

**Depends on:** Task 26
**Files:**
- Create: `twin-core/src/splat/{mod,deform,sort}.rs`, `frontend/lib/twin/webgpu-splat-renderer.ts`
- Modify: `frontend/lib/twin/capabilities.ts`

**Interfaces:**
- Moves FLAME LBS + sparse ARKit expression deformation into SIMD WASM (`twin-core/src/splat/deform.rs`) and 16-bit radix depth sort into a Web Worker (incremental re-sort only when camera/head angle deltas exceed `1.5°`).
- Implements the exact `FaceRenderer` interface via WGSL instanced quads (WebGPU) with WebGL2 fallback — **zero changes to `TwinStage`, `VoiceBus`, or any UI component**.

- [ ] **Step 1: Confirm trigger** — only proceed if `/lab/bench` recorded `p50 fps < 45` desktop or `< 30` mid Android, or relighting/depth-of-field is explicitly requested.
- [ ] **Step 2: Write failing deformation/sort tests** in `twin-core/tests/splat.rs` (front-to-back order strictly monotonic, unchanged view skips re-sort).
- [ ] **Step 3: Implement `splat/` and `webgpu-splat-renderer.ts`, wire preference into `capabilities.ts`**.
- [ ] **Step 4: Re-run `/lab/bench`** and confirm target fps + `twin-core.wasm` gz ≤ 300 KB.
- [ ] **Step 5: Commit** — `git commit -m "feat(3d): add custom Rust SIMD + WebGPU Gaussian splat renderer"`

---

## Review Focus (Uncovered Failure Modes & Pinned Edge Cases)

Five real-world conditions most likely to bite users, each explicitly pinned to an owning task's tests:

1. **Neon scale-to-zero cold start (`500–1000 ms`) blocking `/u/harshal` LCP** — edge SSR `Cache-Control: s-maxage=60, stale-while-revalidate=300` on public persona & avatar GETs ensures the page renders instantaneously from Cloudflare edge cache even while Neon sleeps (Task 4, Task 21, Task 26 Lighthouse test).
2. **Browser autoplay blocking TTS replies or LiveKit audio on iOS Safari / Chrome** — `VoiceBus.unlock()` binds to the first pointer/key gesture; if audio is blocked, Captions still stream and a crisp non-intrusive `"Enable voice"` chip prompts one tap without throwing unhandled rejections (Task 18, Task 21).
3. **1 GB VM OOM during concurrent calls or big photo/audio uploads** — large uploads go **directly browser → R2 via presigned PUT** (never through FastAPI RAM!), FastAPI stays `--workers 1` with `mem_limit: 200m`, agent runs zero local turn-detector/TTS models (`mem_limit: 280m`), and `docker stats` check is verified during Task 17.
4. **LLM / Modal cold-start silence or timeout during a live voice call** — if T1 `speak_s1mini` isn't warm within `1.8 s`, the session locks to T2 `speak_piper` CPU (or T3 if budget capped) *before* speaking the first sentence, while short pre-rendered fillers bridge tool calls > `350 ms` (Task 10, Task 11, Task 17).
5. **Corrupt/fake WAV headers or loud clipped singing takes ruining voice training** — `wav-encoder.ts` encodes real 16-bit mono PCM16 RIFF WAVs (replacing Chromium's WebM labeled as WAV), and `voice_studio.py` + `analyzeTake()` reject clipped (`> -0.5 dBFS`) or tiny (`< 1.5 s`) takes before upload/training (Task 12, Task 23).

---

## $0 Monthly Cost & Capacity Ledger

| Service | Free Allowance (verified Dec 2026) | Expected Personal Showcase Load | Over-Limit Behavior |
|---|---|---|---|
| **Cloudflare Workers + OpenNext** | 100k req/day | < 5k req/day | Cached static/edge SSR |
| **Cloudflare R2** | 10 GB standard, 1M Class A / 10M Class B, **$0 egress** | ~1.5–4 GB (models, takes, LAM `.zip`, songs, `expressions.json`) | Lifecycle prunes unused TTS cache > 30 d |
| **Neon Serverless Postgres** | **1 GB/project**, 100 CU-hours/mo, scale-to-zero | < 120 MB (`halfvec(768)` embeddings) | Compute sleeps at 5 min idle |
| **Oracle AMD Micro VM** | 1 OCPU / 1 GB RAM, always free | Caddy + FastAPI + outbound agent (~465 MB) | 1 GB emergency swap; uploads bypass VM |
| **LiveKit Cloud Build** | **1,000 agent min/mo**, 5,000 WebRTC min/mo, 5 concurrent | ~50–500 min/mo | Hard cap (no surprise bill); toggle `docker-compose.selfhost-lk.yml` |
| **Modal Starter** | **$30/mo credits** (T4 ~$0.54/h, L4 ~$0.74/h, per-second) | Face build ~$0.03–0.06 · Voice train ~$0.40–0.80 once · Song ~$0.03–0.08 · Piper CPU ~$0.01/active hr | `budget.py` disables T1/sing at 90% ($22.50–$27.00); T2/T3 keep calls alive |
| **Gemini 2.5 Flash + Embedding** | AI Studio free tier rate limits *(note: free tier may log inputs for improvement)* | Low-volume chat + RAG | Auto-fallback to Groq `llama-3.3-70b-versatile` on 429/5xx |
| **Groq Whisper Turbo / Llama** | Free tier rate limits | STT + fallback LLM | Graceful caption-only fallback on 429 |
| **Clerk** | 10k MAU | < 100 MAU | — |
| **Fish Audio S2 / Google Lyria 4** | *Optional adapters — OFF by default* | $0 (unless key + env enabled; Fish offers `s2.1-pro-free` prototyping tier; Lyria 4 = $0.10/req) | Feature-flagged cleanly |

---

## Manual End-to-End Acceptance Checklist (After Task 26)

1. **Security:** Confirm old Clerk secret is revoked; `wrangler.jsonc` & git HEAD contain zero secrets; `PUT /api/personas/harshal` without JWT returns `401`.
2. **1 GB VM health:** Run `free -h` and `docker stats --no-stream` during an active voice call — used RAM `< 600 MB`, swap usage `< 50 MB`.
3. **Face:** Upload your sharp front-facing photo in `/dashboard/face` → all 6 MediaPipe checks turn green → build completes → preview looks like you → **Publish** → `/u/harshal` renders your 3D head cleanly on desktop & phone (and `?renderer=mesh` switches cleanly).
4. **Voice:** Record consent + 20–30 min speech + 5 min singing in `/dashboard/voice` → train completes → A/B player sounds like you → start a voice call on `/u/harshal`: speaks in your voice, barge-in interrupts immediately, lips track exact heard audio.
5. **Chat & Memory:** Type a question about Kyoto/projects → tokens stream immediately, face speaks sentence-by-sentence, memory photo card appears, hovering prompts a follow-up.
6. **Sing:** Create `"late-night coding"` lo-fi song → finishes ≤ 90 s → face sings in your voice with word-level karaoke highlighting → shareable `/u/harshal/songs/[id]` link opens with OG cover.
7. **Omnichannel & Takeover:** Send a Telegram voice note → receive a voice-note reply in your voice. Send `"I want to hire you"` → Telegram alert opens `/dashboard/takeover/[id]` → connect & talk live.
8. **Budget Degradation:** Set `MODAL_BUDGET_CENTS=1` → voice calls still work cleanly (T2/T3 fallback); Sing displays the honest `"Studio closed"` notice.
9. **Visual Audit:** Inspect desktop (1440×900) and mobile (390×844) screenshots of `/`, `/u/harshal`, `/dashboard/voice`, `/dashboard/face` — zero blue/violet/purple anywhere, crisp Obsidian Matte + Signal Vermilion instrument feel, readable contrast.
