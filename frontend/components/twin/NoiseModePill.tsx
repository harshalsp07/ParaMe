'use client';

import React from 'react';
import { Mic, ShieldAlert, Volume2 } from 'lucide-react';
import { cn } from '@/lib/utils';
import type { NoiseMode } from '@/lib/audio/room-calibration';

export interface NoiseModePillProps {
  mode: NoiseMode;
  onChange: (mode: NoiseMode) => void;
  ambientDb?: number | null;
  pttActive?: boolean;
  echoWarning?: boolean;
  className?: string;
}

const MODE_OPTIONS: Array<{ value: NoiseMode; label: string; title: string }> = [
  { value: 'auto', label: 'Auto', title: 'Adaptive turn detection' },
  { value: 'noisy_room', label: 'Noisy Room', title: 'Stricter voice lock and confidence floor' },
  { value: 'push_to_talk', label: 'Hold-to-Talk [Space]', title: 'Hold Space to speak' },
];

export function NoiseModePill({
  mode,
  onChange,
  ambientDb = null,
  pttActive = false,
  echoWarning = false,
  className,
}: NoiseModePillProps) {
  return (
    <div
      className={cn(
        'inline-flex flex-wrap items-center gap-1 rounded-full border border-hairline bg-[color-mix(in_srgb,var(--bg-chassis)_88%,transparent)] px-1.5 py-1 backdrop-blur-md',
        className
      )}
      role="group"
      aria-label="Acoustic noise mode"
    >
      {MODE_OPTIONS.map((opt) => {
        const active = mode === opt.value;
        return (
          <button
            key={opt.value}
            type="button"
            title={opt.title}
            aria-pressed={active}
            onClick={() => onChange(opt.value)}
            className={cn(
              'inline-flex items-center gap-1 rounded-full px-2.5 py-1 font-mono text-[10px] uppercase tracking-[0.06em] transition-colors duration-150 ease-detent',
              active
                ? opt.value === 'push_to_talk' && pttActive
                  ? 'bg-signal text-signal-ink'
                  : opt.value === 'noisy_room'
                    ? 'border border-[color-mix(in_srgb,var(--state-warn)_50%,transparent)] bg-[color-mix(in_srgb,var(--state-warn)_14%,transparent)] text-state-warn'
                    : 'bg-raised text-ink-primary border border-strong'
                : 'text-ink-muted hover:text-ink-primary'
            )}
          >
            {opt.value === 'auto' && <Volume2 className="h-3 w-3" aria-hidden="true" />}
            {opt.value === 'noisy_room' && <ShieldAlert className="h-3 w-3" aria-hidden="true" />}
            {opt.value === 'push_to_talk' && <Mic className="h-3 w-3" aria-hidden="true" />}
            <span>{opt.label}</span>
          </button>
        );
      })}
      {typeof ambientDb === 'number' && Number.isFinite(ambientDb) && (
        <span className="hidden px-2 font-mono text-[10px] tabular-nums text-ink-muted sm:inline">
          {Math.round(ambientDb)} dBFS
        </span>
      )}
      {echoWarning && (
        <span
          role="status"
          className="rounded-full border border-[color-mix(in_srgb,var(--state-warn)_50%,transparent)] bg-[color-mix(in_srgb,var(--state-warn)_14%,transparent)] px-2 py-0.5 font-mono text-[10px] uppercase tracking-[0.06em] text-state-warn"
        >
          Echo detected
        </span>
      )}
    </div>
  );
}
