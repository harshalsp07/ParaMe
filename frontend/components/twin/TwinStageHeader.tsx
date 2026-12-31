'use client';

import * as React from 'react';
import dynamic from 'next/dynamic';
import Link from 'next/link';
import { Check, Info, Share2, Sparkles, X } from 'lucide-react';
import type { SceneId } from '@/lib/twin/scenes';
import type { ModeName } from '@/components/twin/TwinStage';
import { cn } from '@/lib/utils';

const ScenePicker = dynamic(
  () => import('@/components/twin/ScenePicker').then((mod) => mod.ScenePicker),
  { ssr: false }
);
const ClipRecorder = dynamic(
  () => import('@/components/twin/ClipRecorder').then((mod) => mod.ClipRecorder),
  { ssr: false }
);
const ThemeToggle = dynamic(
  () => import('@/components/ThemeToggle').then((mod) => mod.ThemeToggle),
  { ssr: false }
);

export interface CustomRoomHeaderInfo {
  id: string;
  name: string;
  format: 'sog' | 'spz';
  splat_url: string;
}

export interface TwinStageHeaderProps {
  displayName: string;
  handle: string;
  bio: string;
  compact: boolean;
  isEmbed: boolean;
  callState: 'idle' | 'connecting' | 'connected' | 'error';
  mode: ModeName;
  modeBadgeText: string;
  energyPct: number;
  showAboutPopover: boolean;
  setShowAboutPopover: React.Dispatch<React.SetStateAction<boolean>>;
  showScenePopover: boolean;
  setShowScenePopover: React.Dispatch<React.SetStateAction<boolean>>;
  shareCopied: boolean;
  onShareTwin: () => void;
  c2paSha256?: string | null;
  watermarkTier?: string | null;
  sceneId: SceneId;
  activeRoomBackdrop: CustomRoomHeaderInfo | null;
  useCustomRoom: boolean;
  onSelectCustomRoom: () => void;
  ambienceEnabled: boolean;
  onToggleAmbience: () => void;
  onSelectScene: (next: SceneId) => void;
  getStageCanvas: () => HTMLCanvasElement | null;
  getTwinAudioStream: () => MediaStream | null;
}

