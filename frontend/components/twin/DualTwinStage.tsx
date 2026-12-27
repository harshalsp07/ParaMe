'use client';

import * as React from 'react';
import Link from 'next/link';

export interface DualTwinStageProps {
  stageId: string;
  hostHandle: string;
  guestHandle: string;
  topic: string;
  mode: 'conversation' | 'debate' | 'duet' | 'time_capsule';
  turnCap: number;
}

export function DualTwinStage({
  stageId,
  hostHandle,
  guestHandle,
  topic,
  mode,
  turnCap,
}: DualTwinStageProps) {
  const [activeSlot, setActiveSlot] = React.useState<'host' | 'guest'>('host');
  const isTimeCapsule = mode === 'time_capsule';

  return (
    <main className="flex min-h-[100dvh] flex-col bg-void text-ink-primary">
      <header className="flex h-14 items-center justify-between border-b border-hairline px-5">
        <div className="flex items-center gap-3">
          <Link href="/" className="font-mono text-[11px] uppercase tracking-[0.12em] text-ink-muted hover:text-ink-primary">
            ParaMe Stage
          </Link>
          <span className="rounded-[var(--radius-badge)] border border-strong bg-chassis px-2 py-0.5 font-mono text-[10px] uppercase text-ink-secondary">
            {isTimeCapsule ? 'TIME CAPSULE' : mode.toUpperCase()}
          </span>
        </div>
        <span className="font-mono text-[10px] text-ink-muted">
          MAX {turnCap} TURNS · {stageId.slice(0, 8)}
        </span>
      </header>

      <section className="mx-auto flex w-full max-w-6xl flex-1 flex-col gap-6 p-6">
        <div className="space-y-1 text-center">
          <div className="caliper-label">STEREO DYADIC STAGE (±0.35 PAN)</div>
          <h1 className="text-2xl font-semibold">{topic}</h1>
        </div>

        <div className="grid flex-1 grid-cols-1 gap-4 md:grid-cols-2">
          <div
            className={`flex flex-col justify-between rounded-[var(--radius-card)] border p-6 ${
              activeSlot === 'host' ? 'border-signal bg-raised' : 'border-hairline bg-chassis'
            }`}
          >
            <div className="flex items-center justify-between">
              <span className="font-mono text-xs uppercase text-ink-secondary">
                {isTimeCapsule ? 'PRESENT SELF · L -0.35' : `HOST · @${hostHandle} · L -0.35`}
              </span>
              <span className="font-mono text-[10px] uppercase text-ink-muted">
                {activeSlot === 'host' ? 'SPEAKING' : 'LISTENING'}
              </span>
            </div>
            <div className="my-12 text-center font-mono text-sm text-ink-secondary">
              @{hostHandle}
            </div>
            <button
              type="button"
              onClick={() => setActiveSlot('host')}
              className="caliper-btn-signal w-full justify-center"
            >
              Spotlight Left
            </button>
          </div>

          <div
            className={`flex flex-col justify-between rounded-[var(--radius-card)] border p-6 ${
              activeSlot === 'guest' ? 'border-signal bg-raised' : 'border-hairline bg-chassis'
            }`}
          >
            <div className="flex items-center justify-between">
              <span className="font-mono text-xs uppercase text-ink-secondary">
                {isTimeCapsule ? 'PAST SELF · R +0.35' : `GUEST · @${guestHandle} · R +0.35`}
              </span>
              <span className="font-mono text-[10px] uppercase text-ink-muted">
                {activeSlot === 'guest' ? 'SPEAKING' : 'LISTENING'}
              </span>
            </div>
            <div className="my-12 text-center font-mono text-sm text-ink-secondary">
              @{guestHandle}
            </div>
            <button
              type="button"
              onClick={() => setActiveSlot('guest')}
              className="caliper-btn-signal w-full justify-center"
            >
              Spotlight Right
            </button>
          </div>
        </div>
      </section>
    </main>
  );
}
