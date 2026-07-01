/**
 * Lazy-loaded thin adapter over `gaussian-splat-renderer-for-lam` (`aigc3d/LAM_WebRender`, MIT).
 *
 * IMPORTANT:
 * - Zero top-level static imports from `gaussian-splat-renderer-for-lam` or `three` so the
 *   3.9 MB splat viewer stays out of SSR and out of the initial `/u/[handle]` JS bundle.
 * - `sharedMemoryForWorkers` is hardcoded to `false` inside `gaussian-splat-renderer-for-lam`,
 *   so no COOP/COEP headers or `SharedArrayBuffer` are required.
 * - `asset.irisUrl` is optional (Task 13 ruling). Upstream `gaussian-splat-renderer-for-lam@0.0.9-alpha.2`
 *   does not accept an `irisUrl` parameter in `getInstance()`, so when provided we fetch and retain
 *   the parsed JSON metadata with the caller's `AbortSignal` and proceed cleanly when omitted.
 */

import { ARKIT_COUNT, ARKIT_NAMES } from './wasm-loader';
import {
  clampUnit,
  createAbortError,
  createFrameStatsTracker,
  type AvatarAsset,
  type FaceFrame,
  type FaceRenderer,
  type FaceRendererStats,
} from './renderer';

/** Obsidian Matte void background matching `--bg-void: #0B0B0A` (LAM requires `0x` prefix for parseInt). */
const LAM_BACKGROUND_HEX = '0x0b0b0a';

export type LamChatState = 'Idle' | 'Listening' | 'Responding' | 'Thinking';

export interface SplatViewerLike {
  gaussianSplatCount?: number;
  selfDrivenModeRunning?: boolean;
  splatMesh?: {
    getSplatCount?: () => number;
  };
  renderer?: {
    setPixelRatio?: (dpr: number) => void;
    setSize?: (width: number, height: number, updateStyle?: boolean) => void;
  };
  camera?: {
    aspect?: number;
    updateProjectionMatrix?: () => void;
  };
  render?: () => void;
  dispose?: () => Promise<void> | void;
}

export interface SplatRendererInstance {
  viewer?: SplatViewerLike;
  render?: () => void;
  dispose: () => void;
}

export interface GaussianSplatGetInstanceOptions {
  backgroundColor?: string;
  alpha?: number;
  downloadProgress?: (percent: number) => void;
  loadProgress?: (percent: number) => void;
  getChatState?: () => LamChatState;
  getExpressionData?: () => Record<string, number>;
}

export interface GaussianSplatRendererModule {
  GaussianSplatRenderer: {
    getInstance(
      container: HTMLElement,
      assetPath: string,
      options?: GaussianSplatGetInstanceOptions
    ): Promise<SplatRendererInstance | undefined>;
  };
}

export interface SplatFaceRendererOptions {
  loadModule?: () => Promise<GaussianSplatRendererModule>;
  fetchFn?: typeof fetch;
  nowMs?: () => number;
  onProgress?: (percent: number) => void;
  backgroundColor?: string;
  alpha?: number;
}

/**
 * Serializes `GaussianSplatRenderer` create/dispose cycles across all instances because
 * upstream `GaussianSplatRenderer._canvas` is a module-level static singleton whose
 * `dispose()` hides `_canvas` and asynchronously removes/disposes it inside `viewer.dispose()`.
 */
let splatLifecycleChain: Promise<void> = Promise.resolve();
let splatLifecyclePending = 0;

function enqueueSplatLifecycle<T>(task: () => Promise<T>): Promise<T> {
  splatLifecyclePending += 1;
  const run = splatLifecycleChain.then(task, task);
  splatLifecycleChain = run
    .then(
      () => undefined,
      () => undefined
    )
    .finally(() => {
      splatLifecyclePending -= 1;
    });
  return run;
}

async function disposeSplatInstanceAsync(instance: SplatRendererInstance): Promise<void> {
  try {
    instance.dispose();
  } catch (err) {
    console.warn('Error disposing GaussianSplatRenderer instance:', err);
  }
  const viewerDispose = instance.viewer?.dispose;
  if (typeof viewerDispose === 'function') {
    try {
      await viewerDispose.call(instance.viewer);
    } catch (err) {
      console.warn('Error awaiting GaussianSplatRenderer viewer.dispose():', err);
    }
  }
}

function defaultLoadModule(): Promise<GaussianSplatRendererModule> {
  return import('gaussian-splat-renderer-for-lam') as unknown as Promise<GaussianSplatRendererModule>;
}

