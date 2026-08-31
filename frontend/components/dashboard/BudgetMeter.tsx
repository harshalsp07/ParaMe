'use client';

import React from 'react';
import { AlertTriangle, Gauge, Lock } from 'lucide-react';
import { cn } from '@/lib/utils';

export type BudgetVisualState = 'live' | 'warn' | 'error' | 'unavailable' | 'restricted';

export function resolveBudgetState(spentCents: number, capCents: number): {
  pct: number;
  displayPct: number;
  state: 'live' | 'warn' | 'error';
  colorVar: string;
  barClass: string;
  iconClass: string;
  badgeClass: string;
} {
  const safeSpent = Number.isFinite(spentCents) ? Math.max(0, spentCents) : 0;
  const safeCap = Number.isFinite(capCents) ? Math.max(0, capCents) : 0;
  const rawPct = safeCap > 0 ? (safeSpent / safeCap) * 100 : 100;
  const pct = Math.min(100, Math.max(0, rawPct));
  const displayPct = Math.round(rawPct);

  if (rawPct >= 90) {
    return {
      pct,
      displayPct,
      state: 'error',
      colorVar: 'var(--state-error)',
      barClass: 'bg-state-error',
      iconClass: 'text-state-error',
      badgeClass:
        'text-state-error border-[color-mix(in_srgb,var(--state-error)_45%,transparent)] bg-[color-mix(in_srgb,var(--state-error)_12%,transparent)]',
    };
  }
  if (rawPct >= 75) {
    return {
      pct,
      displayPct,
      state: 'warn',
      colorVar: 'var(--state-warn)',
      barClass: 'bg-state-warn',
      iconClass: 'text-state-warn',
      badgeClass:
        'text-state-warn border-[color-mix(in_srgb,var(--state-warn)_45%,transparent)] bg-[color-mix(in_srgb,var(--state-warn)_12%,transparent)]',
    };
  }
  return {
    pct,
    displayPct,
    state: 'live',
    colorVar: 'var(--state-live)',
    barClass: 'bg-state-live',
    iconClass: 'text-state-live',
    badgeClass:
      'text-state-live border-[color-mix(in_srgb,var(--state-live)_45%,transparent)] bg-[color-mix(in_srgb,var(--state-live)_12%,transparent)]',
  };
}

function formatUsd(cents: number): string {
  const safe = Number.isFinite(cents) ? cents : 0;
  return `$${(safe / 100).toFixed(2)}`;
}

export interface BudgetMeterProps {
  spentCents: number | null;
  capCents: number | null;
  provider?: string;
  loading?: boolean;
  error?: string | null;
  restricted?: boolean;
  className?: string;
}

