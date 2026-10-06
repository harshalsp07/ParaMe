export type BackgroundTier = 'A' | 'B' | 'C';

export interface BackgroundCapability {
  webgl2: boolean;
  deviceMemoryGb: number | null;
  isIos: boolean;
}

export const FPS_DOWNGRADE_THRESHOLD = 28;
export const BACKGROUND_CROSSFADE_MS = 600;

export function chooseInitialBackgroundTier(
  cap: BackgroundCapability
): BackgroundTier {
  if (!cap.webgl2) {
    return 'C';
  }
  const hasDesktopRam = cap.deviceMemoryGb === null ? false : cap.deviceMemoryGb >= 4;
  if (hasDesktopRam && !cap.isIos) {
    return 'A';
  }
  return 'B';
}

export function stepDownBackgroundTier(
  current: BackgroundTier,
  rollingFps: number
): BackgroundTier {
  if (rollingFps >= FPS_DOWNGRADE_THRESHOLD) {
    return current;
  }
  if (current === 'A') {
    return 'B';
  }
  if (current === 'B') {
    return 'C';
  }
  return 'C';
}

export function detectBackgroundCapability(): BackgroundCapability {
  if (typeof window === 'undefined' || typeof document === 'undefined') {
    return { webgl2: false, deviceMemoryGb: null, isIos: false };
  }
  let webgl2 = false;
  try {
    const canvas = document.createElement('canvas');
    webgl2 = Boolean(canvas.getContext('webgl2'));
  } catch {
    webgl2 = false;
  }
  const nav = navigator as Navigator & { deviceMemory?: number };
  const deviceMemoryGb =
    typeof nav.deviceMemory === 'number' && Number.isFinite(nav.deviceMemory)
      ? nav.deviceMemory
      : null;
  const isIos = /iphone|ipad|ipod/i.test(navigator.userAgent);
  return { webgl2, deviceMemoryGb, isIos };
}

/**
 * Dynamically imports `@sparkjsdev/spark` ONLY on Tier A desktop clients so
 * initial `/u/[username]` JS stays lean (<= 180 KB gz).
 */
export async function loadSparkBackgroundModule(): Promise<Record<string, unknown> | null> {
  try {
    const modName = '@sparkjsdev/spark';
    const dynamicImport = new Function('m', 'return import(m)') as (
      m: string
    ) => Promise<Record<string, unknown>>;
    return await dynamicImport(modName);
  } catch {
    return null;
  }
}

export class BackgroundFpsWatchdog {
  private readonly samples: Array<{ tMs: number; fps: number }> = [];
  private currentTier: BackgroundTier;

  constructor(initialTier: BackgroundTier) {
    this.currentTier = initialTier;
  }

  getTier(): BackgroundTier {
    return this.currentTier;
  }

  recordFrame(nowMs: number, fps: number): BackgroundTier {
    this.samples.push({ tMs: nowMs, fps });
    const cutoff = nowMs - 3000;
    while (this.samples.length > 0 && this.samples[0].tMs < cutoff) {
      this.samples.shift();
    }
    if (this.samples.length >= 10 && this.samples[this.samples.length - 1].tMs - this.samples[0].tMs >= 2800) {
      const avg =
        this.samples.reduce((sum, s) => sum + s.fps, 0) / this.samples.length;
      const next = stepDownBackgroundTier(this.currentTier, avg);
      if (next !== this.currentTier) {
        this.currentTier = next;
        this.samples.length = 0;
      }
    }
    return this.currentTier;
  }
}
