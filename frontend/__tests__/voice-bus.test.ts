/** @jest-environment jsdom */
import {
  VoiceBus,
  SPEAKER_DELAY_SECONDS,
  type LipSyncFrame,
  type PlaybackState,
} from '@/lib/twin/voice-bus';
import {
  ARKIT_COUNT,
  ARKIT_NAMES,
  HEADAUDIO_VISEME_TO_OCULUS_INDEX,
  VISEME_COUNT,
  VISEME_NAMES,
  loadTwinCore,
  resetTwinCoreCacheForTests,
  setTwinCoreModuleLoaderForTests,
  type TwinCoreExports,
} from '@/lib/twin/wasm-loader';

type Connection = { from: FakeAudioNode; to: FakeAudioNode | FakeDestination };

class FakeAudioNode {
  connections: Array<FakeAudioNode | FakeDestination> = [];
  disconnected = false;
  label: string;

  constructor(label: string) {
    this.label = label;
  }

  connect(target: FakeAudioNode | FakeDestination): FakeAudioNode | FakeDestination {
    this.connections.push(target);
    return target;
  }

  disconnect(): void {
    this.disconnected = true;
    this.connections = [];
  }
}

class FakeDestination {
  label = 'destination';
}

class FakeDelayNode extends FakeAudioNode {
  delayTime = { value: 0 };
  maxDelayTime: number;

  constructor(maxDelayTime = 1.0) {
    super('delay');
    this.maxDelayTime = maxDelayTime;
  }
}

class FakeAnalyserNode extends FakeAudioNode {
  fftSize = 256;

  constructor() {
    super('analyser');
  }

  getFloatTimeDomainData(buf: Float32Array): void {
    buf.fill(0.25);
  }
}

class FakeAudioBufferSourceNode extends FakeAudioNode {
  buffer: { duration: number } | null = null;
  onended: (() => void) | null = null;
  started = false;
  stopped = false;
  startCalls: Array<{ when?: number; offset?: number }> = [];

  constructor() {
    super('buffer-source');
  }

  start(when?: number, offset?: number): void {
    this.started = true;
    this.startCalls.push({ when, offset });
  }

  stop(): void {
    this.stopped = true;
  }

  triggerEnded(): void {
    this.onended?.();
  }
}

class FakeMediaStreamSourceNode extends FakeAudioNode {
  stream: MediaStream;

  constructor(stream: MediaStream) {
    super('media-stream-source');
    this.stream = stream;
  }
}

class FakeAudioContext {
  state: AudioContextState = 'suspended';
  currentTime = 0;
  destination = new FakeDestination();
  audioWorklet = {
    addModule: jest.fn(async (_url: string) => undefined),
  };
  resume = jest.fn(async () => {
    this.state = 'running';
  });
  createdDelays: FakeDelayNode[] = [];
  createdSources: FakeAudioBufferSourceNode[] = [];
  createdMediaSources: FakeMediaStreamSourceNode[] = [];
  createdAnalysers: FakeAnalyserNode[] = [];
  decodeAudioData = jest.fn(async (buf: ArrayBuffer) => {
    const view = new Float32Array(buf.byteLength >= 4 ? buf : new ArrayBuffer(4));
    const duration = view[0] > 0 ? view[0] : 1.0;
    return { duration } as unknown as AudioBuffer;
  });

  createDelay(maxDelayTime = 1.0): DelayNode {
    const node = new FakeDelayNode(maxDelayTime);
    this.createdDelays.push(node);
    return node as unknown as DelayNode;
  }

  createAnalyser(): AnalyserNode {
    const node = new FakeAnalyserNode();
    this.createdAnalysers.push(node);
    return node as unknown as AnalyserNode;
  }

  createBufferSource(): AudioBufferSourceNode {
    const node = new FakeAudioBufferSourceNode();
    this.createdSources.push(node);
    return node as unknown as AudioBufferSourceNode;
  }

  createMediaStreamSource(stream: MediaStream): MediaStreamAudioSourceNode {
    const node = new FakeMediaStreamSourceNode(stream);
    this.createdMediaSources.push(node);
    return node as unknown as MediaStreamAudioSourceNode;
  }
}

class FakeHeadAudio extends FakeAudioNode {
  onvalue: ((key: string, value: number) => void) | null = null;
  onended: (() => void) | null = null;
  visemeAlphas: number[] = new Array(15).fill(0);
  visemeActive = -1;
  loadModel = jest.fn(async (_url: string) => undefined);
  start = jest.fn(() => undefined);
  stop = jest.fn(() => undefined);
  resetAll = jest.fn(() => undefined);
  update = jest.fn((_dt: number) => {
    this.onvalue?.('viseme_I', 0.6);
  });

  constructor(_ctx: AudioContext) {
    super('headaudio');
  }
}

function makeAudioBufferWithDuration(seconds: number): ArrayBuffer {
  const buf = new ArrayBuffer(4);
  new Float32Array(buf)[0] = seconds;
  return buf;
}

