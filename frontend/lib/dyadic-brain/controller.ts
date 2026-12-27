/**
 * Dual-Mode Router & Lifecycle Controller for ParaMe's Unified Dyadic Browser Avatar Brain.
 * Gracefully falls back to existing `twin-core` + `HeadAudio` if models or WebGPU/WASM fail to load.
 */

import {
  COMPANION_DEFAULT_HIDDEN_SHAPE,
  DYADIC_DEFAULT_HIDDEN_SHAPE,
  DYADIC_DEFAULT_MODELS,
  DYADIC_MODE,
  emotionNameToVector,
  isDyadicBrainEnabled,
  type DyadicModeValue,
} from './config';
import { DyadicRigAdapter } from './rig-adapter';
import type { DyadicBackend, WorkerRequest, WorkerResponse } from './dyadic.worker';
import { createEmptyFaceFrame, type FaceFrame } from '@/lib/twin/renderer';

export interface DyadicTelemetry {
  active: boolean;
  backend: DyadicBackend;
  mode: DyadicModeValue;
  fps: number;
  inferenceMs: number;
  emotionProbs: Float32Array;
  vadProb: number;
  eotProb: number;
  backchannelProb: number;
  blendshapes: Float32Array;
  error: string | null;
}

export interface DyadicBrainControllerOptions {
  enabled?: boolean;
  brainUrl?: string;
  companionUrl?: string;
  createWorker?: () => Worker;
  onFrame?: (frame: FaceFrame, telemetry: DyadicTelemetry) => void;
  onTelemetry?: (telemetry: DyadicTelemetry) => void;
}

export class DyadicBrainController {
  private readonly enabled: boolean;
  private readonly brainUrl: string;
  private readonly companionUrl: string;
  private readonly createWorkerFn?: () => Worker;
  private readonly onFrame?: (frame: FaceFrame, telemetry: DyadicTelemetry) => void;
  private readonly onTelemetry?: (telemetry: DyadicTelemetry) => void;

  private readonly adapter = new DyadicRigAdapter();
  private readonly faceFrame: FaceFrame = createEmptyFaceFrame();
  private worker: Worker | null = null;
  private ready = false;
  private disposed = false;
  private backend: DyadicBackend = 'fallback';
  private mode: DyadicModeValue = DYADIC_MODE.SPEAKING;
  private emotionVec: Float32Array = emotionNameToVector('neutral');
  private inFlight = false;

  private lastPredAtMs = 0;
  private rollingFps = 0;
  private lastError: string | null = null;
  private lastEmotionProbs = new Float32Array([1, 0, 0, 0, 0, 0]);
  private lastVad = 0;
  private lastEot = 0;
  private lastBackchannel = 0;
  private lastInferenceMs = 0;

  constructor(options: DyadicBrainControllerOptions = {}) {
    this.enabled = options.enabled ?? isDyadicBrainEnabled();
    this.brainUrl = options.brainUrl ?? DYADIC_DEFAULT_MODELS.brainOnnxUrl;
    this.companionUrl = options.companionUrl ?? DYADIC_DEFAULT_MODELS.companionOnnxUrl;
    this.createWorkerFn = options.createWorker;
    this.onFrame = options.onFrame;
    this.onTelemetry = options.onTelemetry;
  }

  isActive(): boolean {
    return this.enabled && this.ready && !this.disposed && this.backend !== 'fallback';
  }

  getBackend(): DyadicBackend {
    return this.backend;
  }

  setMode(mode: DyadicModeValue, nowMs = performance.now()): void {
    this.mode = mode;
    this.adapter.notifyModeChange(mode, nowMs);
  }

  setEmotion(emotion: string | Float32Array): void {
    this.emotionVec = typeof emotion === 'string' ? emotionNameToVector(emotion) : new Float32Array(emotion);
  }

  setReducedMotion(enabled: boolean): void {
    this.adapter.setReducedMotion(enabled);
  }

  snapshotTelemetry(): DyadicTelemetry {
    return {
      active: this.isActive(),
      backend: this.backend,
      mode: this.mode,
      fps: this.rollingFps,
      inferenceMs: this.lastInferenceMs,
      emotionProbs: this.lastEmotionProbs,
      vadProb: this.lastVad,
      eotProb: this.lastEot,
      backchannelProb: this.lastBackchannel,
      blendshapes: this.faceFrame.blendshapes,
      error: this.lastError,
    };
  }

