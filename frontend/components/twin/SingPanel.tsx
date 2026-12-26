'use client';

import * as React from 'react';
import { X, Loader2, Music2, RefreshCw } from 'lucide-react';
import { api, type SongRecord } from '@/lib/api';
import type { VoiceBus } from '@/lib/twin/voice-bus';
import { cn } from '@/lib/utils';
import { SongPlayer } from './SongPlayer';

export interface SingPanelProps {
  username: string;
  voiceBus: VoiceBus | null;
  onSingingChange?: (singing: boolean) => void;
  initialSongId?: string | null;
  onClose: () => void;
  className?: string;
}

const MOODS = ['warm', 'hopeful', 'wistful', 'playful', 'electric'] as const;
const GENRES = ['indie pop', 'acoustic', 'lo-fi', 'synthwave', 'folk'] as const;
const TOPIC_IDEAS = [
  'Late-night coffee & rain',
  'Chasing moonshots from home',
  'Golden hour terrace breeze',
] as const;

const STAGE_STEPS: Array<{ key: string; label: string }> = [
  { key: 'writing_lyrics', label: 'writing lyrics' },
  { key: 'composing', label: 'composing' },
  { key: 'separating', label: 'splitting stems' },
  { key: 'converting', label: 'converting voice' },
  { key: 'mixing', label: 'mixing' },
  { key: 'animating', label: 'animating face' },
  { key: 'aligning', label: 'aligning lyrics' },
  { key: 'uploading', label: 'publishing' },
];

function singJobStorageKey(username: string): string {
  return `parame:active-job:sing:${username.toLowerCase()}`;
}

function readStoredSingJob(username: string): { jobId: string; songId: string } | null {
  if (typeof window === 'undefined' || !username) return null;
  try {
    const raw = window.sessionStorage.getItem(singJobStorageKey(username));
    if (!raw) return null;
    const parsed = JSON.parse(raw) as { jobId?: unknown; songId?: unknown };
    if (typeof parsed.jobId === 'string' && typeof parsed.songId === 'string' && parsed.jobId && parsed.songId) {
      return { jobId: parsed.jobId, songId: parsed.songId };
    }
    return null;
  } catch {
    return null;
  }
}

function writeStoredSingJob(username: string, value: { jobId: string; songId: string } | null): void {
  if (typeof window === 'undefined' || !username) return;
  try {
    if (!value) window.sessionStorage.removeItem(singJobStorageKey(username));
    else window.sessionStorage.setItem(singJobStorageKey(username), JSON.stringify(value));
  } catch {
    // Ignore storage errors.
  }
}

