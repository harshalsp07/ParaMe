import React from 'react';
import Link from 'next/link';
import { ArrowRight, ArrowUpRight } from 'lucide-react';
import type { PublicMetricsResponse } from '@/lib/api';
import { SiteHeader } from '@/components/SiteHeader';
import { BrandWordmark } from '@/components/BrandMark';

const API_BASE =
  process.env.API_BASE_URL ||
  process.env.NEXT_PUBLIC_API_URL ||
  'https://api.harshalsp.com';

const MIN_BENCHMARK_SAMPLES = 10;

export const revalidate = 60;

export const metadata = {
  title: 'Benchmarks · ParaMe',
  description:
    'Live rolling 30-day voice latency telemetry, asset budgets, and client-side WebGL2 benchmark sweep for ParaMe.',
};

async function fetchPublicMetrics(): Promise<PublicMetricsResponse | null> {
  try {
    const res = await fetch(`${API_BASE}/api/metrics/public`, {
      next: { revalidate: 60 },
      headers: { Accept: 'application/json' },
    });
    if (!res.ok) {
      return null;
    }
    return (await res.json()) as PublicMetricsResponse;
  } catch {
    return null;
  }
}

const BUDGET_ROWS = [
  {
    metric: 'Initial JS on /u/[handle]',
    target: '≤ 180 KB gz',
    note: '3D renderer and WASM module load lazily after first paint',
  },
  {
    metric: 'twin-core_bg.wasm',
    target: '≤ 120 KB gz',
    note: 'Measured 58,561 B gz (57.2 KiB gz), single-threaded, zero COOP/COEP',
  },
  {
    metric: 'LAM head.zip archive',
    target: '≤ 6.0 MB',
    note: 'Pruned automatically via splat-transform above 6.0 MB; inspect live archive size in /lab/bench',
  },
  {
    metric: 'Poster LCP on /u/[handle]',
    target: '≤ 2.0 s',
    note: 'Eager WebP poster renders first while WebGL2 streams behind it',
  },
  {
    metric: 'Render frame rate',
    target: '≥ 45 fps desktop / ≥ 30 fps mobile',
    note: 'Adaptive DPR scaling with automatic fallback to ARKit-52 GLB mesh below 24 fps for 3 s',
  },
  {
    metric: 'Oracle 1 GB micro VM RSS',
    target: '≤ 550 MB steady-state',
    note: 'Caddy (64m) + FastAPI (200m) + LiveKit agent (280m); zero local ML models',
  },
];

