'use client';

import * as React from 'react';
import Link from 'next/link';
import { Check, Copy, Pause, Play } from 'lucide-react';
import { TwinStage } from '@/components/twin/TwinStage';
import type { RoomBackdropMetadata } from '@/lib/api';
import type { AvatarAsset } from '@/lib/twin/renderer';
import { DEFAULT_STAGE_GLB_URL, createStageAnimator } from '@/lib/twin/stage-media';

export interface DualTwinStageProps {
  stageId: string;
  hostHandle: string;
  guestHandle: string;
  topic: string;
  mode: 'conversation' | 'debate' | 'duet' | 'time_capsule';
  turnCap: number;
  apiBaseUrl?: string;
  hostAvatarAsset?: AvatarAsset;
  hostFallbackGlbUrl?: string;
  hostRoomBackdrop?: RoomBackdropMetadata | null;
  guestAvatarAsset?: AvatarAsset;
  guestFallbackGlbUrl?: string;
  guestRoomBackdrop?: RoomBackdropMetadata | null;
}

interface StageTurnEntry {
  turnIndex: number;
  speaker: 'host' | 'guest';
  handle: string;
  pan: number;
}

export function DualTwinStage({
  stageId,
  hostHandle,
  guestHandle,
  topic,
  mode,
  turnCap,
  apiBaseUrl = '',
  hostAvatarAsset,
  hostFallbackGlbUrl = DEFAULT_STAGE_GLB_URL,
  hostRoomBackdrop = null,
  guestAvatarAsset,
  guestFallbackGlbUrl = DEFAULT_STAGE_GLB_URL,
  guestRoomBackdrop = null,
}: DualTwinStageProps) {
  const [activeSlot, setActiveSlot] = React.useState<'host' | 'guest'>('host');
  const [turnIndex, setTurnIndex] = React.useState(0);
  const [eraAsOf, setEraAsOf] = React.useState('2026-12-01');
  const [stageDone, setStageDone] = React.useState(false);
  const [advancing, setAdvancing] = React.useState(false);
  const [autoPlay, setAutoPlay] = React.useState(false);
  const [turnError, setTurnError] = React.useState<string | null>(null);
  const [turns, setTurns] = React.useState<StageTurnEntry[]>([]);
  const [copied, setCopied] = React.useState(false);
  const isTimeCapsule = mode === 'time_capsule';

  const activeSlotRef = React.useRef<'host' | 'guest'>(activeSlot);
  activeSlotRef.current = activeSlot;

  const hostAnimator = React.useMemo(
    () =>
      createStageAnimator(() => ({
        modeId: activeSlotRef.current === 'host' ? 3 : 1,
        timeMs: 0,
        playing: false,
        track: null,
        phaseOffset: 0.0,
      })),
    []
  );

  const guestAnimator = React.useMemo(
    () =>
      createStageAnimator(() => ({
        modeId: activeSlotRef.current === 'guest' ? 3 : 1,
        timeMs: 0,
        playing: false,
        track: null,
        phaseOffset: 1.7,
      })),
    []
  );

  const hostAsset = React.useMemo<AvatarAsset>(
    () => hostAvatarAsset ?? { kind: 'glb', url: hostFallbackGlbUrl || DEFAULT_STAGE_GLB_URL },
    [hostAvatarAsset, hostFallbackGlbUrl]
  );
  const guestAsset = React.useMemo<AvatarAsset>(
    () => guestAvatarAsset ?? { kind: 'glb', url: guestFallbackGlbUrl || DEFAULT_STAGE_GLB_URL },
    [guestAvatarAsset, guestFallbackGlbUrl]
  );

  const handleAdvanceTurn = React.useCallback(async () => {
    if (stageDone || advancing) return;
    setAdvancing(true);
    setTurnError(null);
    try {
      const base = apiBaseUrl.replace(/\/$/, '');
      if (base) {
        const res = await fetch(`${base}/api/stages/${encodeURIComponent(stageId)}/next-turn`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ turn_index: turnIndex, last_utterance: '' }),
        });
        if (!res.ok) {
          setTurnError('Could not advance turn via stage arbitrator. Please retry.');
          setAutoPlay(false);
          return;
        }
        const data = (await res.json()) as {
          done?: boolean;
          turn_index?: number;
          speaker?: 'host' | 'guest';
          handle?: string;
          stereo_pan?: number;
        };
        if (data.done) {
          setStageDone(true);
          setAutoPlay(false);
          return;
        }
        const nextSpeaker = data.speaker ?? (turnIndex % 2 === 0 ? 'host' : 'guest');
        const nextIdx = typeof data.turn_index === 'number' ? data.turn_index : turnIndex + 1;
        setActiveSlot(nextSpeaker);
        setTurnIndex(nextIdx);
        setTurns((prev) => [
          ...prev.slice(-7),
          {
            turnIndex: nextIdx,
            speaker: nextSpeaker,
            handle: data.handle ?? (nextSpeaker === 'host' ? hostHandle : guestHandle),
            pan: typeof data.stereo_pan === 'number' ? data.stereo_pan : nextSpeaker === 'host' ? -0.35 : 0.35,
          },
        ]);
        return;
      }

      if (turnIndex >= turnCap) {
        setStageDone(true);
        setAutoPlay(false);
        return;
      }
      const nextSpeaker: 'host' | 'guest' = turnIndex % 2 === 0 ? 'host' : 'guest';
      const nextIdx = turnIndex + 1;
      setActiveSlot(nextSpeaker);
      setTurnIndex(nextIdx);
      setTurns((prev) => [
        ...prev.slice(-7),
        {
          turnIndex: nextIdx,
          speaker: nextSpeaker,
          handle: nextSpeaker === 'host' ? hostHandle : guestHandle,
          pan: nextSpeaker === 'host' ? -0.35 : 0.35,
        },
      ]);
    } catch {
      setTurnError('Network error while advancing stage turn.');
      setAutoPlay(false);
    } finally {
      setAdvancing(false);
    }
  }, [advancing, apiBaseUrl, guestHandle, hostHandle, stageDone, stageId, turnCap, turnIndex]);

  React.useEffect(() => {
    if (!autoPlay || stageDone) return;
    const id = window.setTimeout(() => {
      void handleAdvanceTurn();
    }, 3200);
    return () => window.clearTimeout(id);
  }, [autoPlay, handleAdvanceTurn, stageDone, turnIndex]);

  const handleCopyLink = React.useCallback(async () => {
    if (typeof window === 'undefined') return;
    try {
      await navigator.clipboard.writeText(window.location.href);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1800);
    } catch {
      setCopied(false);
    }
  }, []);

  return (
    <main id="main-content" className="flex min-h-[100dvh] flex-col bg-void text-ink-primary">
      <header className="flex min-h-14 flex-wrap items-center justify-between gap-2 border-b border-hairline px-5 py-2">
        <div className="flex items-center gap-3">
          <Link href="/" className="font-mono text-[11px] uppercase tracking-[0.12em] text-ink-muted hover:text-ink-primary">
            ParaMe Stage
          </Link>
          <span className="rounded-[var(--radius-badge)] border border-strong bg-chassis px-2 py-0.5 font-mono text-[10px] uppercase text-ink-secondary">
            {isTimeCapsule ? 'TIME CAPSULE' : mode.toUpperCase()} · 3D STAGE
          </span>
        </div>
        <div className="flex items-center gap-3">
          <span className="font-mono text-[10px] tabular-nums text-ink-muted">
            TURN {turnIndex}/{turnCap} · {stageId.slice(0, 8)}
          </span>
          <button
            type="button"
            onClick={() => void handleCopyLink()}
            className="caliper-btn-ghost inline-flex h-7 items-center gap-1 px-2.5 text-[11px]"
          >
            {copied ? <Check className="h-3 w-3 text-state-live" aria-hidden="true" /> : <Copy className="h-3 w-3" aria-hidden="true" />}
            {copied ? 'Copied' : 'Share'}
          </button>
        </div>
      </header>

      <section className="mx-auto flex w-full max-w-6xl flex-1 flex-col gap-6 p-4 sm:p-6">
        <div className="space-y-2 text-center">
          <div className="caliper-label">DUAL 3D WEBGL STAGE · STEREO ARBITRATION (±0.35 PAN)</div>
          <h1 className="text-2xl font-semibold tracking-tight">{topic}</h1>
          <p className="text-xs text-ink-secondary">
            Real-time 3D turn spotlighting with stereo pan metadata. Voice synthesis duet streaming connects in live calls.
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
            className={`flex flex-col gap-3 rounded-[var(--radius-card)] border p-4 transition-colors ${
              activeSlot === 'host' ? 'border-signal bg-raised' : 'border-hairline bg-chassis'
            }`}
          >
            <div className="flex items-center justify-between gap-2">
              <span className="font-mono text-[11px] uppercase text-ink-secondary">
                {isTimeCapsule ? 'PRESENT SELF · L -0.35' : `HOST · @${hostHandle} · L -0.35`}
              </span>
              <span className={`font-mono text-[10px] uppercase ${activeSlot === 'host' ? 'text-signal' : 'text-ink-muted'}`}>
                {activeSlot === 'host' ? 'SPEAKING' : 'LISTENING'}
              </span>
            </div>
            <TwinStage
              asset={hostAsset}
              fallbackGlbUrl={hostFallbackGlbUrl}
              animator={hostAnimator}
              energy={activeSlot === 'host' ? 0.55 : 0}
              mode={activeSlot === 'host' ? 'speaking' : 'listening'}
              framing="portrait"
              sceneId="warm_atelier"
              customRoom={hostRoomBackdrop}
              enableOrbit
              alt={isTimeCapsule ? 'Present self avatar' : `@${hostHandle} avatar`}
            />
            <button
              type="button"
              onClick={() => setActiveSlot('host')}
              className={`${activeSlot === 'host' ? 'caliper-btn-ghost' : 'caliper-btn-signal'} w-full justify-center`}
            >
              Spotlight Left
            </button>
          </div>

          <div
            className={`flex flex-col gap-3 rounded-[var(--radius-card)] border p-4 transition-colors ${
              activeSlot === 'guest' ? 'border-signal bg-raised' : 'border-hairline bg-chassis'
            }`}
          >
            <div className="flex items-center justify-between gap-2">
              <span className="font-mono text-[11px] uppercase text-ink-secondary">
                {isTimeCapsule ? `PAST SELF (${eraAsOf}) · R +0.35` : `GUEST · @${guestHandle} · R +0.35`}
              </span>
              <span className={`font-mono text-[10px] uppercase ${activeSlot === 'guest' ? 'text-signal' : 'text-ink-muted'}`}>
                {activeSlot === 'guest' ? 'SPEAKING' : 'LISTENING'}
              </span>
            </div>
            <TwinStage
              asset={guestAsset}
              fallbackGlbUrl={guestFallbackGlbUrl}
              animator={guestAnimator}
              energy={activeSlot === 'guest' ? 0.55 : 0}
              mode={activeSlot === 'guest' ? 'speaking' : 'listening'}
              framing="portrait"
              sceneId={isTimeCapsule ? 'monsoon_studio' : 'golden_rooftop'}
              customRoom={guestRoomBackdrop}
              enableOrbit
              alt={isTimeCapsule ? `Past self (${eraAsOf}) avatar` : `@${guestHandle} avatar`}
            />
            <button
              type="button"
              onClick={() => setActiveSlot('guest')}
              className={`${activeSlot === 'guest' ? 'caliper-btn-ghost' : 'caliper-btn-signal'} w-full justify-center`}
            >
              Spotlight Right
            </button>
          </div>
        </div>

        {turnError && (
          <p role="alert" className="text-center text-xs text-state-error">
            {turnError}
          </p>
        )}

        <div className="flex flex-wrap items-center justify-center gap-3">
          <button
            type="button"
            disabled={stageDone || advancing}
            onClick={() => void handleAdvanceTurn()}
            className="inline-flex items-center rounded-[var(--radius-control)] border border-strong bg-well px-6 py-2.5 font-mono text-xs font-semibold uppercase tracking-[0.08em] text-ink-primary hover:bg-raised disabled:opacity-50"
          >
            {stageDone ? 'Turn Cap Reached' : advancing ? 'Arbitrating…' : 'Advance Turn'}
          </button>
          <button
            type="button"
            disabled={stageDone}
            onClick={() => setAutoPlay((prev) => !prev)}
            className="caliper-btn-ghost inline-flex h-10 items-center gap-1.5 px-4 font-mono text-xs uppercase tracking-[0.06em] disabled:opacity-50"
          >
            {autoPlay ? <Pause className="h-3.5 w-3.5" aria-hidden="true" /> : <Play className="h-3.5 w-3.5" aria-hidden="true" />}
            {autoPlay ? 'Pause Auto' : 'Auto-Cycle'}
          </button>
        </div>

        {turns.length > 0 && (
          <div className="mx-auto flex w-full max-w-3xl flex-wrap justify-center gap-2 border-t border-hairline pt-4">
            {turns.map((t) => (
              <span
                key={t.turnIndex}
                className="rounded-badge border border-hairline bg-chassis px-2.5 py-1 font-mono text-[10px] text-ink-secondary tabular-nums"
              >
                #{t.turnIndex} · @{t.handle} ({t.pan > 0 ? `+${t.pan}` : t.pan})
              </span>
            ))}
          </div>
        )}
      </section>
    </main>
  );
}
