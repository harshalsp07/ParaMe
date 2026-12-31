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

      <main id="main-content" className="flex-1">
        {/* Hero */}
        <section className="border-b border-hairline">
          <div className="mx-auto grid max-w-7xl gap-8 px-6 py-8 lg:grid-cols-12 lg:items-center lg:gap-12 lg:py-10">
            <div className="space-y-6 lg:col-span-6">
              <div className="space-y-4">
                <h1 className="text-balance text-4xl font-semibold tracking-[-0.03em] text-ink-primary leading-[1.05] sm:text-5xl lg:text-[3.4rem]">
                  A lifelike version of you that talks, remembers, and sings.
                </h1>

                <p className="max-w-lg text-[16px] leading-relaxed text-ink-secondary">
                  Start with one clear portrait and a few short voice recordings. ParaMe builds an
                  interactive AI digital twin anyone can talk to right in their browser.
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

              {/* Instant conversation starters deep-linking into /u/harshal */}
              <div className="flex flex-wrap items-center gap-2">
                {[
                  'What are you building right now?',
                  'Tell me about your GPU stack',
                  'Walk me through your origin story',
                ].map((prompt) => (
                  <Link
                    key={prompt}
                    href={`/u/${FEATURED_HANDLE}?prompt=${encodeURIComponent(prompt)}`}
                    className="rounded-full border border-hairline bg-chassis px-3 py-1 text-xs text-ink-secondary transition-colors duration-150 ease-detent hover:border-signal hover:text-ink-primary"
                  >
                    {prompt}
                  </Link>
                ))}
              </div>

              {/* Honest live response indicator */}
              <div className="border-t border-hairline pt-5">
                {hasMeasuredLatency ? (
                  <div className="grid grid-cols-3 gap-6 font-mono">
                    <div>
                      <div className="text-[11px] uppercase tracking-[0.06em] text-ink-muted">
                        Typical reply
                      </div>
                      <div className="mt-1.5 text-2xl font-medium tabular-nums text-ink-primary">
                        {metricsRes!.p50_ms!.toFixed(1)}
                        <span className="ml-1 text-xs font-normal text-ink-secondary">ms</span>
                      </div>
                    </div>
                    <div>
                      <div className="text-[11px] uppercase tracking-[0.06em] text-ink-muted">
                        95% under
                      </div>
                      <div className="mt-1.5 text-2xl font-medium tabular-nums text-ink-primary">
                        {metricsRes!.p95_ms!.toFixed(1)}
                        <span className="ml-1 text-xs font-normal text-ink-secondary">ms</span>
                      </div>
                    </div>
                    <div>
                      <div className="text-[11px] uppercase tracking-[0.06em] text-ink-muted">
                        Calls measured
                      </div>
                      <div className="mt-1.5 text-2xl font-medium tabular-nums text-state-live">
                        {sampleCount}{' '}
                        <span className="text-xs font-normal text-ink-secondary">samples</span>
                      </div>
                    </div>
                  </div>
                ) : (
                  <div className="space-y-2.5">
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
                    <div className="h-1.5 w-full overflow-hidden rounded-full bg-well">
                      <div
                        className="h-full origin-left rounded-full bg-state-warn transition-transform duration-300 ease-detent"
                        style={{
                          transform: `scaleX(${Math.min(1, sampleCount / MIN_BENCHMARK_SAMPLES)})`,
                        }}
                      />
                    </div>
                  </div>
                )}
              </div>
            </div>

            <div className="mx-auto w-full max-w-[380px] lg:col-span-6 lg:max-w-[400px] lg:justify-self-end">
              <LandingStageClient
                persona={personaRes}
                avatar={avatarRes}
                handle={FEATURED_HANDLE}
              />
            </div>
          </div>
        </section>

        {/* 3D Likeness */}
        <section id="face" className="border-b border-hairline">
          <div className="mx-auto max-w-7xl px-6 py-20 lg:py-24">
            <div className="grid gap-12 lg:grid-cols-12 lg:items-start">
              <div className="space-y-4 lg:col-span-5">
                <p className="text-xs font-medium uppercase tracking-[0.1em] text-oxide">
                  3D Likeness
                </p>
                <h2 className="text-balance text-3xl font-semibold tracking-[-0.02em] text-ink-primary leading-[1.12] sm:text-4xl">
                  One photo turns into a moving face you can talk to.
                </h2>
                <p className="text-[15px] leading-relaxed text-ink-secondary">
                  Upload a single front-facing portrait. Your twin looks at you, blinks, smiles,
                  and moves its mouth in time with every spoken word.
                </p>
              </div>

              <div className="divide-y divide-hairline border-t border-b border-hairline lg:col-span-7">
                <div className="grid gap-2 py-6 sm:grid-cols-12 sm:gap-6">
                  <div className="text-sm font-semibold text-ink-primary sm:col-span-4">
                    Opens right away
                  </div>
                  <p className="text-sm leading-relaxed text-ink-secondary sm:col-span-8">
                    Visitors see your portrait immediately while the full 3D view warms up quietly
                    in the background.
                  </p>
                </div>
                <div className="grid gap-2 py-6 sm:grid-cols-12 sm:gap-6">
                  <div className="text-sm font-semibold text-ink-primary sm:col-span-4">
                    Smooth on every phone
                  </div>
                  <p className="text-sm leading-relaxed text-ink-secondary sm:col-span-8">
                    If a visitor is on an older phone or slow connection, the view adjusts itself
                    automatically so the conversation keeps flowing.
                  </p>
                </div>
                <div className="grid gap-2 py-6 sm:grid-cols-12 sm:gap-6">
                  <div className="text-sm font-semibold text-ink-primary sm:col-span-4">
                    Calm, natural expressions
                  </div>
                  <p className="text-sm leading-relaxed text-ink-secondary sm:col-span-8">
                    Subtle nods, blinks, and mood shifts follow the tone of the conversation,
                    and visitors can soften motion anytime.
                  </p>
                </div>
              </div>
            </div>
          </div>
        </section>

        {/* Voice & Consent */}
        <section id="voice" className="border-b border-hairline">
          <div className="mx-auto max-w-7xl px-6 py-20 lg:py-24">
            <div className="grid gap-12 lg:grid-cols-12 lg:items-center">
              <div className="order-2 lg:order-1 lg:col-span-6">
                <div className="relative overflow-hidden rounded-[var(--radius-card)]">
                  {/* eslint-disable-next-line @next/next/no-img-element */}
                  <img
                    src="/images/voice-studio-mic.webp"
                    alt="Studio condenser microphone"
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
                  <h2 className="text-balance text-3xl font-semibold tracking-[-0.02em] text-ink-primary leading-[1.12] sm:text-4xl">
                    Your real voice — unlocked only by your permission.
                  </h2>
                  <p className="text-[15px] leading-relaxed text-ink-secondary">
                    Record a few short lines directly in your browser. Nothing trains until your
                    spoken permission clip matches your own voice, so nobody else can clone you.
                  </p>
                </div>

                <div className="divide-y divide-hairline border-t border-b border-hairline">
                  <div className="flex flex-col gap-1 py-4 sm:flex-row sm:items-baseline sm:justify-between sm:gap-6">
                    <span className="text-sm font-medium text-ink-primary">Natural tone</span>
                    <span className="text-sm text-ink-secondary sm:text-right">
                      Pauses, warmth, and pacing that sound like a real conversation
                    </span>
                  </div>
                  <div className="flex flex-col gap-1 py-4 sm:flex-row sm:items-baseline sm:justify-between sm:gap-6">
                    <span className="text-sm font-medium text-ink-primary">Fast replies</span>
                    <span className="text-sm text-ink-secondary sm:text-right">
                      Answers begin speaking quickly with live word-by-word captions
                    </span>
                  </div>
                  <div className="flex flex-col gap-1 py-4 sm:flex-row sm:items-baseline sm:justify-between sm:gap-6">
                    <span className="text-sm font-medium text-ink-primary">Lips in sync</span>
                    <span className="text-sm text-ink-secondary sm:text-right">
                      Mouth movement stays tightly matched with every spoken syllable
                    </span>
                  </div>
                </div>

                <Link
                  href="/benchmarks"
                  className="inline-flex items-center gap-1.5 text-sm font-medium text-signal transition-colors duration-150 ease-detent hover:text-signal-hover"
                >
                  <span>See live response times</span>
                  <ArrowUpRight className="h-4 w-4" aria-hidden="true" />
                </Link>
              </div>
            </div>
          </div>
        </section>

        {/* Original Singing */}
        <section id="sing" className="border-b border-hairline">
          <div className="mx-auto max-w-7xl space-y-14 px-6 py-20 lg:py-24">
            <div className="grid gap-12 lg:grid-cols-12 lg:items-center">
              <div className="space-y-4 lg:col-span-5">
                <p className="text-xs font-medium uppercase tracking-[0.1em] text-oxide">
                  Original Singing
                </p>
                <h2 className="text-balance text-3xl font-semibold tracking-[-0.02em] text-ink-primary leading-[1.12] sm:text-4xl">
                  Write a mood and hear a short song in your voice.
                </h2>
                <p className="text-[15px] leading-relaxed text-ink-secondary">
                  Turn an idea into a 20 to 90 second original track with synced lyrics and a
                  shareable link. Artist lookalikes and copyrighted lyrics are blocked
                  automatically so every song stays original.
                </p>
              </div>

              <div className="lg:col-span-7">
                <div className="relative overflow-hidden rounded-[var(--radius-card)]">
                  {/* eslint-disable-next-line @next/next/no-img-element */}
                  <img
                    src="/images/sing-reel-platter.webp"
                    alt="Analog studio tape reel and turntable"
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
                  Songs from Harshal
                </h3>
                <Link
                  href={`/u/${encodeURIComponent(FEATURED_HANDLE)}`}
                  className="text-xs font-medium text-ink-secondary transition-colors hover:text-ink-primary"
                >
                  Open full twin page
                </Link>
              </div>
              <LandingSongGallery songs={songs} handle={FEATURED_HANDLE} />
            </div>
          </div>
        </section>

        {/* Memory & Story */}
        <section id="memory" className="border-b border-hairline">
          <div className="mx-auto max-w-7xl px-6 py-20 lg:py-24">
            <div className="grid gap-12 lg:grid-cols-12 lg:items-center">
              <div className="space-y-5 lg:col-span-5">
                <p className="text-xs font-medium uppercase tracking-[0.1em] text-oxide">
                  Memory &amp; Story
                </p>
                <h2 className="text-balance text-3xl font-semibold tracking-[-0.02em] text-ink-primary leading-[1.12] sm:text-4xl">
                  Answers from your real life — never guesswork.
                </h2>
                <p className="text-[15px] leading-relaxed text-ink-secondary">
                  Answer a guided interview about your story, beliefs, and limits. Your core
                  values always stay front and center, private notes stay strictly yours, and you
                  can download or delete your memories anytime.
                </p>
                <div className="flex flex-wrap items-center gap-4 pt-1">
                  <Link
                    href="/dashboard/interview"
                    className="inline-flex items-center gap-1.5 text-sm font-medium text-signal transition-colors duration-150 ease-detent hover:text-signal-hover"
                  >
                    <span>Start your story</span>
                    <ArrowRight className="h-4 w-4" aria-hidden="true" />
                  </Link>
                  <Link
                    href="/dashboard/memories"
                    className="inline-flex items-center gap-1.5 text-sm font-medium text-ink-secondary transition-colors duration-150 ease-detent hover:text-ink-primary"
                  >
                    <span>Open memories</span>
                    <ArrowUpRight className="h-4 w-4" aria-hidden="true" />
                  </Link>
                </div>
              </div>

              <div className="lg:col-span-7">
                <div className="overflow-hidden rounded-[var(--radius-card)] border border-hairline bg-[var(--diagram-plate)]">
                  {/* eslint-disable-next-line @next/next/no-img-element */}
                  <img
                    src="/images/diagrams/memory-os-schematic.svg"
                    alt="How your twin remembers you: share your story, organize and protect it, recall what matters, and send unanswered questions back to you"
                    width={920}
                    height={340}
                    className="w-full h-auto"
                    decoding="async"
                  />
                </div>
              </div>
            </div>
          </div>
        </section>

        {/* Share Everywhere */}
        <section id="channels" className="border-b border-hairline bg-chassis">
          <div className="mx-auto max-w-7xl px-6 py-20 lg:py-24">
            <div className="grid gap-12 lg:grid-cols-12 lg:items-center">
              <div className="order-2 lg:order-1 lg:col-span-7">
                <div className="overflow-hidden rounded-[var(--radius-card)] border border-hairline bg-[var(--diagram-plate)]">
                  {/* eslint-disable-next-line @next/next/no-img-element */}
                  <img
                    src="/images/diagrams/widget-embed-schematic.svg"
                    alt="How your twin appears everywhere: a small button on your website opens into a full conversation, connected across messaging apps and email"
                    width={920}
                    height={340}
                    className="w-full h-auto"
                    decoding="async"
                  />
                </div>
              </div>

              <div className="order-1 space-y-5 lg:order-2 lg:col-span-5">
                <p className="text-xs font-medium uppercase tracking-[0.1em] text-oxide">
                  Everywhere You Are
                </p>
                <h2 className="text-balance text-3xl font-semibold tracking-[-0.02em] text-ink-primary leading-[1.12] sm:text-4xl">
                  One twin, ready on your site and favorite apps.
                </h2>
                <p className="text-[15px] leading-relaxed text-ink-secondary">
                  Add a light corner button to your personal site, share a direct link, or reply
                  through Telegram, WhatsApp, Discord, and email. Whenever someone important
                  writes, step in live and reply yourself.
                </p>
                <div className="divide-y divide-hairline border-t border-b border-hairline text-sm">
                  <div className="flex items-center justify-between py-3">
                    <span className="font-medium text-ink-primary">Personal website</span>
                    <span className="text-xs text-ink-muted">Opens only when clicked</span>
                  </div>
                  <div className="flex items-center justify-between py-3">
                    <span className="font-medium text-ink-primary">Messaging &amp; email</span>
                    <span className="text-xs text-ink-muted">Telegram · WhatsApp · Discord</span>
                  </div>
                  <div className="flex items-center justify-between py-3">
                    <span className="font-medium text-ink-primary">Live handoff</span>
                    <span className="text-xs text-ink-muted">Take over any chat instantly</span>
                  </div>
                </div>
              </div>
            </div>
          </div>
        </section>

        {/* Trust & Control */}
        <section id="trust" className="border-b border-hairline">
          <div className="mx-auto max-w-7xl px-6 py-20 lg:py-24">
            <div className="grid gap-10 lg:grid-cols-12">
              <div className="space-y-4 lg:col-span-5">
                <p className="text-xs font-medium uppercase tracking-[0.1em] text-oxide">
                  Safety &amp; Control
                </p>
                <h2 className="text-balance text-3xl font-semibold tracking-[-0.02em] text-ink-primary leading-[1.12] sm:text-4xl">
                  You always stay in charge of your likeness.
                </h2>
                <p className="text-[15px] leading-relaxed text-ink-secondary">
                  Visitors always know they are speaking with an AI twin. Only you can unlock
                  your voice, and you can pause your entire twin in one click whenever you want.
                </p>
                <div className="flex flex-wrap gap-4 pt-1 text-sm font-medium">
                  <Link href="/trust" className="inline-flex items-center gap-1 text-signal hover:underline">
                    <span>Trust &amp; safety</span>
                    <ArrowUpRight className="h-4 w-4" aria-hidden="true" />
                  </Link>
                  <Link href="/docs" className="inline-flex items-center gap-1 text-ink-secondary hover:text-ink-primary">
                    <span>For developers</span>
                    <ArrowUpRight className="h-4 w-4" aria-hidden="true" />
                  </Link>
                </div>
              </div>

              <div className="divide-y divide-hairline border-t border-b border-hairline lg:col-span-7">
                <div className="grid gap-2 py-5 sm:grid-cols-12 sm:gap-6">
                  <div className="text-sm font-semibold text-ink-primary sm:col-span-4">
                    Clear AI label
                  </div>
                  <p className="text-sm leading-relaxed text-ink-secondary sm:col-span-8">
                    Every page displays an unmistakable AI Twin label, and calls begin with a
                    short spoken notice so visitors are never misled.
                  </p>
                </div>
                <div className="grid gap-2 py-5 sm:grid-cols-12 sm:gap-6">
                  <div className="text-sm font-semibold text-ink-primary sm:col-span-4">
                    Verified voice permission
                  </div>
                  <p className="text-sm leading-relaxed text-ink-secondary sm:col-span-8">
                    Voice training unlocks only after your own spoken consent recording matches
                    your voice samples, with a permanent timestamped record.
                  </p>
                </div>
                <div className="grid gap-2 py-5 sm:grid-cols-12 sm:gap-6">
                  <div className="text-sm font-semibold text-ink-primary sm:col-span-4">
                    One-click pause
                  </div>
                  <p className="text-sm leading-relaxed text-ink-secondary sm:col-span-8">
                    Freeze your twin anytime from your dashboard to hide your public page and
                    end active calls right away.
                  </p>
                </div>
              </div>
            </div>
          </div>
        </section>

        {/* Final Action */}
        <section className="border-b border-hairline bg-chassis">
          <div className="mx-auto flex max-w-7xl flex-col items-start justify-between gap-8 px-6 py-16 lg:flex-row lg:items-center lg:py-20">
            <div className="max-w-xl space-y-3">
              <h2 className="text-balance text-3xl font-semibold tracking-[-0.025em] text-ink-primary sm:text-4xl">
                Try a live call, or build your own in minutes.
              </h2>
              <p className="text-[15px] leading-relaxed text-ink-secondary">
                Say hello to Harshal&apos;s twin right in your browser, or claim your handle and
                upload a portrait to get started.
              </p>
            </div>
            <div className="flex flex-wrap items-center gap-3">
              <Link href={`/u/${FEATURED_HANDLE}?action=talk`} className="caliper-btn-signal px-6 py-3 text-sm">
                <span>Talk to Harshal</span>
                <ArrowRight className="h-4 w-4" aria-hidden="true" />
              </Link>
              <Link href="/dashboard/onboarding" className="caliper-btn-ghost px-6 py-3 text-sm">
                <span>Build yours</span>
                <ArrowUpRight className="h-4 w-4" aria-hidden="true" />
              </Link>
            </div>
          </div>
        </section>
      </main>

      {/* Clean minimal footer */}
      <footer className="bg-void">
        <div className="mx-auto flex max-w-7xl flex-col items-start justify-between gap-6 px-6 py-10 text-xs text-ink-muted sm:flex-row sm:items-center">
          <div className="space-y-1.5">
            <div className="flex items-center gap-3">
              <BrandWordmark markSize={20} />
              <span aria-hidden="true">·</span>
              <span>Interactive AI digital twins</span>
            </div>
            <p data-credits="poly-haven-cc0" className="text-[11px] text-ink-muted">
              Studio backdrops: Brown Photostudio 02, Lythwood Lounge, Sundowner Deck, and Photo
              Studio Loft Hall via{' '}
              <a
                href="https://polyhaven.com"
                target="_blank"
                rel="noreferrer"
                className="underline hover:text-ink-primary"
              >
                Poly Haven
              </a>{' '}
              (CC0 1.0).
            </p>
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
              href="/benchmarks"
              className="transition-colors duration-150 ease-detent hover:text-ink-primary"
            >
              Benchmarks
            </Link>
            <Link
              href="/trust"
              className="transition-colors duration-150 ease-detent hover:text-ink-primary"
            >
              Trust
            </Link>
            <Link
              href="/docs"
              className="transition-colors duration-150 ease-detent hover:text-ink-primary"
            >
              Developers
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
