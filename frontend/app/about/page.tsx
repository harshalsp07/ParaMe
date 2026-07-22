import React from 'react';
import Link from 'next/link';
import { ArrowRight } from 'lucide-react';

export const metadata = {
  title: 'About ParaMe',
  description: 'Architecture, licenses, and honest engineering notes behind ParaMe.',
};

export default function AboutPage() {
  return (
    <div className="min-h-screen bg-void text-ink-primary flex flex-col">
      <header className="border-b border-hairline bg-chassis px-6 py-4">
        <div className="mx-auto flex max-w-5xl items-center justify-between gap-4">
          <Link href="/" className="flex items-center gap-3">
            <div className="flex h-8 w-8 items-center justify-center rounded-[var(--radius-badge)] border border-strong bg-well font-mono text-sm font-semibold text-signal">
              P
            </div>
            <span className="text-sm font-semibold tracking-tight text-ink-primary">
              ParaMe
            </span>
          </Link>
          <div className="flex items-center gap-3">
            <Link href="/docs" className="caliper-btn-ghost text-xs">
              Docs
            </Link>
            <Link href="/" className="caliper-btn-ghost text-xs">
              Back to Home
            </Link>
          </div>
        </div>
      </header>

      <main className="mx-auto w-full max-w-4xl flex-1 space-y-12 px-6 py-20">
        <div className="space-y-4">
          <span className="caliper-label text-oxide">ABOUT / ARCHITECTURE</span>
          <h1 className="text-4xl font-bold tracking-tight text-ink-primary md:text-5xl">
            Built to be inspected, not hyped.
          </h1>
          <p className="max-w-2xl text-base leading-relaxed text-ink-secondary">
            ParaMe is a digital twin system combining a browser-rendered 3D Gaussian head,
            a dual-tier voice synthesis pipeline, original song generation, and pgvector-backed
            autobiographical memory. Latency metrics are published from live rolling samples rather
            than fixed marketing claims.
          </p>
        </div>

        <div className="grid gap-5 md:grid-cols-2">
          <div className="caliper-panel p-6 space-y-2.5">
            <div className="caliper-label">01 · FACE / LAM</div>
            <h2 className="text-base font-semibold text-ink-primary">
              3D Gaussian Head &amp; GLB Fallback
            </h2>
            <p className="text-sm leading-relaxed text-ink-secondary">
              Built with pinned <code className="font-mono text-ink-primary">aigc3d/LAM</code>{' '}
              weights on Modal L4 GPUs and pruned with{' '}
              <code className="font-mono text-ink-primary">@playcanvas/splat-transform</code> when
              over 6 MiB. The browser renders a poster LCP image first, then animates ARKit-52
              blendshapes through the Rust/WASM <code className="font-mono text-ink-primary">twin-core</code>{' '}
              engine.
            </p>
          </div>

          <div className="caliper-panel p-6 space-y-2.5">
            <div className="caliper-label">02 · VOICE / S1·PIPER</div>
            <h2 className="text-base font-semibold text-ink-primary">
              Dual-Tier Voice Engine
            </h2>
            <p className="text-sm leading-relaxed text-ink-secondary">
              Tier 1 uses <code className="font-mono text-ink-primary">OpenAudio S1-mini</code>{' '}
              (or hosted Fish API for commercial deployments). Tier 2 isolates{' '}
              <code className="font-mono text-ink-primary">piper1-gpl</code> (GPL-3.0) inside its
              own CPU container behind authenticated HTTP JSON. Training checks speaker consent via{' '}
              <code className="font-mono text-ink-primary">ECAPA-TDNN</code> cosine similarity.
            </p>
          </div>

          <div className="caliper-panel p-6 space-y-2.5">
            <div className="caliper-label">03 · SING / ACE+RVC</div>
            <h2 className="text-base font-semibold text-ink-primary">
              Original Song Pipeline
            </h2>
            <p className="text-sm leading-relaxed text-ink-secondary">
              <code className="font-mono text-ink-primary">ACE-Step-1.5</code> generates 20–90 s
              original compositions, <code className="font-mono text-ink-primary">demucs</code>{' '}
              splits vocals from accompaniment, and RVC v2 (or{' '}
              <code className="font-mono text-ink-primary">seed-vc</code>) converts the vocal stem.
              Request guardrails refuse artist imitation and copyrighted lyrics.
            </p>
          </div>

          <div className="caliper-panel p-6 space-y-2.5">
            <div className="caliper-label">04 · MEMORY &amp; CHANNELS</div>
            <h2 className="text-base font-semibold text-ink-primary">
              pgvector RAG &amp; Omnichannel Router
            </h2>
            <p className="text-sm leading-relaxed text-ink-secondary">
              Memories are indexed in PostgreSQL with <code className="font-mono text-ink-primary">pgvector</code>{' '}
              so chat and voice sessions retrieve grounded context. Every shareable twin lives at{' '}
              <code className="font-mono text-ink-primary">/u/&lt;handle&gt;</code> with dedicated
              OpenGraph song pages at{' '}
              <code className="font-mono text-ink-primary">/u/&lt;handle&gt;/songs/&lt;id&gt;</code>.
            </p>
          </div>
        </div>

        <div className="rounded-[var(--radius-card)] border border-hairline bg-chassis p-6 flex flex-col gap-4 sm:flex-row sm:items-center sm:justify-between">
          <div>
            <div className="caliper-label">LIVE DEMO</div>
            <p className="mt-1 text-sm text-ink-secondary">
              Explore the live twin or start onboarding your own persona.
            </p>
          </div>
          <div className="flex flex-wrap gap-3">
            <Link href="/u/harshal?action=talk" className="caliper-btn-signal">
              <span>Talk to Harshal</span>
              <ArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
            </Link>
            <Link href="/dashboard/onboarding" className="caliper-btn-ghost">
              Build yours
            </Link>
          </div>
        </div>
      </main>
    </div>
  );
}
