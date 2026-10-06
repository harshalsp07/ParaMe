'use client';

import * as React from 'react';
import { cn } from '@/lib/utils';

export interface WaveformScrubberProps {
  seed: string;
  currentMs: number;
  durationMs: number;
  onSeek: (nextMs: number) => void;
  ariaLabel?: string;
  barCount?: number;
  className?: string;
}

function hashSeed(seed: string): number {
  let h = 2166136261;
  for (let i = 0; i < seed.length; i += 1) {
    h ^= seed.charCodeAt(i);
    h = Math.imul(h, 16777619);
  }
  return h >>> 0;
}

function buildDeterministicBars(seed: string, count: number): number[] {
  let state = hashSeed(seed || 'parame-track') || 1;
  const bars: number[] = [];
  for (let i = 0; i < count; i += 1) {
    state = (Math.imul(state, 1664525) + 1013904223) >>> 0;
    const rand = (state & 0xffff) / 0xffff;
    const env = 0.35 + 0.65 * Math.sin((i / Math.max(1, count - 1)) * Math.PI);
    const val = Math.max(0.16, Math.min(1, env * (0.42 + rand * 0.68)));
    bars.push(Number(val.toFixed(3)));
  }
  return bars;
}

export function WaveformScrubber({
  seed,
  currentMs,
  durationMs,
  onSeek,
  ariaLabel = 'Seek song playback',
  barCount = 56,
  className,
}: WaveformScrubberProps) {
  const safeDuration = Math.max(1000, durationMs || 0);
  const clampedMs = Math.max(0, Math.min(safeDuration, currentMs || 0));
  const ratio = safeDuration > 0 ? clampedMs / safeDuration : 0;
  const bars = React.useMemo(
    () => buildDeterministicBars(seed, barCount),
    [seed, barCount]
  );

  return (
    <div
      className={cn(
        'relative flex h-9 w-full items-center gap-[2px] rounded-[var(--radius-badge)] px-1',
        className
      )}
    >
      <div
        aria-hidden="true"
        className="pointer-events-none flex h-full w-full items-center justify-between gap-[2px]"
      >
        {bars.map((height, idx) => {
          const barPos = (idx + 0.5) / bars.length;
          const active = barPos <= ratio;
          return (
            <span
              key={idx}
              className="flex-1 rounded-[1px] transition-colors duration-75 ease-detent"
              style={{
                height: `${Math.round(height * 100)}%`,
                backgroundColor: active
                  ? 'var(--accent-signal)'
                  : 'var(--border-strong)',
              }}
            />
          );
        })}
      </div>
      <input
        type="range"
        min={0}
        max={safeDuration}
        step={100}
        value={clampedMs}
        onChange={(e) => onSeek(Number(e.target.value))}
        aria-label={ariaLabel}
        className="absolute inset-0 h-full w-full cursor-pointer opacity-0"
      />
    </div>
  );
}
