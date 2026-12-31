'use client';

import React, { useCallback, useEffect, useRef, useState } from 'react';
import Link from 'next/link';
import { useAuth, useUser } from '@/lib/auth-client';
import { ExternalLink, Loader2, Music2, Play, RefreshCw } from 'lucide-react';
import { Sidebar } from '@/components/dashboard/Sidebar';
import { ActiveJobsBanner } from '@/components/dashboard/ActiveJobsBanner';
import { SongPlayer } from '@/components/twin/SongPlayer';
import { VoiceBus } from '@/lib/twin/voice-bus';
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from '@/components/ui/card';
import { Badge } from '@/components/ui/badge';
import { api, type SongRecord } from '@/lib/api';
import { cn } from '@/lib/utils';

const MOODS = ['warm', 'hopeful', 'wistful', 'playful', 'electric'] as const;
const GENRES = ['indie pop', 'acoustic', 'lo-fi', 'synthwave', 'folk'] as const;

function statusBadgeVariant(status: string): 'success' | 'warning' | 'destructive' | 'secondary' {
  if (status === 'ready') return 'success';
  if (status === 'queued' || status === 'running' || status === 'composing' || status === 'separating' || status === 'converting' || status === 'mixing' || status === 'animating' || status === 'aligning' || status === 'uploading') return 'warning';
  if (status === 'failed') return 'destructive';
  return 'secondary';
}

