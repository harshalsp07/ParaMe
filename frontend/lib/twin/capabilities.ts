/**
 * Client capability probe, renderer selection, and adaptive frame-quality monitor
 * for ParaMe's `<TwinStage />`.
 */

export type RendererKind = 'splat' | 'mesh';

export const RENDERER_STORAGE_KEY = 'parame:renderer:v2';
export const RENDERER_META_STORAGE_KEY = 'parame:renderer:v2:meta';
export const RENDERER_AUTO_FALLBACK_TTL_MS = 24 * 60 * 60 * 1000;

export const DPR_WINDOW_SIZE = 60;
export const DPR_DROP_AVG_MS = 22;
export const FALLBACK_MIN_FPS = 24;
export const FALLBACK_HOLD_MS = 3000;
const MIN_DEVICE_MEMORY_GB = 3;
const MAX_VALID_FRAME_DT_MS = 500;

interface NetworkInformationLike {
  saveData?: boolean;
}

interface NavigatorWithCapabilities extends Navigator {
  deviceMemory?: number;
  connection?: NetworkInformationLike;
}

function isRendererKind(value: string | null | undefined): value is RendererKind {
  return value === 'splat' || value === 'mesh';
}

function readUrlRendererOverride(): RendererKind | null {
  if (typeof window === 'undefined') {
    return null;
  }
  try {
    const param = new URLSearchParams(window.location.search).get('renderer');
    return isRendererKind(param) ? param : null;
  } catch {
    return null;
  }
}

interface CachedRendererMeta {
  source?: 'auto' | 'manual';
  expiresAt?: number;
}

function readCachedRendererKind(nowMs = Date.now()): RendererKind | null {
  if (typeof window === 'undefined') {
    return null;
  }
  try {
    const value = window.localStorage.getItem(RENDERER_STORAGE_KEY);
    if (!isRendererKind(value)) {
      return null;
    }
    const rawMeta = window.localStorage.getItem(RENDERER_META_STORAGE_KEY);
    if (rawMeta) {
      const meta = JSON.parse(rawMeta) as CachedRendererMeta;
      if (
        meta?.source === 'auto' &&
        typeof meta.expiresAt === 'number' &&
        nowMs >= meta.expiresAt
      ) {
        window.localStorage.removeItem(RENDERER_STORAGE_KEY);
        window.localStorage.removeItem(RENDERER_META_STORAGE_KEY);
        return null;
      }
    }
    return value;
  } catch {
    return null;
  }
}

export interface CacheRendererOptions {
  source?: 'auto' | 'manual';
  ttlMs?: number;
  nowMs?: number;
}

export function cacheRendererKind(kind: RendererKind, opts?: CacheRendererOptions): void {
  if (typeof window === 'undefined') {
    return;
  }
  try {
    window.localStorage.setItem(RENDERER_STORAGE_KEY, kind);
    if (opts?.source === 'auto') {
      const now = opts.nowMs ?? Date.now();
      const ttl = opts.ttlMs ?? RENDERER_AUTO_FALLBACK_TTL_MS;
      const meta: CachedRendererMeta = { source: 'auto', expiresAt: now + ttl };
      window.localStorage.setItem(RENDERER_META_STORAGE_KEY, JSON.stringify(meta));
    } else if (opts?.source === 'manual' || kind === 'splat') {
      window.localStorage.removeItem(RENDERER_META_STORAGE_KEY);
    }
  } catch {
    // Ignore storage quota or private-mode restrictions.
  }
}

export function resetRendererPreference(): void {
  if (typeof window === 'undefined') {
    return;
  }
  try {
    window.localStorage.removeItem(RENDERER_STORAGE_KEY);
    window.localStorage.removeItem(RENDERER_META_STORAGE_KEY);
  } catch {
    // Ignore storage quota or private-mode restrictions.
  }
}

export function detectWebGL2(): boolean {
  if (typeof document === 'undefined') {
    return false;
  }
  try {
    const canvas = document.createElement('canvas');
    return canvas.getContext('webgl2') !== null;
  } catch {
    return false;
  }
}

/**
 * Selects the optimal face renderer backend for the current device and asset.
 * Respects explicit `opts.force`, URL `?renderer=mesh|splat`, WebGL2 support,
 * `navigator.connection.saveData`, `navigator.deviceMemory < 3`, and cached
 * probe/fallback state in `localStorage("parame:renderer:v2")`.
 */
