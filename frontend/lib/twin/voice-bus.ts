/**
 * Unified audio-to-face playback bus routing every twin sound through a single
 * 40 ms speaker DelayNode (so visual lips lead heard sound), `@met4citizen/headaudio`
 * AudioWorklet viseme detection, and `twin-core::ExpressionTimeline` timelines.
 */

import {
  ARKIT_COUNT,
  HEADAUDIO_VISEME_TO_OCULUS_INDEX,
  VISEME_COUNT,
  loadTwinCore as defaultLoadTwinCore,
  type TwinCoreExports,
  type TwinExpressionTimeline,
} from './wasm-loader';

export const SPEAKER_DELAY_SECONDS = 0.04;
export const HEADAUDIO_JS_URL = '/headaudio/headaudio.min.mjs';
export const HEADWORKLET_URL = '/headaudio/headworklet.min.mjs';
export const HEADAUDIO_MODEL_URL = '/headaudio/model-en-mixed.bin';

export type PlaybackState = 'idle' | 'speaking' | 'singing';
export type LipSyncSource = 'phonemes' | 'headaudio' | 'arkit';

export interface PhonemeEvent {
  t_ms: number;
  dur_ms: number;
  viseme: string;
}

export interface LipSyncFrame {
  tMs: number;
  source: LipSyncSource;
  visemes: Float32Array;
  arkit: Float32Array | null;
  energy: number;
}

export interface SongHandle {
  play(): Promise<void>;
  pause(): void;
  seek(timeMs: number): void;
  getCurrentTimeMs(): number;
  readonly durationMs: number;
  isDisposed?: () => boolean;
  dispose(): void;
}

export interface HeadAudioNodeLike extends AudioNode {
  onvalue: ((key: string, value: number) => void) | null;
  onended: (() => void) | null;
  loadModel(url: string): Promise<void>;
  start(): void;
  stop(): void;
  resetAll(): void;
  update(dt: number): void;
}

export type HeadAudioConstructor = new (
  audioCtx: AudioContext,
  options?: Record<string, unknown>
) => HeadAudioNodeLike;

export interface VoiceBusOptions {
  createAudioContext?: () => AudioContext;
  loadHeadAudio?: () => Promise<HeadAudioConstructor>;
  loadTwinCore?: () => Promise<TwinCoreExports>;
  fetchFn?: typeof fetch;
  nowMs?: () => number;
  workletUrl?: string;
  modelUrl?: string;
  speakerDelaySeconds?: number;
  enableWorkletLipSync?: boolean;
  onRemoteAudioBlocked?: (err: unknown) => void;
}

interface QueuedSentence {
  audio: ArrayBuffer;
  mimeType: string;
  phonemes?: PhonemeEvent[];
  resolve: () => void;
}

interface ActiveSongController {
  readonly handle: SongHandle;
  getCurrentTimeMs(): number;
  isPlaying(): boolean;
  dispose(): void;
}

function createAbortError(message: string): Error {
  const err = new Error(message);
  err.name = 'AbortError';
  return err;
}

function clampUnit(value: number): number {
  if (!Number.isFinite(value) || value <= 0) {
    return 0;
  }
  return value >= 1 ? 1 : value;
}

async function defaultLoadHeadAudio(): Promise<HeadAudioConstructor> {
  if (typeof window === 'undefined') {
    throw new Error('@met4citizen/headaudio can only be loaded in a browser environment.');
  }
  const dynamicImport = new Function('url', 'return import(url)') as (
    url: string,
  ) => Promise<{ HeadAudio: HeadAudioConstructor }>;
  const mod = await dynamicImport(HEADAUDIO_JS_URL);
  return mod.HeadAudio;
}

function defaultCreateAudioContext(): AudioContext {
  const Ctor =
    window.AudioContext ||
    (window as unknown as { webkitAudioContext: typeof AudioContext }).webkitAudioContext;
  return new Ctor();
}

export class VoiceBus {
  private readonly createAudioContext: () => AudioContext;
  private readonly loadHeadAudio: () => Promise<HeadAudioConstructor>;
  private readonly loadTwinCoreFn: () => Promise<TwinCoreExports>;
  private readonly fetchFn: typeof fetch;
  private readonly nowMs: () => number;
  private readonly workletUrl: string;
  private readonly modelUrl: string;
  private readonly speakerDelaySeconds: number;
  private readonly enableWorkletLipSync: boolean;
  private readonly onRemoteAudioBlocked?: (err: unknown) => void;

