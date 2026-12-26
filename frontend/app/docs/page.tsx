import React from 'react';
import Link from 'next/link';
import { ArrowRight, ExternalLink } from 'lucide-react';
import { SiteHeader } from '@/components/SiteHeader';
import { BrandWordmark } from '@/components/BrandMark';
import { CodeBlock } from '@/components/docs/CodeBlock';

export const metadata = {
  title: 'Docs — ParaMe',
  description:
    'Developer reference for ParaMe: REST and SSE streaming APIs, 3D head.zip format, singing pipeline, LiveKit voice, Google OAuth, and deployment.',
};

const NAV_SECTIONS = [
  { id: 'overview', label: 'Overview' },
  { id: 'quickstart', label: 'Quick Start' },
  { id: 'api', label: 'API Reference' },
  { id: 'chat-sse', label: 'Chat SSE Stream' },
  { id: 'avatar-format', label: '3D head.zip Format' },
  { id: 'singing', label: 'Singing Pipeline' },
  { id: 'voice', label: 'Voice & LiveKit' },
  { id: 'memory', label: 'Memory OS' },
  { id: 'widget', label: 'Web Widget' },
  { id: 'auth', label: 'Auth & Google OAuth' },
  { id: 'deployment', label: 'Deployment' },
  { id: 'benchmarks', label: 'Benchmarks' },
];

const API_ENDPOINTS = [
  {
    method: 'GET',
    path: '/api/personas/<handle>',
    auth: 'Public',
    note: 'Persona profile, bio, system prompt, traits, and fallback GLB.',
  },
  {
    method: 'GET',
    path: '/api/avatars/<handle>',
    auth: 'Public',
    note: 'Active Gaussian splat archive URL, instant WebP poster, and version.',
  },
  {
    method: 'POST',
    path: '/api/twin/chat/stream',
    auth: 'Public',
    note: 'SSE stream emitting tokens, mood, memory citations, and sentence audio.',
  },
  {
    method: 'POST',
    path: '/api/livekit/token',
    auth: 'Public',
    note: 'Issues a scoped LiveKit Cloud room token for live voice calls.',
  },
  {
    method: 'POST',
    path: '/api/songs',
    auth: 'Public',
    note: 'Generates original lyrics and dispatches Modal ACE-Step-1.5 sing job.',
  },
  {
    method: 'GET',
    path: '/api/songs?persona=<handle>&limit=4',
    auth: 'Public',
    note: 'Lists ready tracks for a persona gallery.',
  },
  {
    method: 'GET',
    path: '/api/songs/<id>',
    auth: 'Public',
    note: 'Single track status, Opus stem URLs, ARKit-52 JSON, and lyric timings.',
  },
  {
    method: 'POST',
    path: '/api/songs/<id>/play',
    auth: 'Public',
    note: 'Atomically increments the play count for a track.',
  },
  {
    method: 'GET',
    path: '/api/metrics/public',
    auth: 'Public',
    note: 'Rolling 30-day p50/p95 latencies (null until 10+ samples collected).',
  },
  {
    method: 'GET',
    path: '/api/auth/providers',
    auth: 'Public',
    note: 'Reports which OAuth providers (e.g. Google) are configured on the Worker.',
  },
];

const QUICKSTART_CODE = `git clone https://github.com/harshalsp07/ParaMe.git
cd ParaMe
cp .env.example .env

# Start FastAPI backend, LiveKit voice agent, and Caddy
docker compose up --build -d

# Start the Next.js 15 frontend
cd frontend && npm install && npm run dev`;

const CHAT_CURL_CODE = `curl -N -X POST https://api.harshalsp.com/api/twin/chat/stream \\
  -H "Content-Type: application/json" \\
  -d '{
    "persona_handle": "harshal",
    "message": "What are you building right now?",
    "speak": true
  }'`;

const SONG_POST_CODE = `curl -X POST https://api.harshalsp.com/api/songs \\
  -H "Content-Type: application/json" \\
  -d '{
    "persona_handle": "harshal",
    "mood": "warm",
    "genre": "indie acoustic",
    "topic": "surat evening breeze and coding dreams",
    "duration_s": 25
  }'`;