export function BudgetMeter({
  spentCents,
  capCents,
  provider = 'modal',
  loading = false,
  error = null,
  restricted = false,
  className,
}: BudgetMeterProps) {
  if (!loading && error) {
    return (
      <div
        data-testid="budget-meter"
        data-state="unavailable"
        className={cn(
          'rounded-card border border-hairline bg-chassis p-5 space-y-4 transition-colors duration-150 ease-detent hover:border-strong',
          className
        )}
      >
        <div className="flex items-start justify-between gap-3">
          <div className="space-y-1">
            <div className="flex items-center gap-2 font-mono text-[11px] uppercase tracking-[0.08em] text-ink-muted">
              <Gauge className="h-3.5 w-3.5 text-state-error" />
              <span>Monthly GPU Budget ({provider.toUpperCase()})</span>
            </div>
            <div className="flex items-baseline gap-2 font-mono tabular-nums">
              <span className="text-2xl font-medium text-ink-secondary">—</span>
              <span className="text-xs text-ink-muted">/ —</span>
            </div>
          </div>
          <span className="inline-flex items-center rounded-badge border border-[color-mix(in_srgb,var(--state-error)_45%,transparent)] bg-[color-mix(in_srgb,var(--state-error)_12%,transparent)] px-2 py-0.5 font-mono text-[10px] font-medium uppercase tracking-[0.06em] text-state-error">
            UNAVAILABLE
          </span>
        </div>
        <div
          role="alert"
          className="flex items-start gap-2.5 rounded-control border border-[color-mix(in_srgb,var(--state-error)_55%,transparent)] bg-[color-mix(in_srgb,var(--state-error)_10%,transparent)] px-3 py-2.5 text-xs text-state-error"
        >
          <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" />
          <p className="leading-snug text-ink-primary">
            Budget telemetry unavailable ({error}). Spend status is unknown.
          </p>
        </div>
      </div>
    );
  }

  if (!loading && (restricted || spentCents === null || capCents === null)) {
    return (
      <div
        data-testid="budget-meter"
        data-state="restricted"
        className={cn(
          'rounded-card border border-hairline bg-chassis p-5 space-y-4 transition-colors duration-150 ease-detent hover:border-strong',
          className
        )}
      >
        <div className="flex items-start justify-between gap-3">
          <div className="space-y-1">
            <div className="flex items-center gap-2 font-mono text-[11px] uppercase tracking-[0.08em] text-ink-muted">
              <Lock className="h-3.5 w-3.5 text-ink-muted" />
              <span>Monthly GPU Budget ({provider.toUpperCase()})</span>
            </div>
            <div className="flex items-baseline gap-2 font-mono tabular-nums">
              <span className="text-2xl font-medium text-ink-secondary">—</span>
              <span className="text-xs text-ink-muted">/ —</span>
            </div>
          </div>
          <span className="inline-flex items-center rounded-badge border border-hairline bg-well px-2 py-0.5 font-mono text-[10px] font-medium uppercase tracking-[0.06em] text-ink-secondary">
            SHARED CAP
          </span>
        </div>
        <p className="text-xs text-ink-secondary leading-relaxed">
          Deployment-wide GPU spend is visible only to operators.
        </p>
      </div>
    );
  }

  const { pct, displayPct, state, barClass, iconClass, badgeClass } = resolveBudgetState(
    spentCents ?? 0,
    capCents ?? 0
  );

  const badgeLabel =
    state === 'error' ? 'PAUSED' : state === 'warn' ? 'ELEVATED' : 'NOMINAL';

  return (
    <div
      data-testid="budget-meter"
      data-state={state}
      className={cn(
        'rounded-card border border-hairline bg-chassis p-5 space-y-4 transition-colors duration-150 ease-detent hover:border-strong',
        className
      )}
    >
      <div className="flex items-start justify-between gap-3">
        <div className="space-y-1">
          <div className="flex items-center gap-2 font-mono text-[11px] uppercase tracking-[0.08em] text-ink-muted">
            <Gauge className={cn('h-3.5 w-3.5', iconClass)} />
            <span>Monthly GPU Budget ({provider.toUpperCase()})</span>
          </div>
          <div className="flex items-baseline gap-2 font-mono tabular-nums">
            <span className="text-2xl font-medium text-ink-primary">
              {loading ? '—' : formatUsd(spentCents ?? 0)}
            </span>
            <span className="text-xs text-ink-secondary">
              / {loading ? '—' : formatUsd(capCents ?? 0)}
            </span>
          </div>
        </div>

        <span
          className={cn(
            'inline-flex items-center rounded-badge border px-2 py-0.5 font-mono text-[10px] font-medium uppercase tracking-[0.06em] tabular-nums',
            badgeClass
          )}
        >
          {loading ? 'SYNC' : `${badgeLabel} · ${displayPct}%`}
        </span>
      </div>

      <div className="space-y-1.5">
        <div className="h-2.5 w-full overflow-hidden rounded-[2px] border border-hairline bg-well">
          <div
            data-testid="budget-meter-bar"
            role="progressbar"
            aria-valuenow={displayPct}
            aria-valuemin={0}
            aria-valuemax={100}
            aria-label="Monthly Modal GPU budget usage"
            className={cn('h-full transition-[width,background-color] duration-200 ease-detent', barClass)}
            style={{ width: `${loading ? 0 : pct}%` }}
          />
        </div>
        <div className="flex items-center justify-between font-mono text-[10px] uppercase tracking-[0.06em] text-ink-muted tabular-nums">
          <span>0%</span>
          <span>WARN 75%</span>
          <span>CAP 90%</span>
        </div>
      </div>

      {!loading && state === 'error' ? (
        <div
          role="alert"
          className="flex items-start gap-2.5 rounded-control border border-[color-mix(in_srgb,var(--state-error)_55%,transparent)] bg-[color-mix(in_srgb,var(--state-error)_10%,transparent)] px-3 py-2.5 text-xs text-state-error"
        >
          <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" />
          <p className="leading-snug text-ink-primary">
            HD voice &amp; singing paused; T2/T3 calls stay online
          </p>
        </div>
      ) : (
        <div className="flex flex-wrap items-center justify-between gap-2 border-t border-hairline pt-3.5 text-xs text-ink-secondary">
          <span>Guardrail pauses HD voice &amp; singing automatically at 90%.</span>
          <span className="font-mono text-[11px] text-ink-muted">T2/T3 chat stays free</span>
        </div>
      )}
    </div>
  );
}
