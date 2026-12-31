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
  apiBaseUrl?: string;
}

export function DualTwinStage({
  stageId,
  hostHandle,
  guestHandle,
  topic,
  mode,
  turnCap,
  apiBaseUrl = '',
}: DualTwinStageProps) {
  const [activeSlot, setActiveSlot] = React.useState<'host' | 'guest'>('host');
  const [turnIndex, setTurnIndex] = React.useState(0);
  const [eraAsOf, setEraAsOf] = React.useState('2026-12-01');
  const [stageDone, setStageDone] = React.useState(false);
  const [advancing, setAdvancing] = React.useState(false);
  const isTimeCapsule = mode === 'time_capsule';

  const handleAdvanceTurn = React.useCallback(async () => {
    setAdvancing(true);
    try {
      const base = apiBaseUrl.replace(/\/$/, '');
      if (base) {
        const res = await fetch(`${base}/api/stages/${encodeURIComponent(stageId)}/next-turn`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ turn_index: turnIndex, last_utterance: '' }),
        });
        if (res.ok) {
          const data = (await res.json()) as {
            done?: boolean;
            turn_index?: number;
            speaker?: 'host' | 'guest';
          };
          if (data.done) {
            setStageDone(true);
            return;
          }
          if (data.speaker) setActiveSlot(data.speaker);
          if (typeof data.turn_index === 'number') setTurnIndex(data.turn_index);
          return;
        }
      }
      if (turnIndex >= turnCap) {
        setStageDone(true);
        return;
      }
      setActiveSlot(turnIndex % 2 === 0 ? 'host' : 'guest');
      setTurnIndex((n) => n + 1);
    } finally {
      setAdvancing(false);
    }
  }, [apiBaseUrl, stageId, turnCap, turnIndex]);

  return (
    <main className="flex min-h-[100dvh] flex-col bg-void text-ink-primary">
      <header className="flex h-14 items-center justify-between border-b border-hairline px-5">
        <div className="flex items-center gap-3">
          <Link href="/" className="font-mono text-[11px] uppercase tracking-[0.12em] text-ink-muted hover:text-ink-primary">
            ParaMe Stage
          </Link>
          <span className="rounded-[var(--radius-badge)] border border-strong bg-chassis px-2 py-0.5 font-mono text-[10px] uppercase text-ink-secondary">
            {isTimeCapsule ? 'TIME CAPSULE' : mode.toUpperCase()} · BETA PREVIEW
          </span>
        </div>
        <span className="font-mono text-[10px] text-ink-muted">
          TURN {turnIndex}/{turnCap} · {stageId.slice(0, 8)}
        </span>
      </header>

      <section className="mx-auto flex w-full max-w-6xl flex-1 flex-col gap-6 p-6">
        <div className="space-y-2 text-center">
          <div className="caliper-label">BETA PREVIEW · STEREO DYADIC STAGE (±0.35 PAN)</div>
          <h1 className="text-2xl font-semibold">{topic}</h1>
          <p className="text-xs text-ink-secondary">
            Turn-arbitration preview only — live dual-twin audio and video streaming is not active yet.
          </p>
          {isTimeCapsule && (
            <label className="inline-flex items-center gap-2 font-mono text-[11px] text-ink-secondary">
              <span>Past-self horizon:</span>
              <input
                type="date"
                value={eraAsOf}
                onChange={(e) => setEraAsOf(e.target.value)}
                className="rounded-[var(--radius-control)] border border-strong bg-chassis px-2 py-1 text-ink-primary"
              />
            </label>
          )}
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
              className={`${activeSlot === 'host' ? 'caliper-btn-ghost' : 'caliper-btn-signal'} w-full justify-center`}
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
                {isTimeCapsule ? `PAST SELF (${eraAsOf}) · R +0.35` : `GUEST · @${guestHandle} · R +0.35`}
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
              className={`${activeSlot === 'guest' ? 'caliper-btn-ghost' : 'caliper-btn-signal'} w-full justify-center`}
            >
              Spotlight Right
            </button>
          </div>
        </div>

        <div className="flex justify-center">
          <button
            type="button"
            disabled={stageDone || advancing}
            onClick={() => void handleAdvanceTurn()}
            className="inline-flex items-center rounded-[var(--radius-control)] border border-strong bg-well px-6 py-2.5 font-mono text-xs font-semibold uppercase tracking-[0.08em] text-ink-primary hover:bg-raised disabled:opacity-50"
          >
            {stageDone ? 'Turn Cap Reached' : advancing ? 'Arbitrating…' : 'Advance Turn'}
          </button>
        </div>
      </section>
    </main>
  );
}