class FakeExpressionTimeline {
  loadedPhonemes: string | null = null;
  loadedArkit: string | null = null;
  cleared = false;

  load_phonemes_json(json: string): void {
    this.loadedPhonemes = json;
  }

  load_arkit_frames_json(json: string): void {
    JSON.parse(json);
    this.loadedArkit = json;
  }

  sample_visemes(_tMs: number, out15: Float32Array): boolean {
    if (!this.loadedPhonemes) {
      out15.fill(0);
      return false;
    }
    out15.fill(0);
    out15[10] = 0.85; // aa
    return true;
  }

  sample_arkit(_tMs: number, out52: Float32Array): boolean {
    if (!this.loadedArkit) {
      out52.fill(0);
      return false;
    }
    out52.fill(0);
    out52[24] = 0.72; // jawOpen
    return true;
  }

  clear(): void {
    this.cleared = true;
    this.loadedPhonemes = null;
    this.loadedArkit = null;
  }

  free(): void {
    this.clear();
  }
}

function mockResponse(body: ArrayBuffer | string, status = 200): Response {
  return {
    ok: status >= 200 && status < 300,
    status,
    arrayBuffer: async () =>
      typeof body === 'string' ? new TextEncoder().encode(body).buffer : body,
    text: async () =>
      typeof body === 'string' ? body : new TextDecoder().decode(body),
  } as unknown as Response;
}

function createMockHarness() {
  const ctx = new FakeAudioContext();
  let headAudio: FakeHeadAudio | null = null;
  const timelines: FakeExpressionTimeline[] = [];

  class TrackingTimeline extends FakeExpressionTimeline {
    constructor() {
      super();
      timelines.push(this);
    }
  }

  const fakeTwinCore: TwinCoreExports = {
    Animator: jest.fn() as unknown as TwinCoreExports['Animator'],
    ExpressionTimeline: TrackingTimeline as unknown as TwinCoreExports['ExpressionTimeline'],
    Mode: { Idle: 0, Listening: 1, Thinking: 2, Speaking: 3, Singing: 4 },
    ARKIT_COUNT,
    VISEME_COUNT,
    OUTPUT_COUNT: 60,
  };

  const fetchMock = jest.fn(async (input: RequestInfo | URL) => {
    const url = String(input);
    if (url.endsWith('.json')) {
      return mockResponse(
        JSON.stringify({
          fps: 30,
          names: ['jawOpen'],
          frames: [[0.0], [0.72], [0.4]],
        }),
        200
      );
    }
    if (url.includes('mix')) {
      return mockResponse(makeAudioBufferWithDuration(10.0), 200);
    }
    return mockResponse(makeAudioBufferWithDuration(10.0), 200);
  });

  const rafQueue = new Map<number, FrameRequestCallback>();
  let now = 0;
  const bus = new VoiceBus({
    createAudioContext: () => ctx as unknown as AudioContext,
    loadHeadAudio: async () =>
      class extends FakeHeadAudio {
        constructor(audioCtx: AudioContext) {
          super(audioCtx);
          headAudio = this;
        }
      } as unknown as new (audioCtx: AudioContext, options?: Record<string, unknown>) => AudioNode & {
        onvalue: ((key: string, value: number) => void) | null;
        onended: (() => void) | null;
        loadModel(url: string): Promise<void>;
        start(): void;
        stop(): void;
        resetAll(): void;
        update(dt: number): void;
      },
    loadTwinCore: async () => fakeTwinCore,
    fetchFn: fetchMock as unknown as typeof fetch,
    nowMs: () => now,
  });

  const origRaf = globalThis.requestAnimationFrame;
  const origCancelRaf = globalThis.cancelAnimationFrame;
  const origMediaStream = globalThis.MediaStream;

  const installGlobals = () => {
    let id = 1;
    globalThis.requestAnimationFrame = jest.fn((cb: FrameRequestCallback) => {
      const handle = id++;
      rafQueue.set(handle, cb);
      return handle;
    });
    globalThis.cancelAnimationFrame = jest.fn((handle: number) => {
      rafQueue.delete(handle);
    });
    globalThis.MediaStream = class {
      tracks: MediaStreamTrack[];
      constructor(tracks: MediaStreamTrack[] = []) {
        this.tracks = tracks;
      }
    } as unknown as typeof MediaStream;
  };

  const restoreGlobals = () => {
    globalThis.requestAnimationFrame = origRaf;
    globalThis.cancelAnimationFrame = origCancelRaf;
    globalThis.MediaStream = origMediaStream;
  };

  const flushRaf = (advanceMs: number) => {
    now += advanceMs;
    ctx.currentTime = now / 1000;
    const pending = Array.from(rafQueue.values());
    rafQueue.clear();
    for (const cb of pending) {
      cb(now);
    }
  };

  return {
    bus,
    ctx,
    fetchMock,
    timelines,
    getHeadAudio: () => headAudio,
    installGlobals,
    restoreGlobals,
    flushRaf,
    setNow: (ms: number) => {
      now = ms;
      ctx.currentTime = ms / 1000;
    },
  };
}

