/** @jest-environment jsdom */
import React from 'react';
import fs from 'fs';
import path from 'path';
import { TextEncoder, TextDecoder } from 'util';
import { ReadableStream } from 'stream/web';
import { render, screen, fireEvent, waitFor, act } from '@testing-library/react';
import '@testing-library/jest-dom';
import { SingPanel } from '@/components/twin/SingPanel';
import { SongPlayer } from '@/components/twin/SongPlayer';
import type { VoiceBus } from '@/lib/twin/voice-bus';

if (typeof globalThis.TextEncoder === 'undefined') {
  globalThis.TextEncoder = TextEncoder as unknown as typeof globalThis.TextEncoder;
}
if (typeof globalThis.TextDecoder === 'undefined') {
  globalThis.TextDecoder = TextDecoder as unknown as typeof globalThis.TextDecoder;
}
if (typeof globalThis.ReadableStream === 'undefined') {
  globalThis.ReadableStream = ReadableStream as unknown as typeof globalThis.ReadableStream;
}

// --- Mock livekit-client ---
type RoomHandler = (...args: unknown[]) => void;

const mockRoomHandlers = new Map<string, Set<RoomHandler>>();
const mockSetMicrophoneEnabled = jest.fn<Promise<void>, [boolean]>(() => Promise.resolve());
const mockConnect = jest.fn<Promise<void>, [string, string]>(() => Promise.resolve());
const mockDisconnect = jest.fn<Promise<void>, []>(() => Promise.resolve());
const mockRegisterTextStreamHandler = jest.fn();
const mockUnregisterTextStreamHandler = jest.fn();

interface MockRoom {
  on: jest.Mock<MockRoom, [string, RoomHandler]>;
  off: jest.Mock<MockRoom, [string, RoomHandler]>;
  connect: jest.Mock<Promise<void>, [string, string]>;
  disconnect: jest.Mock<Promise<void>, []>;
  registerTextStreamHandler: jest.Mock;
  unregisterTextStreamHandler: jest.Mock;
  localParticipant: {
    setMicrophoneEnabled: jest.Mock<Promise<void>, [boolean]>;
    isMicrophoneEnabled: boolean;
  };
  state: string;
}

const mockRoomOn: jest.Mock<MockRoom, [string, RoomHandler]> = jest.fn(
  (event: string, handler: RoomHandler): MockRoom => {
    let set = mockRoomHandlers.get(event);
    if (!set) {
      set = new Set();
      mockRoomHandlers.set(event, set);
    }
    set.add(handler);
    return mockRoomInstance;
  }
);

const mockRoomOff: jest.Mock<MockRoom, [string, RoomHandler]> = jest.fn(
  (event: string, handler: RoomHandler): MockRoom => {
    mockRoomHandlers.get(event)?.delete(handler);
    return mockRoomInstance;
  }
);

const mockRoomInstance: MockRoom = {
  on: mockRoomOn,
  off: mockRoomOff,
  connect: mockConnect,
  disconnect: mockDisconnect,
  registerTextStreamHandler: mockRegisterTextStreamHandler,
  unregisterTextStreamHandler: mockUnregisterTextStreamHandler,
  localParticipant: {
    setMicrophoneEnabled: mockSetMicrophoneEnabled,
    isMicrophoneEnabled: true,
  },
  state: 'connected',
};

function emitRoomEvent(event: string, ...args: unknown[]) {
  const handlers = mockRoomHandlers.get(event);
  if (!handlers) return;
  for (const fn of handlers) {
    fn(...args);
  }
}

jest.mock('livekit-client', () => ({
  Room: jest.fn(() => mockRoomInstance),
  RoomEvent: {
    Connected: 'connected',
    Disconnected: 'disconnected',
    Reconnecting: 'reconnecting',
    Reconnected: 'reconnected',
    TrackSubscribed: 'trackSubscribed',
    TrackUnsubscribed: 'trackUnsubscribed',
    DataReceived: 'dataReceived',
    TranscriptionReceived: 'transcriptionReceived',
  },
  Track: {
    Kind: {
      Audio: 'audio',
      Video: 'video',
      Unknown: 'unknown',
    },
  },
}));

