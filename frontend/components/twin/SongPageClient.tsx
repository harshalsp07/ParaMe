'use client';

import * as React from 'react';
import Link from 'next/link';
import { ArrowLeft } from 'lucide-react';
import {
  api,
  type AvatarMetadataResponse,
  type Persona,
  type SongRecord,
} from '@/lib/api';
import type { AvatarAsset } from '@/lib/twin/renderer';
import { VoiceBus, type LipSyncFrame, type PlaybackState } from '@/lib/twin/voice-bus';
import { ARKIT_COUNT, VISEME_COUNT, loadTwinCore, type TwinAnimator } from '@/lib/twin/wasm-loader';
import { ErrorBoundary } from '@/components/error-boundary';
import { SongPlayer } from '@/components/twin/SongPlayer';
import { TwinStage, type AnimatorHandle } from '@/components/twin/TwinStage';

const DEFAULT_FALLBACK_GLB_URL = '/models/default-avatar.glb';

export interface SongPageClientProps {
  song: SongRecord;
  handle: string;
  persona: Partial<Persona> | null;
  avatar: AvatarMetadataResponse | null;
}

function createNoopAnimator(): AnimatorHandle {
  return {
    tick(_nowMs: number, out60: Float32Array) {
      out60.fill(0);
    },
    set_mode() {
      // No-op until twin-core WASM loads.
    },
    set_gaze_target() {
      // No-op until twin-core WASM loads.
    },
    set_reduced_motion() {
      // No-op until twin-core WASM loads.
    },
    set_mood() {
      // No-op until twin-core WASM loads.
    },
  };
}

function resolveStageAsset(
  avatar: AvatarMetadataResponse | null,
  fallbackGlbUrl: string
): AvatarAsset {
  if (avatar?.active?.url) {
    return {
      kind: avatar.active.kind === 'splat' ? 'splat' : 'glb',
      url: avatar.active.url,
      ...(avatar.active.iris_url ? { irisUrl: avatar.active.iris_url } : {}),
      ...(avatar.active.preview_url ? { previewUrl: avatar.active.preview_url } : {}),
    };
  }
  return {
    kind: 'glb',
    url: fallbackGlbUrl,
  };
}

function formatDuration(durationS: number | null): string {
  if (typeof durationS !== 'number' || !Number.isFinite(durationS) || durationS <= 0) {
    return '--:--';
  }
  const rounded = Math.round(durationS);
  const mins = Math.floor(rounded / 60);
  const secs = rounded % 60;
  return `${mins}:${String(secs).padStart(2, '0')}`;
}

