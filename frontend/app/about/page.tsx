import React from 'react';
import Link from 'next/link';
import { ArrowRight, ArrowUpRight } from 'lucide-react';
import { SiteHeader } from '@/components/SiteHeader';
import { BrandWordmark } from '@/components/BrandMark';

export const metadata = {
  title: 'About — ParaMe',
  description:
    'The architecture, open-source stack, consent safeguards, and live engineering notes behind ParaMe.',
};

interface StackRow {
  component: string;
  role: string;
  upstream: string;
  license: string;
  isolation: string;
}

const STACK_LEDGER: StackRow[] = [
  {
    component: '3D Gaussian Head',
    role: 'Single-photo animatable portrait export',
    upstream: 'aigc3d/LAM (LAM-20K)',
    license: 'Apache-2.0',
    isolation: 'Modal GPU + Blender 4.0.2',
  },
  {
    component: 'Browser Renderer',
    role: 'WebGL Gaussian splat & ARKit-52 driver',
    upstream: 'LAM_WebRender + twin-core (Rust/WASM)',
    license: 'MIT',
    isolation: 'Client browser (no COOP/COEP)',
  },
  {
    component: 'Splat Optimizer',
    role: 'Prunes oversized head.zip above 6 MiB',
    upstream: '@playcanvas/splat-transform',
    license: 'MIT',
    isolation: 'Modal build step',
  },
  {
    component: 'Fast Conversation LLM',
    role: 'Primary streaming replies & song lyrics',
    upstream: 'Groq llama-3.3-70b-versatile (Gemini fallback)',
    license: 'Hosted API',
    isolation: 'FastAPI streaming SSE',
  },
  {
    component: 'Realtime Voice Room',
    role: 'Full-duplex WebRTC audio & barge-in',
    upstream: 'LiveKit Cloud + Silero VAD + Groq STT',
    license: 'Apache-2.0 / API',
    isolation: 'Dedicated agent container',
  },
  {
    component: 'Speech Synthesis',
    role: 'Streaming TTS with tier fallback',
    upstream: 'OpenAudio S1-mini / Edge-TTS / piper1-gpl',
    license: 'Apache / GPL-3.0',
    isolation: 'Piper isolated via HTTP JSON',
  },
  {
    component: 'Original Singing',
    role: 'Compose, separate, mix, animate, align',
    upstream: 'ACE-Step-1.5 · Demucs · Applio / seed-vc',
    license: 'MIT / GPL-3.0',
    isolation: 'Modal GPU (seed-vc in venv)',
  },
  {
    component: 'Facial Motion & Timing',
    role: 'ARKit-52 curves & lyric word timestamps',
    upstream: 'LAM_Audio2Expression · faster-whisper',
    license: 'Apache-2.0 / MIT',
    isolation: 'Modal GPU pipeline',
  },
  {
    component: 'Memory & Storage',
    role: 'Hybrid pgvector + FTS RAG & media CDN',
    upstream: 'Neon Postgres · Cloudflare R2',
    license: 'Managed',
    isolation: 'Public/private bucket split',
  },
];

const PIPELINE_ROWS = [
  {
    stage: 'Portrait → Live Face',
    steps: ['Cleaned photo', 'LAM-20K on Modal', 'head.zip (≤ 6 MiB)', 'WebGL + WASM lip-sync'],
  },
  {
    stage: 'Voice → Live Reply',
    steps: ['Mic (AEC + NS)', 'Groq STT + Silero VAD', 'Groq LLM + pgvector RAG', 'LiveKit NetEQ audio'],
  },
  {
    stage: 'Prompt → Original Song',
    steps: ['Lyrics + style tags', 'ACE-Step-1.5 + Demucs', 'Voice stem + ffmpeg mix', 'ARKit-52 + word timings'],
  },
];