// --- Mock TwinStage to avoid WebGL/Three/Splat in jsdom ---
jest.mock('@/components/twin/TwinStage', () => ({
  TwinStage: ({
    mode,
    mood,
    alt,
  }: {
    mode: string;
    mood?: string;
    alt?: string;
  }) => (
    <div
      data-testid="mock-twin-stage"
      data-mode={mode}
      data-mood={mood ?? ''}
      data-alt={alt ?? ''}
    />
  ),
}));

// --- Mock wasm-loader ---
const mockAnimator = {
  free: jest.fn(),
  push_arkit_override: jest.fn(),
  push_prosody: jest.fn(),
  push_visemes: jest.fn(),
  set_gaze_target: jest.fn(),
  set_mode: jest.fn(),
  set_mood: jest.fn(),
  set_reduced_motion: jest.fn(),
  tick: jest.fn(),
};

jest.mock('@/lib/twin/wasm-loader', () => ({
  loadTwinCore: jest.fn(() =>
    Promise.resolve({
      Animator: jest.fn(() => mockAnimator),
      ExpressionTimeline: jest.fn(),
      Mode: { Idle: 0, Listening: 1, Thinking: 2, Speaking: 3, Singing: 4 },
      ARKIT_COUNT: 52,
      VISEME_COUNT: 15,
      OUTPUT_COUNT: 60,
    })
  ),
}));

// --- Mock VoiceBus ---
const mockVoiceBus = {
  unlock: jest.fn(() => Promise.resolve()),
  playSentence: jest.fn(() => Promise.resolve()),
  interrupt: jest.fn(),
  attachRemoteTrack: jest.fn(),
  detachRemoteTrack: jest.fn(),
  playSong: jest.fn(() =>
    Promise.resolve({
      play: jest.fn(() => Promise.resolve()),
      pause: jest.fn(),
      seek: jest.fn(),
      getCurrentTimeMs: jest.fn(() => 0),
      durationMs: 45000,
      dispose: jest.fn(),
    })
  ),
  onFrame: jest.fn(() => () => undefined),
  onPlaybackState: jest.fn(() => () => undefined),
};

jest.mock('@/lib/twin/voice-bus', () => ({
  VoiceBus: jest.fn(() => mockVoiceBus),
}));

import { api, resetVoiceWarmDebounceForTests, type StreamEvent } from '@/lib/api';
import PublicTwinClient from '@/components/PublicTwinClient';

function makeChunkedStream(chunks: string[]): ReadableStream<Uint8Array> {
  const encoder = new TextEncoder();
  let index = 0;
  return new ReadableStream<Uint8Array>({
    pull(controller) {
      if (index < chunks.length) {
        controller.enqueue(encoder.encode(chunks[index]));
        index += 1;
      } else {
        controller.close();
      }
    },
  });
}

function makeResponse(body: unknown, status = 200, contentType = 'application/json') {
  const textBody = typeof body === 'string' ? body : JSON.stringify(body);
  return {
    ok: status >= 200 && status < 300,
    status,
    headers: new Headers({ 'content-type': contentType }),
    json: async () => (typeof body === 'string' ? JSON.parse(body) : body),
    text: async () => textBody,
    body: null,
  } as unknown as Response;
}