  private audioCtx: AudioContext | null = null;
  private delayNode: DelayNode | null = null;
  private analyser: AnalyserNode | null = null;
  private recordDest: MediaStreamAudioDestinationNode | null = null;
  private analyserBuf: Float32Array<ArrayBuffer> = new Float32Array(256);
  private headAudio: HeadAudioNodeLike | null = null;
  private initPromise: Promise<void> | null = null;

  private readonly headAudioVisemes = new Float32Array(VISEME_COUNT);
  private readonly headAudioConsumers = new Set<'sentence' | 'remote' | 'song'>();
  private headAudioSilentMs = 0;
  private readonly visemeScratch = new Float32Array(VISEME_COUNT);
  private readonly zeroVisemes = new Float32Array(VISEME_COUNT);
  private readonly arkitScratch = new Float32Array(ARKIT_COUNT);

  private readonly frameListeners = new Set<(frame: LipSyncFrame) => void>();
  private readonly stateListeners = new Set<(state: PlaybackState) => void>();
  private state: PlaybackState = 'idle';

  private rafId: number | null = null;
  private lastRafMs = 0;
  private activeSource: LipSyncSource | null = null;

  // Sentence queue state
  private sentenceQueue: QueuedSentence[] = [];
  private sentenceLoopRunning = false;
  private activeSentence: QueuedSentence | null = null;
  private activeSentenceSource: AudioBufferSourceNode | null = null;
  private activeSentenceGain: GainNode | null = null;
  private activeSentenceTimeline: TwinExpressionTimeline | null = null;
  private activeSentenceStartMs = 0;
  private activeSentenceUsesHeadAudio = false;
  private nextSentenceStartTime = 0;
  private interruptEpoch = 0;
  private activeGenerationEpoch = 0;

  // Remote WebRTC track state
  private remoteSource: MediaStreamAudioSourceNode | null = null;
  private remoteAudioEl: HTMLAudioElement | null = null;
  private remoteAudioStateHandler: (() => void) | null = null;
  private remoteUsesHeadAudio = false;

  // Song playback state
  private activeSong: ActiveSongController | null = null;
  private activeSongTimeline: TwinExpressionTimeline | null = null;
  private songEpoch = 0;

  constructor(options: VoiceBusOptions = {}) {
    this.createAudioContext = options.createAudioContext ?? defaultCreateAudioContext;
    this.loadHeadAudio = options.loadHeadAudio ?? defaultLoadHeadAudio;
    this.loadTwinCoreFn = options.loadTwinCore ?? defaultLoadTwinCore;
    this.fetchFn = options.fetchFn ?? ((input, init) => fetch(input, init));
    this.nowMs = options.nowMs ?? (() => performance.now());
    this.workletUrl = options.workletUrl ?? HEADWORKLET_URL;
    this.modelUrl = options.modelUrl ?? HEADAUDIO_MODEL_URL;
    this.speakerDelaySeconds = options.speakerDelaySeconds ?? SPEAKER_DELAY_SECONDS;
    this.enableWorkletLipSync = options.enableWorkletLipSync ?? true;
    this.onRemoteAudioBlocked = options.onRemoteAudioBlocked;
  }

  /**
   * Resumes `AudioContext` on user gesture and registers the `HeadAudio`
   * AudioWorklet + model exactly once.
   */
  async unlock(): Promise<void> {
    if (!this.audioCtx) {
      this.audioCtx = this.createAudioContext();
    }
    const ctx = this.audioCtx;

    if (ctx.state !== 'running') {
      await ctx.resume();
    }

    if (!this.initPromise) {
      const pending = (async () => {
        if (!this.delayNode) {
          const delayNode = ctx.createDelay(1.0);
          delayNode.delayTime.value = this.speakerDelaySeconds;
          delayNode.connect(ctx.destination);
          this.delayNode = delayNode;

          const analyser = ctx.createAnalyser();
          analyser.fftSize = 256;
          this.analyser = analyser;
          this.analyserBuf = new Float32Array(analyser.fftSize);
          delayNode.connect(analyser);

          if (typeof ctx.createMediaStreamDestination === 'function') {
            try {
              const dest = ctx.createMediaStreamDestination();
              delayNode.connect(dest);
              this.recordDest = dest;
            } catch {
              this.recordDest = null;
            }
          }
        }

        if (this.enableWorkletLipSync) {
          try {
            await ctx.audioWorklet.addModule(this.workletUrl);
            const HeadAudioCtor = await this.loadHeadAudio();
            const headAudio = new HeadAudioCtor(ctx, {
              visemeMinMs: 55,
              visemeRampMs: 45,
              visemeMaxs: [
                0.8, 0.72, 0.68, 0.78, 0.72, 0.8, 0.65, 0.65,
                0.68, 0.78, 0.68, 0.68, 0.68, 0.68, 0.65,
              ],
              parameterData: {
                vadGateActiveDb: -48,
                vadGateInactiveDb: -56,
              },
            });
            headAudio.onvalue = (key: string, value: number) => {
              if (this.headAudioConsumers.size === 0) {
                return;
              }
              const idx = HEADAUDIO_VISEME_TO_OCULUS_INDEX[key];
              if (idx !== undefined) {
                this.headAudioVisemes[idx] = clampUnit(value);
              }
            };
            await headAudio.loadModel(this.modelUrl);
            this.headAudio = headAudio;
          } catch (err) {
            console.warn(
              'VoiceBus: HeadAudio unavailable; continuing with Web Audio playback',
              err
            );
            this.headAudio = null;
          }
        } else {
          this.headAudio = null;
        }
      })();

      this.initPromise = pending;
      pending.catch(() => {
        if (this.initPromise === pending) {
          this.initPromise = null;
        }
      });
    }

    await this.initPromise;
  }

