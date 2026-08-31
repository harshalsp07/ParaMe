'use client';

import React, { useEffect, useState } from 'react';
import Link from 'next/link';
import { useAuth, useUser } from '@/lib/auth-client';
import { ExternalLink, Loader2, Music2, Play } from 'lucide-react';
import { Sidebar } from '@/components/dashboard/Sidebar';
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from '@/components/ui/card';
import { Badge } from '@/components/ui/badge';
import { api, type SongRecord } from '@/lib/api';

function statusBadgeVariant(status: string): 'success' | 'warning' | 'destructive' | 'secondary' {
  if (status === 'ready') return 'success';
  if (status === 'queued' || status === 'running') return 'warning';
  if (status === 'failed') return 'destructive';
  return 'secondary';
}

export default function SongsDashboardPage() {
  const { user, isLoaded } = useUser();
  const { getToken } = useAuth();

  const [handle, setHandle] = useState('');
  const [songs, setSongs] = useState<SongRecord[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const userId = user?.id ?? null;

  useEffect(() => {
    let cancelled = false;
    async function load() {
      if (!isLoaded) return;
      if (!userId) {
        setLoading(false);
        return;
      }

      const token = await getToken();
      if (!token) {
        if (!cancelled) {
          setError('Session unavailable. Please sign in again.');
          setLoading(false);
        }
        return;
      }
      const budgetRes = await api.getBudgetMetrics(token);
      if (cancelled) return;
      if (budgetRes.error || !budgetRes.data) {
        setError(`Unable to resolve your persona: ${budgetRes.error || 'Unknown error'}`);
        setLoading(false);
        return;
      }
      const resolvedHandle = budgetRes.data.persona_handle || '';
      setHandle(resolvedHandle);

      if (resolvedHandle) {
        const { data, error: apiErr } = await api.songs.list(resolvedHandle, 50, 'newest');
        if (!cancelled) {
          if (apiErr) setError(apiErr);
          else setSongs(data?.songs ?? []);
        }
      }
      if (!cancelled) setLoading(false);
    }
    load();
    return () => {
      cancelled = true;
    };
  }, [userId, isLoaded, getToken]);

  const email = user?.primaryEmailAddress?.emailAddress || null;

  return (
    <div className="flex min-h-screen flex-col bg-void text-ink-primary lg:flex-row">
      <Sidebar active="songs" handle={handle || null} email={email} />

      <div className="flex-1 min-w-0">
        <header className="border-b border-hairline bg-void px-6 py-4">
          <div className="mx-auto flex max-w-6xl flex-wrap items-center justify-between gap-3">
            <div>
              <div className="caliper-label">Operate / Songs</div>
              <h1 className="mt-1 text-xl font-semibold tracking-tight text-ink-primary">
                Generated Tracks
              </h1>
            </div>
            {handle && (
              <Link href={`/u/${handle}`} target="_blank" className="caliper-btn-signal">
                <span>Open Song Studio</span>
                <ExternalLink className="h-3.5 w-3.5" />
              </Link>
            )}
          </div>
        </header>

        <main className="mx-auto max-w-6xl space-y-4 p-6">
          {error && (
            <div
              className="rounded-control border px-3.5 py-2.5 text-xs"
              style={{
                borderColor: 'var(--state-error)',
                color: 'var(--state-error)',
                backgroundColor: 'color-mix(in srgb, var(--state-error) 10%, transparent)',
              }}
            >
              {error}
            </div>
          )}

          {loading ? (
            <div className="flex items-center justify-center rounded-card border border-hairline bg-chassis p-12">
              <Loader2 className="h-5 w-5 animate-spin text-signal" />
            </div>
          ) : songs.length === 0 ? (
            <Card>
              <CardContent className="flex flex-col items-center justify-center gap-2 p-12 text-center">
                <Music2 className="h-6 w-6 text-ink-muted" />
                <div className="text-sm font-medium text-ink-primary">No songs yet</div>
                <p className="text-xs text-ink-secondary">
                  Generate an original track from your live twin&apos;s Song Studio.
                </p>
              </CardContent>
            </Card>
          ) : (
            <div className="grid gap-4 md:grid-cols-2">
              {songs.map((song) => (
                <Card key={song.id} className="flex flex-col">
                  <CardHeader>
                    <div className="flex items-start justify-between gap-3">
                      <div className="min-w-0">
                        <CardTitle className="truncate">
                          {song.title || 'Untitled Track'}
                        </CardTitle>
                        <CardDescription className="mt-1 font-mono tabular-nums">
                          {song.duration_s ? `${Math.round(song.duration_s)}s` : '—'} ·{' '}
                          {song.provider || 'modal_acestep'}
                        </CardDescription>
                      </div>
                      <Badge variant={statusBadgeVariant(song.status)}>
                        {song.status}
                      </Badge>
                    </div>
                  </CardHeader>
                  <CardContent className="space-y-3">
                    {song.mix_url ? (
                      <audio
                        controls
                        preload="none"
                        src={song.mix_url}
                        className="w-full h-9"
                      />
                    ) : (
                      <div className="rounded-control border border-hairline bg-well px-3 py-2 font-mono text-[11px] text-ink-muted">
                        Audio mix not available yet.
                      </div>
                    )}

                    <div className="flex items-center justify-between font-mono text-[10px] uppercase tracking-[0.06em] text-ink-muted tabular-nums">
                      <span className="inline-flex items-center gap-1">
                        <Play className="h-3 w-3 text-signal" />
                        {song.plays} plays
                      </span>
                      {song.created_at && <span>{song.created_at.slice(0, 10)}</span>}
                    </div>

                    {song.lyrics && (
                      <details className="rounded-control border border-hairline bg-well p-3">
                        <summary className="cursor-pointer font-mono text-[10px] uppercase tracking-[0.06em] text-ink-secondary">
                          Lyrics
                        </summary>
                        <pre className="mt-2 whitespace-pre-wrap font-mono text-[11px] leading-relaxed text-ink-primary">
                          {song.lyrics}
                        </pre>
                      </details>
                    )}
                  </CardContent>
                </Card>
              ))}
            </div>
          )}
        </main>
      </div>
    </div>
  );
}