export function SingPanel({
  username,
  voiceBus,
  onSingingChange,
  initialSongId,
  onClose,
  className,
}: SingPanelProps) {
  const [mood, setMood] = React.useState<string>('warm');
  const [genre, setGenre] = React.useState<string>('indie pop');
  const [topic, setTopic] = React.useState('');
  const [durationS, setDurationS] = React.useState(45);

  const [submitting, setSubmitting] = React.useState(false);
  const [activeStage, setActiveStage] = React.useState<string | null>(null);
  const [progress, setProgress] = React.useState(0);
  const [studioClosedMessage, setStudioClosedMessage] = React.useState<string | null>(null);
  const [error, setError] = React.useState<string | null>(null);

  const [activeSong, setActiveSong] = React.useState<SongRecord | null>(null);
  const [gallery, setGallery] = React.useState<SongRecord[]>([]);
  const [galleryLoading, setGalleryLoading] = React.useState(true);
  const [refreshingGallery, setRefreshingGallery] = React.useState(false);
  const abortRef = React.useRef<AbortController | null>(null);
  const mountedRef = React.useRef(true);
  const trackingJobIdRef = React.useRef<string | null>(null);

  React.useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
      abortRef.current?.abort();
    };
  }, []);

  const refreshGallery = React.useCallback(async () => {
    setRefreshingGallery(true);
    const { data } = await api.songs.list(username, 12, 'newest');
    if (!mountedRef.current) return [];
    setRefreshingGallery(false);
    const list = data?.songs ?? [];
    setGallery(list);
    return list;
  }, [username]);

  const trackSingJob = React.useCallback(
    async (jobId: string, songId: string) => {
      if (trackingJobIdRef.current === jobId) return;
      trackingJobIdRef.current = jobId;
      writeStoredSingJob(username, { jobId, songId });
      setSubmitting(true);
      setError(null);
      setActiveStage((prev) => prev || 'composing');

      abortRef.current?.abort();
      const controller = new AbortController();
      abortRef.current = controller;

      try {
        await api.jobs.track(
          jobId,
          (ev) => {
            if (!mountedRef.current || controller.signal.aborted) return;
            if (ev.type === 'stage') {
              setActiveStage(ev.stage);
            } else if (ev.type === 'progress') {
              setActiveStage(ev.stage);
              setProgress(ev.progress);
            } else if (ev.type === 'done') {
              writeStoredSingJob(username, null);
              setProgress(1);
              setActiveStage('uploading');
              void Promise.all([
                api.songs.get(songId),
                api.songs.list(username, 12, 'newest'),
              ]).then(([songRes, listRes]) => {
                if (!mountedRef.current || controller.signal.aborted) return;
                const freshList = listRes.data?.songs ?? [];
                if (songRes.data) {
                  setActiveSong(songRes.data);
                  setGallery(
                    freshList.some((item) => item.id === songRes.data!.id)
                      ? freshList
                      : [songRes.data, ...freshList]
                  );
                } else if (freshList.length > 0) {
                  setGallery(freshList);
                }
                setSubmitting(false);
                setActiveStage(null);
              });
            } else if (ev.type === 'error') {
              writeStoredSingJob(username, null);
              setError(ev.error_hint || ev.error || 'Song generation failed.');
              setSubmitting(false);
              setActiveStage(null);
              void refreshGallery();
            }
          },
          controller.signal
        );
      } catch (err) {
        if (!(err instanceof Error && err.name === 'AbortError')) {
          setError(err instanceof Error ? err.message : 'Song tracking interrupted.');
          void refreshGallery();
        }
        setSubmitting(false);
        setActiveStage(null);
      } finally {
        if (trackingJobIdRef.current === jobId) {
          trackingJobIdRef.current = null;
        }
      }
    },
    [username, refreshGallery]
  );

  React.useEffect(() => {
    let active = true;
    setGalleryLoading(true);
    void api.songs.list(username, 12, 'newest').then(async ({ data }) => {
      if (!active || !mountedRef.current) {
        return;
      }
      setGalleryLoading(false);
      const list = data?.songs ?? [];
      if (list.length > 0) {
        setGallery(list);
      }
      const stored = readStoredSingJob(username);
      if (stored && !trackingJobIdRef.current) {
        void trackSingJob(stored.jobId, stored.songId);
      }
      if (!initialSongId) {
        return;
      }
      const matched = list.find((s) => s.id === initialSongId);
      if (matched) {
        setActiveSong(matched);
        return;
      }
      // Fallback for shared links pointing to songs outside the newest 12
      const { data: fetchedSong } = await api.songs.get(initialSongId);
      if (!active || !mountedRef.current || !fetchedSong) {
        return;
      }
      setActiveSong(fetchedSong);
      setGallery((prev) =>
        prev.some((item) => item.id === fetchedSong.id)
          ? prev
          : [fetchedSong, ...prev]
      );
    });
    return () => {
      active = false;
    };
  }, [username, initialSongId, trackSingJob]);

  const handleCompose = async (e: React.FormEvent) => {
    e.preventDefault();
    const cleanTopic = topic.trim();
    if (!cleanTopic || submitting) {
      return;
    }

    abortRef.current?.abort();
    setSubmitting(true);
    setStudioClosedMessage(null);
    setError(null);
    setActiveStage('writing_lyrics');
    setProgress(0.08);

    const res = await api.songs.create({
      persona_handle: username,
      mood,
      genre,
      topic: cleanTopic,
      duration_s: durationS,
    });

    if (!mountedRef.current) {
      return;
    }

    if (res.status === 402 || res.code === 'STUDIO_CLOSED') {
      setSubmitting(false);
      setActiveStage(null);
      setStudioClosedMessage(
        res.error ||
          'Monthly GPU studio budget reached — try listening to the gallery!'
      );
      return;
    }

    if (!res.data) {
      setSubmitting(false);
      setActiveStage(null);
      setError(res.error || 'Could not start song generation.');
      return;
    }

    const { song, job_id: jobId } = res.data;
    if (song.status === 'ready' && song.mix_url) {
      setActiveSong(song);
      setGallery((prev) =>
        prev.some((item) => item.id === song.id) ? prev : [song, ...prev]
      );
      setSubmitting(false);
      setActiveStage(null);
      setProgress(1);
      return;
    }

    if (!jobId) {
      setSubmitting(false);
      setActiveStage(null);
      setError('Song job did not return a tracking ID.');
      return;
    }

    setActiveStage('composing');
    await trackSingJob(jobId, song.id);
  };

  const activeStepIdx = activeStage
    ? Math.max(
        0,
        STAGE_STEPS.findIndex((s) => s.key === activeStage)
      )
    : -1;

  return (
    <section
      aria-label="Sing studio"
      className={cn(
        'flex h-full min-h-[280px] flex-col overflow-hidden bg-chassis',
        className
      )}
    >
      <header className="flex items-center justify-between border-b border-hairline px-4 py-3">
        <div className="flex items-center gap-2">
          <Music2 className="h-3.5 w-3.5 text-signal" aria-hidden="true" />
          <span className="caliper-label text-ink-primary">SING STUDIO</span>
        </div>
        <button
          type="button"
          onClick={onClose}
          aria-label="Close sing studio"
          className="inline-flex h-7 w-7 items-center justify-center rounded-[var(--radius-badge)] border border-hairline text-ink-secondary transition-colors duration-150 ease-detent hover:border-strong hover:text-ink-primary"
        >
          <X className="h-3.5 w-3.5" aria-hidden="true" />
        </button>
      </header>

      <div className="flex-1 space-y-4 overflow-y-auto p-4">
        {studioClosedMessage && (
          <div
            role="status"
            className="rounded-[var(--radius-control)] border border-[color-mix(in_srgb,var(--state-warn)_45%,transparent)] bg-[color-mix(in_srgb,var(--state-warn)_10%,transparent)] p-3 text-[13px] text-ink-primary"
          >
            <div className="mb-1 font-mono text-[10px] uppercase tracking-[0.08em] text-state-warn">
              STUDIO CLOSED
            </div>
            <p className="text-ink-secondary">{studioClosedMessage}</p>
          </div>
        )}

        <form onSubmit={handleCompose} className="space-y-3.5">
          <div className="space-y-1.5">
            <span className="caliper-label block">MOOD</span>
            <div className="flex flex-wrap gap-1.5">
              {MOODS.map((m) => (
                <button
                  key={m}
                  type="button"
                  onClick={() => setMood(m)}
                  aria-pressed={mood === m}
                  className={cn(
                    'rounded-[var(--radius-badge)] border px-2.5 py-1 font-mono text-[11px] uppercase tracking-[0.06em] transition-colors duration-150 ease-detent',
                    mood === m
                      ? 'border-signal bg-signal-wash text-ink-primary'
                      : 'border-hairline bg-well text-ink-muted hover:border-strong hover:text-ink-primary'
                  )}
                >
                  {m}
                </button>
              ))}
            </div>
          </div>

          <div className="space-y-1.5">
            <span className="caliper-label block">GENRE</span>
            <div className="flex flex-wrap gap-1.5">
              {GENRES.map((g) => (
                <button
                  key={g}
                  type="button"
                  onClick={() => setGenre(g)}
                  aria-pressed={genre === g}
                  className={cn(
                    'rounded-[var(--radius-badge)] border px-2.5 py-1 font-mono text-[11px] uppercase tracking-[0.06em] transition-colors duration-150 ease-detent',
                    genre === g
                      ? 'border-signal bg-signal-wash text-ink-primary'
                      : 'border-hairline bg-well text-ink-muted hover:border-strong hover:text-ink-primary'
                  )}
                >
                  {g}
                </button>
              ))}
            </div>
          </div>

          <div className="space-y-1.5">
            <label htmlFor="song-topic" className="caliper-label block">
              TOPIC
            </label>
            <input
              id="song-topic"
              type="text"
              maxLength={280}
              value={topic}
              onChange={(e) => setTopic(e.target.value)}
              placeholder="Late-night coding with rain on the window"
              className="h-10 w-full rounded-[var(--radius-control)] border border-hairline bg-well px-3 text-[13px] text-ink-primary placeholder:text-ink-muted focus:border-signal focus:outline-none"
            />
            <div className="flex flex-wrap gap-1.5 pt-1">
              {TOPIC_IDEAS.map((idea) => (
                <button
                  key={idea}
                  type="button"
                  onClick={() => setTopic(idea)}
                  className="rounded-[var(--radius-badge)] border border-hairline bg-well px-2 py-0.5 text-[11px] text-ink-muted transition-colors hover:border-strong hover:text-ink-primary"
                >
                  {idea}
                </button>
              ))}
            </div>
          </div>

          <div className="space-y-1.5">
            <div className="flex items-center justify-between">
              <label htmlFor="song-duration" className="caliper-label">
                DURATION
              </label>
              <span className="font-mono text-[11px] tabular-nums text-ink-secondary">
                {durationS}s
              </span>
            </div>
            <input
              id="song-duration"
              type="range"
              min={30}
              max={90}
              step={5}
              value={durationS}
              onChange={(e) => setDurationS(Number(e.target.value))}
              className="h-1.5 w-full cursor-pointer appearance-none rounded-full bg-raised accent-[var(--accent-signal)]"
            />
          </div>

          <button
            type="submit"
            disabled={submitting || !topic.trim()}
            className="caliper-btn-signal w-full disabled:border-hairline disabled:bg-well disabled:text-ink-muted disabled:opacity-100"
          >
            {submitting ? (
              <>
                <Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" />
                <span>Composing...</span>
              </>
            ) : (
              <span>Compose Song</span>
            )}
          </button>
        </form>

        {activeStage && (
          <div className="space-y-2 rounded-[var(--radius-control)] border border-hairline bg-well p-3">
            <div className="flex items-center justify-between font-mono text-[10px] uppercase tracking-[0.08em]">
              <span className="text-signal">
                {STAGE_STEPS[activeStepIdx]?.label ?? activeStage}
              </span>
              <span className="tabular-nums text-ink-muted">
                {Math.round(progress * 100)}%
              </span>
            </div>
            <div className="h-1 w-full overflow-hidden rounded-full bg-raised">
              <div
                className="h-full bg-signal transition-[width] duration-150 ease-detent"
                style={{ width: `${Math.max(8, Math.round(progress * 100))}%` }}
              />
            </div>
            <div className="flex flex-wrap gap-x-2 gap-y-1 font-mono text-[9px] uppercase tracking-[0.06em]">
              {STAGE_STEPS.map((step, idx) => (
                <span
                  key={step.key}
                  className={cn(
                    idx < activeStepIdx
                      ? 'text-state-live'
                      : idx === activeStepIdx
                        ? 'text-ink-primary'
                        : 'text-ink-muted'
                  )}
                >
                  {step.label}
                  {idx < STAGE_STEPS.length - 1 ? ' →' : ''}
                </span>
              ))}
            </div>
          </div>
        )}

        {error && (
          <div
            role="alert"
            className="rounded-[var(--radius-control)] border border-[color-mix(in_srgb,var(--state-error)_40%,transparent)] bg-[color-mix(in_srgb,var(--state-error)_10%,transparent)] px-3 py-2 text-[12px] text-state-error"
          >
            {error}
          </div>
        )}

        {activeSong && (
          <SongPlayer
            song={activeSong}
            voiceBus={voiceBus}
            onPlayStarted={(songId) => void api.songs.recordPlay(songId)}
            onModeChange={onSingingChange}
          />
        )}

        <div className="space-y-2 border-t border-hairline pt-3">
          <div className="flex items-center justify-between">
            <span className="caliper-label block">GALLERY</span>
            <button
              type="button"
              onClick={() => void refreshGallery()}
              disabled={refreshingGallery}
              aria-label="Refresh gallery"
              className="inline-flex items-center gap-1 font-mono text-[10px] uppercase tracking-[0.06em] text-ink-muted hover:text-ink-primary disabled:opacity-50"
            >
              <RefreshCw
                className={cn('h-3 w-3', refreshingGallery && 'animate-spin')}
                aria-hidden="true"
              />
              <span>Refresh</span>
            </button>
          </div>
          {galleryLoading ? (
            <div className="space-y-2 py-1" aria-label="Loading tracks">
              <div className="h-9 animate-pulse rounded-[var(--radius-badge)] bg-well" />
              <div className="h-9 animate-pulse rounded-[var(--radius-badge)] bg-well opacity-70" />
            </div>
          ) : gallery.length > 0 ? (
            <ul className="space-y-1.5">
              {gallery.map((item) => (
                <li key={item.id}>
                  <button
                    type="button"
                    onClick={() => setActiveSong(item)}
                    className={cn(
                      'flex w-full items-center justify-between gap-2 rounded-[var(--radius-badge)] border px-3 py-2 text-left text-[12px] transition-colors duration-150 ease-detent',
                      activeSong?.id === item.id
                        ? 'border-signal bg-signal-wash text-ink-primary'
                        : 'border-hairline bg-well text-ink-secondary hover:border-strong hover:text-ink-primary'
                    )}
                  >
                    <span className="truncate font-medium">
                      {item.title || 'Untitled track'}
                    </span>
                    <span className="shrink-0 font-mono text-[10px] tabular-nums text-ink-muted">
                      {item.duration_s ? `${Math.round(item.duration_s)}s` : '--'}
                    </span>
                  </button>
                </li>
              ))}
            </ul>
          ) : (
            <p className="text-[11px] text-ink-muted">No published tracks yet for @{username}.</p>
          )}
        </div>
      </div>
    </section>
  );
}
