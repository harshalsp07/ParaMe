'use client';

import * as React from 'react';
import Link from 'next/link';
import { Check, Copy, Pause, Play, RotateCcw, Sparkles } from 'lucide-react';
import { TwinStage, type FramingMode } from '@/components/twin/TwinStage';
import type { RoomBackdropMetadata } from '@/lib/api';
import { buildDirectorCameraScript } from '@/lib/twin/ai-director';
import type { AvatarAsset } from '@/lib/twin/renderer';
import { SCENES, type SceneId } from '@/lib/twin/scenes';
import {
  DEFAULT_STAGE_GLB_URL,
  createStageAnimator,
  parseArkitTrackPayload,
  type ParsedArkitTrack,
} from '@/lib/twin/stage-media';
import { cn } from '@/lib/utils';

export interface PostcardPlayerProps {
  postcardId: string;
  title: string;
  handle: string;
  displayName: string;
  durationMs: number;
  initialRemixCount: number;
  apiBaseUrl: string;
  avatarAsset?: AvatarAsset;
  fallbackGlbUrl?: string;
  audioUrl?: string | null;
  arkitTrackUrl?: string | null;
  roomSpzUrl?: string | null;
  roomBackdrop?: RoomBackdropMetadata | null;
}

function formatTime(ms: number): string {
  const totalS = Math.max(0, Math.floor(ms / 1000));
  const mins = Math.floor(totalS / 60);
  const secs = totalS % 60;
  return `${mins}:${secs.toString().padStart(2, '0')}`;
}