export function SongPageClient({
  song,
  handle,
  persona,
  avatar,
}: SongPageClientProps) {
  const [plays, setPlays] = React.useState(song.plays ?? 0);
  const [isSinging, setIsSinging] = React.useState(false);
  const [energy, setEnergy] = React.useState(0);
  const [showTwin, setShowTwin] = React.useState(true);

  const [voiceBus, setVoiceBus] = React.useState<VoiceBus | null>(null);

  const wasmAnimatorRef = React.useRef<TwinAnimator | null>(null);
  const animatorProxyRef = React.useRef<AnimatorHandle | null>(null);
  if (!animatorProxyRef.current) {
    const noop = createNoopAnimator();
    animatorProxyRef.current = {
      tick: (nowMs, out60) => (wasmAnimatorRef.current ?? noop).tick(nowMs, out60),
      set_mode: (m) => (wasmAnimatorRef.current ?? noop).set_mode(m),
      set_gaze_target: (x, y) => (wasmAnimatorRef.current ?? noop).set_gaze_target(x, y),
      set_reduced_motion: (enabled) =>
        (wasmAnimatorRef.current ?? noop).set_reduced_motion(enabled),
      set_mood: (mood, intensity) => {
        (wasmAnimatorRef.current ?? noop).set_mood?.(mood, intensity);
      },
    };
  }

  React.useEffect(() => {
    let active = true;
    void loadTwinCore()
      .then((twinCore) => {
        if (!active) {
          return;
        }
        wasmAnimatorRef.current = new twinCore.Animator(42);
      })
      .catch(() => {
        // Stay gracefully on noop animator.
      });
    return () => {
      active = false;
      if (wasmAnimatorRef.current) {
        try {
          wasmAnimatorRef.current.free();
        } catch {
          // Ignore double-free.
        }
        wasmAnimatorRef.current = null;
      }
    };
  }, []);

  React.useEffect(() => {
    const bus = new VoiceBus();
    setVoiceBus(bus);

    let lastEnergyUpdate = 0;
    let hadArkitOverride = false;
    const zeroVisemes = new Float32Array(VISEME_COUNT);
    const zeroArkit = new Float32Array(ARKIT_COUNT);
    const unsubFrame = bus.onFrame((frame: LipSyncFrame) => {
      const anim = wasmAnimatorRef.current;
      if (anim) {
        anim.push_prosody(frame.tMs, frame.energy);
        if (frame.source === 'arkit' && frame.arkit) {
          hadArkitOverride = true;
          anim.push_arkit_override(frame.tMs, frame.arkit, 1);
        } else {
          if (hadArkitOverride) {
            hadArkitOverride = false;
            anim.push_arkit_override(frame.tMs, zeroArkit, 0);
          }
          anim.push_visemes(frame.tMs, frame.visemes);
        }
      }
      const now = typeof performance !== 'undefined' ? performance.now() : Date.now();
      if (now - lastEnergyUpdate >= 60) {
        lastEnergyUpdate = now;
        setEnergy(frame.energy);
      }
    });

    const unsubState = bus.onPlaybackState((next: PlaybackState) => {
      if (next === 'idle') {
        setIsSinging(false);
        setEnergy(0);
        const anim = wasmAnimatorRef.current;
        if (anim) {
          const now = typeof performance !== 'undefined' ? performance.now() : Date.now();
          anim.push_visemes(now, zeroVisemes);
          anim.push_prosody(now, 0);
          if (hadArkitOverride) {
            hadArkitOverride = false;
            anim.push_arkit_override(now, zeroArkit, 0);
          }
        }
      } else if (next === 'singing') {
        setIsSinging(true);
      }
    });

    return () => {
      unsubFrame();
      unsubState();
      bus.stopSong();
      bus.interrupt();
      setVoiceBus(null);
    };
  }, []);

  const handlePlayStarted = React.useCallback((songId: string) => {
    void api.songs.recordPlay(songId).then((res) => {
      if (res.data) {
        setPlays(res.data.plays);
      }
    });
  }, []);

  const fallbackGlbUrl =
    avatar?.fallback_glb_url || persona?.avatar_glb_url || DEFAULT_FALLBACK_GLB_URL;
  const stageAsset = React.useMemo(
    () => resolveStageAsset(avatar, fallbackGlbUrl),
    [avatar, fallbackGlbUrl]
  );

  const displayName = persona?.display_name || handle;
  const promptGenre =
    typeof song.prompt?.genre === 'string' ? song.prompt.genre : null;
  const promptMood =
    typeof song.prompt?.mood === 'string' ? song.prompt.mood : null;

  return (
    <div className="space-y-8">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <Link
          href={`/u/${encodeURIComponent(handle)}`}
          className="inline-flex items-center gap-2 font-mono text-xs uppercase tracking-[0.06em] text-ink-secondary hover:text-ink-primary transition-colors duration-150 ease-detent"
        >
          <ArrowLeft className="h-3.5 w-3.5" aria-hidden="true" />
          <span>Back to /u/{handle}</span>
        </Link>

        <button
          type="button"
          onClick={() => setShowTwin((prev) => !prev)}
          className="caliper-btn-ghost font-mono text-[11px] uppercase tracking-[0.06em]"
        >
          {showTwin ? 'Hide Twin Stage' : 'Show Twin Stage'}
        </button>
      </div>

      <div className="grid gap-8 lg:grid-cols-12 lg:items-start">
        <div className={showTwin ? 'lg:col-span-7 space-y-6' : 'lg:col-span-12 space-y-6'}>
          <div className="space-y-3">
            <div className="flex flex-wrap items-center gap-2">
              <span className="inline-flex items-center rounded-[var(--radius-badge)] border border-strong bg-chassis px-2 py-0.5 font-mono text-[10px] font-medium uppercase tracking-[0.1em] text-ink-secondary">
                AI TWIN
              </span>
              <span className="caliper-label text-oxide">SHAREABLE TRACK</span>
              {promptGenre ? (
                <span className="rounded-[var(--radius-badge)] border border-hairline bg-chassis px-2 py-0.5 font-mono text-[10px] uppercase tracking-[0.06em] text-ink-secondary">
                  {promptGenre}
                </span>
              ) : null}
              {promptMood ? (
                <span className="rounded-[var(--radius-badge)] border border-hairline bg-chassis px-2 py-0.5 font-mono text-[10px] uppercase tracking-[0.06em] text-ink-secondary">
                  {promptMood}
                </span>
              ) : null}
            </div>

            <h1 className="text-3xl font-bold tracking-tight text-ink-primary md:text-4xl">
              {song.title || 'Untitled track'}
            </h1>

            <p className="text-sm text-ink-secondary">
              Performed by <span className="font-medium text-ink-primary">{displayName}</span>&apos;s
              AI digital twin{' '}
              <span className="font-mono text-xs text-ink-muted">(/u/{handle})</span>
            </p>
          </div>

          <div className="grid grid-cols-3 gap-3">
            <div className="rounded-[var(--radius-control)] border border-hairline bg-chassis p-3">
              <div className="font-mono text-[10px] uppercase tracking-[0.08em] text-ink-muted">
                PLAYS
              </div>
              <div className="mt-1 font-mono text-lg font-semibold tabular-nums text-ink-primary">
                {plays}
              </div>
            </div>
            <div className="rounded-[var(--radius-control)] border border-hairline bg-chassis p-3">
              <div className="font-mono text-[10px] uppercase tracking-[0.08em] text-ink-muted">
                DURATION
              </div>
              <div className="mt-1 font-mono text-lg font-semibold tabular-nums text-ink-primary">
                {formatDuration(song.duration_s)}
              </div>
            </div>
            <div className="rounded-[var(--radius-control)] border border-hairline bg-chassis p-3">
              <div className="font-mono text-[10px] uppercase tracking-[0.08em] text-ink-muted">
                ENGINE
              </div>
              <div className="mt-1 font-mono text-xs font-semibold uppercase text-oxide">
                {song.provider === 'lyria_api' ? 'Lyria' : 'ACE+RVC'}
              </div>
            </div>
          </div>

          <SongPlayer
            song={song}
            voiceBus={voiceBus}
            onPlayStarted={handlePlayStarted}
            onModeChange={setIsSinging}
          />
        </div>

        {showTwin ? (
          <div className="lg:col-span-5 space-y-3">
            <div className="flex items-center justify-between font-mono text-[11px] uppercase tracking-[0.08em] text-ink-muted">
              <span>{isSinging ? 'AI TWIN · SINGING SYNC' : 'AI TWIN · STAGE IDLE'}</span>
              <span>/u/{handle}</span>
            </div>

            <ErrorBoundary>
              <TwinStage
                asset={stageAsset}
                fallbackGlbUrl={fallbackGlbUrl}
                animator={animatorProxyRef.current}
                energy={energy}
                mode={isSinging ? 'singing' : 'idle'}
                alt={`${displayName} singing ${song.title || 'track'}`}
              />
            </ErrorBoundary>
          </div>
        ) : null}
      </div>
    </div>
  );
}
