'use client';

import * as React from 'react';
import { cn } from '@/lib/utils';
import type { ModeName } from './TwinStage';

const SEGMENT_COUNT = 24;

const MODE_LABELS: Readonly<Record<ModeName, string>> = {
  idle: 'IDLE',
  listening: 'LISTEN',
  thinking: 'THINK',
  speaking: 'SPEAK',
  singing: 'SING',
};

const MODE_INDICATOR_CLASS: Readonly<Record<ModeName, string>> = {
  idle: 'bg-ink-muted',
  listening: 'bg-signal',
  thinking: 'bg-state-warn',
  speaking: 'bg-state-live',
  singing: 'bg-state-live',
};

export interface VuRibbonProps {
  energy: number;
  mode: ModeName;
  className?: string;
}

function clampUnit(value: number): number {
  if (!Number.isFinite(value) || value <= 0) {
    return 0;
  }
  return value >= 1 ? 1 : value;
}

function segmentColor(index: number, active: boolean, mode: ModeName): string {
  if (!active) {
    return 'bg-border-hairline';
  }
  const ratio = (index + 1) / SEGMENT_COUNT;
  if (ratio > 0.85) {
    return 'bg-signal';
  }
  if (ratio > 0.65) {
    return 'bg-state-warn';
  }
  return mode === 'listening' ? 'bg-signal' : 'bg-state-live';
}

export function VuRibbon({ energy, mode, className }: VuRibbonProps) {
  const level = clampUnit(energy);
  const percent = Math.round(level * 100);
  const litSegments = Math.round(level * SEGMENT_COUNT);

  return (
    <div
      role="meter"
      aria-label="Voice activity level"
      aria-valuemin={0}
      aria-valuemax={100}
      aria-valuenow={percent}
      className={cn(
        'flex h-8 w-full items-center gap-3 border-x border-b border-hairline bg-well px-3 font-mono text-[11px] uppercase tracking-[0.08em]',
        className
      )}
    >
      <div className="flex shrink-0 items-center gap-2 text-ink-secondary">
        <span
          aria-hidden="true"
          className={cn('h-1.5 w-1.5 rounded-[1px] transition-colors duration-150 ease-detent', MODE_INDICATOR_CLASS[mode])}
        />
        <span className="w-[52px]">{MODE_LABELS[mode]}</span>
      </div>

      <div aria-hidden="true" className="flex h-3 flex-1 items-center gap-[3px]">
        {Array.from({ length: SEGMENT_COUNT }, (_, idx) => (
          <span
            key={idx}
            className={cn(
              'h-full flex-1 rounded-[1px] transition-colors duration-75 ease-detent',
              segmentColor(idx, idx < litSegments, mode)
            )}
          />
        ))}
      </div>

      <span className="w-9 shrink-0 text-right tabular-nums text-ink-muted">
        {String(percent).padStart(2, '0')}%
      </span>
    </div>
  );
}