describe('PublicTwin experience (/u/[username])', () => {
  const originalFetch = global.fetch;

  beforeEach(() => {
    jest.clearAllMocks();
    mockRoomHandlers.clear();
    resetVoiceWarmDebounceForTests();
    window.localStorage.clear();
    window.sessionStorage.clear();

    global.fetch = jest.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes('/api/personas/')) {
        return makeResponse({
          id: 'p-1',
          handle: 'harshal',
          display_name: 'Harshal',
          bio: 'Builder and engineer.',
          system_prompt: 'Be concise.',
          avatar_glb_url: 'https://cdn.example.com/harshal.glb',
          voice_config: {},
          traits: {},
          is_public: true,
        });
      }
      if (url.includes('/api/avatars/')) {
        return makeResponse({
          active: {
            id: 'a-1',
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
      if (url.includes('/api/voice/warm')) {
        return makeResponse({ tier: 't2', warming: true });
      }
      if (url.includes('/api/songs?')) {
        return makeResponse({ songs: [], count: 0 });
      }
      return makeResponse({});
    }) as jest.Mock;
  });

  afterEach(() => {
    global.fetch = originalFetch;
  });

  it('test_chat_stream_parser_handles_split_chunks', async () => {
    const rawChunks = [
      'event: mo',
      'od\ndata: {"mood":"happy","inten',
      'sity":0.8}\n\n',
      'event: memory\ndata: {"id":"mem-1","image_url":"https://cdn.example.com/kyoto.jpg","caption":"Kyoto autumn","date":"2025-11"}\n\n',
      'event: token\ndata: {"t":"Hel"}\n\nevent: tok',
      'en\ndata: {"t":"lo!"}\n\n',
      'event: sentence\ndata: {"i":0,"text":"Hello!","audio_b64":"AAEC","media_type":"audio/mpeg","tier":"t2","phonemes":[]}\n\n',
      'event: done\ndata: {"session_id":"sess-42","provider":"gemini","timings_ms":{"llm_ttft_ms":120}}\n\n',
    ];

    global.fetch = jest.fn(async () => ({
      ok: true,
      status: 200,
      headers: new Headers({ 'content-type': 'text/event-stream' }),
      body: makeChunkedStream(rawChunks),
      text: async () => '',
    })) as unknown as jest.Mock;

    const events: StreamEvent[] = [];
    const controller = new AbortController();

    await api.chatStream(
      { persona_handle: 'harshal', message: 'Hi there', speak: true },
      (ev) => events.push(ev),
      controller.signal
    );

    expect(events).toEqual([
      { type: 'mood', mood: 'happy', intensity: 0.8 },
      {
        type: 'memory',
        id: 'mem-1',
        image_url: 'https://cdn.example.com/kyoto.jpg',
        caption: 'Kyoto autumn',
        date: '2025-11',
      },
      { type: 'token', t: 'Hel' },
      { type: 'token', t: 'lo!' },
      {
        type: 'sentence',
        i: 0,
        text: 'Hello!',
        audio_b64: 'AAEC',
        media_type: 'audio/mpeg',
        tier: 't2',
        phonemes: [],
      },
      {
        type: 'done',
        session_id: 'sess-42',
        provider: 'gemini',
        timings_ms: { llm_ttft_ms: 120 },
      },
    ]);
  });

  it('test_talk_connects_livekit_room_and_attaches_track', async () => {
    const fetchMock = global.fetch as jest.Mock;
    fetchMock.mockImplementation(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes('/api/livekit/token')) {
        return makeResponse({
          token: 'lk-jwt-token',
          room_name: 'room_harshal_abc',
          session_id: 'room_harshal_abc',
          livekit_url: 'wss://test.livekit.cloud',
          livekit_mode: 'cloud',
          avatar_glb_url: 'https://cdn.example.com/harshal.glb',
          display_name: 'Harshal',
          bio: 'Builder',
        });
      }
      if (url.includes('/api/voice/warm')) {
        return makeResponse({ tier: 't2', warming: false });
      }
      if (url.includes('/api/songs?')) {
        return makeResponse({ songs: [], count: 0 });
      }
      return makeResponse({});
    });

    render(
      <PublicTwinClient
        username="harshal"
        initialPersona={{
          id: 'p-1',
          handle: 'harshal',
          display_name: 'Harshal',
          bio: 'Builder and engineer.',
          avatar_glb_url: 'https://cdn.example.com/harshal.glb',
        }}
        initialAvatar={{
          active: {
            id: 'a-1',
            kind: 'splat',
            url: 'https://cdn.example.com/head.zip',
            iris_url: null,
            preview_url: 'https://cdn.example.com/poster.webp',
            version: 1,
          },
          fallback_glb_url: 'https://cdn.example.com/harshal.glb',
          versions_count: 1,
        }}
      />
    );

    const talkBtn = screen.getByRole('button', { name: /talk/i });
    await act(async () => {
      fireEvent.click(talkBtn);
    });

    await waitFor(() => {
      expect(mockConnect).toHaveBeenCalledWith('wss://test.livekit.cloud', 'lk-jwt-token');
    });
    expect(mockVoiceBus.unlock).toHaveBeenCalled();
    expect(mockSetMicrophoneEnabled).toHaveBeenCalledWith(true, {
      echoCancellation: true,
      noiseSuppression: false,
      autoGainControl: true,
    });

    const fakeMediaTrack = { kind: 'audio', id: 'track-1' } as unknown as MediaStreamTrack;
    act(() => {
      emitRoomEvent('trackSubscribed', { kind: 'audio', mediaStreamTrack: fakeMediaTrack });
    });

    expect(mockVoiceBus.attachRemoteTrack).toHaveBeenCalledWith(fakeMediaTrack);

    // twin.state data channel mood update flows to TwinStage
    const moodPayload = new TextEncoder().encode(
      JSON.stringify({ type: 'mood', mood: 'curious', intensity: 0.75 })
    );
    act(() => {
      emitRoomEvent('dataReceived', moodPayload, undefined, undefined, 'twin.state');
    });

    await waitFor(() => {
      expect(screen.getByTestId('mock-twin-stage')).toHaveAttribute('data-mood', 'curious');
    });
  });

  it('test_stop_button_interrupts_voicebus_and_aborts_sse', async () => {
    let capturedSignal: AbortSignal | undefined;

    const fetchMock = global.fetch as jest.Mock;
    fetchMock.mockImplementation(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.includes('/api/twin/chat/stream')) {
        capturedSignal = init?.signal as AbortSignal | undefined;
        const stream = new ReadableStream<Uint8Array>({
          start(controller) {
            const encoder = new TextEncoder();
            controller.enqueue(encoder.encode('event: token\ndata: {"t":"Working on it"}\n\n'));
            init?.signal?.addEventListener('abort', () => {
              controller.error(new DOMException('Aborted', 'AbortError'));
            });
          },
        });
        return {
          ok: true,
          status: 200,
          headers: new Headers({ 'content-type': 'text/event-stream' }),
          body: stream,
          text: async () => '',
        } as unknown as Response;
      }
      if (url.includes('/api/voice/warm')) {
        return makeResponse({ tier: 't3', warming: false });
      }
      if (url.includes('/api/songs?')) {
        return makeResponse({ songs: [], count: 0 });
      }
      return makeResponse({});
    });

    render(
      <PublicTwinClient
        username="harshal"
        initialPersona={{
          id: 'p-1',
          handle: 'harshal',
          display_name: 'Harshal',
          bio: 'Builder',
          avatar_glb_url: 'https://cdn.example.com/harshal.glb',
        }}
      />
    );

    // Open chat panel and send a message
    fireEvent.click(screen.getByRole('button', { name: /type/i }));
    const input = await screen.findByPlaceholderText(/ask harshal/i);
    fireEvent.change(input, { target: { value: 'Tell me about your work' } });
    fireEvent.submit(input.closest('form')!);

    await waitFor(() => {
      expect(capturedSignal).toBeDefined();
      expect(capturedSignal?.aborted).toBe(false);
    });

    const stopBtn = screen.getByRole('button', { name: /^stop$/i });
    await act(async () => {
      fireEvent.click(stopBtn);
      await Promise.resolve();
    });

    expect(mockVoiceBus.interrupt).toHaveBeenCalled();
    expect(capturedSignal?.aborted).toBe(true);
  });

  it('test_studio_closed_402_renders_friendly_notice', async () => {
    const fetchMock = global.fetch as jest.Mock;
    fetchMock.mockImplementation(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes('/api/songs?')) {
        return makeResponse({ songs: [], count: 0 });
      }
      if (url.includes('/api/songs')) {
        return makeResponse(
          {
            code: 'STUDIO_CLOSED',
            message: 'Monthly GPU studio budget reached — try listening to the gallery!',
          },
          402
        );
      }
      if (url.includes('/api/voice/warm')) {
        return makeResponse({ tier: 't3', warming: false });
      }
      return makeResponse({});
    });

    render(
      <PublicTwinClient
        username="harshal"
        initialPersona={{
          id: 'p-1',
          handle: 'harshal',
          display_name: 'Harshal',
          bio: 'Builder',
          avatar_glb_url: 'https://cdn.example.com/harshal.glb',
        }}
      />
    );

    fireEvent.click(screen.getByRole('button', { name: /sing/i }));
    const topicInput = await screen.findByPlaceholderText(/late-night coding/i);
    fireEvent.change(topicInput, { target: { value: 'shipping clean code' } });
    fireEvent.click(screen.getByRole('button', { name: /compose song/i }));

    await waitFor(() => {
      expect(screen.getByText(/monthly gpu studio budget reached/i)).toBeInTheDocument();
    });
  });

  it('test_ai_disclosure_always_visible', () => {
    render(
      <PublicTwinClient
        username="harshal"
        initialPersona={{
          id: 'p-1',
          handle: 'harshal',
          display_name: 'Harshal',
          bio: 'Builder',
          avatar_glb_url: 'https://cdn.example.com/harshal.glb',
        }}
      />
    );

    const badge = screen.getByText(/^AI TWIN$/i);
    expect(badge).toBeVisible();
  });

  it('keeps CALIPER files free of banned blue/violet/purple/cyan tokens and unverified latency claims', () => {
    const root = path.resolve(__dirname, '..');
    const files = [
      'components/PublicTwinClient.tsx',
      'components/twin/TwinCallOverlay.tsx',
      'components/twin/TwinWorkspaceShell.tsx',
      'components/twin/Captions.tsx',
      'components/twin/Dock.tsx',
      'components/twin/ChatPanel.tsx',
      'components/twin/SingPanel.tsx',
      'components/twin/SongPlayer.tsx',
      'components/twin/MemoryCard.tsx',
      'components/twin/MemoryDrawer.tsx',
      'lib/twin/visitor.ts',
    ];
    const banned = ['blue-', 'indigo-', 'violet-', 'purple-', 'cyan-', 'fuchsia-', 'sub-450ms'];
    const alphaVarRegex =
      /\b(?:bg|border|text|from|to|via|ring|outline|fill|stroke)-(?:void|chassis|well|raised|ink|signal|oxide|state)[a-z-]*\/[0-9]+/;
    for (const rel of files) {
      const content = fs.readFileSync(path.join(root, rel), 'utf8').toLowerCase();
      for (const token of banned) {
        expect(content).not.toContain(token);
      }
      expect(content).not.toMatch(alphaVarRegex);
    }
  });

  it('stops song playback via voiceBus.interrupt() when Stop button or Space is pressed', async () => {
    const stateListeners: Array<(s: string) => void> = [];
    mockVoiceBus.onPlaybackState.mockImplementation(((cb: (s: string) => void) => {
      stateListeners.push(cb);
      return () => undefined;
    }) as never);

    render(
      <PublicTwinClient
        username="harshal"
        initialPersona={{
          id: 'p-1',
          handle: 'harshal',
          display_name: 'Harshal',
          bio: 'Builder',
          avatar_glb_url: 'https://cdn.example.com/harshal.glb',
        }}
      />
    );

    act(() => {
      for (const cb of stateListeners) {
        cb('singing');
      }
    });

    const stopBtn = await screen.findByRole('button', { name: /^stop$/i });
    fireEvent.click(stopBtn);
    expect(mockVoiceBus.interrupt).toHaveBeenCalledTimes(1);

    fireEvent.keyDown(window, { code: 'Space', key: ' ' });
    expect(mockVoiceBus.interrupt).toHaveBeenCalledTimes(2);
  });

  it('disconnects LiveKit room when unmounted during pending connect', async () => {
    let resolveConnect!: () => void;
    mockConnect.mockImplementationOnce(
      () =>
        new Promise<void>((resolve) => {
          resolveConnect = resolve;
        })
    );

    const fetchMock = global.fetch as jest.Mock;
    fetchMock.mockImplementation(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes('/api/livekit/token')) {
        return makeResponse({
          token: 'lk-jwt-token',
          room_name: 'room_harshal_abc',
          livekit_url: 'wss://test.livekit.cloud',
          avatar_glb_url: 'https://cdn.example.com/harshal.glb',
          display_name: 'Harshal',
          bio: 'Builder',
        });
      }
      if (url.includes('/api/voice/warm')) {
        return makeResponse({ tier: 't2', warming: false });
      }
      return makeResponse({});
    });

    const { unmount } = render(
      <PublicTwinClient
        username="harshal"
        initialPersona={{
          id: 'p-1',
          handle: 'harshal',
          display_name: 'Harshal',
          bio: 'Builder',
          avatar_glb_url: 'https://cdn.example.com/harshal.glb',
        }}
      />
    );

    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: /talk/i }));
    });

    await waitFor(() => {
      expect(mockConnect).toHaveBeenCalledTimes(1);
    });

    unmount();

    await act(async () => {
      resolveConnect();
      await Promise.resolve();
    });

    expect(mockDisconnect).toHaveBeenCalled();
    expect(mockSetMicrophoneEnabled).not.toHaveBeenCalled();
  });

  it('disposes stale song handle when SongPlayer unmounts during pending playSong', async () => {
    const staleDispose = jest.fn();
    let resolvePlaySong!: (handle: {
      play: () => Promise<void>;
      pause: () => void;
      seek: (ms: number) => void;
      getCurrentTimeMs: () => number;
      durationMs: number;
      dispose: () => void;
    }) => void;

    mockVoiceBus.playSong.mockImplementationOnce(
      () =>
        new Promise((resolve) => {
          resolvePlaySong = resolve;
        }) as never
    );

    const { SongPlayer } = await import('@/components/twin/SongPlayer');
    const { unmount } = render(
      <SongPlayer
        song={{
          id: 'song-stale',
          title: 'Stale Track',
          lyrics: 'hello',
          lyric_timings: [],
          mix_url: 'https://cdn.example.com/mix.mp3',
          vocals_url: 'https://cdn.example.com/vocals.mp3',
          expressions_url: null,
          cover_url: null,
          duration_s: 30,
          status: 'ready',
          plays: 0,
        }}
        voiceBus={mockVoiceBus as never}
      />
    );

    fireEvent.click(screen.getByRole('button', { name: /play song/i }));
    await waitFor(() => {
      expect(mockVoiceBus.playSong).toHaveBeenCalledTimes(1);
    });

    unmount();

    await act(async () => {
      resolvePlaySong({
        play: () => Promise.resolve(),
        pause: () => undefined,
        seek: () => undefined,
        getCurrentTimeMs: () => 0,
        durationMs: 30000,
        dispose: staleDispose,
      });
      await Promise.resolve();
    });

    expect(staleDispose).toHaveBeenCalledTimes(1);
  });

  it('renders Twin Not Found when client fallback persona fetch returns 404', async () => {
    const fetchMock = global.fetch as jest.Mock;
    fetchMock.mockImplementation(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes('/api/personas/ghost')) {
        return makeResponse({ detail: 'Persona not found' }, 404);
      }
      if (url.includes('/api/avatars/ghost')) {
        return makeResponse({ detail: 'Persona not found' }, 404);
      }
      return makeResponse({});
    });

    render(<PublicTwinClient username="ghost" />);

    await waitFor(() => {
      expect(screen.getByText(/twin not found/i)).toBeInTheDocument();
    });
    expect(screen.queryByRole('button', { name: /^talk$/i })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /^sing$/i })).not.toBeInTheDocument();
  });

  it('falls back to api.songs.get when shared ?song=<id> is outside the newest 8', async () => {
    const fetchMock = global.fetch as jest.Mock;
    fetchMock.mockImplementation(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes('/api/songs?')) {
        return makeResponse({ songs: [], count: 0 });
      }
      if (url.includes('/api/songs/older-song-99')) {
        return makeResponse({
          id: 'older-song-99',
          title: 'Older Shared Ballad',
          lyrics: 'Lines from before',
          lyric_timings: [],
          mix_url: 'https://cdn.example.com/older.mp3',
          vocals_url: 'https://cdn.example.com/older-v.mp3',
          expressions_url: null,
          cover_url: null,
          duration_s: 42,
          status: 'ready',
          plays: 7,
        });
      }
      if (url.includes('/api/voice/warm')) {
        return makeResponse({ tier: 't3', warming: false });
      }
      return makeResponse({});
    });

    render(
      <PublicTwinClient
        username="harshal"
        initialSongId="older-song-99"
        initialPersona={{
          id: 'p-1',
          handle: 'harshal',
          display_name: 'Harshal',
          bio: 'Builder',
          avatar_glb_url: 'https://cdn.example.com/harshal.glb',
        }}
      />
    );

    await waitFor(() => {
      expect(screen.getAllByText('Older Shared Ballad').length).toBeGreaterThan(0);
    });
  });

  it('renders callError when getLivekitToken rejects before room creation', async () => {
    const tokenSpy = jest
      .spyOn(api, 'getLivekitToken')
      .mockRejectedValueOnce(new Error('Token service down'));

    render(
      <PublicTwinClient
        username="harshal"
        initialPersona={{
          id: 'p-1',
          handle: 'harshal',
          display_name: 'Harshal',
          bio: 'Builder',
          avatar_glb_url: 'https://cdn.example.com/harshal.glb',
        }}
      />
    );

    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: /talk/i }));
    });

    await waitFor(() => {
      expect(screen.getByRole('alert')).toHaveTextContent('Token service down');
    });
    expect(screen.getByRole('button', { name: /^talk$/i })).toBeEnabled();
    tokenSpy.mockRestore();
  });

  it('keeps app/u/[username]/page.tsx edge-cacheable without cookies() and calls notFound() on 404', () => {
    const pageSrc = fs.readFileSync(
      path.resolve(__dirname, '../app/u/[username]/page.tsx'),
      'utf8'
    );
    expect(pageSrc).toContain('export const revalidate = 60');
    expect(pageSrc).toContain('notFound()');
    expect(pageSrc).toContain('initialAction');
    expect(pageSrc).not.toContain("from 'next/headers'");
    expect(pageSrc).not.toContain('cookies(');
  });

  it('focuses Talk button and shows prompt when initialAction is talk', async () => {
    render(
      <PublicTwinClient
        username="harshal"
        initialPersona={{
          id: 'p-1',
          handle: 'harshal',
          display_name: 'Harshal',
          bio: 'Builder and engineer.',
          avatar_glb_url: 'https://cdn.example.com/harshal.glb',
        }}
        initialAvatar={{
          active: {
            id: 'a-1',
            kind: 'splat',
            url: 'https://cdn.example.com/head.zip',
            iris_url: null,
            preview_url: 'https://cdn.example.com/poster.webp',
            version: 1,
          },
          fallback_glb_url: 'https://cdn.example.com/harshal.glb',
          versions_count: 1,
        }}
        initialAction="talk"
      />
    );

    const talkBtn = screen.getByRole('button', { name: /^talk$/i });
    expect(screen.getByText(/Ready to talk — press Talk or T/i)).toBeInTheDocument();
    await waitFor(() => {
      expect(talkBtn).toHaveFocus();
    });

    fireEvent.click(screen.getByRole('button', { name: /dismiss talk prompt/i }));
    expect(screen.queryByText(/Ready to talk — press Talk or T/i)).not.toBeInTheDocument();
  });

  it('SingPanel uses api.jobs.track recovery and refreshes gallery when song completes', async () => {
    const newSong = {
      id: 'song-new-1',
      persona_handle: 'harshalsp',
      title: 'Recovered Song',
      lyrics: '[Verse]\nRain on the screen',
      lyric_timings: [{ line: 'Rain on the screen', start_s: 0.0, end_s: 4.0 }],
      mix_url: 'https://cdn.example.com/mix.opus',
      vocals_url: null,
      expressions_url: null,
      cover_url: null,
      duration_s: 35,
      status: 'ready',
      plays: 0,
    };

    const listSpy = jest
      .spyOn(api.songs, 'list')
      .mockResolvedValueOnce({ data: { songs: [], count: 0 }, error: null })
      .mockResolvedValueOnce({ data: { songs: [newSong], count: 1 }, error: null });
    const createSpy = jest.spyOn(api.songs, 'create').mockResolvedValue({
      status: 200,
      data: {
        song: { ...newSong, status: 'queued', mix_url: null },
        job_id: 'job-sing-99',
        cached: false,
      },
      error: null,
    });
    const getSpy = jest.spyOn(api.songs, 'get').mockResolvedValue({
      data: newSong,
      error: null,
    });
    const trackSpy = jest
      .spyOn(api.jobs, 'track')
      .mockImplementation(async (_jobId, onEvent) => {
        onEvent({ type: 'progress', job_id: 'job-sing-99', status: 'running', stage: 'composing', progress: 0.3 });
        onEvent({ type: 'done', job_id: 'job-sing-99', status: 'completed', stage: 'completed', progress: 1 });
        return null;
      });

    render(
      <SingPanel
        username="harshalsp"
        voiceBus={null}
        onClose={() => {}}
      />
    );

    fireEvent.change(screen.getByLabelText(/topic/i), { target: { value: 'Rain on the screen' } });
    fireEvent.click(screen.getByRole('button', { name: /compose song/i }));

    await waitFor(() => {
      expect(trackSpy).toHaveBeenCalledWith('job-sing-99', expect.any(Function), expect.any(AbortSignal));
      expect(screen.getAllByText('Recovered Song').length).toBeGreaterThanOrEqual(1);
    });
    expect(getSpy).toHaveBeenCalledWith('song-new-1');

    listSpy.mockRestore();
    createSpy.mockRestore();
    getSpy.mockRestore();
    trackSpy.mockRestore();
  });

  it('SongPlayer highlights line-level {line, start_s, end_s} karaoke timings', async () => {
    const fakeBus = {
      onPlaybackState: () => () => {},
      playSong: jest.fn(async () => ({
        durationMs: 10_000,
        getCurrentTimeMs: () => 2500,
        pause: () => {},
        play: async () => {},
        seek: () => {},
        dispose: () => {},
      })),
    };

    render(
      <SongPlayer
        song={{
          id: 'song-karaoke',
          persona_handle: 'harshal',
          title: 'Karaoke Sync Test',
          lyrics: '[Verse]\nLine one\nLine two',
          lyric_timings: [
            { line: 'Line one', start_s: 0.0, end_s: 2.0 },
            { line: 'Line two', start_s: 2.0, end_s: 5.0 },
          ],
          mix_url: 'https://cdn.example.com/karaoke.opus',
          vocals_url: null,
          expressions_url: null,
          cover_url: null,
          duration_s: 10,
          status: 'ready',
          plays: 1,
        }}
        voiceBus={fakeBus as unknown as VoiceBus}
      />
    );

    const slider = screen.getByRole('slider', { name: /seek song playback/i });
    fireEvent.change(slider, { target: { value: '3000' } });

    await waitFor(() => {
      const activeLine = screen.getByText('Line two');
      expect(activeLine).toHaveAttribute('data-active-lyric', 'true');
      expect(screen.getByText('Line one')).not.toHaveAttribute('data-active-lyric');
    });
  });
});
