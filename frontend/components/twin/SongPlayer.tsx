'use client';

import * as React from 'react';
import { Play, Pause, Share2, Check } from 'lucide-react';
import type { SongRecord, LyricWordTiming } from '@/lib/api';
import type { SongHandle, VoiceBus } from '@/lib/twin/voice-bus';
import { cn } from '@/lib/utils';

export interface SongPlayerProps {
  song: SongRecord;
  voiceBus: VoiceBus | null;
  onPlayStarted?: (songId: string) => void;
  onModeChange?: (playing: boolean) => void;
  className?: string;
}

function formatTime(ms: number): string {
  const totalSec = Math.max(0, Math.floor(ms / 1000));
  const min = Math.floor(totalSec / 60);
  const sec = totalSec % 60;
  return `${min}:${String(sec).padStart(2, '0')}`;
}

interface NormalizedWord {
  text: string;
  startMs: number;
  endMs: number;
}

function normalizeTimings(timings: LyricWordTiming[] | undefined): NormalizedWord[] {
  if (!Array.isArray(timings) || timings.length === 0) {
    return [];
  }
  return timings
    .map((item, idx) => {
      const text = (item.word ?? item.text ?? '').trim();
      const startMs =
        typeof item.start_ms === 'number'
          ? item.start_ms
          : typeof item.start === 'number'
            ? item.start * 1000
            : idx * 450;
      const endMs =
        typeof item.end_ms === 'number'
          ? item.end_ms
          : typeof item.end === 'number'
            ? item.end * 1000
            : startMs + 420;
      return { text, startMs, endMs };
    })
    .filter((w) => w.text.length > 0);
}