export default async function BenchmarksPage() {
  const metrics = await fetchPublicMetrics();
  const sampleCount = metrics?.sample_count ?? 0;
  const hasMeasuredLatency =
    sampleCount >= MIN_BENCHMARK_SAMPLES &&
    typeof metrics?.p50_ms === 'number' &&
    typeof metrics?.p95_ms === 'number';

  return (
    <div className="min-h-screen bg-void text-ink-primary flex flex-col">
      <SiteHeader active="benchmarks" />

      <main className="mx-auto w-full max-w-5xl flex-1 px-6 py-14 space-y-12">
        <section className="border-b border-hairline pb-8 space-y-4">
          <div className="caliper-label text-oxide">Measured Telemetry · 30-Day Window</div>
          <h1 className="text-3xl font-semibold tracking-[-0.03em] sm:text-4xl">
            Live latency &amp; runtime budgets
          </h1>
          <p className="max-w-2xl text-[15px] leading-relaxed text-ink-secondary">
            ParaMe never publishes synthetic or hardcoded latency claims. Response times below come
            straight from <code className="font-mono text-ink-primary">GET /api/metrics/public</code>{' '}
            and stay in collecting mode until at least {MIN_BENCHMARK_SAMPLES} live turns are logged.
          </p>
        </section>

        <section className="rounded-[var(--radius-card)] border border-hairline bg-chassis p-6 space-y-5">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <h2 className="text-base font-semibold">Voice turn end-to-end latency</h2>
            <span
              className={
                hasMeasuredLatency
                  ? 'inline-flex items-center gap-2 rounded-badge border border-[color-mix(in_srgb,var(--state-live)_45%,transparent)] bg-[color-mix(in_srgb,var(--state-live)_10%,transparent)] px-2.5 py-1 font-mono text-[10px] uppercase tracking-[0.08em] text-state-live'
                  : 'inline-flex items-center gap-2 rounded-badge border border-[color-mix(in_srgb,var(--state-warn)_45%,transparent)] bg-[color-mix(in_srgb,var(--state-warn)_10%,transparent)] px-2.5 py-1 font-mono text-[10px] uppercase tracking-[0.08em] text-state-warn'
              }
            >
              <span
                className={
                  hasMeasuredLatency
                    ? 'h-1.5 w-1.5 rounded-full bg-state-live'
                    : 'h-1.5 w-1.5 rounded-full bg-state-warn'
                }
                aria-hidden="true"
              />
              {hasMeasuredLatency ? 'Live measured' : 'Live benchmark collecting'}
            </span>
          </div>

          <div className="grid gap-6 border-t border-hairline pt-5 sm:grid-cols-3 font-mono">
            <div>
              <div className="text-[11px] uppercase tracking-[0.06em] text-ink-muted">p50 median</div>
              <div className="mt-1.5 text-3xl font-medium tabular-nums text-ink-primary">
                {hasMeasuredLatency ? `${metrics!.p50_ms!.toFixed(1)} ms` : 'Pending'}
              </div>
            </div>
            <div>
              <div className="text-[11px] uppercase tracking-[0.06em] text-ink-muted">p95 tail</div>
              <div className="mt-1.5 text-3xl font-medium tabular-nums text-ink-primary">
                {hasMeasuredLatency ? `${metrics!.p95_ms!.toFixed(1)} ms` : 'Pending'}
              </div>
            </div>
            <div>
              <div className="text-[11px] uppercase tracking-[0.06em] text-ink-muted">
                Samples (30d)
              </div>
              <div className="mt-1.5 text-3xl font-medium tabular-nums text-ink-primary">
                {sampleCount}
                <span className="ml-1.5 text-xs font-normal text-ink-muted">
                  / {MIN_BENCHMARK_SAMPLES} min
                </span>
              </div>
            </div>
          </div>

          <p className="text-xs leading-relaxed text-ink-secondary">
            Target envelope once warm: ≤ 1.2 s p50 / ≤ 2.0 s p95 from end-of-speech to first audio
            byte. Run <code className="font-mono text-ink-primary">tools/latency_bench.py --turns 20</code>{' '}
            against a live deployment to populate rolling samples.
          </p>

          {!hasMeasuredLatency && (
            <div className="space-y-2 border-t border-hairline pt-4">
              <div className="flex items-center justify-between font-mono text-[11px] text-ink-secondary">
                <span>Collection progress to unlock public p50 / p95</span>
                <span className="tabular-nums text-state-warn">
                  {sampleCount} / {MIN_BENCHMARK_SAMPLES}
                </span>
              </div>
              <div className="h-2 w-full overflow-hidden rounded-full bg-well">
                <div
                  className="h-full rounded-full bg-state-warn"
                  style={{
                    width: `${Math.min(100, Math.round((sampleCount / MIN_BENCHMARK_SAMPLES) * 100))}%`,
                  }}
                />
              </div>
            </div>
          )}

          {/* Target voice turn budget waterfall */}
          <div className="space-y-2.5 border-t border-hairline pt-4">
            <div className="flex items-center justify-between">
              <span className="caliper-label">Target p50 turn budget</span>
              <span className="font-mono text-[11px] tabular-nums text-oxide">1,200 ms envelope</span>
            </div>
            <div className="flex h-3 w-full overflow-hidden rounded-full bg-well">
              <div className="h-full bg-oxide" style={{ width: '25%' }} title="Streaming STT endpoint (~300 ms)" />
              <div className="h-full bg-state-live" style={{ width: '10%' }} title="Hybrid RAG + Redis hot cache (~120 ms)" />
              <div className="h-full bg-signal" style={{ width: '29%' }} title="LLM TTFT via Groq (~350 ms)" />
              <div className="h-full bg-state-warn" style={{ width: '36%' }} title="Streaming TTS TTFB (~430 ms)" />
            </div>
            <div className="grid grid-cols-2 gap-2 pt-1 font-mono text-[10px] text-ink-secondary sm:grid-cols-4">
              <span className="inline-flex items-center gap-1.5">
                <span className="h-2 w-2 rounded-sm bg-oxide" aria-hidden="true" />
                STT ~300 ms
              </span>
              <span className="inline-flex items-center gap-1.5">
                <span className="h-2 w-2 rounded-sm bg-state-live" aria-hidden="true" />
                RAG ~120 ms
              </span>
              <span className="inline-flex items-center gap-1.5">
                <span className="h-2 w-2 rounded-sm bg-signal" aria-hidden="true" />
                LLM ~350 ms
              </span>
              <span className="inline-flex items-center gap-1.5">
                <span className="h-2 w-2 rounded-sm bg-state-warn" aria-hidden="true" />
                TTS ~430 ms
              </span>
            </div>
          </div>
        </section>

        <section className="space-y-4">
          <div className="flex flex-wrap items-end justify-between gap-2">
            <h2 className="text-lg font-semibold">Production performance &amp; memory budgets</h2>
            <span className="caliper-label">Enforced targets</span>
          </div>
          <div className="overflow-x-auto rounded-[var(--radius-card)] border border-hairline bg-chassis">
            <table className="w-full min-w-[600px] text-left text-[13px]">
              <thead className="border-b border-hairline font-mono text-[10px] uppercase tracking-[0.08em] text-ink-muted">
                <tr>
                  <th className="px-4 py-3">Metric</th>
                  <th className="px-4 py-3">Budget</th>
                  <th className="px-4 py-3">Notes</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-hairline">
                {BUDGET_ROWS.map((row) => (
                  <tr key={row.metric}>
                    <td className="px-4 py-3 font-medium text-ink-primary whitespace-nowrap">
                      {row.metric}
                    </td>
                    <td className="px-4 py-3 font-mono text-xs text-oxide whitespace-nowrap">
                      {row.target}
                    </td>
                    <td className="px-4 py-3 text-ink-secondary">{row.note}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>

        <section className="flex flex-col items-start justify-between gap-6 rounded-[var(--radius-card)] border border-hairline bg-chassis p-6 sm:flex-row sm:items-center">
          <div className="space-y-1.5">
            <h2 className="text-base font-semibold text-ink-primary">
              Test renderer frame rate in your own browser
            </h2>
            <p className="text-sm text-ink-secondary">
              Launch the deterministic 20-second ARKit expression sweep comparing Gaussian splat vs.
              mesh fallback on your GPU.
            </p>
          </div>
          <div className="flex flex-wrap gap-3 shrink-0">
            <Link href="/lab/bench" className="caliper-btn-signal">
              <span>Run WebGL2 Sweep</span>
              <ArrowRight className="h-4 w-4" aria-hidden="true" />
            </Link>
            <Link href="/trust" className="caliper-btn-ghost">
              <span>Trust &amp; Provenance</span>
              <ArrowUpRight className="h-4 w-4" aria-hidden="true" />
            </Link>
          </div>
        </section>
      </main>

      <footer className="border-t border-hairline bg-void">
        <div className="mx-auto flex max-w-5xl flex-col items-start justify-between gap-4 px-6 py-8 text-xs text-ink-muted sm:flex-row sm:items-center">
          <BrandWordmark markSize={20} />
          <div className="flex flex-wrap items-center gap-6">
            <Link href="/" className="hover:text-ink-primary transition-colors">Home</Link>
            <Link href="/about" className="hover:text-ink-primary transition-colors">About</Link>
            <Link href="/docs" className="hover:text-ink-primary transition-colors">Docs</Link>
            <Link href="/trust" className="hover:text-ink-primary transition-colors">Trust</Link>
            <Link href="/lab/bench" className="hover:text-ink-primary transition-colors">Lab Bench</Link>
          </div>
        </div>
      </footer>
    </div>
  );
}
