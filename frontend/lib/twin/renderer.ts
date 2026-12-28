/**
 * Shared rendering contracts and lightweight helpers for ParaMe's 3D face backends.
 * Intentionally free of `three` and `gaussian-splat-renderer-for-lam` imports so
 * SSR and the main route bundle stay lean.
 */

export interface FaceFrame {
  /** Canonical ARKit-52 blendshape weights in [0, 1]. */
  blendshapes: Float32Array;
  /** Head orientation quaternion [x, y, z, w]. */
  head: Float32Array;
  /** Left eye gaze [yaw, pitch] in radians. */
  eyeL: Float32Array;
  /** Right eye gaze [yaw, pitch] in radians. */
  eyeR: Float32Array;
}

export interface AvatarAsset {
  kind: 'splat' | 'glb';
  url: string;
  irisUrl?: string;
  previewUrl?: string;
}

export interface FaceRendererStats {
  fps: number;
  drawMs: number;
  splats?: number;
}

export interface FaceRenderer {
  load(asset: AvatarAsset, signal: AbortSignal): Promise<void>;
  apply(frame: FaceFrame): void;
  resize(w: number, h: number, dpr: number): void;
  render(): void;
  stats(): FaceRendererStats;
  dispose(): void;
  /** Optional readiness signal for renderers that finish uploading scenes asynchronously after load(). */
  isReady?(): boolean;
  /** Optional conversational state hook (e.g. idle, listening, thinking, speaking, singing). */
  setMode?(mode: string): void;
}

export function createAbortError(message = 'The operation was aborted.'): Error {
  const err = new Error(message);
  err.name = 'AbortError';
  return err;
}

export function clampUnit(value: number): number {
  if (!Number.isFinite(value) || value <= 0) {
    return 0;
  }
  return value >= 1 ? 1 : value;
}

export function clampRange(value: number, min: number, max: number): number {
  if (!Number.isFinite(value)) {
    return 0;
  }
  if (value <= min) {
    return min;
  }
  return value >= max ? max : value;
}

export function createEmptyFaceFrame(): FaceFrame {
  return {
    blendshapes: new Float32Array(52),
    head: new Float32Array([0, 0, 0, 1]),
    eyeL: new Float32Array(2),
    eyeR: new Float32Array(2),
  };
}

export interface FrameStatsTracker {
  recordFrame(drawMs: number, nowMs: number): void;
  snapshot(): { fps: number; drawMs: number };
  reset(): void;
}

/**
 * Rolling frame-time tracker using exponential smoothing for stable adaptive DPR telemetry.
 */
export function createFrameStatsTracker(): FrameStatsTracker {
  let fps = 0;
  let drawMs = 0;
  let lastFrameMs: number | null = null;

  return {
    recordFrame(sampleDrawMs: number, nowMs: number): void {
      const safeDraw = Number.isFinite(sampleDrawMs) && sampleDrawMs >= 0 ? sampleDrawMs : 0;
      drawMs = drawMs === 0 ? safeDraw : drawMs * 0.8 + safeDraw * 0.2;

      if (lastFrameMs !== null) {
        const dt = nowMs - lastFrameMs;
        if (dt > 0) {
          const instantFps = 1000 / dt;
          fps = fps === 0 ? instantFps : fps * 0.85 + instantFps * 0.15;
        }
      }
      lastFrameMs = nowMs;
    },
    snapshot(): { fps: number; drawMs: number } {
      return { fps, drawMs };
    },
    reset(): void {
      fps = 0;
      drawMs = 0;
      lastFrameMs = null;
    },
  };
}
