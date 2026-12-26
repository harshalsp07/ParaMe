import React from 'react';
import Link from 'next/link';
import { SiteHeader } from '@/components/SiteHeader';
import { BrandWordmark } from '@/components/BrandMark';

export const metadata = {
  title: 'Trust & Provenance · ParaMe',
  description: 'EU AI Act Article 50 disclosure, per-tier AudioSeal watermarking, biometric consent ledger, and instant kill-switch.',
};

const TIERS = [
  {
    tier: 'Modal Qwen3-TTS (L4)',
    license: 'Apache-2.0',
    watermark: 'AudioSeal 0.2 residual-add (16 kHz / 320-sample frames, EOS trimmed)',
    disclosure: 'Visible badge + upfront spoken AI disclosure',
  },
  {
    tier: 'Modal Kokoro-82M (CPU)',
    license: 'Apache-2.0',
    watermark: 'AudioSeal 0.2 optional inline watermark',
    disclosure: 'Visible badge + upfront spoken AI disclosure',
  },
  {
    tier: 'External APIs (Fish Audio / Cartesia / ElevenLabs / Edge)',
    license: 'Provider terms',
    watermark: 'Disclosure-only unless provider adds native marking',
    disclosure: 'Visible badge + upfront spoken AI disclosure',
  },
];

export default function TrustPage() {
  return (
    <div className="min-h-screen bg-void text-ink-primary flex flex-col">
      <SiteHeader active="trust" />

      <main className="mx-auto w-full max-w-5xl flex-1 px-6 py-14">
        <div className="border-b border-hairline pb-8">
          <p className="caliper-label text-oxide">EU AI ACT ART. 50</p>
          <h1 className="mt-2 text-3xl font-semibold tracking-[-0.03em] sm:text-4xl">
            Trust, consent &amp; provenance
          </h1>
          <p className="mt-3 max-w-2xl text-[15px] leading-relaxed text-ink-secondary">
            Every ParaMe digital twin clearly discloses that it is AI-generated—both visually and
            in spoken greetings at the start of voice calls.
          </p>
        </div>

        <section className="mt-8 grid gap-4 sm:grid-cols-3 font-mono">
          <div className="rounded-[var(--radius-card)] border border-hairline bg-chassis px-5 py-4">
            <div className="text-[10px] uppercase tracking-[0.08em] text-ink-muted">Disclosure</div>
            <div className="mt-1.5 text-sm font-semibold text-state-live">Visual + Spoken</div>
          </div>
          <div className="rounded-[var(--radius-card)] border border-hairline bg-chassis px-5 py-4">
            <div className="text-[10px] uppercase tracking-[0.08em] text-ink-muted">Voice Consent Gate</div>
            <div className="mt-1.5 text-sm font-semibold text-oxide tabular-nums">ECAPA ≥ 0.65</div>
          </div>
          <div className="rounded-[var(--radius-card)] border border-hairline bg-chassis px-5 py-4">
            <div className="text-[10px] uppercase tracking-[0.08em] text-ink-muted">Kill-Switch Scope</div>
            <div className="mt-1.5 text-sm font-semibold text-ink-primary">DB + Redis + LiveKit</div>
          </div>
        </section>

        <section className="mt-8 space-y-4">
          <h2 className="text-lg font-semibold">Per-tier audio watermarking status</h2>
          <div className="overflow-x-auto rounded-[var(--radius-card)] border border-hairline bg-chassis">
            <table className="w-full min-w-[600px] text-left text-[13px]">
              <thead className="border-b border-hairline font-mono text-[10px] uppercase tracking-[0.08em] text-ink-muted">
                <tr>
                  <th className="px-4 py-3">Provider Tier</th>
                  <th className="px-4 py-3">License</th>
                  <th className="px-4 py-3">Watermarking</th>
                  <th className="px-4 py-3">Disclosure</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-hairline">
                {TIERS.map((row) => (
                  <tr key={row.tier}>
                    <td className="px-4 py-3 font-medium text-ink-primary">{row.tier}</td>
                    <td className="px-4 py-3 font-mono text-ink-secondary">{row.license}</td>
                    <td className="px-4 py-3 text-ink-secondary">{row.watermark}</td>
                    <td className="px-4 py-3 text-ink-secondary">{row.disclosure}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>

        <section className="mt-8 grid gap-6 sm:grid-cols-2">
          <div className="rounded-[var(--radius-card)] border border-hairline bg-chassis p-6">
            <h3 className="text-sm font-semibold">Biometric Consent Ledger</h3>
            <p className="mt-2 text-[13px] leading-relaxed text-ink-secondary">
              Voice cloning requires a 5-minute nonce phrase challenge verified via
              ECAPA-TDNN (cosine ≥ 0.65) and recorded in an immutable SHA-256 ledger.
            </p>
          </div>
          <div className="rounded-[var(--radius-card)] border border-hairline bg-chassis p-6">
            <h3 className="text-sm font-semibold">Instant Kill-Switch</h3>
            <p className="mt-2 text-[13px] leading-relaxed text-ink-secondary">
              Creators can freeze or restore any persona from the Operate console via{' '}
              <code className="font-mono text-ink-primary">POST /api/personas/:id/freeze</code>,
              flipping DB visibility, setting the Redis flag, and terminating live WebRTC rooms.
            </p>
          </div>
        </section>

        <div className="mt-10 flex flex-wrap gap-3">
          <Link href="/benchmarks" className="caliper-btn-ghost">
            View Benchmarks
          </Link>
          <Link href="/" className="caliper-btn-signal">
            Back Home
          </Link>
        </div>
      </main>

      <footer className="border-t border-hairline bg-void">
        <div className="mx-auto flex max-w-5xl flex-col items-start justify-between gap-4 px-6 py-8 text-xs text-ink-muted sm:flex-row sm:items-center">
          <BrandWordmark markSize={20} />
          <div className="flex flex-wrap items-center gap-6">
            <Link href="/" className="hover:text-ink-primary transition-colors">Home</Link>
            <Link href="/about" className="hover:text-ink-primary transition-colors">About</Link>
            <Link href="/docs" className="hover:text-ink-primary transition-colors">Docs</Link>
            <Link href="/benchmarks" className="hover:text-ink-primary transition-colors">Benchmarks</Link>
          </div>
        </div>
      </footer>
    </div>
  );
}