  /**
   * Enqueues a TTS sentence for sequential gapless playback.
   * When `phonemes` are provided, `ExpressionTimeline` drives visemes directly
   * and audio routes solely through the 40 ms speaker DelayNode.
   * Otherwise, audio feeds both `HeadAudio` and the 40 ms DelayNode.
   */
  getActiveEpoch(): number {
    return this.activeGenerationEpoch;
  }

  /**
   * Returns a live audio MediaStream mixing active WebRTC call audio or Web Audio
   * TTS/song playback so ClipRecorder can export video clips with real sound.
   */
  getActiveAudioStream(): MediaStream | null {
    const remoteSrc = this.remoteAudioEl?.srcObject;
    if (
      remoteSrc &&
      typeof MediaStream !== 'undefined' &&
      remoteSrc instanceof MediaStream &&
      remoteSrc.getAudioTracks().length > 0
    ) {
      return remoteSrc;
    }
    return this.recordDest?.stream ?? null;
  }

  handleEpochFlush(epoch: number): void {
    if (!Number.isFinite(epoch)) {
      return;
    }
    const next = Math.max(this.activeGenerationEpoch, Math.floor(epoch));
    this.activeGenerationEpoch = next;
    this.interrupt();
  }

  async playSentence(
    audio: ArrayBuffer,
    mimeType: string,
    phonemes?: PhonemeEvent[],
    generationEpoch?: number
  ): Promise<void> {
    if (
      typeof generationEpoch === 'number' &&
      generationEpoch < this.activeGenerationEpoch
    ) {
      return;
    }
    const epoch = this.interruptEpoch;
    await this.unlock();
    if (
      epoch !== this.interruptEpoch ||
      (typeof generationEpoch === 'number' &&
        generationEpoch < this.activeGenerationEpoch)
    ) {
      return;
    }

    return new Promise<void>((resolve) => {
      this.sentenceQueue.push({ audio, mimeType, phonemes, resolve });
      if (!this.sentenceLoopRunning) {
        void this.pumpSentenceQueue();
      }
    });
  }

  /**
   * Aborts active and queued sentence playback and pauses any active song immediately.
   */
  interrupt(): void {
    this.interruptEpoch += 1;

    const pending = this.sentenceQueue.splice(0, this.sentenceQueue.length);
    const current = this.activeSentence;
    this.activeSentence = null;

    if (this.activeSentenceSource) {
      try {
        this.activeSentenceSource.onended = null;
        this.activeSentenceSource.stop();
      } catch {
        // Source may have already stopped.
      }
      this.activeSentenceSource.disconnect();
      this.activeSentenceSource = null;
    }

    if (this.activeSentenceGain) {
      try {
        this.activeSentenceGain.disconnect();
      } catch {
        // GainNode may already be disconnected.
      }
      this.activeSentenceGain = null;
    }

    this.nextSentenceStartTime = 0;

    if (this.activeSentenceUsesHeadAudio) {
      this.releaseHeadAudio('sentence');
      this.activeSentenceUsesHeadAudio = false;
    }

    this.releaseSentenceTimeline();

    if (current) {
      current.resolve();
    }
    for (const item of pending) {
      item.resolve();
    }

    this.stopSong();
    this.refreshPlaybackState();
  }

