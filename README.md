<div align="center">
  <img src="docs/assets/parame-hero.svg" alt="ParaMe — open-source 3D AI digital twin platform" width="100%" />
</div>

<br/>

<div align="center">

**Your face. Your voice. Your memory. Online forever.**

ParaMe is an open-source platform for building a photorealistic, real-time 3D AI digital twin
that talks, sings, remembers your story, and represents you across the web and messaging apps.

[![CI](https://github.com/harshalsp07/ParaMe/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/harshalsp07/ParaMe/actions/workflows/ci.yml)
[![Last commit](https://img.shields.io/github/last-commit/harshalsp07/ParaMe?style=flat-square&color=FF4A1C)](https://github.com/harshalsp07/ParaMe/commits/main)
[![Stars](https://img.shields.io/github/stars/harshalsp07/ParaMe?style=flat-square&color=FF4A1C)](https://github.com/harshalsp07/ParaMe/stargazers)
![Next.js 15](https://img.shields.io/badge/Next.js-15-000000?style=flat-square&logo=nextdotjs)
![React 19](https://img.shields.io/badge/React-19-149ECA?style=flat-square&logo=react&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-0.115-009688?style=flat-square&logo=fastapi&logoColor=white)
![Rust + WASM](https://img.shields.io/badge/Rust-WASM-000000?style=flat-square&logo=rust&logoColor=white)
![Postgres + pgvector](https://img.shields.io/badge/PostgreSQL-pgvector-4169E1?style=flat-square&logo=postgresql&logoColor=white)
![License: MIT](https://img.shields.io/badge/license-MIT-FF4A1C?style=flat-square)

</div>

---

## What is ParaMe?

Most "AI personas" are a chat box with a prompt. ParaMe is the whole person:

- a **3D head** rendered from a single portrait, animated at 60 Hz with Apple ARKit-52 blendshapes;
- a **real-time voice** with full-duplex WebRTC, barge-in, streaming sentences, and expressive TTS;
- a **creative studio** that can sing original songs with the twin's own voice;
- a **memory vault** backed by hybrid vector + full-text search, so answers come from your actual story;
- **everywhere presence** across your website, embeddable widget, Telegram, WhatsApp, Discord, and email;
- a **human takeover switch** for the moments that matter — hiring, deals, urgent requests.

All wrapped in a self-hostable stack designed to stay lean: the control plane fits on a **1 GB
Oracle Cloud Always-Free VM**, while GPU work scales to zero on **Modal**.

| Chapter | What it does | Built on |
| :--- | :--- | :--- |
| **01 / FACE** | One-photo 3D Gaussian head, ARKit-52 animation, adaptive rendering | LAM, PlayCanvas `splat-transform`, `gaussian-splat-renderer-for-lam`, Rust/WASM `twin-core` |
| **02 / VOICE** | Full-duplex WebRTC calls, acoustic shield, streaming chat, tiered neural TTS | LiveKit Agents 1.x, Deepgram Nova-3/Flux + Groq Whisper, TwinBrain, Fish Audio, Kokoro, Qwen3-TTS, S1-mini, Piper, Edge-TTS |
| **03 / SING** | Song creation, voice conversion, lip-synced playback, lyric timing | ACE-Step 1.5, Demucs, Applio / Seed-VC, LAM Audio2Expression, faster-whisper |
| **04 / MEMORY** | Memory OS v2 with grounded recall, graph edges & identity interview | Gemini Embeddings, PostgreSQL `pgvector`, Postgres FTS, Reciprocal Rank Fusion, 1-hop graph recall |

---

## Architecture

```mermaid
flowchart LR
  subgraph Surfaces["Visitor surfaces"]
    Web["Web twin<br/>/u/[handle]"]
    Widget["Embeddable widget"]
    Omni["Telegram · WhatsApp<br/>Discord · Email"]
    Studio["Creator Studio<br/>/dashboard"]
  end

  subgraph Edge["Frontend & edge"]
    Next["Next.js 15 + React 19<br/>CALIPER UI"]
    Auth["Better Auth<br/>(Clerk fallback)"]
    Proxy["Caddy / CF Tunnel"]
  end

  subgraph Realtime["Real-time layer"]
    LK["LiveKit WebRTC"]
    Agent["LiveKit Agents 1.x<br/>TwinBrain + tools"]
    Core["twin-core WASM<br/>60 Hz ARKit-52"]
  end

  subgraph Backend["Backend services"]
    API["FastAPI gateway"]
    DB[("PostgreSQL 16<br/>pgvector + FTS")]
    R2[("Cloudflare R2<br/>media + cache")]
    Jobs["Async jobs<br/>HMAC + SSE"]
  end

  subgraph Modal["Modal serverless"]
    Face["LAM face builder"]
    TTS["Fish API · Kokoro · Qwen3-TTS<br/>Piper CPU · S1-mini L4"]
    Sing["Singing pipeline"]
    Train["Voice training"]
  end

  Web --> Next
  Widget --> Next
  Studio --> Next
  Omni --> Proxy --> API
  Next --> Proxy
  Next --> Auth
  Next <--> LK
  LK <--> Agent
  Agent --> API
  Agent --> DB
  Next --> Core
  Core --> LK
  API --> DB
  API --> R2
  API --> Jobs
  Jobs --> Face
  Jobs --> TTS
  Jobs --> Sing
  Jobs --> Train
```

**One request, end to end:** a visitor opens `/u/[handle]` → joins a LiveKit room → the voice agent
streams a reply from **TwinBrain** (retrieving relevant memories from Postgres) → sentences flow
through **TTSRouter** to the browser → **VoiceBus** drives lip-sync in **twin-core** at 60 Hz → the
visitor sees and hears the answer in real time. The same brain answers Telegram, WhatsApp, Discord,
email, and the dashboard chat.

---

## Inside the platform

### 01 / Face — a 3D twin, not an avatar video

- **One-photo Gaussian head build** via `aigc3d/LAM`, with automatic pruning from `6 MiB` using
  `@playcanvas/splat-transform` before repacking.
- **Typed renderer layer** wrapping `gaussian-splat-renderer-for-lam` and a persistent
  TalkingHead-mapped mesh renderer as an automatic fallback.
- **Deterministic 60 Hz animation** in `twin-core` (Rust → WASM): ARKit-52 spring blender,
  phoneme + expression timeline mixer, and a CI-enforced `<= 120 KiB` gzipped size budget.
- **Adaptive rendering** with LCP poster, device capability detection, DPR recovery, live VU
  ribbon, telemetry strip, and graceful mesh fallback.
- **Face Studio** with client-side MediaPipe face QA (pose, sharpness, exposure, eye openness),
  upload → build → publish/rollback, and versioned avatar APIs.

### 02 / Voice — low-latency, full-duplex, multi-tier

- **LiveKit Agents 1.x** worker tuned for LiveKit Cloud and 1 GB VMs: 5-layer acoustic shield
  (speaker lock, echo tail guard, adaptive barge-in, push-to-talk), Deepgram Nova-3/Flux
  streaming STT with Groq Whisper fallback, cloud-only TurnDetector v1 / BVC, and 8 live tools.
- **TwinBrain** orchestrates Groq `qwen/qwen3.8-27b` / Gemini fallback, sentence-boundary streaming,
  mood tags, RAG context, unanswered-question flywheel logging, and error redaction.
- **Session-locked TTSRouter** (plus direct Fish Audio 24 kHz PCM streaming from the agent) with
  bounded RAM/R2 phrase caching, warm-up debouncing, and a budget ledger:

| Tier | Provider | Notes |
| :--- | :--- | :--- |
| `fish_api` | Fish Audio S2 hosted (`VOICE_T1_PROVIDER=fish_api`) | Direct raw 24 kHz PCM streaming in the agent or via backend |
| `t1` | OpenAudio S1-mini on Modal L4 (`modal_s1mini`) | Expressive cloned voice; research/personal license |
| `t2` | Piper CPU on Modal (`PiperCPU`, isolated GPL container) | Fast CPU fallback; Kokoro / Qwen3-TTS scaffolds live under `gpu/` |
| `t3` | Edge-TTS | Free fallback / streaming path |

- **Voice Studio**: teleprompter prompt scripts, real PCM WAV recording, presigned R2 take
  uploads, A/B comparison, ECAPA-TDNN consent verification gate, and Modal Piper + RVC v2
  training jobs.
- **Async job rail**: signed webhooks, job progress persisted in Postgres, SSE relay for the UI,
  and HMAC-protected internal callbacks.
- **Measured, not guessed**: `/lab/bench` + `tools/latency_bench.py` measure end-of-speech to
  first audio packet and enforce `p50 <= 1200 ms`, `p95 <= 2000 ms`. Public metrics only appear
  once at least 10 real samples exist (see [`docs/benchmarks/voice.md`](docs/benchmarks/voice.md)).

### 03 / Sing — the twin can carry a tune

The `sing` Modal pipeline chains six pinned tools:

1. **Compose** — `ACE-Step-1.5` generates a 48 kHz stereo backing track.
2. **Separate** — `Demucs` splits vocals and accompaniment.
3. **Convert** — `Applio` RVC (with `rmvpe` pitch matching) or isolated `Seed-VC` fallback.
4. **Mix** — `ffmpeg` time-align, compress, and `-14 LUFS` loud-normalize to Opus.
5. **Animate** — `LAM_Audio2Expression` produces compact ARKit-52 expressions.
6. **Align** — `faster-whisper` word timestamps are merged back onto lyric lines.

The **Songs API** adds prompt-safety guardrails, cached results, rate limiting, and a
visitor-scoped viewing flow. Songs get shareable pages at `/u/[username]/songs/[id]`, and a
Lyria 4 adapter is available as an alternate music provider (`MUSIC_PROVIDER=lyria_api`).

### 04 / Memory — grounded in your actual story

- **Memory Vault API** for creating, listing, and deleting memories, with R2 media and public
  cards surfaced directly in the twin UI.
- **Gemini Embeddings** (`gemini-embedding-001`, 768 dimensions) for semantic recall.
- **Hybrid retrieval**: `pgvector` cosine similarity + Postgres full-text search, fused with
  Reciprocal Rank Fusion (`RRF_K = 60`).
- **Memory-aware tools**: the voice agent can recall memories, show photo cards, control music,
  and reference what it already knows mid-conversation.
- Idempotent migration runner and embedding backfill CLI:
  `python -m db.migrate` and `python tools/seed_embeddings.py`.

### 05 / Omnichannel & live takeover

- **Telegram** — webhook secret verification, voice-note transcription, and optional spoken
  audio replies.
- **WhatsApp** — Meta Cloud webhook verification and signature-checked inbound messages.
- **Discord** — signature-verified interactions and channel replies.
- **Email** — Resend-backed inbound webhook parsing and owner-authenticated outbound send.
- **VIP takeover** — hiring, contract, urgent, or "real person" intent triggers a Telegram alert
  with a one-click browser takeover link. Takeover sessions are owner-scoped with minted tokens,
  message dispatch, and release back to autopilot.

### 06 / Creator Studio, dashboard & CALIPER design system

- **Better Auth dashboard** (with legacy Clerk JWKS fallback) with onboarding, persona controls,
  consent verification, killswitch freeze/unfreeze, analytics, identity interview, flywheel
  questions, optional Dodo billing, budget meter, and owner-scoped access checks.
- **MCP server** (`/mcp` when optional `mcp` package is installed and `MCP_ENABLED=1`) exposing
  public twin query and memory tools.
- **Android capture companion** (`mobile/`) with portable Rust core (`mobile/rust-bridge`) for
  capture QA, matting, splat I/O, Live Link/VMC OSC, offline postcards, and device pairing.
- **Operate modules** for Face Studio, Voice Studio, Memory Vault, Songs, Personality, Channels,
  and live Takeover.
- **CALIPER design system** — Obsidian Matte and Ceramic Lab themes, self-hosted Archivo and
  IBM Plex Mono, mechanical detent motion, accessible focus rings, and tested design tokens
  (see [`frontend/app/DESIGN.md`](frontend/app/DESIGN.md)).
- **Embeddable widget** — drop a floating twin into any site:

```html
<script
  src="https://your-parame-domain.com/widget.js"
  data-twin="harshal"
  data-domain="https://your-parame-domain.com"
  async
></script>
```

---

## Tech stack

| Layer | Technology |
| :--- | :--- |
| **Frontend** | Next.js 15, React 19, TypeScript, Tailwind CSS, Three.js, LiveKit Client, `@met4citizen/headaudio`, MediaPipe Tasks Vision |
| **Backend** | FastAPI, Pydantic v2, SQLAlchemy Async, asyncpg, Structlog, Prometheus metrics, FastMCP (`/mcp`) |
| **Database** | PostgreSQL 17 + `pgvector` (HNSW / halfvec), Postgres FTS, versioned SQL migrations (`0001`–`0012`), `parame_app` `NOBYPASSRLS` |
| **Real-time** | LiveKit Agents 1.x, LiveKit Cloud or self-hosted SFU, WebRTC, VoiceBus, 5-layer acoustic shield |
| **Animation** | Rust + `wasm-bindgen`, deterministic 60 Hz ARKit-52 spring animator, WASM size budget |
| **AI** | Groq `qwen/qwen3.8-27b`, Gemini fallback, Gemini Embeddings, Deepgram Nova-3/Flux + Groq Whisper, Fish Audio, Edge-TTS |
| **Serverless GPU** | Modal `parame-voice` (L4 / CPU scale-to-zero, 7 services): `build_face`, `PiperCPU`, `KokoroCPU`, `Qwen3TTSL4`, `S1MiniL4`, `sing`, `train_voice` |
| **Storage & auth** | Cloudflare R2, Better Auth (Clerk fallback), Turnstile, Upstash Redis (optional), Resend, Telegram / WhatsApp / Discord, Dodo Payments (optional) |
| **Deployment** | Docker Compose, Caddy or Cloudflare Tunnel (`infra/docker-compose.tunnel.yml`), Cloudflare OpenNext / Workers, Oracle Cloud 1 GB VM |

---

## Repository map

```text
.
├── frontend/                 Next.js 15 app, CALIPER UI, twin stage, studios, dashboard
│   ├── app/                  Landing, /u/[username], /dashboard/*, /lab/bench, /docs
│   ├── components/           Twin UI, studios, dashboard shell, UI primitives
│   └── lib/twin/             VoiceBus, splat/mesh renderers, face QA, WAV encoder, visitor ID
├── backend/                  FastAPI gateway, routers, services, tests
│   ├── routers/              Chat, personas, LiveKit tokens, TTS, songs, avatars, memories, takeover, omnichannel, email, jobs
│   ├── services/             TwinBrain, RAG, embeddings, TTSRouter, storage, budget, jobs, auth, takeover
│   └── db/                   Schema, seed, migrations, migration runner, async session pool
├── agent/                    LiveKit Agents 1.x worker, TwinBrain LLM/TTS adapters, tools
├── twin-core/                Rust/WASM ARKit-52 animator and timeline mixer
├── gpu/                      Modal apps: LAM face builder, Piper, S1-mini, Kokoro, Qwen3-TTS, singing, voice training
├── mobile/                   Android capture app + portable Rust core (`mobile/rust-bridge`)
├── infra/                    Production Compose stacks (Caddy / CF Tunnel / selfhost-LK), LiveKit config, VM setup
├── scripts/                  R2 CORS setup, starter avatar generator, Kaggle training offload
├── tools/                    Embedding backfill, eval harness, LiveKit turn-latency benchmark, SIP dispatch rule generator
├── docs/                     Hero art, voice benchmark status, architecture plans
└── .github/workflows/        CI: frontend, backend, agent, twin-core, E2E, Lighthouse budgets
```

---

## Quick start

### Prerequisites

- Docker + Docker Compose
- Node.js 20+ and npm
- Python 3.11+ (backend tests, migrations, tools)
- Optional: Rust + `wasm-pack` (required to rebuild `twin-core` WASM)
- Optional: Modal CLI for GPU workers

### 1. Clone and configure

```bash
git clone https://github.com/harshalsp07/ParaMe.git
cd ParaMe
cp .env.example .env
```

Open `.env` and fill in at least the core sections: database, Better Auth, LiveKit,
LLM/STT providers, R2, and internal secrets. Generate strong random secrets locally:

```bash
openssl rand -hex 32   # BETTER_AUTH_SECRET, INTERNAL_API_SECRET, VISITOR_COOKIE_SECRET, MODAL_WEBHOOK_SECRET
```

> Never commit `.env`. On Cloudflare Workers, store runtime secrets with
> `wrangler secret put BETTER_AUTH_SECRET` and `wrangler secret put DATABASE_URL`
> instead of putting them in `wrangler.jsonc`.

<details>
<summary><strong>Environment variable groups</strong></summary>

| Group | Keys |
| :--- | :--- |
| App & CORS | `NEXT_PUBLIC_APP_URL`, `NEXT_PUBLIC_API_URL`, `API_BASE_URL`, `BACKEND_PUBLIC_URL`, `CORS_ORIGINS`, `NEXT_PUBLIC_DEPLOY_MODE` |
| Database | `POSTGRES_*`, `DATABASE_URL` |
| Auth | `BETTER_AUTH_URL`, `BETTER_AUTH_SECRET`, `AUTH_JWKS_URL`, `AUTH_ISSUER`, `ADMIN_USER_IDS` (legacy `CLERK_*` fallback optional) |
| LiveKit | `LIVEKIT_MODE`, `LIVEKIT_URL`, `NEXT_PUBLIC_LIVEKIT_URL`, `LIVEKIT_API_*`, `LIVEKIT_AGENT_NAME`, `LIVEKIT_SIP_TRUNK_ID`, `DEFAULT_NOISE_MODE` |
| AI & voice | `GROQ_API_KEY`, `GEMINI_API_KEY`, `LLM_PRIMARY`, `DEEPGRAM_API_KEY`, `STT_PROVIDER`, `STT_MODE`, `STT_LANGUAGE`, `VOICE_T1_PROVIDER`, `FISH_AUDIO_*`, `TTS_STREAM_ENABLED`, `MUSIC_PROVIDER` |
| Security & cache | `INTERNAL_API_SECRET`, `VISITOR_COOKIE_SECRET`, `CONNECTOR_ENCRYPTION_KEY`, `TURNSTILE_*`, `UPSTASH_REDIS_REST_*`, `CLOUDFLARE_TUNNEL_TOKEN` |
| Feature flags | `NEXT_PUBLIC_DYADIC_BRAIN` (`true` enables the gated client-side Unified Dyadic Brain runtime) |
| Modal & billing | `MODAL_WEBHOOK_SECRET`, `MODAL_BUDGET_CENTS`, `MODAL_*_URL`, `MODAL_*_FN`, `DODO_*` |
| Storage | `R2_ENDPOINT`, `R2_ACCESS_KEY_ID`, `R2_SECRET_ACCESS_KEY`, `R2_PUBLIC_BUCKET`, `R2_PRIVATE_BUCKET`, `R2_PUBLIC_DOMAIN` |
| Omnichannel | `TELEGRAM_*`, `WHATSAPP_*`, `DISCORD_*`, `RESEND_*` |
| Integrations | `GOOGLE_*`, `NOTION_*`, `SPOTIFY_*`, `CAL_COM_API_KEY`, `CALCOM_BOOKING_URL` |

The full annotated template lives in [`.env.example`](.env.example).

</details>

### 2. Build the animation core (optional if already built)

```bash
cd twin-core
wasm-pack build --target web --release
cd ..
```

The frontend's `prebuild` script copies `twin-core/pkg` into `frontend/public/wasm` and fails
if the gzipped WASM exceeds `120 KiB`.

### 3. Start the local stack

```bash
docker compose up --build -d
```

This brings up PostgreSQL 17 + pgvector, LiveKit (using `infra/livekit.yaml`), Caddy
(`config/Caddyfile`), the FastAPI backend, and the voice agent. Database schema and seed data
load automatically on a fresh volume.

Then start the frontend:

```bash
cd frontend
npm install
npm run dev
```

Open:

| Surface | Local URL |
| :--- | :--- |
| Landing page | `http://localhost:3000` |
| Public twin | `http://localhost:3000/u/harshal` |
| Creator dashboard | `http://localhost:3000/dashboard` |
| Voice Studio | `http://localhost:3000/dashboard/voice` |
| Face Studio | `http://localhost:3000/dashboard/face` |
| Latency lab | `http://localhost:3000/lab/bench` |
| API docs | `http://localhost:8000/docs` |

### 4. Migrations and seed embeddings

Fresh Docker volumes boot from `backend/db/schema.sql` + `seed.sql`. For an existing database,
install backend dependencies and run the migration runner plus embedding backfill:

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r backend/requirements.txt
cd backend && python -m db.migrate && cd ..
python tools/seed_embeddings.py --dry-run
python tools/seed_embeddings.py
```

### 5. Deploy the Modal GPU workers (optional)

Face builds, cloned voice, singing, and voice training run on Modal with scale-to-zero GPUs.
Follow the exact checklist in [`docs/benchmarks/voice.md`](docs/benchmarks/voice.md):

```bash
modal token new
# Create the `parame-secrets` secret with R2, MODAL_WEBHOOK_SECRET, INTERNAL_API_SECRET...
modal deploy gpu/app.py
```

Then set the generated endpoint URLs in `.env` (`MODAL_PIPER_URL`, `MODAL_S1MINI_URL`, and
any additional worker URLs used by your deployment). Review pinned upstream licenses and
isolation boundaries in [`gpu/THIRD_PARTY.md`](gpu/THIRD_PARTY.md) before publishing or
commercializing.

### 6. Production on a 1 GB VM + Cloudflare edge

For the lean Oracle Always-Free deployment:

```bash
bash infra/setup_vm.sh              # LiveKit Cloud mode (default)
bash infra/setup_vm.sh --selfhost-lk  # self-hosted LiveKit overlay
```

The script configures swap, kernel memory tuning, Docker, and the production compose stack
(`infra/docker-compose.yml` + `infra/docker-compose.prod.yml`). Update domains in
[`infra/Caddyfile`](infra/Caddyfile) and credentials in `.env` first.

For the Cloudflare Workers/OpenNext frontend:

```bash
cd frontend
npm run build:cloudflare
npx wrangler secret put BETTER_AUTH_SECRET
npx wrangler secret put DATABASE_URL
npm run deploy
```

For zero-open-port ingress via Cloudflare Tunnel instead of Caddy:

```bash
docker compose -f infra/docker-compose.yml -f infra/docker-compose.prod.yml -f infra/docker-compose.tunnel.yml up -d --build
```

> If the tunnel routes directly to `http://backend:8000` (bypassing Caddy), configure
> Cloudflare Tunnel ingress or WAF rules to block `/internal/*` (except HMAC-verified
> `/internal/jobs/*`) and `/metrics`.

---

## Testing & quality gates

```bash
# Backend
cd backend && pytest -q

# Voice agent
pytest agent/tests -v

# Frontend
cd frontend
npm run lint
npm run typecheck
npm test
npm run test:e2e

# Rust animation core & mobile capture core
cargo test --manifest-path twin-core/Cargo.toml
cargo test --manifest-path mobile/rust-bridge/Cargo.toml

# GPU pipeline contracts
pytest gpu/tests -v

# Compose validation
docker compose -f infra/docker-compose.yml -f infra/docker-compose.prod.yml config --quiet

# Latency harness
python tools/latency_bench.py --help
```

CI runs separate jobs for frontend (lint, typecheck, Jest), backend (pytest, `latency_bench`
tests, byte-compile), agent (pytest, compose/script validation), `gpu` (contract tests,
byte-compile), `twin-core` (tests + WASM build + 120 KiB gzip budget), `mobile-rust`
(`cargo test`), Playwright E2E, and Lighthouse budgets on `/u/harshal`.

---

## Security, privacy & licensing

- **Fail closed by default** on missing Clerk secrets, webhook signatures, and internal API
  secrets; production webhook checks reject unsigned requests.
- **Scoped access**: owner-scoped personas, voice models, avatars, songs, and takeover sessions;
  signed visitor cookies for anonymous visitors.
- **Safe uploads**: presigned R2 PUTs with bounded audio validation, MIME checks, and deduped
  voice takes.
- **Budget guard**: every paid GPU job is tracked in a usage ledger and gated by
  `MODAL_BUDGET_CENTS`.
- **Voice consent gate**: ECAPA-TDNN speaker verification aborts mismatched training takes with
  `consent_mismatch`.
- **License isolation**: GPL components (Piper, Seed-VC fallback) run in isolated containers or
  subprocess venvs and are never imported in-process by proprietary code. OpenAudio S1-mini is
  covered by its research/personal license — switch `VOICE_T1_PROVIDER=fish_api` for commercial
  deployments. Full pinned-SHA inventory: [`gpu/THIRD_PARTY.md`](gpu/THIRD_PARTY.md).
- **Honest metrics**: benchmark numbers are published only after real samples are recorded;
  no placeholder latency figures are shown as measured data.

---

## Contributing

Issues and pull requests are welcome.

1. Fork the repo and create a topic branch.
2. Keep changes focused and match existing conventions (`feat(scope):`, `fix(scope):`,
   `test(scope):`, `docs(scope):`).
3. Run the relevant checks above before opening a PR.
4. Never commit secrets, generated build artifacts, or local `.env` files.

If you are adding a new integration or voice/GPU provider, include contract tests and update
the relevant docs and license notes.

---

## License

MIT License. ParaMe is built with open-source infrastructure and models from LiveKit, Modal,
Cloudflare, Clerk, Google Gemini, Groq, LAM, PlayCanvas, Piper, ACE-Step, Demucs, Applio,
faster-whisper, and many other projects — see [`gpu/THIRD_PARTY.md`](gpu/THIRD_PARTY.md) for
pinned third-party components and licenses.
