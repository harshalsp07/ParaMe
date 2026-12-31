'use client';

import React from 'react';
import Link from 'next/link';
import { CheckCircle2, Circle, ArrowRight } from 'lucide-react';
import { cn } from '@/lib/utils';

export interface LaunchReadinessStripProps {
  handle: string;
  hasFace: boolean;
  hasVoice: boolean;
  memoriesCount: number;
  isPublic: boolean;
}

export function LaunchReadinessStrip({
  handle,
  hasFace,
  hasVoice,
  memoriesCount,
  isPublic,
}: LaunchReadinessStripProps) {
  const steps = [
    { id: 'handle', label: 'Handle claimed', done: Boolean(handle), href: '/dashboard/onboarding' },
    { id: 'face', label: '3D face published', done: hasFace, href: '/dashboard/face' },
    { id: 'voice', label: 'Voice model active', done: hasVoice, href: '/dashboard/voice' },
    { id: 'memory', label: 'Memories seeded', done: memoriesCount >= 3, href: '/dashboard/interview' },
    { id: 'live', label: 'Public & embed ready', done: Boolean(handle) && isPublic, href: '/dashboard?tab=channels' },
  ];

  const completedCount = steps.filter((s) => s.done).length;
  const pct = Math.round((completedCount / steps.length) * 100);

  return (
    <section
      aria-label="Launch readiness checklist"
      className="rounded-[var(--radius-card)] border border-hairline bg-chassis p-5 space-y-4"
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <span className="caliper-label block">Launch Readiness</span>
          <h2 className="mt-1 text-sm font-semibold text-ink-primary">
            {completedCount === steps.length
              ? `Ready to share /u/${handle}`
              : `${completedCount} of ${steps.length} setup steps complete`}
          </h2>
        </div>
        <span className="font-mono text-xs tabular-nums text-signal">{pct}%</span>
      </div>

      <div className="h-1.5 w-full overflow-hidden rounded-full bg-well">
        <div
          className="h-full origin-left transition-transform duration-200 ease-detent"
          style={{
            transform: `scaleX(${pct / 100})`,
            backgroundColor: completedCount === steps.length ? 'var(--state-live)' : 'var(--accent-signal)',
          }}
        />
      </div>

      <div className="grid gap-2 sm:grid-cols-2 lg:grid-cols-5">
        {steps.map((step) => (
          <Link
            key={step.id}
            href={step.href}
            className={cn(
              'group flex items-center justify-between gap-2 rounded-control border px-3 py-2.5 text-xs transition-colors duration-150 ease-detent',
              step.done
                ? 'border-hairline bg-well text-ink-secondary hover:border-strong'
                : 'border-strong bg-raised text-ink-primary hover:border-signal'
            )}
          >
            <span className="flex items-center gap-2 min-w-0">
              {step.done ? (
                <CheckCircle2 className="h-3.5 w-3.5 shrink-0 text-state-live" aria-hidden="true" />
              ) : (
                <Circle className="h-3.5 w-3.5 shrink-0 text-ink-muted" aria-hidden="true" />
              )}
              <span className="truncate font-medium">{step.label}</span>
            </span>
            {!step.done && (
              <ArrowRight className="h-3 w-3 shrink-0 text-signal opacity-70 group-hover:opacity-100" aria-hidden="true" />
            )}
          </Link>
        ))}
      </div>
    </section>
  );
}