  /**
   * Stops/pauses the active song and cancels any in-flight `playSong()` load.
   */
  stopSong(): void {
    this.songEpoch += 1;
    if (this.activeSong) {
      this.activeSong.handle.pause();
    }
    this.refreshPlaybackState();
  }

  /**
   * Routes a LiveKit WebRTC remote audio track cleanly through a native `<audio>`
   * element so Chromium uses hardware NetEQ jitter buffering and PLC (zero Web Audio
   * `DelayNode` / `AudioWorklet` crackle, and fixes crbug.com/933677).
   * A non-destination `MediaStreamAudioSourceNode` tap feeds `AnalyserNode` and
   * `HeadAudio` in parallel for live VU energy and lip-sync visemes.
   */
  attachRemoteTrack(track: MediaStreamTrack): void {
    this.detachRemoteTrack();

    const stream = new MediaStream([track]);
    let audioEl: HTMLAudioElement | null = null;

    if (typeof document !== 'undefined') {
      audioEl = document.createElement('audio');
      audioEl.autoplay = true;
      audioEl.setAttribute('playsinline', '');
      (audioEl as HTMLAudioElement & { playsInline?: boolean }).playsInline = true;
      audioEl.style.display = 'none';
      audioEl.dataset.parameRemoteAudio = '1';
      audioEl.srcObject = stream;
      // Primary speaker path uses native WebRTC NetEQ playback for glitch-free audio.
      audioEl.muted = false;
      document.body.appendChild(audioEl);
      this.remoteAudioEl = audioEl;
    }

    if (this.audioCtx) {
      const ctx = this.audioCtx;
      if (ctx.state !== 'running') {
        void ctx.resume?.().catch(() => undefined);
      }

      const mediaSource = ctx.createMediaStreamSource(stream);
      if (this.analyser) {
        mediaSource.connect(this.analyser);
      }
      if (this.headAudio) {
        mediaSource.connect(this.headAudio);
        this.acquireHeadAudio('remote');
        this.remoteUsesHeadAudio = true;
      } else {
        this.remoteUsesHeadAudio = false;
      }
      // If headless/non-DOM environment has no <audio> element, fall back to delayNode.
      if (!audioEl && this.delayNode) {
        mediaSource.connect(this.delayNode);
      }
      this.remoteSource = mediaSource;
    } else if (!audioEl) {
      console.warn('VoiceBus.attachRemoteTrack called before unlock()');
      return;
    }

    if (audioEl && typeof audioEl.play === 'function') {
      const playRes = audioEl.play();
      if (playRes && typeof playRes.catch === 'function') {
        playRes.catch((err) => {
          this.onRemoteAudioBlocked?.(err);
        });
      }
    }

    this.refreshPlaybackState();
  }

  /**
   * Disconnects the currently attached WebRTC remote audio track and removes its sink element.
   */
  detachRemoteTrack(): void {
    if (this.remoteAudioStateHandler && this.audioCtx) {
      if (typeof this.audioCtx.removeEventListener === 'function') {
        this.audioCtx.removeEventListener('statechange', this.remoteAudioStateHandler);
      }
      this.remoteAudioStateHandler = null;
    }

    if (this.remoteAudioEl) {
      try {
        if (typeof this.remoteAudioEl.pause === 'function') {
          this.remoteAudioEl.pause();
        }
      } catch {
        // Element may already be stopped.
      }
      this.remoteAudioEl.srcObject = null;
      this.remoteAudioEl.remove?.();
      this.remoteAudioEl = null;
    }

    if (this.remoteSource) {
      this.remoteSource.disconnect();
      this.remoteSource = null;
      if (this.remoteUsesHeadAudio) {
        this.releaseHeadAudio('remote');
        this.remoteUsesHeadAudio = false;
      }
    }

    this.refreshPlaybackState();
  }