const SONG_RESPONSE_CODE = `{
  "id": "9bdf57e8-60f7-4fcf-892b-82626a5bc369",
  "persona_handle": "harshal",
  "title": "Evening Code Breeze",
  "status": "ready",
  "duration_s": 25.0,
  "provider": "modal_acestep",
  "mix_url": "https://.../songs/harshal/<id>/mix.opus",
  "vocals_url": "https://.../songs/harshal/<id>/vocals.opus",
  "expressions_url": "https://.../songs/harshal/<id>/expressions.json",
  "lyric_timings": [
    { "line": "Sunset paints the Gulf...", "start_s": 0.0, "end_s": 7.18 }
  ]
}`;

const HEAD_ZIP_LAYOUT = `head.zip
├── head/                  # REQUIRED explicit directory entry for LAM_WebRender
│   ├── offset.ply         # Canonical 3D Gaussian offsets (e.g. 20,018 vertices)
│   ├── skin.glb           # FLAME-shaped skinned mesh exported via Blender 4.0.2
│   ├── animation.glb      # ARKit-52 facial blendshape rig template
│   └── vertex_order.json  # Z-sorted vertex index map from generateVertexIndices.py`;

const GOOGLE_OAUTH_CODE = `# 1. Google Cloud Console -> Credentials -> OAuth 2.0 Client ID (Web)
#    Authorized JavaScript origin: https://parame.harshalsp.com
#    Authorized redirect URI:      https://parame.harshalsp.com/api/auth/callback/google

# 2. Save secrets on the Cloudflare Worker (no rebuild required)
cd frontend
npx wrangler secret put GOOGLE_CLIENT_ID
npx wrangler secret put GOOGLE_CLIENT_SECRET`;

const SSE_EVENTS_CODE = `event: mood
data: {"mood":"warm","intensity":0.7}

event: memory
data: {"id":"...","image_url":null,"caption":"...","date":"2025-10-12"}

event: token
data: {"t":"Right now "}

event: sentence
data: {"i":0,"text":"Right now I am focused on edge AI.","audio_b64":"//uQ...","media_type":"audio/mpeg","tier":"t2","cached":false}

event: done
data: {"session_id":"...","provider":"groq","timings_ms":{"rag_ms":42.1,"llm_ttft_ms":310.4}}`;

