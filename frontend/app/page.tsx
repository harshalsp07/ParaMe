import React from 'react';
import Link from 'next/link';
import { ArrowRight, ArrowUpRight } from 'lucide-react';
import type {
  AvatarMetadataResponse,
  Persona,
  PublicMetricsResponse,
  SongRecord,
} from '@/lib/api';
import { LandingStageClient } from '@/components/landing/LandingStageClient';
import { LandingSongGallery } from '@/components/landing/LandingSongGallery';
import { SiteHeader } from '@/components/SiteHeader';
import { BrandWordmark } from '@/components/BrandMark';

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
      <SiteHeader active="home" featuredHandle={FEATURED_HANDLE} />

      <main className="flex-1">
        {/* Hero — open obsidian canvas, single focal portrait stage */}
        <section className="border-b border-hairline">
          <div className="mx-auto grid max-w-7xl gap-12 px-6 py-14 lg:grid-cols-12 lg:items-center lg:gap-16 lg:py-20">
            <div className="space-y-8 lg:col-span-6">
              <div className="space-y-5">
                <h1 className="text-4xl font-semibold tracking-[-0.03em] text-ink-primary leading-[1.05] sm:text-5xl lg:text-[3.5rem]">
                  Your digital twin, built to look, speak, and sing like you.
                </h1>

                <p className="max-w-lg text-[16px] leading-relaxed text-ink-secondary">
                  Turn a single portrait and consented voice takes into an interactive AI digital
                  twin that runs right in the browser, remembers real context, and performs
                  original tracks in your timbre.
                </p>
              </div>

              <div className="flex flex-wrap items-center gap-3">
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

              {/* Quiet hairline-divided live telemetry readout */}
              <div className="border-t border-hairline pt-6">
                {hasMeasuredLatency ? (
                  <div className="grid grid-cols-3 gap-6 font-mono">
                    <div>
                      <div className="text-[11px] uppercase tracking-[0.06em] text-ink-muted">
                        Median (30d)
                      </div>
                      <div className="mt-1.5 text-2xl font-medium tabular-nums text-ink-primary">
                        {metricsRes!.p50_ms!.toFixed(1)}
                        <span className="ml-1 text-xs font-normal text-ink-secondary">ms</span>
                      </div>
                    </div>
                    <div>
                      <div className="text-[11px] uppercase tracking-[0.06em] text-ink-muted">
                        p95 (30d)
                      </div>
                      <div className="mt-1.5 text-2xl font-medium tabular-nums text-ink-primary">
                        {metricsRes!.p95_ms!.toFixed(1)}
                        <span className="ml-1 text-xs font-normal text-ink-secondary">ms</span>
                      </div>
                    </div>
                    <div>
                      <div className="text-[11px] uppercase tracking-[0.06em] text-ink-muted">
                        Measured
                      </div>
                      <div className="mt-1.5 text-2xl font-medium tabular-nums text-state-live">
                        {sampleCount}{' '}
                        <span className="text-xs font-normal text-ink-secondary">samples</span>
                      </div>
                    </div>
                  </div>
                ) : (
                  <div className="flex flex-wrap items-center justify-between gap-4">
                    <div className="flex items-center gap-2.5">
                      <span
                        className="h-2 w-2 rounded-full bg-state-warn"
                        aria-hidden="true"
                      />
                      <span className="font-mono text-xs font-medium uppercase tracking-[0.06em] text-state-warn">
                        Live benchmark collecting
                      </span>
                    </div>
                    <span className="font-mono text-xs tabular-nums text-ink-secondary">
                      {sampleCount} / {MIN_BENCHMARK_SAMPLES} samples recorded
                    </span>
                  </div>
                )}
              </div>
            </div>

            <div className="lg:col-span-6">
              <LandingStageClient
                persona={personaRes}
                avatar={avatarRes}
                handle={FEATURED_HANDLE}
              />
            </div>
          </div>
        </section>

        {/* Face band — clean hairline-divided index (no card soup) */}
        <section id="face" className="border-b border-hairline">
          <div className="mx-auto max-w-7xl px-6 py-20 lg:py-24">
            <div className="grid gap-12 lg:grid-cols-12 lg:items-start">
              <div className="space-y-4 lg:col-span-5">
                <p className="text-xs font-medium uppercase tracking-[0.1em] text-oxide">
                  3D Likeness
                </p>
                <h2 className="text-3xl font-semibold tracking-[-0.02em] text-ink-primary leading-[1.12] sm:text-4xl">
                  One portrait becomes a rigged head that renders anywhere.
                </h2>
                <p className="text-[15px] leading-relaxed text-ink-secondary">
                  Every uploaded portrait goes through a single-view reconstruction job on demand,
                  exporting both a Gaussian splat head and a fast preview poster. Visitors on older
                  phones drop seamlessly to a lightweight 3D mesh without losing lip sync.
                </p>
              </div>

              <div className="divide-y divide-hairline border-t border-b border-hairline lg:col-span-7">
                <div className="grid gap-2 py-6 sm:grid-cols-12 sm:gap-6">
                  <div className="text-sm font-semibold text-ink-primary sm:col-span-4">
                    Fast first frame
                  </div>
                  <p className="text-sm leading-relaxed text-ink-secondary sm:col-span-8">
                    A crisp preview poster paints immediately while the 3D engine loads lazily
                    off the main bundle, keeping page loads snappy on mobile connections.
                  </p>
                </div>
                <div className="grid gap-2 py-6 sm:grid-cols-12 sm:gap-6">
                  <div className="text-sm font-semibold text-ink-primary sm:col-span-4">
                    Automatic fallback
                  </div>
                  <p className="text-sm leading-relaxed text-ink-secondary sm:col-span-8">
                    The stage watches frame times in real time and steps down resolution or switches
                    to a Three.js GLB mesh whenever WebGL headroom gets tight.
                  </p>
                </div>
                <div className="grid gap-2 py-6 sm:grid-cols-12 sm:gap-6">
                  <div className="text-sm font-semibold text-ink-primary sm:col-span-4">
                    Natural motion
                  </div>
                  <p className="text-sm leading-relaxed text-ink-secondary sm:col-span-8">
                    A compact Rust/WASM animation engine drives 52 ARKit facial targets, eye gaze,
                    and blinks every frame while honoring reduced-motion preferences.
                  </p>
                </div>
              </div>
            </div>
          </div>
        </section>

        {/* Voice band — seamless matte studio microphone photography */}
        <section id="voice" className="border-b border-hairline">
          <div className="mx-auto max-w-7xl px-6 py-20 lg:py-24">
            <div className="grid gap-12 lg:grid-cols-12 lg:items-center">
              <div className="order-2 lg:order-1 lg:col-span-6">
                <div className="relative overflow-hidden">
                  {/* eslint-disable-next-line @next/next/no-img-element */}
                  <img
                    src="/images/voice-studio-mic.webp"
                    alt="Matte charcoal studio condenser microphone"
                    width={1280}
                    height={720}
                    className="h-auto w-full object-cover select-none"
                    decoding="async"
                  />
                </div>
              </div>

              <div className="order-1 space-y-6 lg:order-2 lg:col-span-6">
                <div className="space-y-4">
                  <p className="text-xs font-medium uppercase tracking-[0.1em] text-oxide">
                    Voice &amp; Consent
                  </p>
                  <h2 className="text-3xl font-semibold tracking-[-0.02em] text-ink-primary leading-[1.12] sm:text-4xl">
                    Real speech cloning, gated by your spoken consent.
                  </h2>
                  <p className="text-[15px] leading-relaxed text-ink-secondary">
                    Guided studio recording captures clean 16-bit PCM takes directly in the
                    browser. Before training begins, speaker verification confirms the consent take
                    matches the rest of the dataset and aborts if similarity falls below 0.65.
                  </p>
                </div>

                <div className="divide-y divide-hairline border-t border-b border-hairline">
                  <div className="flex flex-col gap-1 py-4 sm:flex-row sm:items-baseline sm:justify-between sm:gap-6">
                    <span className="text-sm font-medium text-ink-primary">Expressive tier</span>
                    <span className="text-sm text-ink-secondary sm:text-right">
                      OpenAudio S1-mini on dedicated L4 GPU, with hosted API option
                    </span>
                  </div>
                  <div className="flex flex-col gap-1 py-4 sm:flex-row sm:items-baseline sm:justify-between sm:gap-6">
                    <span className="text-sm font-medium text-ink-primary">Responsive tier</span>
                    <span className="text-sm text-ink-secondary sm:text-right">
                      Isolated Piper ONNX CPU worker for fast, low-cost turns
                    </span>
                  </div>
                  <div className="flex flex-col gap-1 py-4 sm:flex-row sm:items-baseline sm:justify-between sm:gap-6">
                    <span className="text-sm font-medium text-ink-primary">Lip-sync timing</span>
                    <span className="text-sm text-ink-secondary sm:text-right">
                      40 ms audio delay bus so facial movement leads heard sound
                    </span>
                  </div>
                </div>

                <Link
                  href="/docs#benchmarks"
                  className="inline-flex items-center gap-1.5 text-sm font-medium text-signal transition-colors duration-150 ease-detent hover:text-signal-hover"
                >
                  <span>Read benchmark status</span>
                  <ArrowUpRight className="h-4 w-4" aria-hidden="true" />
                </Link>
              </div>
            </div>
          </div>
        </section>

        {/* Singing band — seamless matte analog reel platter + live gallery */}
        <section id="sing" className="border-b border-hairline">
          <div className="mx-auto max-w-7xl space-y-14 px-6 py-20 lg:py-24">
            <div className="grid gap-12 lg:grid-cols-12 lg:items-center">
              <div className="space-y-4 lg:col-span-5">
                <p className="text-xs font-medium uppercase tracking-[0.1em] text-oxide">
                  Original Singing
                </p>
                <h2 className="text-3xl font-semibold tracking-[-0.02em] text-ink-primary leading-[1.12] sm:text-4xl">
                  Generate short original tracks sung in your vocal timbre.
                </h2>
                <p className="text-[15px] leading-relaxed text-ink-secondary">
                  Songs run 20 to 90 seconds from original prompts, separate stems cleanly, and
                  convert the vocal line into your trained voice model. Built-in guardrails block
                  artist imitation and copyrighted lyrics before a GPU spins up.
                </p>
              </div>

              <div className="lg:col-span-7">
                <div className="relative overflow-hidden">
                  {/* eslint-disable-next-line @next/next/no-img-element */}
                  <img
                    src="/images/sing-reel-platter.webp"
                    alt="Matte obsidian studio tape reel and turntable platter"
                    width={1280}
                    height={720}
                    className="h-auto w-full object-cover select-none"
                    decoding="async"
                  />
                </div>
              </div>
            </div>

            <div className="space-y-5">
              <div className="flex flex-wrap items-baseline justify-between gap-2 border-b border-hairline pb-3">
                <h3 className="text-sm font-semibold text-ink-primary">
                  Published tracks from Harshal
                </h3>
                <Link
                  href={`/u/${encodeURIComponent(FEATURED_HANDLE)}`}
                  className="text-xs font-medium text-ink-secondary transition-colors hover:text-ink-primary"
                >
                  Open full twin studio
                </Link>
              </div>
              <LandingSongGallery songs={songs} handle={FEATURED_HANDLE} />
            </div>
          </div>
        </section>
      </main>

      {/* Clean minimal footer */}
      <footer className="bg-void">
        <div className="mx-auto flex max-w-7xl flex-col items-start justify-between gap-6 px-6 py-10 text-xs text-ink-muted sm:flex-row sm:items-center">
          <div className="flex items-center gap-3">
            <BrandWordmark markSize={20} />
            <span aria-hidden="true">·</span>
            <span>Interactive AI digital twins</span>
          </div>
          <div className="flex flex-wrap items-center gap-6">
            <Link
              href={`/u/${FEATURED_HANDLE}`}
              className="transition-colors duration-150 ease-detent hover:text-ink-primary"
            >
              Try Harshal
            </Link>
            <Link
              href="/about"
              className="transition-colors duration-150 ease-detent hover:text-ink-primary"
            >
              About
            </Link>
            <Link
              href="/docs"
              className="transition-colors duration-150 ease-detent hover:text-ink-primary"
            >
              Docs
            </Link>
            <Link
              href="/sign-in"
              className="transition-colors duration-150 ease-detent hover:text-ink-primary"
            >
              Sign in
            </Link>
            <Link
              href="/dashboard"
              className="transition-colors duration-150 ease-detent hover:text-ink-primary"
            >
              Dashboard
            </Link>
          </div>
        </div>
      </footer>
    </div>
  );
}