  /**
   * Plays a song mix through the 40 ms speaker DelayNode.
   * Prefers neural ARKit-52 `expressionsUrl` synced to `ctx.currentTime`,
   * falling back to silent `vocalsUrl` routed solely into `HeadAudio`.
   */
  async playSong(
    mixUrl: string,
    vocalsUrl: string,
    expressionsUrl?: string
  ): Promise<SongHandle> {
    if (this.activeSong) {
      this.activeSong.dispose();
    }
    const epoch = ++this.songEpoch;

    await this.unlock();
    if (epoch !== this.songEpoch) {
      throw createAbortError('playSong superseded while unlocking AudioContext');
    }
    const ctx = this.audioCtx!;
    const delayNode = this.delayNode!;
    const headAudio = this.headAudio;

    const mixBuffer = await this.fetchAndDecodeAudio(ctx, mixUrl);
    if (epoch !== this.songEpoch) {
      throw createAbortError('playSong superseded after loading mix audio');
    }

    let arkitTimeline: TwinExpressionTimeline | null = null;
    let vocalsBuffer: AudioBuffer | null = null;

    if (expressionsUrl) {
      try {
        const res = await this.fetchFn(expressionsUrl);
        if (epoch !== this.songEpoch) {
          throw createAbortError('playSong superseded while fetching expressions');
        }
        if (!res.ok) {
          throw new Error(`expressions fetch failed with status ${res.status}`);
        }
        const json = await res.text();
        if (epoch !== this.songEpoch) {
          throw createAbortError('playSong superseded while reading expressions');
        }
        const twinCore = await this.loadTwinCoreFn();
        if (epoch !== this.songEpoch) {
          throw createAbortError('playSong superseded while loading twin-core');
        }
        const timeline = new twinCore.ExpressionTimeline();
        try {
          timeline.load_arkit_frames_json(json);
        } catch (err) {
          timeline.free();
          throw err;
        }
        arkitTimeline = timeline;
      } catch (err) {
        if (epoch !== this.songEpoch) {
          throw err;
        }
        console.warn('VoiceBus: falling back to silent vocals for song lip-sync', err);
      }
    }

    if (!arkitTimeline) {
      vocalsBuffer = await this.fetchAndDecodeAudio(ctx, vocalsUrl);
      if (epoch !== this.songEpoch) {
        throw createAbortError('playSong superseded after loading vocals audio');
      }
    }

    const durationMs = Math.max(0, mixBuffer.duration * 1000);
    const usesArkit = arkitTimeline !== null;

    let mixSource: AudioBufferSourceNode | null = null;
    let vocalsSource: AudioBufferSourceNode | null = null;
    let offsetMs = 0;
    let startedAtCtxMs = 0;
    let playing = false;
    let disposed = false;
    let playCmdToken = 0;

    const stopSources = () => {
      if (mixSource) {
        try {
          mixSource.onended = null;
          mixSource.stop();
        } catch {
          // Source may already be stopped.
        }
        mixSource.disconnect();
        mixSource = null;
      }
      if (vocalsSource) {
        try {
          vocalsSource.onended = null;
          vocalsSource.stop();
        } catch {
          // Source may already be stopped.
        }
        vocalsSource.disconnect();
        vocalsSource = null;
      }
    };

    const startSourcesFrom = (fromMs: number) => {
      stopSources();
      const clampedMs = Math.min(Math.max(0, fromMs), durationMs);
      const offsetSec = clampedMs / 1000;

      const nextMix = ctx.createBufferSource();
      nextMix.buffer = mixBuffer;
      nextMix.connect(delayNode);
      nextMix.onended = () => {
        if (mixSource !== nextMix || disposed || !playing) {
          return;
        }
        playing = false;
        offsetMs = 0;
        stopSources();
        if (!usesArkit) {
          this.releaseHeadAudio('song');
        }
        if (this.activeSong === controller) {
          this.refreshPlaybackState();
        }
      };
      nextMix.start(0, offsetSec);
      mixSource = nextMix;

      if (!usesArkit && vocalsBuffer && headAudio) {
        const nextVocals = ctx.createBufferSource();
        nextVocals.buffer = vocalsBuffer;
        // Silent vocals ONLY feed HeadAudio — never delayNode or destination.
        nextVocals.connect(headAudio);
        nextVocals.start(0, offsetSec);
        vocalsSource = nextVocals;
        this.acquireHeadAudio('song');
      }

      offsetMs = clampedMs;
      startedAtCtxMs = ctx.currentTime * 1000;
      playing = true;
    };

    const getCurrentTimeMs = (): number => {
      if (disposed) {
        return 0;
      }
      if (!playing) {
        return offsetMs;
      }
      const elapsed = Math.max(0, ctx.currentTime * 1000 - startedAtCtxMs);
      return Math.min(durationMs, offsetMs + elapsed);
    };

    const controller: ActiveSongController = {
      getCurrentTimeMs,
      isPlaying: () => !disposed && playing,
      dispose: () => {
        if (disposed) {
          return;
        }
        disposed = true;
        playing = false;
        playCmdToken += 1;
        offsetMs = 0;
        stopSources();

        if (!usesArkit) {
          this.releaseHeadAudio('song');
        }

        if (arkitTimeline) {
          arkitTimeline.free();
          if (this.activeSongTimeline === arkitTimeline) {
            this.activeSongTimeline = null;
          }
        }

        if (this.activeSong === controller) {
          this.activeSong = null;
          this.refreshPlaybackState();
        }
      },
      handle: {
        durationMs,
        getCurrentTimeMs,
        play: async () => {
          const token = ++playCmdToken;
          if (disposed || playing || this.activeSong !== controller) {
            return;
          }
          if (ctx.state !== 'running') {
            await ctx.resume();
          }
          if (
            disposed ||
            playing ||
            token !== playCmdToken ||
            this.activeSong !== controller
          ) {
            return;
          }
          startSourcesFrom(offsetMs);
          this.refreshPlaybackState();
        },
        pause: () => {
          if (disposed || !playing) {
            playCmdToken += 1;
            return;
          }
          playCmdToken += 1;
          offsetMs = getCurrentTimeMs();
          playing = false;
          stopSources();
          if (!usesArkit) {
            this.releaseHeadAudio('song');
          }
          if (this.activeSong === controller) {
            this.refreshPlaybackState();
          }
        },
        seek: (timeMs: number) => {
          if (disposed) {
            return;
          }
          const clampedMs = Math.min(Math.max(0, timeMs), durationMs);
          offsetMs = clampedMs;
          if (playing) {
            startSourcesFrom(clampedMs);
          }
        },
        isDisposed: () => disposed,
        dispose: () => {
          controller.dispose();
        },
      },
    };

    if (this.activeSong) {
      this.activeSong.dispose();
    }

    try {
      startSourcesFrom(0);
    } catch (err) {
      if (!usesArkit) {
        this.releaseHeadAudio('song');
      }
      arkitTimeline?.free();
      throw err;
    }

    this.activeSong = controller;
    this.activeSongTimeline = arkitTimeline;
    this.refreshPlaybackState();

    return controller.handle;
  }

