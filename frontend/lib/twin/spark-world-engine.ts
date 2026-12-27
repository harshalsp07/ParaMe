/**
 * Unified 3DGS + GLB stage abstraction backed by World Labs SparkJS (`@sparkjsdev/spark`, MIT)
 * loaded strictly lazily post-interaction so `/u/[username]` Lighthouse stays >= 0.99.
 *
 * Gracefully falls back to `room-splat-loader.ts` + `MeshFaceRenderer` when SparkJS is
 * not installed, WebGL2 is unavailable, or sustained frame drops trigger `mesh_fallback`.
 */

export type HardwareTier = 'desktop' | 'mid_mobile' | 'low_end';
export type QualityTier = 'full' | 'lod0' | 'ml_30hz' | 'mesh_fallback';

export const SPLAT_LOD_BUDGETS: Readonly<Record<HardwareTier, number>> = {
  desktop: 250_000,
  mid_mobile: 90_000,
  low_end: 35_000,
} as const;

export function pickSplatLodBudget(tier: HardwareTier): number {
  return SPLAT_LOD_BUDGETS[tier];
}

export interface SparkCapabilityInput {
  webgl2: boolean;
  reducedPower?: boolean;
  userDisabled?: boolean;
}

export function shouldUseSparkEngine(input: SparkCapabilityInput): boolean {
  if (!input.webgl2 || input.reducedPower || input.userDisabled) {
    return false;
  }
  return true;
}

export interface QualitySnapshot {
  tier: QualityTier;
  dpr: number;
  lod: 'auto' | 'lod0';
  mlHz: 60 | 30;
  avgFrameMs: number;
}

export interface DynamicQualityGuardOptions {
  initialDpr?: number;
  targetFrameMs?: number;
  minFrameSamples?: number;
}

/**
 * Closed-loop quality governor keeping perceived motion locked near 60 FPS:
 * DPR 2.0 -> 1.5 -> 1.0 -> lod0 -> ml_30hz -> mesh_fallback.
 */
export class DynamicQualityGuard {
  private dpr: number;
  private lod: 'auto' | 'lod0' = 'auto';
  private mlHz: 60 | 30 = 60;
  private tier: QualityTier = 'full';
  private readonly targetFrameMs: number;
  private readonly minFrameSamples: number;
  private windowMs: number[] = [];

  constructor(options: DynamicQualityGuardOptions = {}) {
    this.dpr = Math.min(2.0, Math.max(1.0, options.initialDpr ?? 2.0));
    this.targetFrameMs = options.targetFrameMs ?? 18.0;
    this.minFrameSamples = Math.max(1, options.minFrameSamples ?? 10);
  }

  pushFrameMs(frameMs: number): QualitySnapshot {
    if (!Number.isFinite(frameMs) || frameMs <= 0) {
      return this.snapshot();
    }
    this.windowMs.push(frameMs);
    if (this.windowMs.length > this.minFrameSamples) {
      this.windowMs.shift();
    }
    if (this.windowMs.length < this.minFrameSamples) {
      return this.snapshot();
    }

    const avg = this.avg();
    if (avg > this.targetFrameMs) {
      this.stepDown();
      this.windowMs = [];
    }
    return this.snapshot();
  }

  private stepDown(): void {
    if (this.dpr > 1.5) {
      this.dpr = 1.5;
      return;
    }
    if (this.dpr > 1.0) {
      this.dpr = 1.0;
      return;
    }
    if (this.lod !== 'lod0') {
      this.lod = 'lod0';
      this.tier = 'lod0';
      return;
    }
    if (this.mlHz !== 30) {
      this.mlHz = 30;
      this.tier = 'ml_30hz';
      return;
    }
    this.tier = 'mesh_fallback';
  }

  private avg(): number {
    if (this.windowMs.length === 0) return 0;
    return this.windowMs.reduce((acc, v) => acc + v, 0) / this.windowMs.length;
  }

  snapshot(): QualitySnapshot {
    return {
      tier: this.tier,
      dpr: this.dpr,
      lod: this.lod,
      mlHz: this.mlHz,
      avgFrameMs: Math.round(this.avg() * 100) / 100,
    };
  }
}

export interface SparkSplatLayer {
  id: string;
  url: string;
  format: 'spz' | 'sog' | 'ply';
  opacity?: number;
}

export interface SparkWorldHandle {
  backend: 'spark' | 'three_fallback';
  setSh2Probe(coeffs: Float32Array): void;
  setPointBudget(maxPoints: number): void;
  dispose(): void;
}

export type SparkImporter = () => Promise<unknown>;

/**
 * Lazy-load SparkJS only after user interaction (no `new Function` / CSP-safe).
 * Callers may inject a dynamic `() => import('@sparkjsdev/spark')` once the
 * optional package is installed; otherwise falls back cleanly to pure Three.js.
 */
export async function loadSparkWorldEngine(
  importer?: SparkImporter
): Promise<{
  available: boolean;
  backend: 'spark' | 'three_fallback';
}> {
  if (!importer) {
    return { available: false, backend: 'three_fallback' };
  }
  try {
    const mod = await importer();
    return mod ? { available: true, backend: 'spark' } : { available: false, backend: 'three_fallback' };
  } catch {
    return { available: false, backend: 'three_fallback' };
  }
}
