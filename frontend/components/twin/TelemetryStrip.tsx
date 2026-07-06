'use client';

import * as React from 'react';
import { cn } from '@/lib/utils';
import type { RendererStats } from './TwinStage';

export interface TelemetryStripProps {
  stats: RendererStats | null;
  className?: string;
}

function formatSplats(splats: number): string {
  if (splats >= 1_000_000) {
    return `${(splats / 1_000_000).toFixed(1)}M`;
  }
  if (splats >= 1_000) {
    return `${(splats / 1_000).toFixed(1)}K`;
  }
  return String(Math.round(splats));
}

export function TelemetryStrip({ stats, className }: TelemetryStripProps) {
  const fpsLabel = stats && stats.fps > 0 ? `${Math.round(stats.fps)} FPS` : '-- FPS';
  const drawLabel = stats ? `${stats.drawMs.toFixed(1)} MS` : '-- MS';
  const dprLabel = stats ? `DPR ${stats.dpr.toFixed(1)}` : 'DPR --';
  const kindLabel = stats ? stats.kind.toUpperCase() : 'INIT';

  return (
    <div
      className={cn(
        'flex flex-wrap items-center gap-x-4 gap-y-1 border-x border-b border-hairline bg-chassis px-3 py-1.5 font-mono text-[11px] uppercase tracking-[0.08em] text-ink-muted tabular-nums',
        className
      )}
    >
      <span className="inline-flex items-center gap-1.5 text-ink-secondary">
        <span>{kindLabel}</span>
        {stats?.fallbackTriggered && (
          <span className="rounded-[var(--radius-badge)] border border-[color-mix(in_srgb,var(--state-warn)_40%,transparent)] px-1 py-px text-[9px] text-state-warn">
            FB
          </span>
        )}
      </span>
      <span>{fpsLabel}</span>
      <span>{drawLabel}</span>
      <span>{dprLabel}</span>
      {stats?.splats !== undefined && stats.splats > 0 && (
        <span>{formatSplats(stats.splats)}</span>
      )}
    </div>
  );
}