export default function SongsDashboardPage() {
  const { user, isLoaded } = useUser();
  const { getToken } = useAuth();

  const [handle, setHandle] = useState('');
  const [songs, setSongs] = useState<SongRecord[]>([]);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [voiceBus, setVoiceBus] = useState<VoiceBus | null>(null);

  // Quick Compose state
  const [mood, setMood] = useState<string>('hopeful');
  const [genre, setGenre] = useState<string>('lo-fi');
  const [topic, setTopic] = useState('');
  const [durationS, setDurationS] = useState(40);
  const [composing, setComposing] = useState(false);
  const [composeStage, setComposeStage] = useState<string | null>(null);
  const [composeProgress, setComposeProgress] = useState(0);
  const [composeError, setComposeError] = useState<string | null>(null);
  const [creditBalance, setCreditBalance] = useState<number | null>(null);
  const abortRef = useRef<AbortController | null>(null);
  const mountedRef = useRef(true);

  const userId = user?.id ?? null;

  useEffect(() => {
    const bus = new VoiceBus();
    setVoiceBus(bus);
    return () => {
      bus.stopSong();
      bus.interrupt();
      setVoiceBus(null);
    };
  }, []);

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
      abortRef.current?.abort();
    };
  }, []);

  const loadSongs = useCallback(
    async (targetHandle: string) => {
      const token = await getToken();
      if (!token) return;
      const mineRes = await api.songs.listMine(targetHandle, token, 50);
      if (!mountedRef.current) return;
      if (mineRes.error) {
        // Graceful fallback to public gallery if backend hasn't deployed /mine yet.
        const pubRes = await api.songs.list(targetHandle, 50, 'newest');
        if (!mountedRef.current) return;
        if (pubRes.error) setError(mineRes.error);
        else setSongs(pubRes.data?.songs ?? []);
      } else {
        setSongs(mineRes.data?.songs ?? []);
        setError(null);
      }
    },
    [getToken]
  );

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
        await loadSongs(resolvedHandle);
      }
      const billRes = await api.billing.summary(token, 1);
      if (!cancelled && typeof billRes.data?.credit_balance === 'number') {
        setCreditBalance(billRes.data.credit_balance);
      }
      if (!cancelled) setLoading(false);
    }
    const refreshCredits = async () => {
      const token = await getToken();
      if (!token || cancelled) return;
      const billRes = await api.billing.summary(token, 1);
      if (!cancelled && typeof billRes.data?.credit_balance === 'number') {
        setCreditBalance(billRes.data.credit_balance);
      }
    };
    const onFocus = () => void refreshCredits();
    const onVis = () => {
      if (document.visibilityState === 'visible') void refreshCredits();
    };
    const onStorage = (e: StorageEvent) => {
      if (e.key === 'parame:credits-updated') void refreshCredits();
    };
    void load();
    window.addEventListener('focus', onFocus);
    document.addEventListener('visibilitychange', onVis);
    window.addEventListener('storage', onStorage);
    return () => {
      cancelled = true;
      window.removeEventListener('focus', onFocus);
      document.removeEventListener('visibilitychange', onVis);
      window.removeEventListener('storage', onStorage);
    };
  }, [userId, isLoaded, getToken, loadSongs]);

  const handleRefresh = async () => {
    if (!handle) return;
    setRefreshing(true);
    await loadSongs(handle);
    if (mountedRef.current) setRefreshing(false);
  };

  const handleQuickCompose = async (e: React.FormEvent) => {
    e.preventDefault();
    const cleanTopic = topic.trim();
    if (!handle || !cleanTopic || composing) return;

    abortRef.current?.abort();
    setComposing(true);
    setComposeError(null);
    setComposeStage('writing_lyrics');
    setComposeProgress(8);

    const res = await api.songs.create({
      persona_handle: handle,
      mood,
      genre,
      topic: cleanTopic,
      duration_s: durationS,
    });
    if (!mountedRef.current) return;

    if (!res.data) {
      setComposing(false);
      setComposeStage(null);
      setComposeError(res.error || 'Could not start song generation.');
      return;
    }

    const { song, job_id: jobId } = res.data;
    setTopic('');
    setSongs((prev) => (prev.some((s) => s.id === song.id) ? prev : [song, ...prev]));
    try {
      window.localStorage.setItem('parame:credits-updated', String(Date.now()));
    } catch {
      // Ignore storage errors.
    }
    void getToken().then(async (tok) => {
      if (!tok || !mountedRef.current) return;
      const b = await api.billing.summary(tok, 1);
      if (mountedRef.current && typeof b.data?.credit_balance === 'number') {
        setCreditBalance(b.data.credit_balance);
      }
    });

    if (song.status === 'ready' && song.mix_url) {
      setComposing(false);
      setComposeStage(null);
      setComposeProgress(100);
      return;
    }

    if (!jobId) {
      setComposing(false);
      setComposeStage(null);
      setComposeError('Song job did not return a tracking ID.');
      return;
    }

    const ac = new AbortController();
    abortRef.current = ac;
    setComposeStage('composing');

    try {
      await api.jobs.track(
        jobId,
        (ev) => {
          if (!mountedRef.current || ac.signal.aborted) return;
          if (ev.type === 'stage') {
            setComposeStage(ev.stage);
          } else if (ev.type === 'progress') {
            setComposeStage(ev.stage);
            setComposeProgress(Math.round(ev.progress * 100));
          } else if (ev.type === 'done') {
            setComposeStage('completed');
            setComposeProgress(100);
            setComposing(false);
            void loadSongs(handle);
          } else if (ev.type === 'error') {
            setComposeError(ev.error_hint || ev.error || 'Song generation failed.');
            setComposeStage('failed');
            setComposing(false);
            void loadSongs(handle);
          }
        },
        ac.signal
      );
    } catch (err) {
      if (!(err instanceof Error && err.name === 'AbortError')) {
        setComposeError(err instanceof Error ? err.message : 'Song tracking interrupted.');
      }
      setComposing(false);
      setComposeStage(null);
      void loadSongs(handle);
    }
  };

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
                Song Studio &amp; Generated Tracks
              </h1>
            </div>
            <div className="flex flex-wrap items-center gap-2">
              {creditBalance !== null && (
                <Link
                  href="/dashboard/billing"
                  aria-label={`${creditBalance} GPU credits available; manage billing`}
                  className={cn(
                    'inline-flex items-center gap-1.5 rounded-badge border px-2.5 py-1 font-mono text-[11px] tabular-nums transition-colors hover:border-signal',
                    creditBalance < 35
                      ? 'border-state-warn bg-[color-mix(in_srgb,var(--state-warn)_12%,transparent)] text-state-warn'
                      : 'border-hairline bg-well text-ink-secondary'
                  )}
                >
                  <span>{creditBalance.toLocaleString()} CR</span>
                  {creditBalance < 35 ? <span className="text-[10px] uppercase">· Need 35</span> : null}
                </Link>
              )}
              {handle && (
                <button
                  type="button"
                  onClick={() => void handleRefresh()}
                  disabled={refreshing}
                  className="caliper-btn-ghost"
                >
                  <RefreshCw className={cn('h-3.5 w-3.5', refreshing && 'animate-spin')} />
                  <span>Refresh</span>
                </button>
              )}
              {handle && (
                <Link href={`/u/${handle}`} target="_blank" className="caliper-btn-signal">
                  <span>Open Live Stage</span>
                  <ExternalLink className="h-3.5 w-3.5" />
                </Link>
              )}
            </div>
          </div>
        </header>

        <main className="mx-auto max-w-6xl space-y-5 p-6">
          {handle && <ActiveJobsBanner handle={handle} />}

          {handle && handle !== 'harshal' && (
            <div className="rounded-control border border-hairline bg-chassis px-4 py-3 text-xs text-ink-secondary">
              Showing tracks owned by <strong className="font-mono text-ink-primary">@{handle}</strong>.
              The public homepage features <strong className="font-mono text-ink-primary">@harshal</strong>,
              so tracks composed on <Link href="/u/harshal" className="text-signal hover:underline">/u/harshal</Link> appear there rather than under @{handle}.
            </div>
          )}

          {handle && (
            <Card>
              <CardHeader className="pb-3">
                <CardTitle className="flex items-center gap-2 text-base">
                  <Music2 className="h-4 w-4 text-signal" aria-hidden="true" />
                  Quick Compose for @{handle}
                </CardTitle>
                <CardDescription>
                  Generate an original track with resilient background tracking and automatic gallery refresh.
                </CardDescription>
              </CardHeader>
              <CardContent className="space-y-4">
                <form onSubmit={handleQuickCompose} className="grid gap-3 md:grid-cols-12 md:items-end">
                  <div className="space-y-1.5 md:col-span-5">
                    <label htmlFor="dash-song-topic" className="caliper-label block">
                      Topic
                    </label>
                    <input
                      id="dash-song-topic"
                      type="text"
                      maxLength={280}
                      value={topic}
                      onChange={(e) => setTopic(e.target.value)}
                      placeholder="Late-night coding with rain on the window"
                      className="h-10 w-full rounded-control border border-hairline bg-well px-3 text-xs text-ink-primary placeholder:text-ink-muted focus-visible:border-signal focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-signal"
                    />
                  </div>
                  <div className="space-y-1.5 md:col-span-2">
                    <label htmlFor="dash-song-mood" className="caliper-label block">
                      Mood
                    </label>
                    <select
                      id="dash-song-mood"
                      value={mood}
                      onChange={(e) => setMood(e.target.value)}
                      className="h-10 w-full rounded-control border border-hairline bg-well px-2.5 text-xs text-ink-primary focus-visible:border-signal focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-signal"
                    >
                      {MOODS.map((m) => (
                        <option key={m} value={m}>{m}</option>
                      ))}
                    </select>
                  </div>
                  <div className="space-y-1.5 md:col-span-2">
                    <label htmlFor="dash-song-genre" className="caliper-label block">
                      Genre
                    </label>
                    <select
                      id="dash-song-genre"
                      value={genre}
                      onChange={(e) => setGenre(e.target.value)}
                      className="h-10 w-full rounded-control border border-hairline bg-well px-2.5 text-xs text-ink-primary focus-visible:border-signal focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-signal"
                    >
                      {GENRES.map((g) => (
                        <option key={g} value={g}>{g}</option>
                      ))}
                    </select>
                  </div>
                  <div className="space-y-1.5 md:col-span-1">
                    <label htmlFor="dash-song-duration" className="caliper-label block">
                      Sec
                    </label>
                    <input
                      id="dash-song-duration"
                      type="number"
                      min={20}
                      max={90}
                      step={5}
                      value={durationS}
                      onChange={(e) => setDurationS(Math.max(20, Math.min(90, Number(e.target.value) || 40)))}
                      className="h-10 w-full rounded-control border border-hairline bg-well px-2.5 font-mono text-xs tabular-nums text-ink-primary focus-visible:border-signal focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-signal"
                    />
                  </div>
                  <div className="md:col-span-2">
                    <button
                      type="submit"
                      disabled={composing || !topic.trim()}
                      className="caliper-btn-signal h-10 w-full"
                    >
                      {composing ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : null}
                      <span>{composing ? 'Composing' : 'Compose · 35 cr'}</span>
                    </button>
                  </div>
                </form>

                {composeStage && (
                  <div className="space-y-1.5 rounded-control bg-well p-3">
                    <div className="flex items-center justify-between font-mono text-[10px] uppercase tracking-[0.08em]">
                      <span
                        className={
                          composeStage === 'completed'
                            ? 'text-state-live'
                            : composeStage === 'failed'
                              ? 'text-state-error'
                              : 'text-signal'
                        }
                      >
                        {composeStage}
                      </span>
                      <span className="tabular-nums text-ink-muted">{composeProgress}%</span>
                    </div>
                    <div className="h-1.5 w-full overflow-hidden rounded-full bg-raised">
                      <div
                        className="h-full origin-left transition-transform duration-150 ease-detent"
                        style={{
                          transform: `scaleX(${Math.max(0.08, Math.min(1, composeProgress / 100))})`,
                          backgroundColor:
                            composeStage === 'completed'
                              ? 'var(--state-live)'
                              : composeStage === 'failed'
                                ? 'var(--state-error)'
                                : 'var(--accent-signal)',
                        }}
                      />
                    </div>
                  </div>
                )}

                {composeError && (
                  <div
                    role="alert"
                    className="rounded-control border border-state-error bg-[color-mix(in_srgb,var(--state-error)_10%,transparent)] px-3 py-2 text-xs text-state-error space-y-1.5"
                  >
                    <p>{composeError}</p>
                    {/credit|402|insufficient/i.test(composeError) && (
                      <Link
                        href="/dashboard/billing"
                        className="inline-block font-mono text-[10px] uppercase tracking-[0.06em] underline hover:text-ink-primary"
                      >
                        Top up GPU credits →
                      </Link>
                    )}
                  </div>
                )}
              </CardContent>
            </Card>
          )}

          {error && (
            <div
              className="rounded-control border border-state-error bg-[color-mix(in_srgb,var(--state-error)_10%,transparent)] px-3.5 py-2.5 text-xs text-state-error"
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
                <div className="text-sm font-medium text-ink-primary">No songs yet for @{handle}</div>
                <p className="text-xs text-ink-secondary">
                  Use Quick Compose above to generate your first original track.
                </p>
              </CardContent>
            </Card>
          ) : (
            <div className="grid gap-4 md:grid-cols-2">
              {songs.map((song) => (
                <Card key={song.id} className="flex flex-col">
                  <CardHeader className="pb-3">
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
                    {song.status === 'ready' && song.mix_url ? (
                      <SongPlayer
                        song={song}
                        voiceBus={voiceBus}
                        onPlayStarted={(songId) => void api.songs.recordPlay(songId)}
                        className="border-0 bg-transparent p-0"
                      />
                    ) : song.status === 'failed' ? (
                      <div className="rounded-control bg-[color-mix(in_srgb,var(--state-error)_10%,transparent)] px-3 py-2 text-xs text-state-error">
                        {song.error_hint || song.error_code || 'Song generation failed on the GPU worker.'}
                      </div>
                    ) : (
                      <div className="flex items-center gap-2 rounded-control bg-well px-3 py-2 font-mono text-[11px] text-ink-secondary">
                        <Loader2 className="h-3.5 w-3.5 animate-spin text-signal" />
                        <span>{song.job_stage || song.status}…</span>
                      </div>
                    )}

                    <div className="flex items-center justify-between font-mono text-[10px] uppercase tracking-[0.06em] text-ink-muted tabular-nums">
                      <span className="inline-flex items-center gap-1">
                        <Play className="h-3 w-3 text-signal" />
                        {song.plays} plays
                      </span>
                      {song.created_at && <span>{song.created_at.slice(0, 10)}</span>}
                    </div>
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