export function PostcardPlayer({
  postcardId,
  title,
  handle,
  displayName,
  durationMs,
  initialRemixCount,
  apiBaseUrl,
  avatarAsset,
  fallbackGlbUrl = DEFAULT_STAGE_GLB_URL,
  audioUrl = null,
  arkitTrackUrl = null,
  roomSpzUrl = null,
  roomBackdrop = null,
}: PostcardPlayerProps) {
  const [arkitTrack, setArkitTrack] = React.useState<ParsedArkitTrack | null>(null);
  const [playing, setPlaying] = React.useState(false);
  const [elapsedMs, setElapsedMs] = React.useState(0);
  const [audioAvailable, setAudioAvailable] = React.useState(Boolean(audioUrl));
  const [framingOverride, setFramingOverride] = React.useState<FramingMode | 'auto'>('auto');
  const [sceneId, setSceneId] = React.useState<SceneId>('warm_atelier');
  const [resetViewSignal, setResetViewSignal] = React.useState(0);
  const [remixCount, setRemixCount] = React.useState(initialRemixCount);
  const [remixing, setRemixing] = React.useState(false);
  const [remixError, setRemixError] = React.useState<string | null>(null);
  const [copied, setCopied] = React.useState(false);

  const audioRef = React.useRef<HTMLAudioElement | null>(null);
  const playbackRef = React.useRef({
    playing: false,
    timeMs: 0,
    track: null as ParsedArkitTrack | null,
  });

  const effectiveDurationMs = Math.max(
    3000,
    arkitTrack?.durationMs || 0,
    durationMs || 0,
    4000
  );

  React.useEffect(() => {
    setAudioAvailable(Boolean(audioUrl));
  }, [audioUrl]);

  React.useEffect(() => {
    if (!arkitTrackUrl) {
      setArkitTrack(null);
      return;
    }
    const ac = new AbortController();
    void fetch(arkitTrackUrl, { signal: ac.signal })
      .then((res) => (res.ok ? res.json() : null))
      .then((json) => {
        if (!ac.signal.aborted && json) {
          setArkitTrack(parseArkitTrackPayload(json));
        }
      })
      .catch(() => {
        // Fall back smoothly to procedural director animation.
      });
    return () => ac.abort();
  }, [arkitTrackUrl]);

  playbackRef.current = { playing, timeMs: elapsedMs, track: arkitTrack };

  const animator = React.useMemo(
    () =>
      createStageAnimator(() => ({
        modeId: playbackRef.current.playing ? 3 : 0,
        timeMs: playbackRef.current.timeMs,
        playing: playbackRef.current.playing,
        track: playbackRef.current.track,
      })),
    []
  );

  const cameraScript = React.useMemo(
    () =>
      buildDirectorCameraScript(
        [
          { tMs: Math.round(effectiveDurationMs * 0.35), energy: 0.85, emotion: 'laugh' },
          { tMs: Math.round(effectiveDurationMs * 0.7), energy: 0.6 },
        ],
        effectiveDurationMs
      ),
    [effectiveDurationMs]
  );

  const activeCue = React.useMemo(() => {
    let chosen = cameraScript[0];
    for (const cue of cameraScript) {
      if (elapsedMs >= cue.tMs) chosen = cue;
    }
    return chosen;
  }, [cameraScript, elapsedMs]);

  const effectiveFraming: FramingMode =
    framingOverride !== 'auto'
      ? framingOverride
      : activeCue?.shot === 'hero_close' || activeCue?.shot === 'medium_close'
        ? 'portrait'
        : 'bust';

  const stageAsset = React.useMemo<AvatarAsset>(
    () => avatarAsset ?? { kind: 'glb', url: fallbackGlbUrl || DEFAULT_STAGE_GLB_URL },
    [avatarAsset, fallbackGlbUrl]
  );

  const effectiveRoom = React.useMemo<RoomBackdropMetadata | null>(() => {
    if (roomSpzUrl) {
      return {
        id: `postcard-${postcardId}`,
        name: title,
        format: roomSpzUrl.toLowerCase().endsWith('.sog') ? 'sog' : 'spz',
        splat_url: roomSpzUrl,
      };
    }
    return roomBackdrop;
  }, [postcardId, roomBackdrop, roomSpzUrl, title]);

  // Synchronized playback loop (audio-locked when media exists, RAF timer otherwise).
  React.useEffect(() => {
    if (!playing) {
      return;
    }
    let rafId = 0;
    let lastTs = performance.now();
    const tick = (now: number) => {
      const audioEl = audioRef.current;
      if (audioAvailable && audioEl && !audioEl.paused && Number.isFinite(audioEl.currentTime)) {
        const nextMs = Math.min(effectiveDurationMs, Math.round(audioEl.currentTime * 1000));
        setElapsedMs(nextMs);
        if (audioEl.ended || nextMs >= effectiveDurationMs) {
          setPlaying(false);
          return;
        }
      } else {
        const delta = Math.max(0, now - lastTs);
        lastTs = now;
        setElapsedMs((prev) => {
          const next = prev + delta;
          if (next >= effectiveDurationMs) {
            setPlaying(false);
            return effectiveDurationMs;
          }
          return next;
        });
      }
      rafId = window.requestAnimationFrame(tick);
    };
    rafId = window.requestAnimationFrame(tick);
    return () => window.cancelAnimationFrame(rafId);
  }, [audioAvailable, effectiveDurationMs, playing]);

  const handleTogglePlay = React.useCallback(() => {
    const audioEl = audioRef.current;
    if (playing) {
      audioEl?.pause();
      setPlaying(false);
      return;
    }
    if (elapsedMs >= effectiveDurationMs) {
      setElapsedMs(0);
      if (audioEl) audioEl.currentTime = 0;
    }
    if (audioAvailable && audioEl) {
      void audioEl.play().catch(() => {
        // Still run visual playback if autoplay/media fails.
      });
    }
    setPlaying(true);
  }, [audioAvailable, effectiveDurationMs, elapsedMs, playing]);

  const handleReplay = React.useCallback(() => {
    setElapsedMs(0);
    if (audioRef.current) {
      audioRef.current.currentTime = 0;
      if (audioAvailable) {
        void audioRef.current.play().catch(() => {});
      }
    }
    setPlaying(true);
  }, [audioAvailable]);

  const handleScrub = React.useCallback(
    (nextMs: number) => {
      const clamped = Math.max(0, Math.min(effectiveDurationMs, nextMs));
      setElapsedMs(clamped);
      if (audioRef.current && audioAvailable) {
        audioRef.current.currentTime = clamped / 1000;
      }
    },
    [audioAvailable, effectiveDurationMs]
  );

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

  const handleRemix = React.useCallback(async () => {
    setRemixing(true);
    setRemixError(null);
    try {
      const base = apiBaseUrl.replace(/\/$/, '');
      if (!base) {
        setRemixError('Remix API is not configured right now.');
        return;
      }
      const res = await fetch(`${base}/api/postcards/${encodeURIComponent(postcardId)}/remix`, {
        method: 'POST',
      });
      if (!res.ok) {
        setRemixError('Could not record remix right now. Please try again.');
        return;
      }
      const data = (await res.json()) as { remix_count?: number };
      if (typeof data.remix_count === 'number') {
        setRemixCount(data.remix_count);
        return;
      }
      setRemixError('Server returned an unexpected remix response.');
    } catch {
      setRemixError('Network error while remixing postcard. Please try again.');
    } finally {
      setRemixing(false);
    }
  }, [apiBaseUrl, postcardId]);

  const energy = playing
    ? 0.35 + 0.3 * Math.abs(Math.sin(elapsedMs / 240))
    : 0;

  return (
    <main
      id="main-content"
      className="flex min-h-[100dvh] flex-col items-center justify-center bg-void p-4 text-ink-primary sm:p-6"
    >
      {audioUrl && (
        <audio
          ref={audioRef}
          src={audioUrl}
          preload="metadata"
          onError={() => setAudioAvailable(false)}
          onEnded={() => {
            setPlaying(false);
            setElapsedMs(effectiveDurationMs);
          }}
        />
      )}

      <div className="grid w-full max-w-5xl grid-cols-1 gap-6 rounded-[var(--radius-card)] border border-hairline bg-chassis p-5 sm:p-7 lg:grid-cols-12">
        {/* Real WebGL 3D Stage */}
        <div className="lg:col-span-7 space-y-3">
          <TwinStage
            asset={stageAsset}
            fallbackGlbUrl={fallbackGlbUrl}
            animator={animator}
            energy={energy}
            mode={playing ? 'speaking' : 'idle'}
            framing={effectiveFraming}
            sceneId={sceneId}
            customRoom={effectiveRoom}
            enableOrbit
            resetViewSignal={resetViewSignal}
            alt={`${displayName} 3D postcard`}
          />

          <div className="flex flex-wrap items-center justify-between gap-2 rounded-control border border-hairline bg-well px-3 py-2">
            <div className="flex items-center gap-1.5" role="group" aria-label="Camera framing">
              <span className="font-mono text-[10px] uppercase tracking-[0.06em] text-ink-muted pr-1">
                Shot
              </span>
              {(['auto', 'portrait', 'bust'] as const).map((option) => (
                <button
                  key={option}
                  type="button"
                  aria-pressed={framingOverride === option}
                  onClick={() => setFramingOverride(option)}
                  className={cn(
                    'rounded-badge border px-2 py-0.5 font-mono text-[10px] uppercase tracking-[0.06em] transition-colors',
                    framingOverride === option
                      ? 'border-signal bg-[color-mix(in_srgb,var(--accent-signal)_12%,transparent)] text-ink-primary'
                      : 'border-hairline bg-chassis text-ink-muted hover:text-ink-primary'
                  )}
                >
                  {option}
                </button>
              ))}
            </div>
            <div className="flex items-center gap-2">
              <label className="flex items-center gap-1.5">
                <span className="font-mono text-[10px] uppercase tracking-[0.06em] text-ink-muted">
                  Scene
                </span>
                <select
                  value={sceneId}
                  onChange={(e) => setSceneId(e.target.value as SceneId)}
                  className="rounded-badge border border-hairline bg-chassis px-2 py-0.5 font-mono text-[10px] text-ink-primary"
                >
                  {SCENES.map((s) => (
                    <option key={s.id} value={s.id}>
                      {s.label}
                    </option>
                  ))}
                </select>
              </label>
              <button
                type="button"
                onClick={() => setResetViewSignal((n) => n + 1)}
                className="rounded-badge border border-hairline bg-chassis px-2 py-0.5 font-mono text-[10px] uppercase tracking-[0.06em] text-ink-secondary hover:text-ink-primary"
              >
                Reset View
              </button>
            </div>
          </div>
        </div>

        {/* Metadata, AI Director Playback & Actions */}
        <div className="flex flex-col justify-between gap-5 lg:col-span-5">
          <div className="space-y-4">
            <div className="flex items-center justify-between gap-2">
              <span className="caliper-label">INTERACTIVE 3D POSTCARD</span>
              <span className="rounded-badge border border-strong bg-well px-2 py-0.5 font-mono text-[10px] uppercase text-ink-secondary">
                {activeCue ? activeCue.shot.replace('_', ' ') : 'establishing'}
              </span>
            </div>
            <div className="space-y-1.5">
              <h1 className="text-2xl font-semibold tracking-tight text-ink-primary">{title}</h1>
              <p className="text-[13px] text-ink-secondary">
                By {displayName} (@{handle}) · {Math.max(1, Math.round(effectiveDurationMs / 1000))}s ·{' '}
                <span className="tabular-nums">{remixCount}</span> remixes
              </p>
              <p className="text-[11.5px] text-ink-muted">
                Drag the 3D stage to orbit.{' '}
                {arkitTrack
                  ? `Synced with ${arkitTrack.frames.length} ARKit-52 frames.`
                  : 'Playing AI Director motion cues.'}
              </p>
            </div>

            {/* Playback timeline */}
            <div className="space-y-3 rounded-[var(--radius-control)] border border-hairline bg-well p-4">
              <div className="flex items-center gap-2">
                <button
                  type="button"
                  onClick={handleTogglePlay}
                  aria-label={playing ? 'Pause postcard' : 'Play postcard'}
                  className="caliper-btn-signal inline-flex h-9 items-center gap-1.5 px-3.5 text-xs"
                >
                  {playing ? <Pause className="h-3.5 w-3.5" aria-hidden="true" /> : <Play className="h-3.5 w-3.5" aria-hidden="true" />}
                  {playing ? 'Pause' : elapsedMs >= effectiveDurationMs ? 'Play Again' : 'Play'}
                </button>
                <button
                  type="button"
                  onClick={handleReplay}
                  aria-label="Restart postcard"
                  className="caliper-btn-ghost inline-flex h-9 items-center gap-1.5 px-3 text-xs"
                >
                  <RotateCcw className="h-3.5 w-3.5" aria-hidden="true" />
                  Restart
                </button>
                <span className="ml-auto font-mono text-[11px] tabular-nums text-ink-muted">
                  {formatTime(elapsedMs)} / {formatTime(effectiveDurationMs)}
                </span>
              </div>

              <label className="block space-y-1">
                <span className="sr-only">Postcard playback position</span>
                <input
                  type="range"
                  min={0}
                  max={effectiveDurationMs}
                  step={50}
                  value={Math.round(elapsedMs)}
                  onChange={(e) => handleScrub(Number(e.target.value))}
                  className="h-1.5 w-full cursor-pointer appearance-none rounded-full bg-chassis accent-[var(--accent-signal)]"
                />
              </label>

              <div className="flex flex-wrap gap-1.5">
                {cameraScript.map((cue) => (
                  <button
                    key={`${cue.shot}-${cue.tMs}`}
                    type="button"
                    onClick={() => handleScrub(cue.tMs)}
                    className={cn(
                      'rounded-badge border px-2 py-0.5 font-mono text-[10px] uppercase tracking-[0.06em] transition-colors',
                      activeCue?.tMs === cue.tMs
                        ? 'border-signal bg-[color-mix(in_srgb,var(--accent-signal)_12%,transparent)] text-ink-primary'
                        : 'border-hairline bg-chassis text-ink-muted hover:text-ink-primary'
                    )}
                  >
                    {formatTime(cue.tMs)} · {cue.shot.replace('_', ' ')}
                  </button>
                ))}
              </div>
            </div>
          </div>

          <div className="space-y-3 border-t border-hairline pt-4">
            {remixError && (
              <p role="alert" className="text-xs text-state-error">
                {remixError}
              </p>
            )}

            <div className="flex flex-wrap gap-2.5">
              <Link href={`/u/${handle}`} className="caliper-btn-signal inline-flex items-center gap-1.5">
                Talk to @{handle}
              </Link>
              <button
                type="button"
                disabled={remixing}
                onClick={() => void handleRemix()}
                className="inline-flex items-center gap-1.5 rounded-[var(--radius-control)] border border-strong bg-well px-4 py-2 text-[12px] font-medium text-ink-primary hover:bg-raised disabled:opacity-60"
              >
                <Sparkles className="h-3.5 w-3.5" aria-hidden="true" />
                {remixing ? 'Remixing…' : 'Remix with Your Twin'}
              </button>
              <button
                type="button"
                onClick={() => void handleCopyLink()}
                className="caliper-btn-ghost inline-flex items-center gap-1.5 text-xs"
              >
                {copied ? <Check className="h-3.5 w-3.5 text-state-live" aria-hidden="true" /> : <Copy className="h-3.5 w-3.5" aria-hidden="true" />}
                {copied ? 'Copied' : 'Copy Link'}
              </button>
            </div>
          </div>
        </div>
      </div>
    </main>
  );
}
