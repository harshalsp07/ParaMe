import React from 'react';
import Link from 'next/link';
import { ArrowRight, ArrowUpRight, Layers, Mic, Music2 } from 'lucide-react';
import type {
  AvatarMetadataResponse,
  Persona,
  PublicMetricsResponse,
  SongRecord,
} from '@/lib/api';
import { LandingStageClient } from '@/components/landing/LandingStageClient';
import { LandingSongGallery } from '@/components/landing/LandingSongGallery';

const API_BASE =
  process.env.API_BASE_URL ||
  process.env.NEXT_PUBLIC_API_URL ||
  'https://api.harshalsp.com';

const FEATURED_HANDLE = 'harshal';
const MIN_BENCHMARK_SAMPLES = 10;

export const revalidate = 60;

async function fetchJson<T>(url: string): Promise<T | null> {
  try {
    const res = await fetch(url, {
      next: { revalidate: 60 },
      headers: { Accept: 'application/json' },
    });
    if (!res.ok) {
      return null;
    }
    return (await res.json()) as T;
  } catch {
    return null;
  }
}

export default async function HomePage() {
  const [metricsRes, songsRes, personaRes, avatarRes] = await Promise.all([
    fetchJson<PublicMetricsResponse>(`${API_BASE}/api/metrics/public`),
    fetchJson<{ songs: SongRecord[]; count: number }>(
      `${API_BASE}/api/songs?persona=${FEATURED_HANDLE}&limit=4`
    ),
    fetchJson<Persona>(`${API_BASE}/api/personas/${FEATURED_HANDLE}`),
    fetchJson<AvatarMetadataResponse>(`${API_BASE}/api/avatars/${FEATURED_HANDLE}`),
  ]);

  const sampleCount = metricsRes?.sample_count ?? 0;
  const hasMeasuredLatency =
    sampleCount >= MIN_BENCHMARK_SAMPLES &&
    typeof metricsRes?.p50_ms === 'number' &&
    typeof metricsRes?.p95_ms === 'number';
  const songs = Array.isArray(songsRes?.songs) ? songsRes.songs : [];

  return (
    <div className="min-h-screen bg-void text-ink-primary flex flex-col">
      {/* Header */}
      <header className="sticky top-0 z-50 border-b border-hairline bg-[color-mix(in_srgb,var(--bg-void)_88%,transparent)] backdrop-blur-md">
        <div className="mx-auto flex max-w-7xl items-center justify-between gap-4 px-6 py-4">
          <Link href="/" className="flex items-center gap-3">
            <div className="flex h-8 w-8 items-center justify-center rounded-[var(--radius-badge)] border border-strong bg-chassis font-mono text-sm font-semibold text-signal">
              P
            </div>
            <div className="flex items-center gap-2">
              <span className="text-base font-semibold tracking-tight text-ink-primary">
                ParaMe
              </span>
              <span className="rounded-[var(--radius-badge)] border border-hairline bg-well px-1.5 py-0.5 font-mono text-[10px] uppercase tracking-[0.08em] text-ink-muted">
                2.0
              </span>
            </div>
          </Link>

          <nav className="hidden items-center gap-7 font-mono text-xs text-ink-secondary md:flex">
            <a
              href="#chapter-face"
              className="hover:text-ink-primary transition-colors duration-150 ease-detent"
            >
              01/FACE
            </a>
            <a
              href="#chapter-voice"
              className="hover:text-ink-primary transition-colors duration-150 ease-detent"
            >
              02/VOICE
            </a>
            <a
              href="#chapter-sing"
              className="hover:text-ink-primary transition-colors duration-150 ease-detent"
            >
              03/SING
            </a>
            <Link
              href="/about"
              className="hover:text-ink-primary transition-colors duration-150 ease-detent"
            >
              /about
            </Link>
            <Link
              href="/docs"
              className="hover:text-ink-primary transition-colors duration-150 ease-detent"
            >
              /docs
            </Link>
          </nav>

          <div className="flex items-center gap-2.5">
            <Link href="/dashboard/onboarding" className="caliper-btn-ghost hidden sm:inline-flex">
              Build yours
            </Link>
            <Link href={`/u/${FEATURED_HANDLE}?action=talk`} className="caliper-btn-signal">
              <span>Talk to Harshal</span>
              <ArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
            </Link>
          </div>
        </div>
      </header>

      <main className="flex-1">
        {/* Asymmetric Split Hero */}
        <section className="border-b border-hairline caliper-dot-grid">
          <div className="mx-auto grid max-w-7xl gap-12 px-6 py-16 lg:grid-cols-12 lg:items-center lg:py-24">
            <div className="space-y-7 lg:col-span-7">
              <div className="inline-flex items-center gap-2 rounded-[var(--radius-badge)] border border-hairline bg-chassis px-3 py-1.5 font-mono text-[11px] uppercase tracking-[0.08em] text-ink-secondary">
                <span className="h-1.5 w-1.5 rounded-full bg-signal" aria-hidden="true" />
                <span>AI Digital Twin · 3D Gaussian Head · Dual-Tier Voice</span>
              </div>

              <h1 className="text-4xl font-bold tracking-tight text-ink-primary leading-[1.06] sm:text-5xl lg:text-6xl">
                An AI digital twin built from real geometry, real voice models, and measured telemetry.
              </h1>

              <p className="max-w-2xl text-base leading-relaxed text-ink-secondary">
                ParaMe turns a portrait and consented voice recordings into an interactive AI digital
                twin. It renders in the browser via a lazy-loaded Gaussian splat or GLB mesh, speaks
                through a unified lip-sync audio bus, and performs original songs generated from
                your own vocal timbre.
              </p>

              {/* Honest Live Metrics Readout */}
              <div className="rounded-[var(--radius-card)] border border-hairline bg-chassis p-4 sm:p-5">
                <div className="flex flex-wrap items-center justify-between gap-2 border-b border-hairline pb-3">
                  <span className="caliper-label">PUBLIC END-TO-END LATENCY (30D)</span>
                  <span className="font-mono text-[10px] uppercase tracking-[0.08em] text-ink-muted tabular-nums">
                    SOURCE: /api/metrics/public
                  </span>
                </div>

                {hasMeasuredLatency ? (
                  <div className="mt-4 grid grid-cols-3 gap-4 font-mono">
                    <div>
                      <div className="text-[10px] uppercase tracking-[0.08em] text-ink-muted">
                        p50
                      </div>
                      <div className="mt-1 text-2xl font-semibold tabular-nums text-ink-primary">
                        {metricsRes!.p50_ms!.toFixed(1)}
                        <span className="ml-1 text-xs font-normal text-ink-secondary">ms</span>
                      </div>
                    </div>
                    <div>
                      <div className="text-[10px] uppercase tracking-[0.08em] text-ink-muted">
                        p95
                      </div>
                      <div className="mt-1 text-2xl font-semibold tabular-nums text-ink-primary">
                        {metricsRes!.p95_ms!.toFixed(1)}
                        <span className="ml-1 text-xs font-normal text-ink-secondary">ms</span>
                      </div>
                    </div>
                    <div>
                      <div className="text-[10px] uppercase tracking-[0.08em] text-ink-muted">
                        SAMPLES
                      </div>
                      <div className="mt-1 text-2xl font-semibold tabular-nums text-state-live">
                        {sampleCount}{' '}
                        <span className="text-xs font-normal text-ink-secondary">samples</span>
                      </div>
                    </div>
                  </div>
                ) : (
                  <div className="mt-4 flex flex-wrap items-center justify-between gap-3">
                    <div className="flex items-center gap-2.5">
                      <span
                        className="h-2 w-2 rounded-full bg-state-warn"
                        aria-hidden="true"
                      />
                      <span className="font-mono text-xs font-semibold uppercase tracking-[0.08em] text-state-warn">
                        LIVE BENCHMARK COLLECTING
                      </span>
                    </div>
                    <span className="font-mono text-xs tabular-nums text-ink-secondary">
                      {sampleCount} / {MIN_BENCHMARK_SAMPLES} samples recorded
                    </span>
                  </div>
                )}
              </div>

              {/* Hero CTAs */}
              <div className="flex flex-wrap items-center gap-3 pt-1">
                <Link
                  href={`/u/${FEATURED_HANDLE}?action=talk`}
                  className="caliper-btn-signal px-6 py-3 text-sm"
                >
                  <span>Talk to Harshal</span>
                  <ArrowRight className="h-4 w-4" aria-hidden="true" />
                </Link>
                <Link
                  href="/dashboard/onboarding"
                  className="caliper-btn-ghost px-6 py-3 text-sm"
                >
                  <span>Build yours</span>
                  <ArrowUpRight className="h-4 w-4" aria-hidden="true" />
                </Link>
              </div>
            </div>

            <div className="lg:col-span-5">
              <div className="rounded-[var(--radius-card)] border border-hairline bg-chassis p-4">
                <LandingStageClient
                  persona={personaRes}
                  avatar={avatarRes}
                  handle={FEATURED_HANDLE}
                />
              </div>
            </div>
          </div>
        </section>

        {/* Chapter 01: FACE / LAM */}
        <section id="chapter-face" className="border-b border-hairline">
          <div className="mx-auto max-w-7xl px-6 py-20">
            <div className="grid gap-10 lg:grid-cols-12 lg:items-start">
              <div className="space-y-4 lg:col-span-5">
                <div className="inline-flex items-center gap-2 font-mono text-xs uppercase tracking-[0.08em] text-oxide">
                  <Layers className="h-4 w-4" aria-hidden="true" />
                  <span>01 FACE / LAM</span>
                </div>
                <h2 className="text-3xl font-bold tracking-tight text-ink-primary">
                  Single-view 3D Gaussian head with automatic mesh fallback.
                </h2>
                <p className="text-sm leading-relaxed text-ink-secondary">
                  The Modal worker in <code className="font-mono text-ink-primary">gpu/build_face.py</code>{' '}
                  runs pinned <code className="font-mono text-ink-primary">aigc3d/LAM</code> weights to
                  build a rigged head archive and preview poster. If the exported zip exceeds 6 MiB,
                  it prunes splats via <code className="font-mono text-ink-primary">@playcanvas/splat-transform</code>.
                </p>
              </div>

              <div className="grid gap-4 sm:grid-cols-2 lg:col-span-7">
                <div className="caliper-panel p-5 space-y-2">
                  <div className="caliper-label">RENDERER PIPELINE</div>
                  <div className="text-sm font-semibold text-ink-primary">
                    Poster LCP -&gt; lazy splat or GLB
                  </div>
                  <p className="text-xs leading-relaxed text-ink-secondary">
                    Visitors see an eager WebP poster first. The heavy splat renderer is imported
                    dynamically off the main bundle and drops to a Three.js GLB mesh if WebGL
                    performance falls behind.
                  </p>
                </div>
                <div className="caliper-panel p-5 space-y-2">
                  <div className="caliper-label">ANIMATION CORE</div>
                  <div className="text-sm font-semibold text-ink-primary">
                    Rust/WASM ARKit-52 animator
                  </div>
                  <p className="text-xs leading-relaxed text-ink-secondary">
                    <code className="font-mono text-ink-primary">twin-core</code> outputs 60 floats
                    per frame (52 ARKit blendshapes, head rotation, and dual eye gaze) while
                    respecting <code className="font-mono text-ink-primary">prefers-reduced-motion</code>.
                  </p>
                </div>
              </div>
            </div>
          </div>
        </section>

        {/* Chapter 02: VOICE / S1·PIPER */}
        <section id="chapter-voice" className="border-b border-hairline bg-chassis">
          <div className="mx-auto max-w-7xl px-6 py-20">
            <div className="grid gap-10 lg:grid-cols-12 lg:items-start">
              <div className="space-y-4 lg:col-span-5">
                <div className="inline-flex items-center gap-2 font-mono text-xs uppercase tracking-[0.08em] text-oxide">
                  <Mic className="h-4 w-4" aria-hidden="true" />
                  <span>02 VOICE / S1·PIPER</span>
                </div>
                <h2 className="text-3xl font-bold tracking-tight text-ink-primary">
                  Two isolated speech tiers behind a consent-gated training job.
                </h2>
                <p className="text-sm leading-relaxed text-ink-secondary">
                  Speech synthesis splits between high-fidelity{' '}
                  <code className="font-mono text-ink-primary">OpenAudio S1-mini</code> (Modal L4 or
                  hosted Fish API) and an isolated GPL-3.0{' '}
                  <code className="font-mono text-ink-primary">piper1-gpl</code> CPU worker. No
                  benchmark figures are fabricated; live numbers publish above once 10+ samples land.
                </p>
                <Link
                  href="/docs#benchmarks"
                  className="inline-flex items-center gap-1.5 font-mono text-xs uppercase tracking-[0.06em] text-signal hover:text-signal-hover transition-colors duration-150 ease-detent"
                >
                  <span>Read benchmark status</span>
                  <ArrowUpRight className="h-3.5 w-3.5" aria-hidden="true" />
                </Link>
              </div>

              <div className="grid gap-4 sm:grid-cols-3 lg:col-span-7">
                <div className="rounded-[var(--radius-card)] border border-hairline bg-well p-5 space-y-2">
                  <div className="caliper-label">TIER 1 · L4</div>
                  <div className="text-sm font-semibold text-ink-primary">OpenAudio S1-mini</div>
                  <p className="text-xs leading-relaxed text-ink-secondary">
                    Expressive cloning for personal twins via{' '}
                    <code className="font-mono text-ink-primary">gpu/speak_s1mini.py</code>, with a
                    Fish API toggle for commercial use.
                  </p>
                </div>
                <div className="rounded-[var(--radius-card)] border border-hairline bg-well p-5 space-y-2">
                  <div className="caliper-label">TIER 2 · CPU</div>
                  <div className="text-sm font-semibold text-ink-primary">Piper ONNX</div>
                  <p className="text-xs leading-relaxed text-ink-secondary">
                    Runs inside its own standalone container (<code className="font-mono text-ink-primary">gpu/speak_piper.py</code>)
                    communicating solely over authenticated HTTP JSON.
                  </p>
                </div>
                <div className="rounded-[var(--radius-card)] border border-hairline bg-well p-5 space-y-2">
                  <div className="caliper-label">CONSENT &amp; SYNC</div>
                  <div className="text-sm font-semibold text-ink-primary">ECAPA-TDNN + 40 ms bus</div>
                  <p className="text-xs leading-relaxed text-ink-secondary">
                    Training aborts if cosine similarity drops below{' '}
                    <code className="font-mono text-ink-primary">0.65</code>. Playback delays
                    audio 40 ms so facial lips lead heard sound.
                  </p>
                </div>
              </div>
            </div>
          </div>
        </section>

        {/* Chapter 03: SING / ACE+RVC */}
        <section id="chapter-sing" className="border-b border-hairline">
          <div className="mx-auto max-w-7xl px-6 py-20 space-y-10">
            <div className="grid gap-6 lg:grid-cols-12 lg:items-end">
              <div className="space-y-4 lg:col-span-7">
                <div className="inline-flex items-center gap-2 font-mono text-xs uppercase tracking-[0.08em] text-oxide">
                  <Music2 className="h-4 w-4" aria-hidden="true" />
                  <span>03 SING / ACE+RVC</span>
                </div>
                <h2 className="text-3xl font-bold tracking-tight text-ink-primary">
                  Original tracks converted into the twin&apos;s vocal timbre.
                </h2>
                <p className="text-sm leading-relaxed text-ink-secondary">
                  <code className="font-mono text-ink-primary">gpu/sing.py</code> composes 20–90 s
                  songs with <code className="font-mono text-ink-primary">ACE-Step-1.5</code>,
                  splits stems with <code className="font-mono text-ink-primary">demucs</code>{' '}
                  (<code className="font-mono text-ink-primary">htdemucs</code>), and converts
                  vocals with RVC v2 or zero-shot <code className="font-mono text-ink-primary">seed-vc</code>.
                  Prompt guardrails block artist imitation and copyrighted lyrics.
                </p>
              </div>
              <div className="flex lg:col-span-5 lg:justify-end">
                <div className="rounded-[var(--radius-control)] border border-hairline bg-chassis px-4 py-3 font-mono text-[11px] uppercase tracking-[0.08em] text-ink-secondary">
                  FEED: GET /api/songs?persona={FEATURED_HANDLE}&amp;limit=4
                </div>
              </div>
            </div>

            <LandingSongGallery songs={songs} handle={FEATURED_HANDLE} />
          </div>
        </section>
      </main>

      {/* Footer */}
      <footer className="bg-chassis">
        <div className="mx-auto flex max-w-7xl flex-col items-start justify-between gap-4 px-6 py-10 font-mono text-xs text-ink-muted sm:flex-row sm:items-center">
          <div className="flex items-center gap-3">
            <span className="font-semibold text-ink-primary">ParaMe</span>
            <span>·</span>
            <span>CALIPER / Obsidian Matte</span>
          </div>
          <div className="flex flex-wrap items-center gap-6">
            <Link
              href={`/u/${FEATURED_HANDLE}`}
              className="hover:text-ink-primary transition-colors duration-150 ease-detent"
            >
              /u/{FEATURED_HANDLE}
            </Link>
            <Link
              href="/about"
              className="hover:text-ink-primary transition-colors duration-150 ease-detent"
            >
              /about
            </Link>
            <Link
              href="/docs"
              className="hover:text-ink-primary transition-colors duration-150 ease-detent"
            >
              /docs
            </Link>
            <Link
              href="/dashboard/onboarding"
              className="hover:text-ink-primary transition-colors duration-150 ease-detent"
            >
              /dashboard/onboarding
            </Link>
          </div>
        </div>
      </footer>
    </div>
  );
}
