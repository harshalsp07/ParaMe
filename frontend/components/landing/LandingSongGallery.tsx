'use client';

import * as React from 'react';
import Link from 'next/link';
import { ArrowUpRight, Play } from 'lucide-react';
import { api, type SongRecord } from '@/lib/api';
import { VoiceBus } from '@/lib/twin/voice-bus';
import { SongPlayer } from '@/components/twin/SongPlayer';

export interface LandingSongGalleryProps {
  songs: SongRecord[];
  handle: string;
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

export function LandingSongGallery({ songs, handle }: LandingSongGalleryProps) {
  const [voiceBus, setVoiceBus] = React.useState<VoiceBus | null>(null);

  const [playsById, setPlaysById] = React.useState<Record<string, number>>(() => {
    const initial: Record<string, number> = {};
    for (const s of songs) {
      initial[s.id] = s.plays ?? 0;
    }
    return initial;
  });

  React.useEffect(() => {
    const bus = new VoiceBus();
    setVoiceBus(bus);
    return () => {
      bus.stopSong();
      bus.interrupt();
      setVoiceBus(null);
    };
  }, []);

  const handlePlayStarted = React.useCallback((songId: string) => {
    void api.songs.recordPlay(songId).then((res) => {
      if (res.data) {
        setPlaysById((prev) => ({ ...prev, [songId]: res.data!.plays }));
      }
    });
  }, []);

  if (songs.length === 0) {
    return (
      <div className="flex flex-col items-start justify-between gap-4 border border-hairline rounded-[var(--radius-card)] bg-chassis px-6 py-7 sm:flex-row sm:items-center">
        <div className="space-y-1">
          <p className="text-sm font-medium text-ink-primary">
            No published tracks yet for @{handle}
          </p>
          <p className="text-xs text-ink-secondary">
            Open the studio to compose a short original track in this voice once training is live.
          </p>
        </div>
        <Link
          href={`/u/${encodeURIComponent(handle)}`}
          className="caliper-btn-ghost shrink-0"
        >
          <span>Open twin studio</span>
          <ArrowUpRight className="h-3.5 w-3.5" aria-hidden="true" />
        </Link>
      </div>
    );
  }

  return (
    <div className="grid min-w-0 gap-4 md:grid-cols-2">
      {songs.map((song) => {
        const songHandle = song.persona_handle || handle;
        const playCount = playsById[song.id] ?? song.plays ?? 0;

        return (
          <article
            key={song.id}
            className="caliper-panel flex min-w-0 flex-col justify-between gap-4 p-4"
          >
            <div className="flex min-w-0 items-start justify-between gap-3">
              <div className="min-w-0 flex-1">
                <div className="font-mono text-[10px] uppercase tracking-[0.08em] text-ink-muted tabular-nums">
                  {formatDuration(song.duration_s)} · {playCount}{' '}
                  {playCount === 1 ? 'PLAY' : 'PLAYS'}
                </div>
                <Link
                  href={`/u/${encodeURIComponent(songHandle)}/songs/${encodeURIComponent(song.id)}`}
                  className="mt-1 flex min-w-0 items-center gap-1 text-sm font-semibold text-ink-primary hover:text-signal transition-colors duration-150 ease-detent"
                >
                  <span className="truncate">{song.title || 'Untitled track'}</span>
                  <ArrowUpRight className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                </Link>
              </div>
              <span className="inline-flex shrink-0 items-center gap-1 rounded-[var(--radius-badge)] border border-hairline bg-well px-2 py-1 font-mono text-[10px] uppercase tracking-[0.06em] text-oxide">
                <Play className="h-2.5 w-2.5" aria-hidden="true" />
                <span>{song.provider === 'lyria_api' ? 'LYRIA' : 'ACE+RVC'}</span>
              </span>
            </div>

            <SongPlayer
              song={song}
              voiceBus={voiceBus}
              hideHeader
              onPlayStarted={handlePlayStarted}
              className="border-0 bg-transparent p-0"
            />
          </article>
        );
      })}
    </div>
  );
}