  onFrame(cb: (frame: LipSyncFrame) => void): () => void {
    this.frameListeners.add(cb);
    return () => {
      this.frameListeners.delete(cb);
    };
  }

  onPlaybackState(cb: (state: PlaybackState) => void): () => void {
    this.stateListeners.add(cb);
    return () => {
      this.stateListeners.delete(cb);
    };
  }

  private async fetchAndDecodeAudio(ctx: AudioContext, url: string): Promise<AudioBuffer> {
    const res = await this.fetchFn(url);
    if (!res.ok) {
      throw new Error(`Audio fetch failed for ${url} with status ${res.status}`);
    }
    const buf = await res.arrayBuffer();
    return ctx.decodeAudioData(buf);
  }

  private async pumpSentenceQueue(): Promise<void> {
    this.sentenceLoopRunning = true;

    try {
      while (this.sentenceQueue.length > 0) {
        const epoch = this.interruptEpoch;
        const item = this.sentenceQueue.shift()!;
        this.activeSentence = item;

        try {
          await this.playOneSentence(item, epoch);
        } catch (err) {
          console.warn('VoiceBus: sentence playback failed', err);
        } finally {
          if (this.activeSentence === item) {
            this.activeSentence = null;
          }
          item.resolve();
        }
      }
    } finally {
      this.sentenceLoopRunning = false;
      this.nextSentenceStartTime = 0;
      this.refreshPlaybackState();
    }
  }