async function flushMicrotasks(ticks = 6): Promise<void> {
  for (let i = 0; i < ticks; i += 1) {
    await Promise.resolve();
  }
}

describe('VoiceBus', () => {
  let harness: ReturnType<typeof createMockHarness>;

  beforeEach(() => {
    harness = createMockHarness();
    harness.installGlobals();
    resetTwinCoreCacheForTests();
    setTwinCoreModuleLoaderForTests(null);
  });

  afterEach(() => {
    harness.restoreGlobals();
    resetTwinCoreCacheForTests();
    setTwinCoreModuleLoaderForTests(null);
  });

  it('test_delay_node_set_to_40ms', async () => {
    await harness.bus.unlock();

    expect(SPEAKER_DELAY_SECONDS).toBe(0.04);
    expect(harness.ctx.createdDelays).toHaveLength(1);
    const delayNode = harness.ctx.createdDelays[0];
    expect(delayNode.delayTime.value).toBeCloseTo(0.04, 6);
    expect(delayNode.connections).toContain(harness.ctx.destination);
  });

  it('unlock is idempotent and registers HeadAudio worklet once', async () => {
    await Promise.all([harness.bus.unlock(), harness.bus.unlock()]);
    harness.ctx.state = 'suspended';
    await harness.bus.unlock();

    expect(harness.ctx.audioWorklet.addModule).toHaveBeenCalledTimes(1);
    expect(harness.ctx.audioWorklet.addModule).toHaveBeenCalledWith(
      '/headaudio/headworklet.min.mjs'
    );
    expect(harness.ctx.createdDelays).toHaveLength(1);
    expect(harness.getHeadAudio()?.loadModel).toHaveBeenCalledTimes(1);
    expect(harness.getHeadAudio()?.loadModel).toHaveBeenCalledWith(
      '/headaudio/model-en-mixed.bin'
    );
    expect(harness.ctx.resume).toHaveBeenCalledTimes(2);
  });

  it('test_play_sentence_queues_and_interrupt_clears_queue', async () => {
    const states: PlaybackState[] = [];
    const frames: LipSyncFrame[] = [];
    const unsubState = harness.bus.onPlaybackState((s) => states.push(s));
    const unsubFrame = harness.bus.onFrame((f) => frames.push(f));

    await harness.bus.unlock();

    const p1 = harness.bus.playSentence(
      makeAudioBufferWithDuration(1.0),
      'audio/ogg; codecs=opus',
      [{ t_ms: 0, dur_ms: 500, viseme: 'aa' }]
    );
    const p2 = harness.bus.playSentence(
      makeAudioBufferWithDuration(0.8),
      'audio/ogg; codecs=opus'
    );
    const p3 = harness.bus.playSentence(
      makeAudioBufferWithDuration(0.6),
      'audio/ogg; codecs=opus'
    );

    await flushMicrotasks(12);
    expect(harness.ctx.createdSources).toHaveLength(1);
    const first = harness.ctx.createdSources[0];
    expect(first.started).toBe(true);
    expect(first.connections).toContain(harness.ctx.createdDelays[0]);
    expect(first.connections).not.toContain(harness.getHeadAudio());
    expect(states).toEqual(['speaking']);

    harness.flushRaf(16);
    expect(frames.length).toBeGreaterThan(0);
    expect(frames[0].source).toBe('phonemes');
    expect(frames[0].visemes[10]).toBeCloseTo(0.85, 5);

    harness.bus.interrupt();
    await Promise.all([p1, p2, p3]);
    await flushMicrotasks(12);

    expect(first.stopped).toBe(true);
    expect(harness.ctx.createdSources).toHaveLength(1);
    expect(states).toEqual(['speaking', 'idle']);

    // Queue is clear; next sentence plays normally with HeadAudio path.
    const p4 = harness.bus.playSentence(
      makeAudioBufferWithDuration(0.5),
      'audio/ogg; codecs=opus'
    );
    await flushMicrotasks(12);
    expect(harness.ctx.createdSources).toHaveLength(2);
    const second = harness.ctx.createdSources[1];
    expect(second.connections).toContain(harness.getHeadAudio());
    expect(second.connections).toContain(harness.ctx.createdDelays[0]);

    harness.flushRaf(16);
    expect(frames[frames.length - 1].source).toBe('headaudio');
    // viseme_I from HeadAudio maps to canonical Oculus index 12 ('ih')
    expect(frames[frames.length - 1].visemes[12]).toBeCloseTo(0.6, 5);

    second.triggerEnded();
    await p4;
    expect(states).toEqual(['speaking', 'idle', 'speaking', 'idle']);

    unsubState();
    unsubFrame();
    const prevStates = states.length;
    const prevFrames = frames.length;
    harness.bus.interrupt();
    harness.flushRaf(16);
    expect(states).toHaveLength(prevStates);
    expect(frames).toHaveLength(prevFrames);
  });

  it('test_song_prefers_expressions_json_falls_back_to_silent_vocals', async () => {
    const frames: LipSyncFrame[] = [];
    const states: PlaybackState[] = [];
    harness.bus.onFrame((f) => frames.push(f));
    harness.bus.onPlaybackState((s) => states.push(s));

    // Branch 1: expressionsUrl present -> uses ARKit JSON and never fetches vocalsUrl
    const songWithExpr = await harness.bus.playSong(
      'https://cdn.example/mix.mp3',
      'https://cdn.example/vocals.mp3',
      'https://cdn.example/expressions.json'
    );
    expect(states).toEqual(['singing']);
    expect(harness.fetchMock).toHaveBeenCalledWith('https://cdn.example/mix.mp3');
    expect(harness.fetchMock).toHaveBeenCalledWith('https://cdn.example/expressions.json');
    expect(harness.fetchMock).not.toHaveBeenCalledWith('https://cdn.example/vocals.mp3');
    expect(harness.ctx.createdSources).toHaveLength(1);
    expect(harness.ctx.createdSources[0].connections).toContain(harness.ctx.createdDelays[0]);
    expect(harness.ctx.createdSources[0].connections).not.toContain(harness.getHeadAudio());

    harness.flushRaf(250);
    const arkitFrame = frames[frames.length - 1];
    expect(arkitFrame.source).toBe('arkit');
    expect(arkitFrame.arkit).toHaveLength(ARKIT_COUNT);
    expect(arkitFrame.arkit?.[24]).toBeCloseTo(0.72, 5);
    songWithExpr.dispose();
    expect(states).toEqual(['singing', 'idle']);

    // Branch 2: expressionsUrl absent -> mix to delayNode/speakers, vocals ONLY to HeadAudio
    harness.fetchMock.mockClear();
    const songFallback = await harness.bus.playSong(
      'https://cdn.example/mix2.mp3',
      'https://cdn.example/vocals2.mp3'
    );
    expect(harness.fetchMock).toHaveBeenCalledWith('https://cdn.example/mix2.mp3');
    expect(harness.fetchMock).toHaveBeenCalledWith('https://cdn.example/vocals2.mp3');
    const mixSrc = harness.ctx.createdSources[1];
    const vocalsSrc = harness.ctx.createdSources[2];
    expect(mixSrc.connections).toContain(harness.ctx.createdDelays[0]);
    expect(mixSrc.connections).not.toContain(harness.getHeadAudio());
    expect(vocalsSrc.connections).toContain(harness.getHeadAudio());
    expect(vocalsSrc.connections).not.toContain(harness.ctx.createdDelays[0]);
    expect(vocalsSrc.connections).not.toContain(harness.ctx.destination);

    harness.flushRaf(16);
    expect(frames[frames.length - 1].source).toBe('headaudio');
    songFallback.dispose();
    expect(states[states.length - 1]).toBe('idle');

    // Branch 3: expressionsUrl fails -> gracefully falls back to silent vocals
    harness.fetchMock.mockImplementationOnce(async () => mockResponse(makeAudioBufferWithDuration(10.0), 200));
    harness.fetchMock.mockImplementationOnce(async () => mockResponse('missing', 404));
    harness.fetchMock.mockImplementationOnce(async () => mockResponse(makeAudioBufferWithDuration(10.0), 200));
    const warnSpy = jest.spyOn(console, 'warn').mockImplementation(() => undefined);
    const songExprFail = await harness.bus.playSong(
      'https://cdn.example/mix3.mp3',
      'https://cdn.example/vocals3.mp3',
      'https://cdn.example/broken-expressions.json'
    );
    warnSpy.mockRestore();
    const vocalsFallback = harness.ctx.createdSources[4];
    expect(vocalsFallback.connections).toContain(harness.getHeadAudio());
    expect(vocalsFallback.connections).not.toContain(harness.ctx.createdDelays[0]);
    songExprFail.dispose();
  });

  it('SongHandle supports play, pause, seek, getCurrentTimeMs, durationMs, and dispose', async () => {
    const song = await harness.bus.playSong(
      'https://cdn.example/mix.mp3',
      'https://cdn.example/vocals.mp3',
      'https://cdn.example/expressions.json'
    );

    expect(song.durationMs).toBe(10000);
    harness.setNow(2500);
    expect(song.getCurrentTimeMs()).toBeCloseTo(2500, 1);

    song.pause();
    harness.setNow(5000);
    expect(song.getCurrentTimeMs()).toBeCloseTo(2500, 1);

    song.seek(7200);
    expect(song.getCurrentTimeMs()).toBeCloseTo(7200, 1);

    await song.play();
    const resumedSrc = harness.ctx.createdSources[harness.ctx.createdSources.length - 1];
    expect(resumedSrc.startCalls[0].offset).toBeCloseTo(7.2, 3);
    harness.setNow(6000);
    expect(song.getCurrentTimeMs()).toBeCloseTo(8200, 1);

    song.seek(99999);
    expect(song.getCurrentTimeMs()).toBe(10000);

    expect(song.isDisposed?.()).toBe(false);
    song.dispose();
    song.dispose(); // idempotent
    expect(song.isDisposed?.()).toBe(true);
    expect(song.getCurrentTimeMs()).toBe(0);
  });

  it('attachRemoteTrack routes audio cleanly via native <audio> sink while tapping HeadAudio and AnalyserNode', async () => {
    const playSpy = jest
      .spyOn(HTMLMediaElement.prototype, 'play')
      .mockResolvedValue(undefined);
    const pauseSpy = jest
      .spyOn(HTMLMediaElement.prototype, 'pause')
      .mockImplementation(() => undefined);
    try {
      const states: PlaybackState[] = [];
      harness.bus.onPlaybackState((s) => states.push(s));
      await harness.bus.unlock();

      const fakeTrack = { id: 'remote-1', kind: 'audio' } as MediaStreamTrack;
      harness.bus.attachRemoteTrack(fakeTrack);

      expect(harness.ctx.createdMediaSources).toHaveLength(1);
      const mediaSrc = harness.ctx.createdMediaSources[0];
      expect(mediaSrc.connections).toContain(harness.getHeadAudio());
      expect(mediaSrc.connections).toContain(harness.ctx.createdAnalysers[0]);
      expect(mediaSrc.connections).not.toContain(harness.ctx.createdDelays[0]);
      const sinkEl = document.querySelector('audio[data-parame-remote-audio="1"]') as HTMLAudioElement | null;
      expect(sinkEl).not.toBeNull();
      expect(sinkEl?.muted).toBe(false);
      expect(harness.getHeadAudio()?.start).toHaveBeenCalled();
      expect(states).toEqual(['speaking']);

      harness.bus.detachRemoteTrack();
      expect(mediaSrc.disconnected).toBe(true);
      expect(harness.getHeadAudio()?.stop).toHaveBeenCalled();
      expect(document.querySelector('audio[data-parame-remote-audio="1"]')).toBeNull();
      expect(states).toEqual(['speaking', 'idle']);
    } finally {
      playSpy.mockRestore();
      pauseSpy.mockRestore();
    }
  });

  it('keeps native <audio> unmuted before and after unlock for glitch-free WebRTC NetEQ playback', async () => {
    const playSpy = jest
      .spyOn(HTMLMediaElement.prototype, 'play')
      .mockResolvedValue(undefined);
    const pauseSpy = jest
      .spyOn(HTMLMediaElement.prototype, 'pause')
      .mockImplementation(() => undefined);

    try {
      const fakeTrack = { id: 'remote-fallback', kind: 'audio' } as MediaStreamTrack;
      harness.bus.attachRemoteTrack(fakeTrack);
      const fallbackEl = document.querySelector(
        'audio[data-parame-remote-audio="1"]'
      ) as HTMLAudioElement | null;
      expect(fallbackEl).not.toBeNull();
      expect(fallbackEl?.muted).toBe(false);
      expect(fallbackEl?.autoplay).toBe(true);
      expect(playSpy).toHaveBeenCalled();

      harness.bus.detachRemoteTrack();
      expect(pauseSpy).toHaveBeenCalled();
      expect(document.querySelector('audio[data-parame-remote-audio="1"]')).toBeNull();

      await harness.bus.unlock();
      harness.bus.attachRemoteTrack(fakeTrack);
      const sinkEl = document.querySelector(
        'audio[data-parame-remote-audio="1"]'
      ) as HTMLAudioElement | null;
      expect(sinkEl).not.toBeNull();
      expect(sinkEl?.muted).toBe(false);

      harness.bus.detachRemoteTrack();
      expect(document.querySelector('audio[data-parame-remote-audio="1"]')).toBeNull();
    } finally {
      playSpy.mockRestore();
      pauseSpy.mockRestore();
    }
  });

  it('still plays sentence audio through 40ms DelayNode when HeadAudio fails to initialize', async () => {
    const warnSpy = jest.spyOn(console, 'warn').mockImplementation(() => undefined);
    const frames: LipSyncFrame[] = [];
    const degradedBus = new VoiceBus({
      createAudioContext: () => harness.ctx as unknown as AudioContext,
      loadHeadAudio: async () => {
        throw new Error('worklet unavailable');
      },
      nowMs: () => 0,
    });
    degradedBus.onFrame((f) => frames.push(f));

    await expect(degradedBus.unlock()).resolves.toBeUndefined();
    const p = degradedBus.playSentence(makeAudioBufferWithDuration(0.4), 'audio/mpeg');
    await flushMicrotasks(12);
    expect(harness.ctx.createdSources).toHaveLength(1);
    expect(harness.ctx.createdSources[0].connections).toContain(harness.ctx.createdDelays[0]);
    harness.flushRaf(16);
    expect(frames.length).toBeGreaterThan(0);
    expect(frames[0].energy).toBeGreaterThan(0);
    // Amplitude fallback drives jaw/aa viseme when HeadAudio is unavailable
    expect(frames[0].visemes[10]).toBeGreaterThan(0.15);
    harness.ctx.createdSources[0].triggerEnded();
    await p;
    warnSpy.mockRestore();
  });

  it('passes responsive low-latency options to HeadAudio and falls back to RMS when HeadAudio emits silence', async () => {
    let receivedOptions: Record<string, unknown> | undefined;
    const frames: LipSyncFrame[] = [];
    const silentBus = new VoiceBus({
      createAudioContext: () => harness.ctx as unknown as AudioContext,
      loadHeadAudio: async () =>
        class extends FakeHeadAudio {
          constructor(audioCtx: AudioContext, options?: Record<string, unknown>) {
            super(audioCtx);
            receivedOptions = options;
            this.update = jest.fn((_dt: number) => undefined); // emits no visemes
          }
        } as unknown as new (audioCtx: AudioContext, options?: Record<string, unknown>) => AudioNode & {
          onvalue: ((key: string, value: number) => void) | null;
          onended: (() => void) | null;
          loadModel(url: string): Promise<void>;
          start(): void;
          stop(): void;
          resetAll(): void;
          update(dt: number): void;
        },
      nowMs: () => 0,
    });
    silentBus.onFrame((f) => frames.push(f));
    await silentBus.unlock();

    expect(receivedOptions?.visemeMinMs).toBeLessThanOrEqual(60);
    expect(receivedOptions?.visemeRampMs).toBeLessThanOrEqual(50);
    expect((receivedOptions?.parameterData as { vadGateActiveDb?: number })?.vadGateActiveDb).toBeLessThanOrEqual(-45);

    const p = silentBus.playSentence(makeAudioBufferWithDuration(0.4), 'audio/mpeg');
    await flushMicrotasks(12);
    // Advance past the 120 ms grace window while HeadAudio remains silent on active energy
    for (let i = 0; i < 9; i += 1) {
      harness.flushRaf(16);
    }
    const last = frames[frames.length - 1];
    expect(last.energy).toBeGreaterThan(0);
    expect(last.visemes[10]).toBeGreaterThan(0.15);
    harness.ctx.createdSources[0].triggerEnded();
    await p;
  });

  it('transitions song to idle on natural completion and allows replay', async () => {
    const states: PlaybackState[] = [];
    const frames: LipSyncFrame[] = [];
    harness.bus.onPlaybackState((s) => states.push(s));
    harness.bus.onFrame((f) => frames.push(f));

    const song = await harness.bus.playSong(
      'https://cdn.example/mix.mp3',
      'https://cdn.example/vocals.mp3'
    );
    const firstMix = harness.ctx.createdSources[0];
    const firstVocals = harness.ctx.createdSources[1];
    expect(states).toEqual(['singing']);

    firstMix.triggerEnded();
    expect(firstMix.disconnected).toBe(true);
    expect(firstVocals.disconnected).toBe(true);
    expect(harness.getHeadAudio()?.stop).toHaveBeenCalledTimes(1);
    expect(states).toEqual(['singing', 'idle']);
    expect(song.getCurrentTimeMs()).toBe(0);

    const frameCountAfterEnd = frames.length;
    harness.flushRaf(16);
    expect(frames).toHaveLength(frameCountAfterEnd);

    await song.play();
    expect(states).toEqual(['singing', 'idle', 'singing']);
    const replayedMix = harness.ctx.createdSources[2];
    expect(replayedMix.startCalls[0].offset).toBe(0);
    song.dispose();
  });

  it('concurrent playSong cancels superseded song without leaking timeline or audio nodes', async () => {
    let resolveFirstFetch!: (res: Response) => void;
    harness.fetchMock.mockImplementationOnce(
      () => new Promise<Response>((resolve) => { resolveFirstFetch = resolve; })
    );

    const songAPromise = harness.bus.playSong(
      'https://cdn.example/mixA.mp3',
      'https://cdn.example/vocalsA.mp3',
      'https://cdn.example/exprA.json'
    );
    await flushMicrotasks(6);

    const songB = await harness.bus.playSong(
      'https://cdn.example/mixB.mp3',
      'https://cdn.example/vocalsB.mp3',
      'https://cdn.example/exprB.json'
    );

    resolveFirstFetch(mockResponse(makeAudioBufferWithDuration(10.0), 200));
    await expect(songAPromise).rejects.toMatchObject({ name: 'AbortError' });

    // Only song B's mix source was created and only song B's timeline exists.
    expect(harness.ctx.createdSources).toHaveLength(1);
    expect(harness.timelines).toHaveLength(1);
    expect(harness.timelines[0].cleared).toBe(false);

    songB.dispose();
    expect(harness.timelines[0].cleared).toBe(true);
  });

  it('interrupt during pending unlock cancels sentence before it enters queue', async () => {
    let resolveResume!: () => void;
    harness.ctx.resume.mockImplementationOnce(
      () =>
        new Promise<void>((resolve) => {
          resolveResume = () => {
            harness.ctx.state = 'running';
            resolve();
          };
        })
    );

    const sentencePromise = harness.bus.playSentence(
      makeAudioBufferWithDuration(1.0),
      'audio/ogg; codecs=opus'
    );
    await flushMicrotasks(4);

    harness.bus.interrupt();
    resolveResume();
    await sentencePromise;
    await flushMicrotasks(12);

    expect(harness.ctx.createdSources).toHaveLength(0);
    expect(harness.ctx.decodeAudioData).not.toHaveBeenCalled();
  });

  it('interrupt pauses active song playback and transitions state to idle', async () => {
    const states: PlaybackState[] = [];
    const unsub = harness.bus.onPlaybackState((s) => states.push(s));

    const song = await harness.bus.playSong(
      'https://cdn.example/mix.mp3',
      'https://cdn.example/vocals.mp3',
      'https://cdn.example/expressions.json'
    );
    expect(states[states.length - 1]).toBe('singing');

    harness.bus.interrupt();
    expect(states[states.length - 1]).toBe('idle');

    song.dispose();
    unsub();
  });

  it('SongHandle.play does not start orphaned audio if paused or disposed during resume', async () => {
    const song = await harness.bus.playSong(
      'https://cdn.example/mix.mp3',
      'https://cdn.example/vocals.mp3',
      'https://cdn.example/expressions.json'
    );
    song.pause();
    expect(harness.ctx.createdSources).toHaveLength(1);

    let resolveResume!: () => void;
    harness.ctx.state = 'suspended';
    harness.ctx.resume.mockImplementationOnce(
      () =>
        new Promise<void>((resolve) => {
          resolveResume = () => {
            harness.ctx.state = 'running';
            resolve();
          };
        })
    );

    const playPromise = song.play();
    await flushMicrotasks(4);
    song.pause();
    resolveResume();
    await playPromise;
    expect(harness.ctx.createdSources).toHaveLength(1);

    // Same guard when disposed during resume
    harness.ctx.state = 'suspended';
    harness.ctx.resume.mockImplementationOnce(
      () =>
        new Promise<void>((resolve) => {
          resolveResume = () => {
            harness.ctx.state = 'running';
            resolve();
          };
        })
    );
    const playPromise2 = song.play();
    await flushMicrotasks(4);
    song.dispose();
    resolveResume();
    await playPromise2;
    expect(harness.ctx.createdSources).toHaveLength(1);
  });

  it('refcounts shared HeadAudio across remote track and sentence and preserves singing state', async () => {
    const playSpy = jest
      .spyOn(HTMLMediaElement.prototype, 'play')
      .mockResolvedValue(undefined);
    const pauseSpy = jest
      .spyOn(HTMLMediaElement.prototype, 'pause')
      .mockImplementation(() => undefined);
    try {
      const states: PlaybackState[] = [];
      harness.bus.onPlaybackState((s) => states.push(s));
      await harness.bus.unlock();

      const fakeTrack = { id: 'remote-shared', kind: 'audio' } as MediaStreamTrack;
      harness.bus.attachRemoteTrack(fakeTrack);
      expect(harness.getHeadAudio()?.start).toHaveBeenCalledTimes(1);
      expect(harness.getHeadAudio()?.stop).toHaveBeenCalledTimes(0);

      const sentencePromise = harness.bus.playSentence(
        makeAudioBufferWithDuration(0.5),
        'audio/ogg; codecs=opus'
      );
      await flushMicrotasks(12);
      const sentenceSrc = harness.ctx.createdSources[0];
      expect(harness.getHeadAudio()?.start).toHaveBeenCalledTimes(1);

      // Sentence finishing must not stop HeadAudio while remote track is active.
      sentenceSrc.triggerEnded();
      await sentencePromise;
      expect(harness.getHeadAudio()?.stop).toHaveBeenCalledTimes(0);
      expect(states).toEqual(['speaking']);

      // Once remote track detaches, HeadAudio stops.
      harness.bus.detachRemoteTrack();
      expect(harness.getHeadAudio()?.stop).toHaveBeenCalledTimes(1);
      expect(states).toEqual(['speaking', 'idle']);

      // A concurrent sentence must not downgrade active singing state to speaking.
      const song = await harness.bus.playSong(
        'https://cdn.example/mix.mp3',
        'https://cdn.example/vocals.mp3',
        'https://cdn.example/expressions.json'
      );
      expect(states[states.length - 1]).toBe('singing');
      const bgSentence = harness.bus.playSentence(
        makeAudioBufferWithDuration(0.3),
        'audio/ogg; codecs=opus',
        [{ t_ms: 0, dur_ms: 300, viseme: 'aa' }]
      );
      await flushMicrotasks(12);
      expect(states[states.length - 1]).toBe('singing');
      harness.ctx.createdSources[harness.ctx.createdSources.length - 1].triggerEnded();
      await bgSentence;
      expect(states[states.length - 1]).toBe('singing');
      song.dispose();
      expect(states[states.length - 1]).toBe('idle');
    } finally {
      playSpy.mockRestore();
      pauseSpy.mockRestore();
    }
  });

  it('resets stale HeadAudio visemeAlphas, visemeActive, and ring buffers across utterances and ignores inactive callbacks', async () => {
    const frames: LipSyncFrame[] = [];
    harness.bus.onFrame((f) => frames.push(f));
    await harness.bus.unlock();

    const headAudio = harness.getHeadAudio()!;
    const p1 = harness.bus.playSentence(
      makeAudioBufferWithDuration(0.5),
      'audio/ogg; codecs=opus'
    );
    await flushMicrotasks(12);
    expect(headAudio.resetAll).toHaveBeenCalledTimes(1);

    // Simulate dirty internal state left by previous utterance.
    headAudio.visemeAlphas[12] = 0.9;
    headAudio.visemeActive = 12;

    harness.ctx.createdSources[0].triggerEnded();
    await p1;

    expect(headAudio.visemeAlphas.every((v) => v === 0)).toBe(true);
    expect(headAudio.visemeActive).toBe(-1);

    // Callback emitted while inactive must not populate visemes.
    headAudio.onvalue?.('viseme_aa', 0.95);

    const p2 = harness.bus.playSentence(
      makeAudioBufferWithDuration(0.5),
      'audio/ogg; codecs=opus'
    );
    await flushMicrotasks(12);
    expect(headAudio.resetAll).toHaveBeenCalledTimes(2);

    // Override update to inspect visemes without injecting new values.
    headAudio.update.mockImplementationOnce(() => undefined);
    harness.flushRaf(16);
    const frame = frames[frames.length - 1];
    expect(frame.visemes[10]).toBe(0);
    expect(frame.visemes[12]).toBe(0);

    harness.ctx.createdSources[1].triggerEnded();
    await p2;
  });
});

