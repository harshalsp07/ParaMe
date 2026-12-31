'use client';

import * as React from 'react';
import dynamic from 'next/dynamic';
import { X } from 'lucide-react';
import type { MemoryRecord } from '@/lib/api';
import { RETURNING_VISITOR_GREETING } from '@/lib/twin/visitor';
import type { DyadicTelemetry } from '@/lib/dyadic-brain/controller';
import type { NoiseMode } from '@/lib/audio/room-calibration';
import { Captions } from '@/components/twin/Captions';
import { Dock, type ActivePanel } from '@/components/twin/Dock';

const MemoryCard = dynamic(
  () => import('@/components/twin/MemoryCard').then((mod) => mod.MemoryCard),
  { ssr: false }
);
const NoiseModePill = dynamic(
  () => import('@/components/twin/NoiseModePill').then((mod) => mod.NoiseModePill),
  { ssr: false }
);
const DyadicDebugHud = dynamic(
  () => import('@/components/twin/DyadicDebugHud').then((mod) => mod.DyadicDebugHud),
  { ssr: false }
);

export interface TwinCallOverlayProps {
  dyadicEnabled: boolean;
  dyadicTelemetry: DyadicTelemetry | null;
  showReturningGreeting: boolean;
  onDismissReturningGreeting: () => void;
  showTalkReadyPrompt: boolean;
  onDismissTalkReadyPrompt: () => void;
  callState: 'idle' | 'connecting' | 'connected';
  callDurationS: number;
  callError: string | null;
  activeMemoryCard: MemoryRecord | null;
  onAskMemory: (prompt: string) => void;
  onDismissMemoryCard: () => void;
  captionText: string;
  captionSpeaker: 'twin' | 'visitor' | null;
  captionInterim: boolean;
  isStreaming: boolean;
  noiseMode: NoiseMode;
  onNoiseModeChange: (next: NoiseMode) => void;
  ambientDb: number | null;
  pttActive: boolean;
  echoWarning: boolean;
  muted: boolean;
  canStop: boolean;
  activePanel: ActivePanel;
  memoryCount: number;
  onToggleTalk: () => void;
  onTalkHover: () => void;
  onToggleMute: () => void;
  onStop: () => void;
  onSelectPanel: (next: ActivePanel) => void;
  talkButtonRef: React.RefObject<HTMLButtonElement | null>;
}

export function TwinCallOverlay({
  dyadicEnabled,
  dyadicTelemetry,
  showReturningGreeting,
  onDismissReturningGreeting,
  showTalkReadyPrompt,
  onDismissTalkReadyPrompt,
  callState,
  callDurationS,
  callError,
  activeMemoryCard,
  onAskMemory,
  onDismissMemoryCard,
  captionText,
  captionSpeaker,
  captionInterim,
  isStreaming,
  noiseMode,
  onNoiseModeChange,
  ambientDb,
  pttActive,
  echoWarning,
  muted,
  canStop,
  activePanel,
  memoryCount,
  onToggleTalk,
  onTalkHover,
  onToggleMute,
  onStop,
  onSelectPanel,
  talkButtonRef,
}: TwinCallOverlayProps) {
  return (
    <>
      {/* Contextual banners tucked cleanly below the top-left bar (never across the twin's face) */}
      <div className="pointer-events-none absolute left-3 top-[58px] z-20 flex max-w-[calc(100%-24px)] flex-col items-start gap-2 sm:left-6 sm:top-[64px] sm:max-w-sm">
        {dyadicEnabled && <DyadicDebugHud telemetry={dyadicTelemetry} />}
        {showReturningGreeting && (
          <div
            role="status"
            className="pointer-events-auto flex items-center justify-between gap-3 rounded-full border border-strong bg-[color-mix(in_srgb,var(--bg-chassis)_92%,transparent)] px-3.5 py-1.5 text-[11.5px] text-ink-secondary shadow-lg backdrop-blur-md"
          >
            <span>{RETURNING_VISITOR_GREETING}</span>
            <button
              type="button"
              onClick={onDismissReturningGreeting}
              aria-label="Dismiss greeting"
              className="inline-flex h-5 w-5 shrink-0 items-center justify-center rounded-full text-ink-muted hover:text-ink-primary"
            >
              <X className="h-3 w-3" aria-hidden="true" />
            </button>
          </div>
        )}

        {showTalkReadyPrompt && callState === 'idle' && (
          <div
            role="status"
            className="pointer-events-auto flex items-center justify-between gap-3 rounded-full border border-strong bg-[color-mix(in_srgb,var(--bg-chassis)_92%,transparent)] px-3.5 py-1.5 text-[11.5px] text-ink-primary shadow-lg backdrop-blur-md"
          >
            <span>Ready to talk — press Talk or T</span>
            <button
              type="button"
              onClick={onDismissTalkReadyPrompt}
              aria-label="Dismiss talk prompt"
              className="inline-flex h-5 w-5 shrink-0 items-center justify-center rounded-full text-ink-muted hover:text-ink-primary"
            >
              <X className="h-3 w-3" aria-hidden="true" />
            </button>
          </div>
        )}

        {callError && (
          <div
            role="alert"
            className="pointer-events-auto rounded-[var(--radius-control)] border border-[color-mix(in_srgb,var(--state-error)_45%,transparent)] bg-[color-mix(in_srgb,var(--bg-void)_90%,transparent)] px-3.5 py-2 text-[11.5px] text-state-error shadow-lg backdrop-blur-md"
          >
            {callError}
          </div>
        )}
      </div>

      {/* Memory card pops cleanly beside the portrait when RAG returns a photo */}
      {activeMemoryCard && (
        <MemoryCard
          memory={activeMemoryCard}
          onAsk={onAskMemory}
          onDismiss={onDismissMemoryCard}
          className="absolute right-4 top-20 z-30 sm:right-6"
        />
      )}

      {/* Bottom floating caption strip + single-row pill call dock */}
      <div className="pointer-events-none absolute inset-x-0 bottom-0 z-20 flex flex-col items-center gap-2.5 px-3 pb-[max(1rem,env(safe-area-inset-bottom))] sm:gap-3 sm:px-6 sm:pb-6">
        {captionText && (
          <Captions
            text={captionText}
            speaker={captionSpeaker}
            streaming={isStreaming || captionInterim}
            interim={captionInterim}
            className="pointer-events-auto max-w-2xl"
          />
        )}

        {callState === 'connected' && (
          <div className="pointer-events-auto">
            <NoiseModePill
              mode={noiseMode}
              onChange={onNoiseModeChange}
              ambientDb={ambientDb}
              pttActive={pttActive}
              echoWarning={echoWarning}
            />
          </div>
        )}

        <div className="pointer-events-auto max-w-full">
          <Dock
            callState={callState}
            callDurationS={callDurationS}
            muted={muted}
            canStop={canStop}
            activePanel={activePanel}
            memoryCount={memoryCount}
            onToggleTalk={onToggleTalk}
            onTalkHover={onTalkHover}
            onToggleMute={onToggleMute}
            onStop={onStop}
            onSelectPanel={onSelectPanel}
            talkButtonRef={talkButtonRef}
          />
        </div>
      </div>
    </>
  );
}