  async init(): Promise<boolean> {
    if (!this.enabled || this.disposed || typeof Worker === 'undefined' && !this.createWorkerFn) {
      this.backend = 'fallback';
      return false;
    }
    try {
      const worker = this.createWorkerFn
        ? this.createWorkerFn()
        : new Worker(new URL('./dyadic.worker.ts', import.meta.url), { type: 'module' });
      this.worker = worker;

      return await new Promise<boolean>((resolve) => {
        let settled = false;
        const finish = (ok: boolean) => {
          if (!settled) {
            settled = true;
            resolve(ok);
          }
        };

        worker.onmessage = (event: MessageEvent<WorkerResponse>) => {
          if (this.disposed) {
            return;
          }
          const msg = event.data;
          if (msg.type === 'ready') {
            this.ready = true;
            this.backend = msg.backend;
            this.lastError = null;
            this.onTelemetry?.(this.snapshotTelemetry());
            finish(msg.backend !== 'fallback');
          } else if (msg.type === 'error') {
            this.lastError = msg.message;
            this.backend = 'fallback';
            this.ready = false;
            this.onTelemetry?.(this.snapshotTelemetry());
            finish(false);
          } else if (msg.type === 'prediction') {
            this.inFlight = false;
            const now = typeof performance !== 'undefined' ? performance.now() : Date.now();
            if (this.lastPredAtMs > 0 && now > this.lastPredAtMs) {
              const instFps = 1000 / (now - this.lastPredAtMs);
              this.rollingFps = this.rollingFps === 0 ? instFps : this.rollingFps * 0.85 + instFps * 0.15;
            }
            this.lastPredAtMs = now;
            this.lastInferenceMs = msg.inferenceMs;
            this.backend = msg.backend;
            if (msg.emotionProbs) {
              this.lastEmotionProbs.set(msg.emotionProbs.subarray(0, this.lastEmotionProbs.length));
            }
            if (typeof msg.vadProb === 'number') {
              this.lastVad = msg.vadProb;
            }
            if (typeof msg.eotProb === 'number') {
              this.lastEot = msg.eotProb;
            }
            if (typeof msg.backchannelProb === 'number') {
              this.lastBackchannel = msg.backchannelProb;
            }
            this.adapter.applyPrediction(msg, now, this.faceFrame);
            const tel = this.snapshotTelemetry();
            this.onFrame?.(this.faceFrame, tel);
            this.onTelemetry?.(tel);
          }
        };

        worker.onerror = () => {
          this.lastError = 'Dyadic worker failed to initialize';
          this.backend = 'fallback';
          this.ready = false;
          this.onTelemetry?.(this.snapshotTelemetry());
          finish(false);
        };

        const initMsg: WorkerRequest = {
          type: 'init',
          brainUrl: this.brainUrl,
          companionUrl: this.companionUrl,
          brainHiddenShape: [...DYADIC_DEFAULT_HIDDEN_SHAPE],
          companionHiddenShape: [...COMPANION_DEFAULT_HIDDEN_SHAPE],
        };
        worker.postMessage(initMsg);
      });
    } catch (err) {
      this.lastError = err instanceof Error ? err.message : String(err);
      this.backend = 'fallback';
      this.ready = false;
      this.onTelemetry?.(this.snapshotTelemetry());
      return false;
    }
  }

  /** Push one 80-bin log-Mel frame into the worker (drops frame if prior inference is still in flight). */
  pushMelFrame(melFrame80: Float32Array, runCompanion = this.mode === DYADIC_MODE.LISTENING): void {
    if (!this.isActive() || !this.worker || this.inFlight) {
      return;
    }
    this.inFlight = true;
    const copy = new Float32Array(melFrame80);
    const emoCopy = new Float32Array(this.emotionVec);
    const stepMsg: WorkerRequest = {
      type: 'step',
      mel: copy,
      emotion: emoCopy,
      mode: this.mode,
      runCompanion,
    };
    this.worker.postMessage(stepMsg, [copy.buffer, emoCopy.buffer]);
  }

  reset(): void {
    this.adapter.reset();
    this.inFlight = false;
    this.worker?.postMessage({ type: 'reset' } satisfies WorkerRequest);
  }

  dispose(): void {
    if (this.disposed) {
      return;
    }
    this.disposed = true;
    this.ready = false;
    if (this.worker) {
      try {
        this.worker.postMessage({ type: 'dispose' } satisfies WorkerRequest);
        this.worker.terminate();
      } catch {
        // Ignore termination race.
      }
      this.worker = null;
    }
  }
}