export function SongPlayer({
  song,
  voiceBus,
  onPlayStarted,
  onModeChange,
  className,
}: SongPlayerProps) {
  const handleRef = React.useRef<SongHandle | null>(null);
  const mountedRef = React.useRef(true);
  const loadEpochRef = React.useRef(0);
  const [isPlaying, setIsPlaying] = React.useState(false);
  const [currentMs, setCurrentMs] = React.useState(0);
  const [durationMs, setDurationMs] = React.useState(
    (song.duration_s ?? 0) * 1000
  );
  const [loading, setLoading] = React.useState(false);
  const [error, setError] = React.useState<string | null>(null);
  const [copied, setCopied] = React.useState(false);
  const reportedPlayRef = React.useRef(false);

  const words = React.useMemo(
    () => normalizeTimings(song.lyric_timings),
    [song.lyric_timings]
  );

  React.useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
      loadEpochRef.current += 1;
    };
  }, []);

  React.useEffect(() => {
    if (!voiceBus) {
      return;
    }
    return voiceBus.onPlaybackState((next) => {
      if (next !== 'singing') {
        setIsPlaying(false);
        onModeChange?.(false);
        if (handleRef.current?.isDisposed?.()) {
          handleRef.current = null;
          setCurrentMs(0);
          reportedPlayRef.current = false;
        }
      }
    });
  }, [voiceBus, onModeChange]);

  React.useEffect(() => {
    loadEpochRef.current += 1;
    reportedPlayRef.current = false;
    setCurrentMs(0);
    setDurationMs((song.duration_s ?? 0) * 1000);
    setIsPlaying(false);
    setLoading(false);
    setError(null);

    return () => {
      loadEpochRef.current += 1;
      if (handleRef.current?.isDisposed?.()) {
      handleRef.current = null;
      setCurrentMs(0);
      reportedPlayRef.current = false;
    }

    if (handleRef.current) {
        handleRef.current.dispose();
        handleRef.current = null;
      }
      onModeChange?.(false);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [song.id]);

  React.useEffect(() => {
    if (!isPlaying) {
      return;
    }
    const interval = window.setInterval(() => {
      const h = handleRef.current;
      if (!h) {
        return;
      }
      const next = h.getCurrentTimeMs();
      setCurrentMs(next);
      if (h.durationMs > 0 && next >= h.durationMs - 50) {
        setIsPlaying(false);
        onModeChange?.(false);
      }
    }, 80);
    return () => window.clearInterval(interval);
  }, [isPlaying, onModeChange]);

  const handleTogglePlay = async () => {
    if (!voiceBus || !song.mix_url) {
      setError('Audio stream is not ready yet.');
      return;
    }
    setError(null);

    if (handleRef.current?.isDisposed?.()) {
      handleRef.current = null;
      setCurrentMs(0);
      reportedPlayRef.current = false;
    }

    if (handleRef.current) {
      if (isPlaying) {
        handleRef.current.pause();
        setIsPlaying(false);
        onModeChange?.(false);
      } else {
        const epoch = ++loadEpochRef.current;
        const currentHandle = handleRef.current;
        await currentHandle.play();
        if (!mountedRef.current || epoch !== loadEpochRef.current) {
          currentHandle.pause();
          return;
        }
        setIsPlaying(true);
        onModeChange?.(true);
      }
      return;
    }

    const epoch = ++loadEpochRef.current;
    setLoading(true);
    try {
      const handle = await voiceBus.playSong(
        song.mix_url,
        song.vocals_url ?? song.mix_url,
        song.expressions_url ?? undefined
      );
      if (!mountedRef.current || epoch !== loadEpochRef.current) {
        handle.dispose();
        return;
      }
      handleRef.current = handle;
      setDurationMs(handle.durationMs || (song.duration_s ?? 0) * 1000);
      setIsPlaying(true);
      onModeChange?.(true);
      if (!reportedPlayRef.current) {
        reportedPlayRef.current = true;
        onPlayStarted?.(song.id);
      }
    } catch (err) {
      if (!mountedRef.current || epoch !== loadEpochRef.current) {
        return;
      }
      if (err instanceof Error && err.name === 'AbortError') {
        return;
      }
      setError(err instanceof Error ? err.message : 'Unable to play song.');
    } finally {
      if (mountedRef.current && epoch === loadEpochRef.current) {
        setLoading(false);
      }
    }
  };

  const handleSeek = (e: React.ChangeEvent<HTMLInputElement>) => {
    const nextMs = Number(e.target.value);
    setCurrentMs(nextMs);
    handleRef.current?.seek(nextMs);
  };

  const handleCopyShareLink = async () => {
    if (typeof window === 'undefined') {
      return;
    }
    const url = new URL(window.location.href);
    url.searchParams.set('song', song.id);
    try {
      await navigator.clipboard.writeText(url.toString());
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1800);
    } catch {
      // Clipboard unavailable in restricted contexts.
    }
  };

  return (
    <div
      className={cn(
        'space-y-3 rounded-[var(--radius-control)] border border-strong bg-well p-3.5',
        className
      )}
    >
      <div className="flex items-start justify-between gap-3">
        <div className="min-w-0">
          <div className="font-mono text-[10px] uppercase tracking-[0.08em] text-oxide">
            {song.status === 'ready' ? 'READY TO PLAY' : song.status.toUpperCase()}
          </div>
          <h4 className="truncate text-[14px] font-semibold text-ink-primary">
            {song.title || 'Untitled track'}
          </h4>
        </div>
        <button
          type="button"
          onClick={handleCopyShareLink}
          aria-label="Copy share link"
          className="inline-flex h-7 shrink-0 items-center gap-1 rounded-[var(--radius-badge)] border border-hairline bg-chassis px-2 font-mono text-[10px] uppercase tracking-[0.06em] text-ink-secondary hover:border-strong hover:text-ink-primary"
        >
          {copied ? (
            <>
              <Check className="h-3 w-3 text-state-live" aria-hidden="true" />
              <span>Copied</span>
            </>
          ) : (
            <>
              <Share2 className="h-3 w-3" aria-hidden="true" />
              <span>Share</span>
            </>
          )}
        </button>
      </div>

      <div className="flex items-center gap-3">
        <button
          type="button"
          onClick={handleTogglePlay}
          disabled={loading || !song.mix_url}
          aria-label={isPlaying ? 'Pause song' : 'Play song'}
          className="inline-flex h-9 w-9 shrink-0 items-center justify-center rounded-[var(--radius-control)] bg-signal text-signal-ink transition-colors duration-150 ease-detent hover:bg-signal-hover disabled:opacity-45"
        >
          {isPlaying ? (
            <Pause className="h-4 w-4" aria-hidden="true" />
          ) : (
            <Play className="h-4 w-4 translate-x-px" aria-hidden="true" />
          )}
        </button>

        <div className="flex-1 space-y-1">
          <input
            type="range"
            min={0}
            max={Math.max(1000, durationMs)}
            step={100}
            value={Math.min(currentMs, Math.max(1000, durationMs))}
            onChange={handleSeek}
            aria-label="Seek song playback"
            className="h-1.5 w-full cursor-pointer appearance-none rounded-full bg-raised accent-[var(--accent-signal)]"
          />
          <div className="flex justify-between font-mono text-[10px] tabular-nums text-ink-muted">
            <span>{formatTime(currentMs)}</span>
            <span>{formatTime(durationMs)}</span>
          </div>
        </div>
      </div>

      {words.length > 0 ? (
        <div
          aria-label="Synchronized lyrics"
          className="max-h-28 overflow-y-auto rounded-[var(--radius-badge)] border border-hairline bg-[color-mix(in_srgb,var(--bg-void)_60%,transparent)] p-2.5 text-[12px] leading-relaxed"
        >
          {words.map((w, idx) => {
            const active = currentMs >= w.startMs && currentMs < w.endMs;
            const past = currentMs >= w.endMs;
            return (
              <span
                key={`${w.text}-${idx}`}
                className={cn(
                  'mr-1 inline-block transition-colors duration-75 ease-detent',
                  active
                    ? 'font-semibold text-signal'
                    : past
                      ? 'text-ink-primary'
                      : 'text-ink-muted'
                )}
              >
                {w.text}
              </span>
            );
          })}
        </div>
      ) : song.lyrics ? (
        <pre className="max-h-28 overflow-y-auto whitespace-pre-wrap rounded-[var(--radius-badge)] border border-hairline bg-[color-mix(in_srgb,var(--bg-void)_60%,transparent)] p-2.5 font-sans text-[12px] leading-relaxed text-ink-secondary">
          {song.lyrics}
        </pre>
      ) : null}

      {error && (
        <p role="alert" className="text-[12px] text-state-error">
          {error}
        </p>
      )}
    </div>
  );
}