export function pickRendererKind(
  hasSplatAsset: boolean,
  opts?: { force?: RendererKind }
): RendererKind {
  if (!hasSplatAsset) {
    return 'mesh';
  }

  if (opts?.force) {
    return opts.force;
  }

  const urlOverride = readUrlRendererOverride();
  if (urlOverride) {
    return urlOverride;
  }

  if (typeof window === 'undefined' || typeof document === 'undefined') {
    return 'mesh';
  }

  if (!detectWebGL2()) {
    cacheRendererKind('mesh');
    return 'mesh';
  }

  const nav = window.navigator as NavigatorWithCapabilities;
  if (nav.connection?.saveData === true) {
    cacheRendererKind('mesh');
    return 'mesh';
  }

  if (typeof nav.deviceMemory === 'number' && nav.deviceMemory < MIN_DEVICE_MEMORY_GB) {
    cacheRendererKind('mesh');
    return 'mesh';
  }

  const cached = readCachedRendererKind();
  if (cached) {
    return cached;
  }

  cacheRendererKind('splat');
  return 'splat';
}

export interface AdaptiveQualitySample {
  dpr: number;
  avgFrameMs: number;
  rollingFps: number;
  shouldDropDpr: boolean;
  shouldFallback: boolean;
}

export interface AdaptiveQualityMonitor {
  sample(dtMs: number): AdaptiveQualitySample;
  getDpr(): number;
  getAvgFrameMs(): number;
  getRollingFps(): number;
  reset(): void;
}

/**
 * Allocation-free rolling 60-frame monitor that:
 * - drops DPR to `1.0` once the rolling 60-frame average exceeds `22 ms`
 * - flags a mid-session fallback when rolling FPS stays below `24` for `3.0 s` continuously
 */
export function createAdaptiveQualityMonitor(initialDpr: number): AdaptiveQualityMonitor {
  const safeInitialDpr = Number.isFinite(initialDpr) ? Math.max(1.0, Math.min(initialDpr, 2.0)) : 1.0;
  const frameWindow = new Float32Array(DPR_WINDOW_SIZE);

  let writeIdx = 0;
  let count = 0;
  let sumMs = 0;
  let dpr = safeInitialDpr;
  let lowFpsAccumMs = 0;
  let fallbackFired = false;

  const avgMs = (): number => (count > 0 ? sumMs / count : 0);
  const fps = (): number => {
    const avg = avgMs();
    return avg > 0 ? 1000 / avg : 0;
  };

  return {
    sample(dtMs: number): AdaptiveQualitySample {
      if (!Number.isFinite(dtMs) || dtMs <= 0 || dtMs > MAX_VALID_FRAME_DT_MS) {
        return {
          dpr,
          avgFrameMs: avgMs(),
          rollingFps: fps(),
          shouldDropDpr: false,
          shouldFallback: false,
        };
      }

      if (count === DPR_WINDOW_SIZE) {
        sumMs -= frameWindow[writeIdx];
      } else {
        count += 1;
      }
      frameWindow[writeIdx] = dtMs;
      sumMs += dtMs;
      writeIdx = (writeIdx + 1) % DPR_WINDOW_SIZE;

      const currentAvg = avgMs();
      const currentFps = currentAvg > 0 ? 1000 / currentAvg : 0;

      let shouldDropDpr = false;
      let shouldFallback = false;

      if (count === DPR_WINDOW_SIZE && currentAvg > DPR_DROP_AVG_MS && dpr > 1.0) {
        dpr = 1.0;
        shouldDropDpr = true;
        // Reset rolling history and low-fps hold timer so DPR 1.0 gets a clean 3.0s recovery window.
        frameWindow.fill(0);
        writeIdx = 0;
        count = 0;
        sumMs = 0;
        lowFpsAccumMs = 0;
      } else if (currentFps > 0 && currentFps < FALLBACK_MIN_FPS) {
        lowFpsAccumMs += dtMs;
        if (!fallbackFired && lowFpsAccumMs >= FALLBACK_HOLD_MS) {
          fallbackFired = true;
          shouldFallback = true;
        }
      } else {
        lowFpsAccumMs = 0;
      }

      return {
        dpr,
        avgFrameMs: currentAvg,
        rollingFps: currentFps,
        shouldDropDpr,
        shouldFallback,
      };
    },
    getDpr(): number {
      return dpr;
    },
    getAvgFrameMs(): number {
      return avgMs();
    },
    getRollingFps(): number {
      return fps();
    },
    reset(): void {
      frameWindow.fill(0);
      writeIdx = 0;
      count = 0;
      sumMs = 0;
      lowFpsAccumMs = 0;
      fallbackFired = false;
    },
  };
}
