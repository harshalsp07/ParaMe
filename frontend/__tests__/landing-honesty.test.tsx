/** @jest-environment jsdom */
import React from 'react';
import fs from 'fs';
import path from 'path';
import { render, screen } from '@testing-library/react';
import '@testing-library/jest-dom';

const mockNotFound = jest.fn(() => {
  throw new Error('NEXT_NOT_FOUND');
});

jest.mock('next/navigation', () => ({
  notFound: () => mockNotFound(),
}));

jest.mock('@/components/twin/TwinStage', () => ({
  TwinStage: ({
    asset,
    mode,
    alt,
  }: {
    asset: { kind: string; url: string; previewUrl?: string };
    mode: string;
    alt?: string;
  }) => (
    <div data-testid="twin-stage" data-kind={asset.kind} data-mode={mode}>
      {asset.previewUrl ? (
        // eslint-disable-next-line @next/next/no-img-element
        <img src={asset.previewUrl} alt={alt ?? ''} />
      ) : null}
    </div>
  ),
}));

jest.mock('@/components/twin/SongPlayer', () => ({
  SongPlayer: ({
    song,
    onPlayStarted,
  }: {
    song: { id: string; title: string | null };
    onPlayStarted?: (songId: string) => void;
  }) => (
    <div data-testid={`song-player-${song.id}`}>
      <span>{song.title ?? 'Untitled'}</span>
      <button type="button" onClick={() => onPlayStarted?.(song.id)}>
        Trigger Play
      </button>
    </div>
  ),
}));

const FRONTEND_ROOT = path.resolve(__dirname, '..');

const BANNED_CLAIMS = [
  'Alex Rivera',
  'Elena Rostova',
  'Marcus Chen',
  'David Kim',
  'sub-450ms',
  '15-second',
];

