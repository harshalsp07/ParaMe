'use client';

import * as React from 'react';
import Link from 'next/link';
import { Play, Pause, Share2, Check, Download, ExternalLink } from 'lucide-react';
import type { SongRecord, LyricWordTiming } from '@/lib/api';
import type { SongHandle, VoiceBus } from '@/lib/twin/voice-bus';
import { cn } from '@/lib/utils';
import { WaveformScrubber } from './WaveformScrubber';

export interface SongPlayerProps {
  song: SongRecord;
  voiceBus: VoiceBus | null;
  onPlayStarted?: (songId: string) => void;
  onModeChange?: (playing: boolean) => void;
  hideHeader?: boolean;
  className?: string;
}

function formatTime(ms: number): string {
  const totalSec = Math.max(0, Math.floor(ms / 1000));
  const min = Math.floor(totalSec / 60);
  const sec = totalSec % 60;
  return `${min}:${String(sec).padStart(2, '0')}`;
}

interface NormalizedLyricEntry {
  text: string;
  startMs: number;
  endMs: number;
  kind: 'line' | 'word';
}

function normalizeTimings(timings: LyricWordTiming[] | undefined): {
  mode: 'line' | 'word' | 'none';
  entries: NormalizedLyricEntry[];
} {
  if (!Array.isArray(timings) || timings.length === 0) {
    return { mode: 'none', entries: [] };
  }
  const hasLine = timings.some(
    (item) => typeof item.line === 'string' && item.line.trim().length > 0
  );
  const mode: 'line' | 'word' = hasLine ? 'line' : 'word';
  const entries = timings
    .map((item, idx): NormalizedLyricEntry => {
      const text = (
        hasLine
          ? item.line ?? item.word ?? item.text ?? ''
          : item.word ?? item.text ?? item.line ?? ''
      ).trim();
      const startMs =
        typeof item.start_ms === 'number'
          ? item.start_ms
          : typeof item.start_s === 'number'
            ? item.start_s * 1000
            : typeof item.start === 'number'
              ? item.start * 1000
              : idx * (hasLine ? 2500 : 450);
      const endMs =
        typeof item.end_ms === 'number'
          ? item.end_ms
          : typeof item.end_s === 'number'
            ? item.end_s * 1000
            : typeof item.end === 'number'
              ? item.end * 1000
              : startMs + (hasLine ? 2400 : 420);
      return { text, startMs, endMs, kind: mode };
    })
    .filter((entry) => entry.text.length > 0);
  return { mode: entries.length > 0 ? mode : 'none', entries };
}

export function SongPlayer({
  song,
  voiceBus,
  onPlayStarted,
  onModeChange,
  hideHeader = false,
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

  const { mode: timingMode, entries: lyricEntries } = React.useMemo(
    () => normalizeTimings(song.lyric_timings),
    [song.lyric_timings]
  );
  const lyricsContainerRef = React.useRef<HTMLDivElement | null>(null);
  const activeLyricRef = React.useRef<HTMLDivElement | null>(null);
  const activeLyricIndex = React.useMemo(() => {
    if (lyricEntries.length === 0) return -1;
    return lyricEntries.findIndex(
      (entry) => currentMs >= entry.startMs && currentMs < entry.endMs
    );
  }, [lyricEntries, currentMs]);

  React.useEffect(() => {
    // Only scroll internally inside the lyrics box while actively playing —
    // calling scrollIntoView on initial mount yanks the whole window down to the song card.
    if (!isPlaying || activeLyricIndex < 0) return;
    const container = lyricsContainerRef.current;
    const activeEl = activeLyricRef.current;
    if (!container || !activeEl) return;
    const targetTop = activeEl.offsetTop - container.clientHeight / 2 + activeEl.clientHeight / 2;
    container.scrollTop = Math.max(0, targetTop);
  }, [isPlaying, activeLyricIndex]);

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

  const handleSeek = (nextMs: number) => {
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
        'min-w-0 space-y-3 rounded-[var(--radius-control)] border border-strong bg-well p-3.5',
        className
      )}
    >
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div className="min-w-0 flex-1">
          {hideHeader ? (
            <div className="font-mono text-[10px] uppercase tracking-[0.08em] text-oxide">
              {song.status === 'ready' ? 'READY TO PLAY' : song.status.toUpperCase()}
            </div>
          ) : (
            <>
              <div className="font-mono text-[10px] uppercase tracking-[0.08em] text-oxide">
                {song.status === 'ready' ? 'READY TO PLAY' : song.status.toUpperCase()}
              </div>
              <h4 className="truncate text-[14px] font-semibold text-ink-primary">
                {song.title || 'Untitled track'}
              </h4>
            </>
          )}
        </div>
        <div className="flex shrink-0 items-center gap-1.5">
          {song.persona_handle && song.status === 'ready' && (
            <Link
              href={`/u/${encodeURIComponent(song.persona_handle)}/songs/${encodeURIComponent(song.id)}`}
              aria-label="Open track page"
              className="inline-flex h-7 items-center justify-center rounded-[var(--radius-badge)] border border-hairline bg-chassis px-1.5 text-ink-secondary hover:border-strong hover:text-ink-primary"
            >
              <ExternalLink className="h-3 w-3" aria-hidden="true" />
            </Link>
          )}
          {song.mix_url && (
            <a
              href={song.mix_url}
              download={`${song.title || 'parame-track'}.opus`}
              aria-label="Download audio"
              className="inline-flex h-7 items-center justify-center rounded-[var(--radius-badge)] border border-hairline bg-chassis px-1.5 text-ink-secondary hover:border-strong hover:text-ink-primary"
            >
              <Download className="h-3 w-3" aria-hidden="true" />
            </a>
          )}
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
          <WaveformScrubber
            seed={song.id}
            currentMs={currentMs}
            durationMs={durationMs}
            onSeek={handleSeek}
          />
          <div className="flex justify-between font-mono text-[10px] tabular-nums text-ink-muted">
            <span>{formatTime(currentMs)}</span>
            <span>{formatTime(durationMs)}</span>
          </div>
        </div>
      </div>

      {timingMode === 'line' ? (
        <div
          ref={lyricsContainerRef}
          aria-label="Synchronized lyrics"
          className="relative max-h-32 space-y-1 overflow-y-auto rounded-[var(--radius-badge)] border border-hairline bg-[color-mix(in_srgb,var(--bg-void)_60%,transparent)] p-2.5 text-[12px] leading-relaxed"
        >
          {lyricEntries.map((entry, idx) => {
            const active = idx === activeLyricIndex;
            const past = currentMs >= entry.endMs;
            return (
              <div
                key={`${entry.text}-${idx}`}
                ref={active ? activeLyricRef : undefined}
                data-active-lyric={active ? 'true' : undefined}
                className={cn(
                  'transition-colors duration-100 ease-detent',
                  active
                    ? 'font-semibold text-signal'
                    : past
                      ? 'text-ink-primary'
                      : 'text-ink-muted'
                )}
              >
                {entry.text}
              </div>
            );
          })}
        </div>
      ) : timingMode === 'word' ? (
        <div
          aria-label="Synchronized lyrics"
          className="max-h-28 overflow-y-auto rounded-[var(--radius-badge)] border border-hairline bg-[color-mix(in_srgb,var(--bg-void)_60%,transparent)] p-2.5 text-[12px] leading-relaxed"
        >
          {lyricEntries.map((w, idx) => {
            const active = idx === activeLyricIndex;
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