export default function AboutPage() {
  return (
    <div className="min-h-screen bg-void text-ink-primary flex flex-col">
      <SiteHeader active="about" />

      <main className="flex-1">
        {/* Editorial hero */}
        <section className="border-b border-hairline">
          <div className="mx-auto max-w-5xl px-6 pb-16 pt-16 sm:pt-24">
            <h1 className="max-w-4xl text-4xl font-semibold leading-[1.04] tracking-[-0.035em] text-ink-primary sm:text-5xl lg:text-[3.6rem]">
              Built to be inspected down to the shaders, stems, and latency traces.
            </h1>
            <p className="mt-6 max-w-[64ch] text-[17px] leading-relaxed text-ink-secondary">
              ParaMe turns one portrait, consented voice recordings, and grounded personal memory
              into an interactive AI digital twin that lives at a shareable URL. Every model boundary,
              license split, and fallback path is documented openly—no synthetic benchmarks, no
              hidden puppet strings.
            </p>

            <div className="mt-10 flex flex-wrap items-center gap-3">
              <Link href="/u/harshal?action=talk" className="caliper-btn-signal px-5 py-3 text-sm">
                <span>Try the live twin</span>
                <ArrowRight className="h-4 w-4" aria-hidden="true" />
              </Link>
              <Link href="/docs" className="caliper-btn-ghost px-5 py-3 text-sm">
                Read the developer docs
              </Link>
            </div>
          </div>
        </section>

        {/* System dataflow overview */}
        <section className="border-b border-hairline bg-chassis">
          <div className="mx-auto max-w-5xl px-6 py-16">
            <div className="flex flex-col gap-2 sm:flex-row sm:items-end sm:justify-between">
              <h2 className="text-2xl font-semibold tracking-[-0.025em] text-ink-primary">
                Three pipelines behind one video-call stage
              </h2>
              <p className="text-sm text-ink-secondary">
                Browser stays light; heavy GPU work runs serverless on demand.
              </p>
            </div>

            <div className="mt-10 divide-y divide-[var(--border-hairline)] border-y border-hairline">
              {PIPELINE_ROWS.map((row) => (
                <div
                  key={row.stage}
                  className="grid gap-4 py-6 lg:grid-cols-[220px_1fr] lg:items-center"
                >
                  <div className="text-sm font-semibold text-ink-primary">{row.stage}</div>
                  <div className="flex flex-wrap items-center gap-2">
                    {row.steps.map((step, idx) => (
                      <React.Fragment key={step}>
                        <span className="rounded-full border border-hairline bg-well px-3.5 py-1.5 text-xs font-medium text-ink-primary">
                          {step}
                        </span>
                        {idx < row.steps.length - 1 && (
                          <ArrowRight
                            className="h-3.5 w-3.5 shrink-0 text-signal"
                            aria-hidden="true"
                          />
                        )}
                      </React.Fragment>
                    ))}
                  </div>
                </div>
              ))}
            </div>
          </div>
        </section>

        {/* Open editorial deep-dive sections (hairline-separated, no lazy boxes) */}
        <section className="mx-auto max-w-5xl px-6 py-16 sm:py-20">
          <div className="space-y-16">
            <article className="grid gap-6 border-t border-hairline pt-10 lg:grid-cols-12">
              <h2 className="text-xl font-semibold tracking-[-0.02em] text-ink-primary lg:col-span-4">
                Face &amp; real-time WebGL
              </h2>
              <div className="space-y-4 text-[15px] leading-relaxed text-ink-secondary lg:col-span-8">
                <p>
                  Instead of streaming expensive server-rendered video frames for every visitor,
                  ParaMe ships a compact Gaussian splat head directly to the browser. Harshal&apos;s
                  live twin archive is <strong className="font-medium text-ink-primary tabular-nums">4.08 MB</strong>{' '}
                  across <strong className="font-medium text-ink-primary tabular-nums">20,018</strong> Gaussians,
                  packaged with an explicit <code className="font-mono text-[13px] text-ink-primary">head/</code> directory
                  layout containing <code className="font-mono text-[13px] text-ink-primary">offset.ply</code>,{' '}
                  <code className="font-mono text-[13px] text-ink-primary">skin.glb</code>,{' '}
                  <code className="font-mono text-[13px] text-ink-primary">animation.glb</code>, and{' '}
                  <code className="font-mono text-[13px] text-ink-primary">vertex_order.json</code>.
                </p>
                <p>
                  An instant WebP poster renders first for fast Largest Contentful Paint while the
                  splat viewer lazy-loads in the background. Our Rust/WASM{' '}
                  <code className="font-mono text-[13px] text-ink-primary">twin-core</code> runtime
                  blends ARKit-52 facial curves at 60 fps and only falls back to a GLB mesh if the
                  browser cannot sustain splat rendering.
                </p>
              </div>
            </article>

            <article className="grid gap-6 border-t border-hairline pt-10 lg:grid-cols-12">
              <h2 className="text-xl font-semibold tracking-[-0.02em] text-ink-primary lg:col-span-4">
                Voice, turn-taking &amp; consent
              </h2>
              <div className="space-y-4 text-[15px] leading-relaxed text-ink-secondary lg:col-span-8">
                <p>
                  Live conversation runs over LiveKit Cloud WebRTC with explicit microphone echo
                  cancellation, noise suppression, and auto-gain control. Remote agent audio plays
                  directly through the native unmuted NetEQ jitter buffer to avoid Web Audio
                  main-thread crackle, while a parallel analyser taps RMS levels for lip-sync and
                  expression cues.
                </p>
                <p>
                  On the server side, Groq serves primary streaming responses before falling back to
                  Gemini, and conversation persistence happens after the SSE <code className="font-mono text-[13px] text-ink-primary">done</code>{' '}
                  event so database latency never stalls a reply. Voice clone training requires
                  speaker-consent verification via <code className="font-mono text-[13px] text-ink-primary">ECAPA-TDNN</code>{' '}
                  cosine similarity before any custom model activates.
                </p>
              </div>
            </article>

            <article className="grid gap-6 border-t border-hairline pt-10 lg:grid-cols-12">
              <h2 className="text-xl font-semibold tracking-[-0.02em] text-ink-primary lg:col-span-4">
                Original singing &amp; safety rails
              </h2>
              <div className="space-y-4 text-[15px] leading-relaxed text-ink-secondary lg:col-span-8">
                <p>
                  Every track generated on <code className="font-mono text-[13px] text-ink-primary">/u/&lt;handle&gt;</code>{' '}
                  starts from original lyrics and mood tags. On Modal GPUs,{' '}
                  <code className="font-mono text-[13px] text-ink-primary">ACE-Step-1.5</code> composes
                  a 20–90 s track, <code className="font-mono text-[13px] text-ink-primary">Demucs</code>{' '}
                  separates vocals and accompaniment, optional RVC v2 or isolated{' '}
                  <code className="font-mono text-[13px] text-ink-primary">seed-vc</code> converts the
                  stem, and <code className="font-mono text-[13px] text-ink-primary">ffmpeg</code> masters
                  <code className="font-mono text-[13px] text-ink-primary">mix.opus</code> and{' '}
                  <code className="font-mono text-[13px] text-ink-primary">vocals.opus</code> at -14 LUFS.
                </p>
                <p>
                  <code className="font-mono text-[13px] text-ink-primary">LAM_Audio2Expression</code>{' '}
                  generates 30 fps ARKit-52 singing animation curves, and{' '}
                  <code className="font-mono text-[13px] text-ink-primary">faster-whisper</code> aligns
                  original lyrics to word timestamps so the twin sings in sync on dedicated OpenGraph
                  song pages.
                </p>
              </div>
            </article>

            <article className="grid gap-6 border-t border-hairline pt-10 lg:grid-cols-12">
              <h2 className="text-xl font-semibold tracking-[-0.02em] text-ink-primary lg:col-span-4">
                Live today vs. next up
              </h2>
              <div className="grid gap-8 sm:grid-cols-2 lg:col-span-8">
                <div className="space-y-3">
                  <h3 className="text-sm font-semibold text-state-live">Running in production</h3>
                  <ul className="space-y-2 text-sm leading-relaxed text-ink-secondary">
                    <li>Real 3D Gaussian head on /u/harshal (20,018 Gaussians)</li>
                    <li>Full-viewport video-call stage with LiveKit Talk &amp; barge-in</li>
                    <li>Groq-first streaming chat with pgvector + FTS memories</li>
                    <li>End-to-end Modal singing pipeline with timed lyrics &amp; Opus stems</li>
                    <li>Better Auth email sign-in &amp; Google OAuth integration</li>
                  </ul>
                </div>
                <div className="space-y-3">
                  <h3 className="text-sm font-semibold text-oxide">On the roadmap</h3>
                  <ul className="space-y-2 text-sm leading-relaxed text-ink-secondary">
                    <li>Higher-contrast portrait rebuild for sharper brow geometry</li>
                    <li>Warming dedicated S1-mini voice clone containers</li>
                    <li>Public rolling latency ledger once 10+ benchmark samples accrue</li>
                    <li>Neon database region move to Mumbai for lower Studio RTT</li>
                  </ul>
                </div>
              </div>
            </article>
          </div>
        </section>

        {/* Transparency & license ledger */}
        <section className="border-y border-hairline bg-chassis">
          <div className="mx-auto max-w-5xl px-6 py-16">
            <h2 className="text-2xl font-semibold tracking-[-0.025em] text-ink-primary">
              Open-source stack &amp; license boundaries
            </h2>
            <p className="mt-2 max-w-[65ch] text-sm text-ink-secondary">
              GPL-3.0 tools stay strictly isolated behind subprocess or HTTP JSON boundaries so the
              core web app, FastAPI service, and WASM runtime remain cleanly licensed.
            </p>

            <div className="mt-8 overflow-x-auto">
              <table className="w-full min-w-[680px] border-collapse text-left text-sm">
                <thead>
                  <tr className="border-b border-strong text-[11px] font-mono uppercase tracking-[0.06em] text-ink-muted">
                    <th className="py-3 pr-4 font-medium">Component</th>
                    <th className="py-3 pr-4 font-medium">Role</th>
                    <th className="py-3 pr-4 font-medium">Upstream</th>
                    <th className="py-3 pr-4 font-medium">License</th>
                    <th className="py-3 font-medium">Boundary</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-[var(--border-hairline)]">
                  {STACK_LEDGER.map((row) => (
                    <tr key={row.component} className="align-top">
                      <td className="py-3.5 pr-4 font-medium text-ink-primary whitespace-nowrap">
                        {row.component}
                      </td>
                      <td className="py-3.5 pr-4 text-ink-secondary">{row.role}</td>
                      <td className="py-3.5 pr-4 font-mono text-[12px] text-ink-primary">
                        {row.upstream}
                      </td>
                      <td className="py-3.5 pr-4 font-mono text-[12px] text-oxide whitespace-nowrap">
                        {row.license}
                      </td>
                      <td className="py-3.5 text-ink-secondary whitespace-nowrap">
                        {row.isolation}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        </section>

        {/* Bottom CTA */}
        <section className="mx-auto max-w-5xl px-6 py-16">
          <div className="flex flex-col gap-6 border-t border-hairline pt-10 sm:flex-row sm:items-center sm:justify-between">
            <div className="space-y-1.5">
              <h2 className="text-xl font-semibold tracking-[-0.02em] text-ink-primary">
                Built by Harshal Patel at IIT Bhilai
              </h2>
              <p className="text-sm text-ink-secondary">
                Drop in to talk systems, edge AI, GPUs, or test a track in the live stage.
              </p>
            </div>
            <div className="flex flex-wrap items-center gap-3">
              <a
                href="https://www.harshal.pro"
                target="_blank"
                rel="noreferrer"
                className="caliper-btn-ghost"
              >
                <span>harshal.pro</span>
                <ArrowUpRight className="h-3.5 w-3.5" aria-hidden="true" />
              </a>
              <Link href="/dashboard/onboarding" className="caliper-btn-signal">
                <span>Build your twin</span>
                <ArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
              </Link>
            </div>
          </div>
        </section>
      </main>

      <footer className="border-t border-hairline bg-void">
        <div className="mx-auto flex max-w-5xl flex-col items-start justify-between gap-4 px-6 py-8 text-xs text-ink-muted sm:flex-row sm:items-center">
          <BrandWordmark markSize={20} />
          <div className="flex flex-wrap items-center gap-6">
            <Link href="/" className="hover:text-ink-primary transition-colors">Home</Link>
            <Link href="/docs" className="hover:text-ink-primary transition-colors">Docs</Link>
            <Link href="/u/harshal" className="hover:text-ink-primary transition-colors">Live Twin</Link>
            <Link href="/sign-in" className="hover:text-ink-primary transition-colors">Sign in</Link>
          </div>
        </div>
      </footer>
    </div>
  );
}
