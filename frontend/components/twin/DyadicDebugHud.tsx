'use client';

import * as React from 'react';
import { cn } from '@/lib/utils';
import { DYADIC_EMOTIONS, DYADIC_MODE } from '@/lib/dyadic-brain/config';
import type { DyadicTelemetry } from '@/lib/dyadic-brain/controller';

const METER_SHAPES: ReadonlyArray<{ label: string; index: number }> = [
  { label: 'jawOpen', index: 24 },
  { label: 'mouthClose', index: 26 },
  { label: 'funnel', index: 31 },
  { label: 'pucker', index: 37 },
  { label: 'smileL', index: 43 },
  { label: 'browUp', index: 2 },
  { label: 'blinkL', index: 8 },
];

export interface DyadicDebugHudProps {
  telemetry: DyadicTelemetry | null;
  defaultOpen?: boolean;
  className?: string;
}

export function DyadicDebugHud({
  telemetry,
  defaultOpen = false,
  className,
}: DyadicDebugHudProps) {
  const [open, setOpen] = React.useState(defaultOpen);

  const backendLabel = telemetry ? telemetry.backend.toUpperCase() : 'INIT';
  const modeLabel = telemetry
    ? telemetry.mode === DYADIC_MODE.LISTENING
      ? 'm=1 LISTEN'
      : 'm=0 SPEAK'
    : 'm=0 SPEAK';
  const fpsLabel = telemetry && telemetry.fps > 0 ? `${Math.round(telemetry.fps)}` : '--';
  const msLabel = telemetry ? telemetry.inferenceMs.toFixed(2) : '--';

  return (
    <div className={cn('pointer-events-auto font-mono text-[10px] uppercase tracking-[0.06em]', className)}>
      <button
        type="button"
        onClick={() => setOpen((v) => !v)}
        aria-expanded={open}
        className="inline-flex items-center gap-2 rounded-[var(--radius-badge)] border border-strong bg-[color-mix(in_srgb,var(--bg-chassis)_92%,transparent)] px-2.5 py-1 text-ink-secondary backdrop-blur-md transition-colors hover:text-ink-primary"
      >
        <span
          aria-hidden="true"
          className={cn(
            'h-1.5 w-1.5 rounded-full',
            telemetry?.backend === 'webgpu'
              ? 'bg-state-live'
              : telemetry?.backend === 'wasm'
                ? 'bg-state-warn'
                : 'bg-oxide'
          )}
        />
        <span>DYADIC · {backendLabel}</span>
        <span className="tabular-nums text-ink-muted">{msLabel} MS</span>
      </button>

      {open && (
        <div
          role="region"
          aria-label="Dyadic Brain Debug HUD"
          className="mt-2 w-64 space-y-2.5 rounded-[var(--radius-card)] border border-hairline bg-[color-mix(in_srgb,var(--bg-chassis)_94%,transparent)] p-3 text-ink-secondary shadow-2xl backdrop-blur-md"
        >
          <div className="grid grid-cols-3 gap-1.5 border-b border-hairline pb-2 tabular-nums">
            <div>
              <div className="text-[9px] text-ink-muted">FPS</div>
              <div className="text-ink-primary">{fpsLabel}</div>
            </div>
            <div>
              <div className="text-[9px] text-ink-muted">INF MS</div>
              <div className="text-ink-primary">{msLabel}</div>
            </div>
            <div>
              <div className="text-[9px] text-ink-muted">MODE</div>
              <div className="text-signal">{modeLabel}</div>
            </div>
          </div>

          <div className="space-y-1">
            <div className="text-[9px] text-ink-muted">Emotion (6-D)</div>
            {DYADIC_EMOTIONS.map((name, i) => {
              const val = Math.min(1, Math.max(0, telemetry?.emotionProbs[i] ?? 0));
              return (
                <div key={name} className="flex items-center gap-2">
                  <span className="w-16 truncate text-[9px]">{name}</span>
                  <div className="h-1.5 flex-1 overflow-hidden rounded-full bg-well">
                    <div
                      className="h-full bg-signal transition-[width] duration-100 ease-detent"
                      style={{ width: `${Math.round(val * 100)}%` }}
                    />
                  </div>
                  <span className="w-7 text-right text-[9px] tabular-nums">{val.toFixed(2)}</span>
                </div>
              );
            })}
          </div>

          <div className="grid grid-cols-3 gap-1.5 border-t border-hairline pt-2 tabular-nums">
            <div>
              <div className="text-[9px] text-ink-muted">VAD</div>
              <div className="text-ink-primary">{(telemetry?.vadProb ?? 0).toFixed(2)}</div>
            </div>
            <div>
              <div className="text-[9px] text-ink-muted">EoT</div>
              <div className="text-ink-primary">{(telemetry?.eotProb ?? 0).toFixed(2)}</div>
            </div>
            <div>
              <div className="text-[9px] text-ink-muted">BC</div>
              <div className="text-ink-primary">{(telemetry?.backchannelProb ?? 0).toFixed(2)}</div>
            </div>
          </div>

          <div className="space-y-1 border-t border-hairline pt-2">
            <div className="text-[9px] text-ink-muted">Blendshapes</div>
            {METER_SHAPES.map(({ label, index }) => {
              const val = Math.min(1, Math.max(0, telemetry?.blendshapes[index] ?? 0));
              return (
                <div key={label} className="flex items-center gap-2">
                  <span className="w-16 truncate text-[9px]">{label}</span>
                  <div className="h-1 flex-1 overflow-hidden rounded-full bg-well">
                    <div
                      className="h-full bg-oxide transition-[width] duration-75 ease-detent"
                      style={{ width: `${Math.round(val * 100)}%` }}
                    />
                  </div>
                  <span className="w-7 text-right text-[9px] tabular-nums">{val.toFixed(2)}</span>
                </div>
              );
            })}
          </div>

          {telemetry?.error && (
            <div className="rounded-[var(--radius-badge)] border border-[color-mix(in_srgb,var(--state-error)_40%,transparent)] px-2 py-1 text-[9px] normal-case text-state-error">
              Fallback: {telemetry.error}
            </div>
          )}
        </div>
      )}
    </div>
  );
}