describe('wasm-loader', () => {
  afterEach(() => {
    resetTwinCoreCacheForTests();
    setTwinCoreModuleLoaderForTests(null);
  });

  it('caches singleton promise and retries after failure', async () => {
    const init = jest.fn(async () => undefined);
    const rawMod = {
      default: init,
      Animator: class {},
      ExpressionTimeline: class {},
      Mode: { Idle: 0, Listening: 1, Thinking: 2, Speaking: 3, Singing: 4 },
    };

    let attempts = 0;
    const loader = jest.fn(async () => {
      attempts += 1;
      if (attempts === 1) {
        throw new Error('network boom');
      }
      return rawMod;
    });
    setTwinCoreModuleLoaderForTests(loader as never);

    await expect(loadTwinCore()).rejects.toThrow('network boom');

    const [a, b] = await Promise.all([loadTwinCore(), loadTwinCore()]);
    expect(a).toBe(b);
    expect(loader).toHaveBeenCalledTimes(2);
    expect(init).toHaveBeenCalledTimes(1);
    expect(init).toHaveBeenCalledWith({ module_or_path: '/wasm/twin_core_bg.wasm' });
    expect(a.ARKIT_COUNT).toBe(52);
    expect(a.VISEME_COUNT).toBe(15);
    expect(a.OUTPUT_COUNT).toBe(60);
    expect(ARKIT_NAMES).toHaveLength(52);
    expect(VISEME_NAMES).toHaveLength(15);
  });

  it('maps all 15 HeadAudio viseme names to canonical Oculus indices', () => {
    expect(Object.keys(HEADAUDIO_VISEME_TO_OCULUS_INDEX)).toHaveLength(15);
    expect(HEADAUDIO_VISEME_TO_OCULUS_INDEX.viseme_sil).toBe(VISEME_NAMES.indexOf('sil'));
    expect(HEADAUDIO_VISEME_TO_OCULUS_INDEX.viseme_I).toBe(VISEME_NAMES.indexOf('ih'));
    expect(HEADAUDIO_VISEME_TO_OCULUS_INDEX.viseme_O).toBe(VISEME_NAMES.indexOf('oh'));
    expect(HEADAUDIO_VISEME_TO_OCULUS_INDEX.viseme_U).toBe(VISEME_NAMES.indexOf('ou'));
    expect(HEADAUDIO_VISEME_TO_OCULUS_INDEX.viseme_aa).toBe(VISEME_NAMES.indexOf('aa'));
  });

  it('skips HeadAudio worklet when enableWorkletLipSync is false', async () => {
    const loadHeadAudio = jest.fn();
    const fakeCtx = {
      state: 'running',
      currentTime: 0,
      resume: jest.fn(async () => undefined),
      createDelay: jest.fn(() => ({
        delayTime: { value: 0 },
        connect: jest.fn(),
        disconnect: jest.fn(),
      })),
      createAnalyser: jest.fn(() => ({
        fftSize: 256,
        connect: jest.fn(),
        disconnect: jest.fn(),
        getFloatTimeDomainData: jest.fn(),
      })),
      audioWorklet: { addModule: jest.fn(async () => undefined) },
      destination: {},
    };
    const bus = new VoiceBus({
      createAudioContext: () => fakeCtx as unknown as AudioContext,
      loadHeadAudio,
      enableWorkletLipSync: false,
    });
    await bus.unlock();
    expect(fakeCtx.audioWorklet.addModule).not.toHaveBeenCalled();
    expect(loadHeadAudio).not.toHaveBeenCalled();
  });
});
