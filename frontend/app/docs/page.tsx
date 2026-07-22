import React from 'react';
import Link from 'next/link';
import { ArrowRight } from 'lucide-react';

export const metadata = {
  title: 'Docs — ParaMe',
  description: 'ParaMe developer documentation, endpoints, and benchmark status.',
};

const API_ENDPOINTS = [
  { method: 'GET', path: '/api/personas/<handle>', note: 'Public persona profile and fallback GLB.' },
  { method: 'GET', path: '/api/avatars/<handle>', note: 'Active splat/GLB avatar metadata and preview URL.' },
  { method: 'POST', path: '/api/twin/chat/stream', note: 'SSE chat stream with tokens, mood, memory, and sentence audio.' },
  { method: 'POST', path: '/api/livekit/token', note: 'Issues LiveKit room credentials for voice sessions.' },
  { method: 'GET', path: '/api/songs?persona=<handle>&limit=4', note: 'Public gallery of ready songs.' },
  { method: 'GET', path: '/api/songs/<id>', note: 'Single song metadata, audio URLs, and lyric timings.' },
  { method: 'POST', path: '/api/songs/<id>/play', note: 'Atomically increments the song play counter.' },
  { method: 'GET', path: '/api/metrics/public', note: '30-day rolling p50/p95 end-to-end latency (null if < 10 samples).' },
];

export default function DocsPage() {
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
            <Link href="/about" className="caliper-btn-ghost text-xs">
              About
            </Link>
            <Link href="/" className="caliper-btn-ghost text-xs">
              Back to Home
            </Link>
          </div>
        </div>
      </header>

      <main className="mx-auto w-full max-w-4xl flex-1 space-y-10 px-6 py-20">
        <div className="space-y-4">
          <span className="caliper-label text-oxide">DOCUMENTATION</span>
          <h1 className="text-4xl font-bold tracking-tight text-ink-primary md:text-5xl">
            Developer Reference
          </h1>
          <p className="max-w-2xl text-base leading-relaxed text-ink-secondary">
            Deploy, verify, and integrate the ParaMe frontend, FastAPI backend, Rust/WASM
            animator, and Modal GPU workers.
          </p>
        </div>

        <section className="caliper-panel p-6 space-y-3">
          <div className="caliper-label">QUICK START</div>
          <h2 className="text-base font-semibold text-ink-primary">Local Development</h2>
          <pre className="overflow-x-auto rounded-[var(--radius-control)] border border-hairline bg-well p-4 font-mono text-xs leading-relaxed text-ink-primary">
{`cp .env.example .env
docker compose up --build -d
cd frontend && npm install && npm run dev`}
          </pre>
        </section>

        <section className="caliper-panel p-6 space-y-4">
          <div>
            <div className="caliper-label">REST &amp; SSE API</div>
            <h2 className="mt-1 text-base font-semibold text-ink-primary">
              Key Public Endpoints
            </h2>
          </div>

          <div className="divide-y divide-[var(--border-hairline)] rounded-[var(--radius-control)] border border-hairline bg-well">
            {API_ENDPOINTS.map((ep) => (
              <div
                key={`${ep.method}-${ep.path}`}
                className="flex flex-col gap-1 px-4 py-3 sm:flex-row sm:items-center sm:justify-between sm:gap-4"
              >
                <div className="flex items-center gap-2.5 font-mono text-xs">
                  <span className="rounded-[var(--radius-badge)] border border-hairline bg-chassis px-1.5 py-0.5 text-[10px] font-semibold text-oxide">
                    {ep.method}
                  </span>
                  <code className="text-ink-primary">{ep.path}</code>
                </div>
                <span className="text-xs text-ink-secondary">{ep.note}</span>
              </div>
            ))}
          </div>
          <p className="text-xs text-ink-muted">
            Full interactive Swagger schema is served by the backend at{' '}
            <code className="font-mono text-ink-secondary">/docs</code>.
          </p>
        </section>

        <section id="benchmarks" className="caliper-panel p-6 space-y-3">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <span className="caliper-label">BENCHMARK STATUS</span>
            <span className="rounded-[var(--radius-badge)] border border-hairline bg-well px-2 py-0.5 font-mono text-[10px] uppercase tracking-[0.08em] text-state-warn">
              PENDING LIVE MODAL MEASUREMENTS
            </span>
          </div>
          <h2 className="text-base font-semibold text-ink-primary">Voice Endpoint Matrix</h2>
          <p className="text-sm leading-relaxed text-ink-secondary">
            See <code className="font-mono text-ink-primary">docs/benchmarks/voice.md</code> in the
            repository for the Modal deploy checklist. Until 10+ live end-to-end samples are
            recorded, the landing page displays{' '}
            <span className="font-mono text-xs text-state-warn">LIVE BENCHMARK COLLECTING</span>{' '}
            instead of synthetic numbers.
          </p>
        </section>

        <section className="caliper-panel p-6 space-y-3">
          <div className="caliper-label">DEPLOYMENT</div>
          <h2 className="text-base font-semibold text-ink-primary">Production Topology</h2>
          <ul className="space-y-2 text-sm text-ink-secondary">
            <li>
              <strong className="font-medium text-ink-primary">Frontend:</strong> Next.js 15
              deployed to Cloudflare Workers via OpenNext.
            </li>
            <li>
              <strong className="font-medium text-ink-primary">Backend &amp; Agent:</strong> Docker
              Compose behind Caddy with PostgreSQL + pgvector and Cloudflare R2 object storage.
            </li>
            <li>
              <strong className="font-medium text-ink-primary">GPU / Voice Workers:</strong> Modal
              serverless app defined in <code className="font-mono text-ink-primary">gpu/app.py</code>{' '}
              (<code className="font-mono text-ink-primary">build_face</code>,{' '}
              <code className="font-mono text-ink-primary">PiperCPU</code>,{' '}
              <code className="font-mono text-ink-primary">S1MiniL4</code>,{' '}
              <code className="font-mono text-ink-primary">train_voice</code>,{' '}
              <code className="font-mono text-ink-primary">sing</code>).
            </li>
          </ul>
        </section>

        <div className="pt-2">
          <Link href="/dashboard/onboarding" className="caliper-btn-signal px-6 py-3 text-sm">
            <span>Start Onboarding</span>
            <ArrowRight className="h-4 w-4" aria-hidden="true" />
          </Link>
        </div>
      </main>
    </div>
  );
}