  private async playOneSentence(item: QueuedSentence, epoch: number): Promise<void> {
    const ctx = this.audioCtx!;
    const delayNode = this.delayNode!;
    const headAudio = this.headAudio;

    if (ctx.state !== 'running') {
      await ctx.resume().catch(() => undefined);
    }

    const decoded = await ctx.decodeAudioData(item.audio.slice(0));
    if (epoch !== this.interruptEpoch) {
      return;
    }

    const hasPhonemes = Array.isArray(item.phonemes) && item.phonemes.length > 0;
    let timeline: TwinExpressionTimeline | null = null;

    if (hasPhonemes) {
      const twinCore = await this.loadTwinCoreFn();
      if (epoch !== this.interruptEpoch) {
        return;
      }
      timeline = new twinCore.ExpressionTimeline();
      timeline.load_phonemes_json(JSON.stringify(item.phonemes));
      this.releaseSentenceTimeline();
      this.activeSentenceTimeline = timeline;
    }

    await new Promise<void>((resolve) => {
      const source = ctx.createBufferSource();
      source.buffer = decoded;
      const nowCtx = Number.isFinite(ctx.currentTime) ? ctx.currentTime : 0;
      const startAt = Math.max(nowCtx, this.nextSentenceStartTime);
      const dur = Number.isFinite(decoded.duration) && decoded.duration > 0 ? decoded.duration : 0;
      this.nextSentenceStartTime = dur > 0 ? startAt + dur : 0;

      let envGain: GainNode | null = null;
      if (typeof ctx.createGain === 'function') {
        envGain = ctx.createGain();
        envGain.gain.setValueAtTime(0.0001, startAt);
        envGain.gain.linearRampToValueAtTime(1.0, startAt + Math.min(0.006, dur * 0.25));
        if (dur > 0.04) {
          envGain.gain.setValueAtTime(1.0, startAt + dur - 0.01);
          envGain.gain.linearRampToValueAtTime(0.0001, startAt + dur);
        }
        source.connect(envGain);
        envGain.connect(delayNode);
      } else {
        source.connect(delayNode);
      }

      if (hasPhonemes || !headAudio) {
        this.activeSentenceUsesHeadAudio = false;
      } else {
        source.connect(headAudio);
        this.acquireHeadAudio('sentence');
        this.activeSentenceUsesHeadAudio = true;
      }

      this.activeSentenceSource = source;
      this.activeSentenceGain = envGain;
      this.activeSentenceStartMs = this.nowMs();
      this.refreshPlaybackState();

      const finish = () => {
        if (this.activeSentenceSource === source) {
          source.onended = null;
          source.disconnect();
          this.activeSentenceSource = null;
        }
        if (envGain) {
          try {
            envGain.disconnect();
          } catch {
            // GainNode may already be disconnected.
          }
          if (this.activeSentenceGain === envGain) {
            this.activeSentenceGain = null;
          }
        }
        if (this.activeSentenceUsesHeadAudio) {
          this.releaseHeadAudio('sentence');
          this.activeSentenceUsesHeadAudio = false;
        }
        if (timeline && this.activeSentenceTimeline === timeline) {
          this.releaseSentenceTimeline();
        }
        this.refreshPlaybackState();
        resolve();
      };

      // Tie interrupt cancellation to this sentence's promise resolution.
      const prevResolve = item.resolve;
      item.resolve = () => {
        prevResolve();
        resolve();
      };

      source.onended = finish;
      source.start(startAt);
    });
  }

  private acquireHeadAudio(consumer: 'sentence' | 'remote' | 'song'): void {
    const headAudio = this.headAudio;
    if (!headAudio) {
      return;
    }
    const wasIdle = this.headAudioConsumers.size === 0;
    this.headAudioConsumers.add(consumer);
    if (wasIdle) {
      this.resetHeadAudioState();
      headAudio.resetAll();
      headAudio.start();
    }
  }

  private releaseHeadAudio(consumer: 'sentence' | 'remote' | 'song'): void {
    this.headAudioConsumers.delete(consumer);
    if (this.headAudioConsumers.size === 0 && this.headAudio) {
      this.headAudio.stop();
      this.resetHeadAudioState();
    }
  }

  private resetHeadAudioState(): void {
    this.headAudioVisemes.fill(0);
    this.headAudioSilentMs = 0;
    const internal = this.headAudio as (HeadAudioNodeLike & {
      visemeAlphas?: number[];
      visemeActive?: number;
    }) | null;
    if (internal) {
      if (Array.isArray(internal.visemeAlphas)) {
        internal.visemeAlphas.fill(0);
      }
      if (typeof internal.visemeActive === 'number') {
        internal.visemeActive = -1;
      }
    }
  }

  private releaseSentenceTimeline(): void {
    if (this.activeSentenceTimeline) {
      this.activeSentenceTimeline.free();
      this.activeSentenceTimeline = null;
    }
  }

  private refreshPlaybackState(): void {
    if (this.activeSong && this.activeSong.isPlaying()) {
      this.activeSource = this.activeSongTimeline ? 'arkit' : 'headaudio';
      this.setPlaybackState('singing');
      this.startFrameLoop();
      return;
    }
    if (this.remoteSource || this.remoteAudioEl) {
      this.activeSource = 'headaudio';
      this.setPlaybackState('speaking');
      this.startFrameLoop();
      return;
    }
    if (this.activeSentenceSource) {
      this.activeSource = this.activeSentenceTimeline ? 'phonemes' : 'headaudio';
      this.setPlaybackState('speaking');
      this.startFrameLoop();
      return;
    }

    this.activeSource = null;
    this.stopFrameLoop();
    this.setPlaybackState('idle');
  }