function raceWithAbort<T>(promise: Promise<T>, signal: AbortSignal): Promise<T> {
  if (signal.aborted) {
    return Promise.reject(createAbortError());
  }
  return new Promise<T>((resolve, reject) => {
    const onAbort = () => {
      reject(createAbortError());
    };
    signal.addEventListener('abort', onAbort, { once: true });
    promise.then(
      (value) => {
        signal.removeEventListener('abort', onAbort);
        resolve(value);
      },
      (err) => {
        signal.removeEventListener('abort', onAbort);
        reject(err);
      }
    );
  });
}

export class SplatFaceRenderer implements FaceRenderer {
  private readonly container: HTMLElement;
  private readonly loadModule: () => Promise<GaussianSplatRendererModule>;
  private readonly fetchFn?: typeof fetch;
  private readonly nowMs: () => number;
  private readonly onProgress?: (percent: number) => void;
  private readonly backgroundColor: string;
  private readonly alpha: number;
  private readonly statsTracker = createFrameStatsTracker();

  /** Preallocated ARKit-52 map read every frame by LAM_WebRender's `getExpressionData` callback. */
  private readonly expressionMap: Record<string, number>;
  private readonly latestHead = new Float32Array([0, 0, 0, 1]);
  private readonly latestEyeL = new Float32Array(2);
  private readonly latestEyeR = new Float32Array(2);

  private chatState: LamChatState = 'Idle';
  private instance: SplatRendererInstance | null = null;
  private irisOcclusion: unknown = null;
  private activeLoadController: AbortController | null = null;
  private disposed = false;

  constructor(container: HTMLElement, options: SplatFaceRendererOptions = {}) {
    this.container = container;
    this.loadModule = options.loadModule ?? defaultLoadModule;
    this.fetchFn = options.fetchFn;
    this.nowMs = options.nowMs ?? (() => (typeof performance !== 'undefined' ? performance.now() : Date.now()));
    this.onProgress = options.onProgress;
    this.backgroundColor = options.backgroundColor ?? LAM_BACKGROUND_HEX;
    this.alpha = options.alpha ?? 0;

    this.expressionMap = {};
    for (let i = 0; i < ARKIT_NAMES.length; i += 1) {
      this.expressionMap[ARKIT_NAMES[i]] = 0;
    }
  }

  setChatState(state: LamChatState): void {
    this.chatState = state;
  }

  getIrisOcclusion(): unknown {
    return this.irisOcclusion;
  }

  async load(asset: AvatarAsset, signal: AbortSignal): Promise<void> {
    if (this.disposed) {
      throw createAbortError('SplatFaceRenderer is disposed.');
    }
    if (signal.aborted) {
      throw createAbortError();
    }

    this.activeLoadController?.abort();
    const internalAbort = new AbortController();
    this.activeLoadController = internalAbort;
    const forwardAbort = () => internalAbort.abort();
    signal.addEventListener('abort', forwardAbort, { once: true });

    const combinedSignal = internalAbort.signal;

    try {
      // Optional iris_occlusion.json fetch (Task 13 ruling).
      let irisPromise: Promise<unknown> = Promise.resolve(null);
      if (asset.irisUrl) {
        irisPromise = this.fetchOptionalIris(asset.irisUrl, combinedSignal);
        // Prevent unhandledRejection if module import or lifecycle wait aborts first.
        irisPromise.catch(() => undefined);
      }

      const modPromise = this.loadModule();
      modPromise.catch(() => undefined);

      // Serialize disposal + getInstance() so two instances never share `_canvas` at once.
      const serializedLoad = enqueueSplatLifecycle(async () => {
        if (this.instance) {
          const previous = this.instance;
          this.instance = null;
          await disposeSplatInstanceAsync(previous);
        }

        if (combinedSignal.aborted || this.disposed) {
          throw createAbortError();
        }

        const mod = await modPromise;
        if (combinedSignal.aborted || this.disposed) {
          throw createAbortError();
        }

        const nextInstance = await mod.GaussianSplatRenderer.getInstance(this.container, asset.url, {
          backgroundColor: this.backgroundColor,
          alpha: this.alpha,
          loadProgress: this.onProgress,
          getChatState: () => this.chatState,
          getExpressionData: () => this.expressionMap,
        });

        if (!nextInstance) {
          throw new Error(`GaussianSplatRenderer failed to load splat asset: ${asset.url}`);
        }

        // Wait for late-instance disposal before releasing the static `_canvas` mutex.
        if (combinedSignal.aborted || this.disposed) {
          await disposeSplatInstanceAsync(nextInstance);
          throw createAbortError();
        }

        this.instance = nextInstance;
        return nextInstance;
      });
      serializedLoad.catch(() => undefined);

      const [, irisData] = await raceWithAbort(
        Promise.all([serializedLoad, irisPromise]),
        combinedSignal
      );

      if (combinedSignal.aborted || this.disposed) {
        throw createAbortError();
      }

      this.irisOcclusion = irisData;
    } finally {
      signal.removeEventListener('abort', forwardAbort);
      if (this.activeLoadController === internalAbort) {
        this.activeLoadController = null;
      }
    }
  }