export function TwinStageHeader({
  displayName,
  handle,
  bio,
  compact,
  isEmbed,
  callState,
  mode,
  modeBadgeText,
  energyPct,
  showAboutPopover,
  setShowAboutPopover,
  showScenePopover,
  setShowScenePopover,
  shareCopied,
  onShareTwin,
  c2paSha256,
  watermarkTier,
  sceneId,
  activeRoomBackdrop,
  useCustomRoom,
  onSelectCustomRoom,
  ambienceEnabled,
  onToggleAmbience,
  onSelectScene,
  getStageCanvas,
  getTwinAudioStream,
}: TwinStageHeaderProps) {
  return (
    <header className="pointer-events-none absolute inset-x-0 top-0 z-30 flex items-center justify-between gap-2 px-3 py-3 sm:gap-3 sm:px-6 sm:py-4">
      <div className="pointer-events-auto relative flex min-w-0 max-w-[58%] shrink items-center gap-2 rounded-full border border-hairline bg-[color-mix(in_srgb,var(--bg-void)_82%,transparent)] px-3 py-1.5 backdrop-blur-md sm:max-w-none sm:gap-2.5 sm:px-3.5">
        <Link
          href="/"
          prefetch={false}
          className="shrink-0 font-mono text-[10px] font-semibold uppercase tracking-[0.12em] text-ink-muted transition-colors duration-150 ease-detent hover:text-ink-primary"
        >
          ParaMe
        </Link>
        <span aria-hidden="true" className="h-3 w-px shrink-0 bg-border-hairline" />
        <h1 className="min-w-0 truncate text-[12.5px] font-semibold text-ink-primary sm:text-[13px]">
          {displayName}
        </h1>
        <span className="hidden truncate font-mono text-[11px] text-ink-muted sm:inline">
          @{handle}
        </span>
        {bio && !compact && (
          <button
            type="button"
            aria-expanded={showAboutPopover}
            aria-label={`About ${displayName}`}
            onClick={() => {
              setShowAboutPopover((prev) => !prev);
              setShowScenePopover(false);
            }}
            className={cn(
              'inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-full border transition-colors duration-150 ease-detent',
              showAboutPopover
                ? 'border-strong bg-raised text-ink-primary'
                : 'border-transparent text-ink-muted hover:border-hairline hover:text-ink-primary'
            )}
          >
            <Info className="h-3 w-3" aria-hidden="true" />
          </button>
        )}
        {showAboutPopover && bio && (
          <div
            role="dialog"
            aria-label={`About ${displayName}`}
            className="absolute left-0 top-full mt-2 w-72 rounded-[var(--radius-card)] border border-hairline bg-[color-mix(in_srgb,var(--bg-chassis)_94%,transparent)] p-4 text-left shadow-[var(--shadow-floating)] backdrop-blur-md sm:w-80"
          >
            <div className="flex items-start justify-between gap-2">
              <div>
                <div className="text-[13px] font-semibold text-ink-primary">{displayName}</div>
                <div className="font-mono text-[11px] text-ink-muted">@{handle}</div>
              </div>
              <button
                type="button"
                aria-label="Close about panel"
                onClick={() => setShowAboutPopover(false)}
                className="inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-full text-ink-muted hover:bg-raised hover:text-ink-primary"
              >
                <X className="h-3.5 w-3.5" aria-hidden="true" />
              </button>
            </div>
            <p className="mt-2.5 text-[13px] leading-relaxed text-ink-secondary">{bio}</p>
            <p className="mt-3 border-t border-hairline pt-2.5 font-mono text-[10px] uppercase tracking-[0.06em] text-ink-muted">
              Keys: T talk · M mute · Space stop/PTT · Esc close
            </p>
          </div>
        )}
      </div>

      <div className="pointer-events-auto relative flex shrink-0 items-center gap-1.5 sm:gap-2">
        {(callState === 'connected' || mode !== 'idle') && (
          <span
            className={cn(
              'hidden items-center gap-1.5 rounded-full border px-2.5 py-1 font-mono text-[10px] uppercase tracking-[0.08em] backdrop-blur-md sm:inline-flex',
              callState === 'connected' || mode === 'speaking' || mode === 'singing'
                ? 'border-[color-mix(in_srgb,var(--state-live)_45%,transparent)] bg-[color-mix(in_srgb,var(--bg-void)_80%,transparent)] text-state-live'
                : mode === 'thinking'
                  ? 'border-[color-mix(in_srgb,var(--state-warn)_45%,transparent)] bg-[color-mix(in_srgb,var(--bg-void)_80%,transparent)] text-state-warn'
                  : 'border-[color-mix(in_srgb,var(--accent-signal)_45%,transparent)] bg-[color-mix(in_srgb,var(--bg-void)_80%,transparent)] text-signal'
            )}
          >
            <span
              aria-hidden="true"
              className={cn(
                'h-1.5 w-1.5 rounded-full',
                callState === 'connected' || mode === 'speaking' || mode === 'singing'
                  ? 'bg-state-live'
                  : mode === 'thinking'
                    ? 'bg-state-warn'
                    : 'bg-signal'
              )}
            />
            {callState === 'connected' && mode === 'idle' ? 'LIVE' : modeBadgeText}
            {energyPct > 0 && (
              <span className="tabular-nums opacity-80">
                {String(energyPct).padStart(2, '0')}%
              </span>
            )}
          </span>
        )}
        {!compact && (
          <button
            type="button"
            aria-expanded={showScenePopover}
            aria-label="Change room and ambience"
            onClick={() => {
              setShowScenePopover((prev) => !prev);
              setShowAboutPopover(false);
            }}
            className={cn(
              'inline-flex items-center gap-1.5 rounded-full border px-2 py-1 font-mono text-[10px] uppercase tracking-[0.08em] backdrop-blur-md transition-colors sm:px-2.5',
              showScenePopover
                ? 'border-strong bg-[color-mix(in_srgb,var(--bg-chassis)_92%,transparent)] text-ink-primary'
                : 'border-hairline bg-[color-mix(in_srgb,var(--bg-void)_78%,transparent)] text-ink-secondary hover:border-strong hover:text-ink-primary'
            )}
          >
            <Sparkles className="h-3 w-3" aria-hidden="true" />
            <span className="hidden sm:inline">Scene</span>
          </button>
        )}
        {!isEmbed && !compact && callState === 'connected' && (
          <ClipRecorder
            getCanvas={getStageCanvas}
            getAudioStream={getTwinAudioStream}
            className="hidden md:inline-flex"
          />
        )}
        {!isEmbed && !compact && (
          <button
            type="button"
            onClick={onShareTwin}
            aria-label="Share twin link"
            className="inline-flex items-center gap-1.5 rounded-full border border-hairline bg-[color-mix(in_srgb,var(--bg-void)_78%,transparent)] px-2 py-1 font-mono text-[10px] uppercase tracking-[0.08em] text-ink-secondary backdrop-blur-md transition-colors hover:border-strong hover:text-ink-primary sm:px-2.5"
          >
            {shareCopied ? (
              <>
                <Check className="h-3 w-3 text-state-live" aria-hidden="true" />
                <span className="hidden sm:inline">Copied</span>
              </>
            ) : (
              <>
                <Share2 className="h-3 w-3" aria-hidden="true" />
                <span className="hidden sm:inline">Share</span>
              </>
            )}
          </button>
        )}
        <span
          title={
            c2paSha256
              ? `Verified Human Capture · C2PA SHA-256 ${c2paSha256.slice(0, 12)}…`
              : watermarkTier === 'audioseal'
                ? 'Verified AI Twin · C2PA + AudioSeal provenance active'
                : 'AI Twin · C2PA capture manifest & spoken/visual disclosure active'
          }
          aria-label={
            c2paSha256
              ? 'Verified Human Capture AI Twin'
              : watermarkTier === 'audioseal'
                ? 'Verified AI Twin with C2PA and AudioSeal provenance'
                : 'AI Twin with disclosure active'
          }
          className="inline-flex items-center gap-1 rounded-full border border-strong bg-[color-mix(in_srgb,var(--bg-void)_78%,transparent)] px-2 py-1 font-mono text-[10px] font-medium uppercase tracking-[0.1em] text-ink-secondary backdrop-blur-md sm:px-2.5"
        >
          <span
            aria-hidden="true"
            className={cn(
              'h-1.5 w-1.5 rounded-full',
              c2paSha256 || watermarkTier === 'audioseal' ? 'bg-state-live' : 'bg-oxide'
            )}
          />
          <span className="sm:hidden">AI</span>
          <span className="hidden sm:inline">
            {c2paSha256
              ? 'C2PA VERIFIED'
              : watermarkTier === 'audioseal'
                ? 'C2PA · AI TWIN'
                : 'AI TWIN'}
          </span>
        </span>
        {showScenePopover && !compact && (
          <div
            role="dialog"
            aria-label="Room scene and ambience"
            className="absolute right-0 top-full mt-2 z-40 w-[290px] rounded-[var(--radius-card)] border border-strong bg-[color-mix(in_srgb,var(--bg-chassis)_96%,transparent)] p-3 shadow-[var(--shadow-floating)] backdrop-blur-md sm:w-[320px]"
          >
            <div className="mb-2.5 flex items-center justify-between gap-4 px-0.5">
              <span className="font-mono text-[10px] uppercase tracking-[0.08em] text-ink-muted">
                Room &amp; Ambience
              </span>
              <div className="flex items-center gap-1.5">
                <ThemeToggle compact />
                <button
                  type="button"
                  aria-label="Close scene menu"
                  onClick={() => setShowScenePopover(false)}
                  className="inline-flex h-8 w-8 items-center justify-center rounded-full text-ink-muted hover:bg-raised hover:text-ink-primary"
                >
                  <X className="h-3 w-3" aria-hidden="true" />
                </button>
              </div>
            </div>
            <ScenePicker
              activeSceneId={sceneId}
              customRoom={activeRoomBackdrop}
              customRoomActive={useCustomRoom && Boolean(activeRoomBackdrop?.splat_url)}
              onSelectCustomRoom={onSelectCustomRoom}
              ambienceEnabled={ambienceEnabled}
              onToggleAmbience={onToggleAmbience}
              onSelect={onSelectScene}
              className="rounded-none border-0 bg-transparent p-0 backdrop-blur-none"
            />
          </div>
        )}
      </div>
    </header>
  );
}