  private setPlaybackState(next: PlaybackState): void {
    if (this.state === next) {
      return;
    }
    this.state = next;
    for (const cb of this.stateListeners) {
      cb(next);
    }
  }

  private startFrameLoop(): void {
    if (this.rafId !== null) {
      return;
    }
    this.lastRafMs = this.nowMs();
    const tick = (frameTimeMs: number) => {
      this.rafId = null;
      if (!this.activeSource) {
        return;
      }

      const now = Number.isFinite(frameTimeMs) ? frameTimeMs : this.nowMs();
      const dtMs = Math.max(0, Math.min(100, now - this.lastRafMs));
      this.lastRafMs = now;

      this.emitFrame(now, dtMs);

      if (this.activeSource) {
        this.rafId = requestAnimationFrame(tick);
      }
    };
    this.rafId = requestAnimationFrame(tick);
  }

  private stopFrameLoop(): void {
    if (this.rafId !== null) {
      cancelAnimationFrame(this.rafId);
      this.rafId = null;
    }
  }

  private emitFrame(nowMs: number, dtMs: number): void {
    const energy = this.measureEnergy();
    const source = this.activeSource;
    if (!source) {
      return;
    }

    if (source === 'arkit' && this.activeSong && this.activeSongTimeline) {
      const songMs = this.activeSong.getCurrentTimeMs();
      this.activeSongTimeline.sample_arkit(songMs, this.arkitScratch);
      const frame: LipSyncFrame = {
        tMs: songMs,
        source: 'arkit',
        visemes: this.zeroVisemes,
        arkit: this.arkitScratch,
        energy,
      };
      this.broadcastFrame(frame);
      return;
    }

    if (source === 'phonemes' && this.activeSentenceTimeline) {
      const elapsedMs = Math.max(0, nowMs - this.activeSentenceStartMs);
      this.activeSentenceTimeline.sample_visemes(elapsedMs, this.visemeScratch);
      const frame: LipSyncFrame = {
        tMs: elapsedMs,
        source: 'phonemes',
        visemes: this.visemeScratch,
        arkit: null,
        energy,
      };
      this.broadcastFrame(frame);
      return;
    }

    if (source === 'headaudio') {
      if (this.headAudio) {
        this.headAudio.update(dtMs);
        this.visemeScratch.set(this.headAudioVisemes);
      } else {
        this.visemeScratch.fill(0);
      }
      // If HeadAudio is unavailable or misses soft/non-English syllables while speech audio
      // is clearly playing, drive a proportional jaw/aa envelope from RMS so lips never freeze.
      let maxActive = 0;
      for (let i = 1; i < VISEME_COUNT; i += 1) {
        if (this.visemeScratch[i] > maxActive) {
          maxActive = this.visemeScratch[i];
        }
      }
      if (!this.headAudio) {
        if (energy > 0.025) {
          const rmsJaw = clampUnit((energy - 0.02) * 4.5);
          this.visemeScratch[10] = Math.min(0.75, rmsJaw);
        }
      } else if (maxActive < 0.15 && energy > 0.025) {
        this.headAudioSilentMs += dtMs;
        // Wait 120 ms so HeadAudio gets priority for crisp consonants and initial FFT windows.
        if (this.headAudioSilentMs >= 120) {
          const rmsJaw = clampUnit((energy - 0.02) * 4.5);
          this.visemeScratch[10] = Math.max(this.visemeScratch[10], Math.min(0.75, rmsJaw));
        }
      } else {
        this.headAudioSilentMs = 0;
      }
      const frame: LipSyncFrame = {
        tMs: nowMs,
        source: 'headaudio',
        visemes: this.visemeScratch,
        arkit: null,
        energy,
      };
      this.broadcastFrame(frame);
    }
  }

  private measureEnergy(): number {
    if (!this.analyser) {
      return 0;
    }
    this.analyser.getFloatTimeDomainData(this.analyserBuf);
    let sumSq = 0;
    for (let i = 0; i < this.analyserBuf.length; i += 1) {
      const s = this.analyserBuf[i];
      sumSq += s * s;
    }
    return clampUnit(Math.sqrt(sumSq / this.analyserBuf.length));
  }

  private broadcastFrame(frame: LipSyncFrame): void {
    for (const cb of this.frameListeners) {
      cb(frame);
    }
  }
}