  private async fetchOptionalIris(irisUrl: string, signal: AbortSignal): Promise<unknown> {
    try {
      const fetchImpl = this.fetchFn ?? globalThis.fetch.bind(globalThis);
      const response = await fetchImpl(irisUrl, { signal });
      if (signal.aborted) {
        throw createAbortError();
      }
      if (!response.ok) {
        console.warn(`Optional iris occlusion metadata unavailable (${response.status}): ${irisUrl}`);
        return null;
      }
      return await response.json();
    } catch (err) {
      if (signal.aborted || (err instanceof Error && err.name === 'AbortError')) {
        throw createAbortError();
      }
      console.warn(`Failed to load optional iris occlusion metadata: ${irisUrl}`, err);
      return null;
    }
  }

  apply(frame: FaceFrame): void {
    if (this.disposed) {
      return;
    }

    const weights = frame.blendshapes;
    if (weights.length >= ARKIT_COUNT) {
      for (let i = 0; i < ARKIT_NAMES.length; i += 1) {
        this.expressionMap[ARKIT_NAMES[i]] = clampUnit(weights[i]);
      }
    }

    // Upstream `gaussian-splat-renderer-for-lam@0.0.9-alpha.2` does not expose a
    // direct head-quaternion or eye-bone setter (viewer.boneRoot is the `hip` root).
    // Cache pose locally; gaze already drives ARKit `eyeLook*` channels via `twin-core`.
    if (frame.head.length >= 4) {
      this.latestHead.set(frame.head.subarray(0, 4));
    }
    if (frame.eyeL.length >= 2) {
      this.latestEyeL.set(frame.eyeL.subarray(0, 2));
    }
    if (frame.eyeR.length >= 2) {
      this.latestEyeR.set(frame.eyeR.subarray(0, 2));
    }
  }

  resize(w: number, h: number, dpr: number): void {
    if (this.disposed || w <= 0 || h <= 0) {
      return;
    }
    const viewer = this.instance?.viewer;
    if (!viewer) {
      return;
    }
    const clampedDpr = Math.max(0.5, Math.min(dpr, 2));
    viewer.renderer?.setPixelRatio?.(clampedDpr);
    viewer.renderer?.setSize?.(w, h, false);
    if (viewer.camera) {
      viewer.camera.aspect = w / h;
      viewer.camera.updateProjectionMatrix?.();
    }
  }

  render(): void {
    if (this.disposed || !this.instance) {
      return;
    }
    const startMs = this.nowMs();
    const viewer = this.instance.viewer;
    // Upstream LAM_WebRender runs its own rAF loop once addSplatScene resolves;
    // avoid spawning duplicate loops when self-driven mode is already running.
    if (viewer && !viewer.selfDrivenModeRunning && typeof viewer.render === 'function') {
      viewer.render();
    }
    const endMs = this.nowMs();
    this.statsTracker.recordFrame(endMs - startMs, endMs);
  }

  stats(): FaceRendererStats {
    const base = this.statsTracker.snapshot();
    const viewer = this.instance?.viewer;
    const splats =
      typeof viewer?.gaussianSplatCount === 'number' && viewer.gaussianSplatCount > 0
        ? viewer.gaussianSplatCount
        : viewer?.splatMesh?.getSplatCount?.();
    return splats !== undefined ? { ...base, splats } : base;
  }

  dispose(): void {
    if (this.disposed) {
      return;
    }
    this.disposed = true;
    this.activeLoadController?.abort();
    this.activeLoadController = null;
    if (this.instance) {
      const toDispose = this.instance;
      this.instance = null;
      if (splatLifecyclePending === 0) {
        splatLifecyclePending += 1;
        const disposing = disposeSplatInstanceAsync(toDispose);
        splatLifecycleChain = disposing
          .then(
            () => undefined,
            () => undefined
          )
          .finally(() => {
            splatLifecyclePending -= 1;
          });
      } else {
        void enqueueSplatLifecycle(() => disposeSplatInstanceAsync(toDispose));
      }
    }
    this.irisOcclusion = null;
    this.statsTracker.reset();
  }
}