export default function DocsPage() {
  return (
    <div className="min-h-screen bg-void text-ink-primary flex flex-col">
      <SiteHeader active="docs" />

      <div className="mx-auto flex w-full max-w-6xl flex-1 flex-col gap-10 px-6 pb-20 pt-12 lg:flex-row lg:gap-14 lg:pt-16">
        {/* Sticky left navigation */}
        <aside className="lg:w-[220px] lg:shrink-0">
          <div className="lg:sticky lg:top-24">
            <div className="mb-3 hidden text-xs font-semibold text-ink-primary lg:block">
              On this page
            </div>
            <nav
              aria-label="Documentation sections"
              className="flex gap-1.5 overflow-x-auto pb-2 lg:flex-col lg:gap-0.5 lg:overflow-visible lg:pb-0"
            >
              {NAV_SECTIONS.map((item) => (
                <a
                  key={item.id}
                  href={`#${item.id}`}
                  className="whitespace-nowrap rounded-full border border-hairline bg-chassis px-3 py-1.5 text-[12.5px] font-medium text-ink-secondary transition-colors hover:border-strong hover:text-ink-primary lg:rounded-[8px] lg:border-0 lg:bg-transparent lg:px-2.5 lg:py-1.5 lg:hover:bg-well"
                >
                  {item.label}
                </a>
              ))}
            </nav>

            <div className="mt-6 hidden space-y-2 border-t border-hairline pt-5 lg:block">
              <a
                href="https://api.harshalsp.com/docs"
                target="_blank"
                rel="noreferrer"
                className="flex items-center justify-between rounded-[8px] border border-hairline bg-chassis px-3 py-2 text-xs font-medium text-ink-secondary transition-colors hover:border-strong hover:text-ink-primary"
              >
                <span>OpenAPI Swagger</span>
                <ExternalLink className="h-3.5 w-3.5 text-oxide" aria-hidden="true" />
              </a>
              <Link
                href="/u/harshal?action=talk"
                className="flex items-center justify-between rounded-[8px] bg-signal px-3 py-2 text-xs font-semibold text-signal-ink transition-colors hover:bg-signal-hover"
              >
                <span>Live twin demo</span>
                <ArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
              </Link>
            </div>
          </div>
        </aside>

        {/* Main reading column */}
        <main className="min-w-0 flex-1 space-y-16">
          <section id="overview" className="scroll-mt-24 space-y-5 border-b border-hairline pb-12">
            <h1 className="text-4xl font-semibold leading-[1.06] tracking-[-0.03em] text-ink-primary sm:text-[3rem]">
              ParaMe Developer Reference
            </h1>
            <p className="max-w-[65ch] text-[16px] leading-relaxed text-ink-secondary">
              Everything needed to run, extend, and integrate ParaMe&apos;s Next.js 15 frontend,
              FastAPI streaming backend, LiveKit voice agent, Rust/WASM animator, and Modal GPU
              pipelines.
            </p>
            <div className="flex flex-wrap gap-x-6 gap-y-2 pt-2 text-xs text-ink-secondary">
              <span>
                Web: <code className="font-mono text-ink-primary">parame.harshalsp.com</code>
              </span>
              <span>
                API: <code className="font-mono text-ink-primary">api.harshalsp.com</code>
              </span>
              <span>
                Modal App: <code className="font-mono text-ink-primary">parame-voice</code>
              </span>
            </div>
          </section>

          <section id="quickstart" className="scroll-mt-24 space-y-4">
            <h2 className="text-2xl font-semibold tracking-[-0.02em] text-ink-primary">
              Quick start
            </h2>
            <p className="max-w-[65ch] text-sm leading-relaxed text-ink-secondary">
              Run the backend API and LiveKit agent via Docker Compose, then launch the Next.js 15
              frontend locally against your environment file.
            </p>
            <CodeBlock label="shell" code={QUICKSTART_CODE} />
          </section>

          <section id="api" className="scroll-mt-24 space-y-4">
            <h2 className="text-2xl font-semibold tracking-[-0.02em] text-ink-primary">
              REST &amp; streaming API
            </h2>
            <p className="max-w-[65ch] text-sm leading-relaxed text-ink-secondary">
              Public endpoints serve live personas, avatars, tracks, and rolling benchmark samples.
              Authenticated studio routes require a Better Auth RS256 bearer JWT minted from{' '}
              <code className="font-mono text-ink-primary">/api/auth/token</code>.
            </p>
            <div className="overflow-x-auto rounded-[12px] border border-hairline bg-chassis">
              <table className="w-full min-w-[620px] border-collapse text-left text-xs">
                <thead>
                  <tr className="border-b border-hairline font-mono text-[10px] uppercase tracking-[0.08em] text-ink-muted">
                    <th className="px-4 py-3 font-medium">Method</th>
                    <th className="px-4 py-3 font-medium">Endpoint</th>
                    <th className="px-4 py-3 font-medium">Access</th>
                    <th className="px-4 py-3 font-medium">Description</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-[var(--border-hairline)]">
                  {API_ENDPOINTS.map((ep) => (
                    <tr key={`${ep.method}-${ep.path}`} className="align-top">
                      <td className="px-4 py-3">
                        <span className="inline-flex rounded-[6px] border border-hairline bg-well px-1.5 py-0.5 font-mono text-[10px] font-semibold text-oxide">
                          {ep.method}
                        </span>
                      </td>
                      <td className="px-4 py-3 font-mono text-ink-primary whitespace-nowrap">
                        {ep.path}
                      </td>
                      <td className="px-4 py-3 text-ink-muted whitespace-nowrap">{ep.auth}</td>
                      <td className="px-4 py-3 text-ink-secondary">{ep.note}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </section>

          <section id="chat-sse" className="scroll-mt-24 space-y-4">
            <h2 className="text-2xl font-semibold tracking-[-0.02em] text-ink-primary">
              Chat SSE stream
            </h2>
            <p className="max-w-[65ch] text-sm leading-relaxed text-ink-secondary">
              <code className="font-mono text-ink-primary">POST /api/twin/chat/stream</code> routes
              primary generation to Groq (<code className="font-mono text-ink-primary">llama-3.3-70b-versatile</code>)
              with Gemini fallback, injects top <code className="font-mono text-ink-primary">pgvector</code> +
              FTS memories, synthesizes per-sentence audio when <code className="font-mono text-ink-primary">speak: true</code>,
              and writes conversation logs asynchronously after emitting <code className="font-mono text-ink-primary">done</code>.
            </p>
            <CodeBlock label="request" code={CHAT_CURL_CODE} />
            <CodeBlock label="sse events" code={SSE_EVENTS_CODE} />
          </section>

          <section id="avatar-format" className="scroll-mt-24 space-y-4">
            <h2 className="text-2xl font-semibold tracking-[-0.02em] text-ink-primary">
              3D Gaussian head.zip format
            </h2>
            <p className="max-w-[65ch] text-sm leading-relaxed text-ink-secondary">
              The browser viewer (<code className="font-mono text-ink-primary">gaussian-splat-renderer-for-lam</code>)
              scans ZIP entries for a directory record before reading any asset. Omitting the explicit{' '}
              <code className="font-mono text-ink-primary">head/</code> directory entry causes{' '}
              <code className="font-mono text-ink-primary">Error: file fold is not found</code>. Keep
              compressed archives at or under <strong className="font-medium text-ink-primary tabular-nums">6 MiB</strong>;{' '}
              <code className="font-mono text-ink-primary">gpu/build_face.py</code> prunes larger files
              automatically with <code className="font-mono text-ink-primary">@playcanvas/splat-transform</code>.
            </p>
            <CodeBlock label="archive layout" code={HEAD_ZIP_LAYOUT} />
          </section>

          <section id="singing" className="scroll-mt-24 space-y-4">
            <h2 className="text-2xl font-semibold tracking-[-0.02em] text-ink-primary">
              Original singing pipeline
            </h2>
            <p className="max-w-[65ch] text-sm leading-relaxed text-ink-secondary">
              <code className="font-mono text-ink-primary">POST /api/songs</code> generates lyrics
              with Groq first, then dispatches Modal <code className="font-mono text-ink-primary">parame-voice:sing</code>{' '}
              (<code className="font-mono text-ink-primary">A10G</code> / <code className="font-mono text-ink-primary">L4</code> fallback).
              The worker chains <code className="font-mono text-ink-primary">ACE-Step-1.5</code>,{' '}
              <code className="font-mono text-ink-primary">Demucs</code>, voice conversion (or{' '}
              <code className="font-mono text-ink-primary">ace_step_original</code> when no custom voice
              model is trained), <code className="font-mono text-ink-primary">ffmpeg -14 LUFS</code> Opus
              mastering, <code className="font-mono text-ink-primary">LAM_Audio2Expression</code>, and{' '}
              <code className="font-mono text-ink-primary">faster-whisper</code> alignment.
            </p>
            <CodeBlock label="create song (returns { song, job_id, cached })" code={SONG_POST_CODE} />
            <CodeBlock label="GET /api/songs/<id> (ready)" code={SONG_RESPONSE_CODE} />
          </section>

          <section id="voice" className="scroll-mt-24 space-y-4">
            <h2 className="text-2xl font-semibold tracking-[-0.02em] text-ink-primary">
              Voice &amp; LiveKit turn-taking
            </h2>
            <p className="max-w-[65ch] text-sm leading-relaxed text-ink-secondary">
              Real-time calls publish microphone audio with{' '}
              <code className="font-mono text-ink-primary">echoCancellation</code>,{' '}
              <code className="font-mono text-ink-primary">noiseSuppression</code>, and{' '}
              <code className="font-mono text-ink-primary">autoGainControl</code> enabled. Remote
              speech plays through a native unmuted <code className="font-mono text-ink-primary">&lt;audio&gt;</code>{' '}
              sink using WebRTC&apos;s NetEQ jitter buffer, while a secondary Web Audio analyser feeds
              expression energy to the 3D head.
            </p>
            <div className="grid gap-4 sm:grid-cols-2">
              <div className="border-t border-hairline pt-4">
                <h3 className="text-sm font-semibold text-ink-primary">Endpointing</h3>
                <p className="mt-1.5 text-sm text-ink-secondary">
                  Deterministic Silero VAD with preemptive generation and{' '}
                  <code className="font-mono text-[12px] text-ink-primary">0.35 s – 1.1 s</code>{' '}
                  endpointing delay so answers trigger sharply after a pause.
                </p>
              </div>
              <div className="border-t border-hairline pt-4">
                <h3 className="text-sm font-semibold text-ink-primary">Barge-in</h3>
                <p className="mt-1.5 text-sm text-ink-secondary">
                  Interrupts playback after{' '}
                  <code className="font-mono text-[12px] text-ink-primary">0.25 s</code> of user
                  speech (minimum 1 word) and resumes cleanly on false triggers.
                </p>
              </div>
            </div>
          </section>

          <section id="memory" className="scroll-mt-24 space-y-4">
            <h2 className="text-2xl font-semibold tracking-[-0.02em] text-ink-primary">
              Memory OS &amp; core interview
            </h2>
            <p className="max-w-[65ch] text-sm leading-relaxed text-ink-secondary">
              ParaMe stores typed memories (<code className="font-mono text-ink-primary">core_value</code>,{' '}
              <code className="font-mono text-ink-primary">boundary</code>,{' '}
              <code className="font-mono text-ink-primary">experience</code>,{' '}
              <code className="font-mono text-ink-primary">stance</code>,{' '}
              <code className="font-mono text-ink-primary">state</code>, and{' '}
              <code className="font-mono text-ink-primary">qa_pair</code>) in Postgres with{' '}
              <code className="font-mono text-ink-primary">pgvector</code>, full-text search,
              bi-temporal validity windows, and row-level tenant isolation. Public queries always
              filter to active <code className="font-mono text-ink-primary">public</code> rows;
              pinned core values and boundaries never decay or merge automatically.
            </p>
            <div className="overflow-hidden rounded-[12px] border border-hairline bg-chassis p-4">
              {/* eslint-disable-next-line @next/next/no-img-element */}
              <img
                src="/images/diagrams/memory-os-schematic.svg"
                alt="ParaMe Memory OS schematic"
                className="w-full h-auto"
              />
            </div>
            <CodeBlock
              label="memory endpoints"
              code={`GET  /api/memories?handle=harshal&q=...&explain=true\nGET  /api/memories/scenes?handle=harshal\nGET  /api/memories/graph?handle=harshal          # Owner JWT\nPOST /api/memories/reflect                       # Owner JWT\nPOST /api/memories/consolidate                   # Preview-first (dry_run=true)\nGET  /api/memories/export?handle=harshal&format=markdown\nPOST /api/interview/sessions                     # Core-value interview`}
            />
          </section>

          <section id="widget" className="scroll-mt-24 space-y-4">
            <h2 className="text-2xl font-semibold tracking-[-0.02em] text-ink-primary">
              Embeddable Shadow-DOM widget
            </h2>
            <p className="max-w-[65ch] text-sm leading-relaxed text-ink-secondary">
              Drop <code className="font-mono text-ink-primary">/widget.js</code> onto any site. It
              isolates styles inside a Shadow DOM, lazy-loads the iframe only on click (or hover
              with <code className="font-mono text-ink-primary">data-preload=&quot;hover&quot;</code>),
              and exposes <code className="font-mono text-ink-primary">window.ParaMeWidget</code>{' '}
              (<code className="font-mono text-ink-primary">open</code>,{' '}
              <code className="font-mono text-ink-primary">close</code>,{' '}
              <code className="font-mono text-ink-primary">toggle</code>,{' '}
              <code className="font-mono text-ink-primary">ask</code>,{' '}
              <code className="font-mono text-ink-primary">setScene</code>,{' '}
              <code className="font-mono text-ink-primary">setTheme</code>,{' '}
              <code className="font-mono text-ink-primary">destroy</code>).
            </p>
            <CodeBlock
              label="embed snippet"
              code={`<script\n  src="https://parame.harshalsp.com/widget.js"\n  data-twin="harshal"\n  data-theme="obsidian"\n  data-scene="warm_atelier"\n  data-position="bottom-right"\n  defer\n></script>`}
            />
          </section>

          <section id="auth" className="scroll-mt-24 space-y-4">
            <h2 className="text-2xl font-semibold tracking-[-0.02em] text-ink-primary">
              Authentication &amp; Google OAuth
            </h2>
            <p className="max-w-[65ch] text-sm leading-relaxed text-ink-secondary">
              Authentication runs on Better Auth with Neon Postgres session tables and RS256 JWT
              minting for FastAPI. Email/password works out of the box; Google OAuth activates
              automatically as soon as both Worker secrets below are set.
            </p>
            <CodeBlock label="cloudflare worker secrets" code={GOOGLE_OAUTH_CODE} />
          </section>

          <section id="deployment" className="scroll-mt-24 space-y-4">
            <h2 className="text-2xl font-semibold tracking-[-0.02em] text-ink-primary">
              Production topology
            </h2>
            <dl className="divide-y divide-[var(--border-hairline)] border-y border-hairline text-sm">
              <div className="grid gap-1 py-3.5 sm:grid-cols-[190px_1fr]">
                <dt className="font-medium text-ink-primary">Frontend</dt>
                <dd className="text-ink-secondary">
                  Next.js 15 built with OpenNext and deployed to Cloudflare Workers at{' '}
                  <code className="font-mono text-[12px] text-ink-primary">parame.harshalsp.com</code>.
                </dd>
              </div>
              <div className="grid gap-1 py-3.5 sm:grid-cols-[190px_1fr]">
                <dt className="font-medium text-ink-primary">Backend &amp; Agent</dt>
                <dd className="text-ink-secondary">
                  Docker Compose behind Caddy (<code className="font-mono text-[12px] text-ink-primary">api.harshalsp.com</code>)
                  running FastAPI and the LiveKit Cloud voice worker.
                </dd>
              </div>
              <div className="grid gap-1 py-3.5 sm:grid-cols-[190px_1fr]">
                <dt className="font-medium text-ink-primary">Database &amp; Media</dt>
                <dd className="text-ink-secondary">
                  Neon Postgres with <code className="font-mono text-[12px] text-ink-primary">pgvector</code>{' '}
                  plus Cloudflare R2 (<code className="font-mono text-[12px] text-ink-primary">parame-public</code>{' '}
                  immutable CDN assets and <code className="font-mono text-[12px] text-ink-primary">parame-private</code>{' '}
                  source uploads).
                </dd>
              </div>
              <div className="grid gap-1 py-3.5 sm:grid-cols-[190px_1fr]">
                <dt className="font-medium text-ink-primary">Serverless GPU</dt>
                <dd className="text-ink-secondary">
                  Modal app <code className="font-mono text-[12px] text-ink-primary">parame-voice</code>{' '}
                  (<code className="font-mono text-[12px] text-ink-primary">gpu/app.py</code>) hosting{' '}
                  <code className="font-mono text-[12px] text-ink-primary">PiperCPU</code>,{' '}
                  <code className="font-mono text-[12px] text-ink-primary">S1MiniL4</code>,{' '}
                  <code className="font-mono text-[12px] text-ink-primary">sing</code>, and{' '}
                  <code className="font-mono text-[12px] text-ink-primary">train_voice</code>.
                </dd>
              </div>
            </dl>
          </section>

          <section id="benchmarks" className="scroll-mt-24 space-y-4">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <h2 className="text-2xl font-semibold tracking-[-0.02em] text-ink-primary">
                Benchmark policy
              </h2>
              <span className="rounded-full border border-hairline bg-chassis px-2.5 py-1 font-mono text-[10px] uppercase tracking-[0.08em] text-state-warn">
                Pending 10+ live samples
              </span>
            </div>
            <p className="max-w-[65ch] text-sm leading-relaxed text-ink-secondary">
              The home page pulls live rolling samples from{' '}
              <code className="font-mono text-ink-primary">GET /api/metrics/public</code>. Until at
              least 10 end-to-end voice turns are logged over the trailing 30 days, it shows{' '}
              <span className="font-mono text-xs text-state-warn">LIVE BENCHMARK COLLECTING</span>{' '}
              rather than publishing static estimates.
            </p>
            <div className="pt-4">
              <Link href="/dashboard/onboarding" className="caliper-btn-signal px-5 py-3 text-sm">
                <span>Build your digital twin</span>
                <ArrowRight className="h-4 w-4" aria-hidden="true" />
              </Link>
            </div>
          </section>
        </main>
      </div>

      <footer className="border-t border-hairline bg-void">
        <div className="mx-auto flex max-w-6xl flex-col items-start justify-between gap-4 px-6 py-8 text-xs text-ink-muted sm:flex-row sm:items-center">
          <BrandWordmark markSize={20} />
          <div className="flex flex-wrap items-center gap-6">
            <Link href="/" className="hover:text-ink-primary transition-colors">Home</Link>
            <Link href="/about" className="hover:text-ink-primary transition-colors">About</Link>
            <Link href="/u/harshal" className="hover:text-ink-primary transition-colors">Live Twin</Link>
            <Link href="/sign-in" className="hover:text-ink-primary transition-colors">Sign in</Link>
          </div>
        </div>
      </footer>
    </div>
  );
}