const BANNED_STYLE_PATTERNS: Array<{ label: string; regex: RegExp }> = [
  { label: 'blue-*', regex: /\bblue-\d{2,3}\b/i },
  { label: 'indigo-*', regex: /\bindigo-\d{2,3}\b/i },
  { label: 'violet-*', regex: /\bviolet-\d{2,3}\b/i },
  { label: 'purple-*', regex: /\bpurple-\d{2,3}\b/i },
  { label: 'cyan-*', regex: /\bcyan-\d{2,3}\b/i },
  { label: 'fuchsia-*', regex: /\bfuchsia-\d{2,3}\b/i },
  { label: 'slate-*', regex: /\bslate-\d{2,3}\b/i },
  { label: 'sky-*', regex: /\bsky-\d{2,3}\b/i },
  { label: 'amber-*', regex: /\bamber-\d{2,3}\b/i },
  { label: 'legacy plinth-card', regex: /\bplinth-card\b/ },
  { label: 'legacy ks-gold-text', regex: /\bks-gold-text\b/ },
  { label: 'legacy ks-button-*', regex: /\bks-button-/ },
  { label: 'static splat-renderer import', regex: /from\s+['"][^'"]*splat-renderer['"]/ },
  {
    label: 'static gaussian-splat-renderer-for-lam import',
    regex: /from\s+['"]gaussian-splat-renderer-for-lam['"]/,
  },
];

function readIfExists(relPath: string): string {
  const full = path.join(FRONTEND_ROOT, relPath);
  if (!fs.existsSync(full)) {
    return '';
  }
  return fs.readFileSync(full, 'utf8');
}

function makeJsonResponse(body: unknown, status = 200): Response {
  return {
    ok: status >= 200 && status < 300,
    status,
    json: async () => body,
    text: async () => JSON.stringify(body),
  } as unknown as Response;
}

describe('Task 22: landing page honesty, CALIPER restyle, and shareable song page', () => {
  const originalFetch = global.fetch;

  beforeEach(() => {
    jest.clearAllMocks();
  });

  afterEach(() => {
    global.fetch = originalFetch;
  });

  it('replaces app/page.jsx with app/page.tsx and removes fabricated claims and banned classes', () => {
    expect(fs.existsSync(path.join(FRONTEND_ROOT, 'app/page.tsx'))).toBe(true);
    expect(fs.existsSync(path.join(FRONTEND_ROOT, 'app/page.jsx'))).toBe(false);

    const filesToAudit = [
      'app/page.tsx',
      'app/about/page.tsx',
      'app/docs/page.tsx',
      'app/u/[username]/songs/[id]/page.tsx',
      'components/landing/LandingStageClient.tsx',
      'components/landing/LandingSongGallery.tsx',
      'components/twin/SongPageClient.tsx',
    ];

    for (const rel of filesToAudit) {
      const content = readIfExists(rel);
      expect(content.length).toBeGreaterThan(0);

      for (const banned of BANNED_CLAIMS) {
        expect({ file: rel, banned, found: content.includes(banned) }).toEqual({
          file: rel,
          banned,
          found: false,
        });
      }

      for (const { label, regex } of BANNED_STYLE_PATTERNS) {
        expect({ file: rel, label, found: regex.test(content) }).toEqual({
          file: rel,
          label,
          found: false,
        });
      }
    }
  });

  it('renders LIVE BENCHMARK COLLECTING when /api/metrics/public has fewer than 10 samples', async () => {
    global.fetch = jest.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes('/api/metrics/public')) {
        return makeJsonResponse({ sample_count: 4, p50_ms: null, p95_ms: null });
      }
      if (url.includes('/api/songs')) {
        return makeJsonResponse({
          songs: [
            {
              id: 'song-1',
              persona_handle: 'harshal',
              title: 'Neon Signals',
              lyrics: 'Test lyrics',
              lyric_timings: [],
              mix_url: 'https://cdn.example.com/song-1.mp3',
              vocals_url: null,
              expressions_url: null,
              cover_url: 'https://cdn.example.com/song-1.webp',
              duration_s: 42,
              provider: 'modal_acestep',
              status: 'ready',
              plays: 7,
            },
          ],
          count: 1,
        });
      }
      if (url.includes('/api/personas/harshal')) {
        return makeJsonResponse({
          id: 'p1',
          handle: 'harshal',
          display_name: 'Harshal',
          bio: 'Builder',
          system_prompt: '',
          avatar_glb_url: 'https://cdn.example.com/harshal.glb',
          voice_config: {},
          traits: {},
          is_public: true,
        });
      }
      if (url.includes('/api/avatars/harshal')) {
        return makeJsonResponse({
          active: {
            id: 'a1',
            kind: 'splat',
            url: 'https://cdn.example.com/head.zip',
            iris_url: null,
            preview_url: 'https://cdn.example.com/poster.webp',
            version: 1,
          },
          fallback_glb_url: 'https://cdn.example.com/harshal.glb',
          versions_count: 1,
        });
      }
      return makeJsonResponse({}, 404);
    }) as typeof fetch;

    const HomePage = (await import('@/app/page')).default;
    const jsx = await HomePage();
    render(jsx);

    expect(screen.getByText(/LIVE BENCHMARK COLLECTING/i)).toBeInTheDocument();
    expect(screen.getByText(/4 \/ 10/i)).toBeInTheDocument();
    const talkLinks = screen.getAllByRole('link', { name: /Talk to Harshal/i });
    expect(talkLinks.length).toBeGreaterThanOrEqual(1);
    for (const link of talkLinks) {
      expect(link).toHaveAttribute('href', '/u/harshal?action=talk');
    }
    const buildLinks = screen.getAllByRole('link', { name: /Build yours/i });
    expect(buildLinks.length).toBeGreaterThanOrEqual(1);
    for (const link of buildLinks) {
      expect(link).toHaveAttribute('href', '/dashboard/onboarding');
    }
    expect(screen.getByText(/01 FACE \/ LAM/i)).toBeInTheDocument();
    expect(screen.getByText(/02 VOICE \/ S1·PIPER/i)).toBeInTheDocument();
    expect(screen.getByText(/03 SING \/ ACE\+RVC/i)).toBeInTheDocument();
    expect(screen.getByTestId('twin-stage')).toHaveAttribute('data-mode', 'idle');
    expect(screen.getByTestId('song-player-song-1')).toBeInTheDocument();

    const html = document.body.textContent ?? '';
    for (const banned of BANNED_CLAIMS) {
      expect(html).not.toContain(banned);
    }
  });

  it('renders measured p50/p95 latencies when /api/metrics/public has 10+ samples', async () => {
    global.fetch = jest.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes('/api/metrics/public')) {
        return makeJsonResponse({ sample_count: 42, p50_ms: 812.4, p95_ms: 1490.2 });
      }
      if (url.includes('/api/songs')) {
        return makeJsonResponse({ songs: [], count: 0 });
      }
      return makeJsonResponse({}, 404);
    }) as typeof fetch;

    const HomePage = (await import('@/app/page')).default;
    const jsx = await HomePage();
    render(jsx);

    expect(screen.queryByText(/LIVE BENCHMARK COLLECTING/i)).not.toBeInTheDocument();
    expect(screen.getByText(/812\.4/)).toBeInTheDocument();
    expect(screen.getByText(/1490\.2/)).toBeInTheDocument();
    expect(
      screen.getByText((_content, element) => {
        if (!element || element.tagName !== 'DIV') {
          return false;
        }
        return (element.textContent ?? '').replace(/\s+/g, ' ').trim() === '42 samples';
      })
    ).toBeInTheDocument();
  });

  it('emits og:title and og:audio metadata on /u/[username]/songs/[id]', async () => {
    global.fetch = jest.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes('/api/songs/song-42')) {
        return makeJsonResponse({
          id: 'song-42',
          persona_handle: 'harshal',
          title: 'Copper Static',
          lyrics: '[Verse]\nSignal through the dark',
          lyric_timings: [],
          mix_url: 'https://cdn.example.com/songs/song-42/mix.mp3',
          vocals_url: 'https://cdn.example.com/songs/song-42/vocals.wav',
          expressions_url: null,
          cover_url: 'https://cdn.example.com/songs/song-42/cover.webp',
          duration_s: 58,
          provider: 'modal_acestep',
          status: 'ready',
          plays: 12,
        });
      }
      if (url.includes('/api/avatars/harshal')) {
        return makeJsonResponse({
          active: {
            id: 'a1',
            kind: 'splat',
            url: 'https://cdn.example.com/head.zip',
            iris_url: null,
            preview_url: 'https://cdn.example.com/harshal-preview.webp',
            version: 1,
          },
          fallback_glb_url: 'https://cdn.example.com/harshal.glb',
          versions_count: 1,
        });
      }
      return makeJsonResponse({}, 404);
    }) as typeof fetch;

    const songPageMod = await import('@/app/u/[username]/songs/[id]/page');
    const metadata = await songPageMod.generateMetadata({
      params: Promise.resolve({ username: 'harshal', id: 'song-42' }),
    });

    expect(metadata.openGraph).toBeDefined();
    expect(metadata.openGraph?.title).toContain('Copper Static');
    expect(metadata.openGraph?.audio).toEqual([
      {
        url: 'https://cdn.example.com/songs/song-42/mix.mp3',
        type: 'audio/mpeg',
      },
    ]);
    expect(metadata.openGraph?.images).toBeDefined();
  });

  it('calls notFound() when /u/[username]/songs/[id] gets a 404 from backend', async () => {
    global.fetch = jest.fn(async () => makeJsonResponse({ detail: 'Not found' }, 404)) as typeof fetch;

    const songPageMod = await import('@/app/u/[username]/songs/[id]/page');
    await expect(
      songPageMod.default({
        params: Promise.resolve({ username: 'harshal', id: 'missing-id' }),
      })
    ).rejects.toThrow('NEXT_NOT_FOUND');
    expect(mockNotFound).toHaveBeenCalledTimes(1);
  });

  it('rejects mismatched persona_handle, non-ready status, and invalid handle on /u/[username]/songs/[id]', async () => {
    const songPageMod = await import('@/app/u/[username]/songs/[id]/page');

    // Invalid handle in generateMetadata
    const badHandleMeta = await songPageMod.generateMetadata({
      params: Promise.resolve({ username: 'bad handle!', id: 'song-42' }),
    });
    expect(badHandleMeta.openGraph).toBeUndefined();

    // Mismatched persona_handle (song belongs to harshal, visited at /u/otheruser/...)
    global.fetch = jest.fn(async () =>
      makeJsonResponse({
        id: 'song-42',
        persona_handle: 'harshal',
        title: 'Copper Static',
        lyrics: '',
        lyric_timings: [],
        mix_url: 'https://cdn.example.com/mix.mp3',
        vocals_url: null,
        expressions_url: null,
        cover_url: null,
        duration_s: 45,
        provider: 'modal_acestep',
        status: 'ready',
        plays: 3,
      })
    ) as typeof fetch;

    const mismatchMeta = await songPageMod.generateMetadata({
      params: Promise.resolve({ username: 'otheruser', id: 'song-42' }),
    });
    expect(mismatchMeta.openGraph).toBeUndefined();

    await expect(
      songPageMod.default({
        params: Promise.resolve({ username: 'otheruser', id: 'song-42' }),
      })
    ).rejects.toThrow('NEXT_NOT_FOUND');

    // Non-ready song status (queued)
    global.fetch = jest.fn(async () =>
      makeJsonResponse({
        id: 'song-99',
        persona_handle: 'harshal',
        title: 'Pending Track',
        lyrics: '',
        lyric_timings: [],
        mix_url: null,
        vocals_url: null,
        expressions_url: null,
        cover_url: null,
        duration_s: 45,
        provider: 'modal_acestep',
        status: 'queued',
        plays: 0,
      })
    ) as typeof fetch;

    const queuedMeta = await songPageMod.generateMetadata({
      params: Promise.resolve({ username: 'harshal', id: 'song-99' }),
    });
    expect(queuedMeta.openGraph).toBeUndefined();

    await expect(
      songPageMod.default({
        params: Promise.resolve({ username: 'harshal', id: 'song-99' }),
      })
    ).rejects.toThrow('NEXT_NOT_FOUND');
    expect(mockNotFound).toHaveBeenCalledTimes(2);
  });

  it('shows visible AI digital twin disclosure on landing page and SongPageClient', async () => {
    const { SongPageClient } = await import('@/components/twin/SongPageClient');
    render(
      <SongPageClient
        handle="harshal"
        persona={{ display_name: 'Harshal', avatar_glb_url: 'https://cdn.example.com/a.glb' }}
        avatar={null}
        song={{
          id: 'song-42',
          persona_handle: 'harshal',
          title: 'Copper Static',
          lyrics: '[Verse]\nHello',
          lyric_timings: [],
          mix_url: 'https://cdn.example.com/mix.mp3',
          vocals_url: null,
          expressions_url: null,
          cover_url: null,
          duration_s: 45,
          provider: 'modal_acestep',
          status: 'ready',
          plays: 12,
        }}
      />
    );

    expect(screen.getByText('AI TWIN')).toBeInTheDocument();
    expect(screen.getByText(/AI digital twin/i)).toBeInTheDocument();
    expect(screen.getByText(/AI TWIN · STAGE IDLE/i)).toBeInTheDocument();

    const landingSrc = readIfExists('app/page.tsx');
    expect(landingSrc).toMatch(/AI digital twin/i);
  });

  it('reloads a previously switched song cleanly when sharing a VoiceBus across SongPlayers', async () => {
    const { SongPlayer: RealSongPlayer } = jest.requireActual(
      '@/components/twin/SongPlayer'
    ) as typeof import('@/components/twin/SongPlayer');
    const { fireEvent, waitFor, act } = await import('@testing-library/react');

    const listeners = new Set<(state: 'idle' | 'speaking' | 'singing') => void>();
    const emit = (state: 'idle' | 'speaking' | 'singing') => {
      for (const cb of listeners) {
        cb(state);
      }
    };

    const createdHandles: Array<{
      url: string;
      disposed: boolean;
      play: jest.Mock;
      pause: jest.Mock;
      dispose: jest.Mock;
    }> = [];

    const fakeVoiceBus = {
      onPlaybackState: (cb: (state: 'idle' | 'speaking' | 'singing') => void) => {
        listeners.add(cb);
        return () => listeners.delete(cb);
      },
      playSong: jest.fn(async (url: string) => {
        for (const h of createdHandles) {
          if (!h.disposed) {
            h.dispose();
          }
        }
        const entry = {
          url,
          disposed: false,
          play: jest.fn(async () => {}),
          pause: jest.fn(),
          seek: jest.fn(),
          getCurrentTimeMs: () => 0,
          durationMs: 30000,
          isDisposed: () => entry.disposed,
          dispose: jest.fn(() => {
            entry.disposed = true;
            emit('idle');
          }),
        };
        createdHandles.push(entry);
        emit('singing');
        return entry;
      }),
      stopSong: jest.fn(),
      interrupt: jest.fn(),
    } as unknown as import('@/lib/twin/voice-bus').VoiceBus;

    const songA = {
      id: 'song-a',
      persona_handle: 'harshal',
      title: 'Track A',
      lyrics: '',
      lyric_timings: [],
      mix_url: 'https://cdn.example.com/a.mp3',
      vocals_url: null,
      expressions_url: null,
      cover_url: null,
      duration_s: 30,
      provider: 'modal_acestep',
      status: 'ready',
      plays: 0,
    };
    const songB = { ...songA, id: 'song-b', title: 'Track B', mix_url: 'https://cdn.example.com/b.mp3' };

    render(
      <div>
        <RealSongPlayer song={songA} voiceBus={fakeVoiceBus} />
        <RealSongPlayer song={songB} voiceBus={fakeVoiceBus} />
      </div>
    );

    const getPlayButtons = () => screen.getAllByRole('button', { name: /play song|pause song/i });

    // Play Song A
    await act(async () => {
      fireEvent.click(getPlayButtons()[0]);
    });
    await waitFor(() => expect(fakeVoiceBus.playSong).toHaveBeenCalledTimes(1));

    // Switch to Song B (disposes handleA)
    await act(async () => {
      fireEvent.click(getPlayButtons()[1]);
    });
    await waitFor(() => expect(fakeVoiceBus.playSong).toHaveBeenCalledTimes(2));
    expect(createdHandles[0].disposed).toBe(true);

    // Replay Song A — must call voiceBus.playSong again, NOT disposed handleA.play()
    await act(async () => {
      fireEvent.click(getPlayButtons()[0]);
    });
    await waitFor(() => expect(fakeVoiceBus.playSong).toHaveBeenCalledTimes(3));
    expect(createdHandles[0].play).not.toHaveBeenCalled();
    expect((fakeVoiceBus.playSong as jest.Mock).mock.calls[2][0]).toBe(
      'https://cdn.example.com/a.mp3'
    );
  });

  it('instantiates VoiceBus in useEffect rather than nulling a render-created ref', () => {
    for (const rel of [
      'components/landing/LandingSongGallery.tsx',
      'components/twin/SongPageClient.tsx',
    ]) {
      const content = readIfExists(rel);
      expect(content).not.toContain('voiceBusRef.current = null');
      expect(content).toContain('setVoiceBus(bus)');
    }
  });
});
