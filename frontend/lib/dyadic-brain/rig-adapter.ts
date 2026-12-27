/**
 * Maps 59-dim Dyadic Brain ONNX outputs -> ParaMe's audited `FaceFrame` contract (`RIG_CONTRACT.md`).
 * Handles:
 * - Canonical ARKit-52 clamping `[0, 1]` and blink micro-timing fusion
 * - Euler YXZ (radians) -> unit quaternion `[x, y, z, w]` matching `twin-core/src/animator/springs.rs`
 * - Gaze degrees -> radians + `eyeLook*` ARKit projection (for SplatFaceRenderer compatibility)
 * - Smooth 150 ms crossfade across speaking (m=0) <-> listening (m=1) transitions
 * - `prefers-reduced-motion` safety (zeros head quaternion while keeping lip-sync & blinks)
 */

import { ARKIT_COUNT } from '@/lib/twin/wasm-loader';
import { clampRange, clampUnit, type FaceFrame } from '@/lib/twin/renderer';

export const CROSSFADE_DURATION_MS = 150;
const DEG_TO_RAD = Math.PI / 180;

const LIMITS = {
  neckYawRad: 0.55,
  neckPitchRad: 0.45,
  neckRollRad: 0.35,
  gazeYawRad: 0.45,
  gazePitchRad: 0.35,
} as const;

// Canonical ARKit indices from `ml/configs/rig_schema.json`
const IDX = {
  eyeBlinkLeft: 8,
  eyeBlinkRight: 9,
  eyeLookDownLeft: 10,
  eyeLookDownRight: 11,
  eyeLookInLeft: 12,
  eyeLookInRight: 13,
  eyeLookOutLeft: 14,
  eyeLookOutRight: 15,
  eyeLookUpLeft: 16,
  eyeLookUpRight: 17,
} as const;

export interface DyadicRawFrame {
  blendshapes: Float32Array; // [52]
  neckPose: Float32Array;    // [3] yaw, pitch, roll (radians, YXZ)
  gazeOffset: Float32Array;  // [2] yawDeg, pitchDeg
  blinkMicro: Float32Array;  // [2] eyeBlinkLeft, eyeBlinkRight
}

/**
 * Intrinsic YXZ Euler `(yaw, pitch, roll)` radians -> unit quaternion `[x, y, z, w]`.
 * Matches `twin-core/src/animator/springs.rs::euler_to_quat`: q = q_yaw(Y) * q_pitch(X) * q_roll(Z).
 */
export function eulerYxzToQuat(
  yaw: number,
  pitch: number,
  roll: number,
  out: Float32Array
): void {
  const hy = (Number.isFinite(yaw) ? yaw : 0) * 0.5;
  const hp = (Number.isFinite(pitch) ? pitch : 0) * 0.5;
  const hr = (Number.isFinite(roll) ? roll : 0) * 0.5;

  const sy = Math.sin(hy);
  const cy = Math.cos(hy);
  const sp = Math.sin(hp);
  const cp = Math.cos(hp);
  const sr = Math.sin(hr);
  const cr = Math.cos(hr);

  const x = cy * sp * cr + sy * cp * sr;
  const y = sy * cp * cr - cy * sp * sr;
  const z = cy * cp * sr - sy * sp * cr;
  const w = cy * cp * cr + sy * sp * sr;

  const lenSq = x * x + y * y + z * z + w * w;
  if (!Number.isFinite(lenSq) || lenSq < 1e-12) {
    out[0] = 0;
    out[1] = 0;
    out[2] = 0;
    out[3] = 1;
    return;
  }
  const inv = 1 / Math.sqrt(lenSq);
  out[0] = x * inv;
  out[1] = y * inv;
  out[2] = z * inv;
  out[3] = w * inv;
}

export class DyadicRigAdapter {
  private readonly currBs = new Float32Array(ARKIT_COUNT);
  private readonly currNeck = new Float32Array(3);
  private readonly currGazeRad = new Float32Array(2);

  private readonly prevBs = new Float32Array(ARKIT_COUNT);
  private readonly prevNeck = new Float32Array(3);
  private readonly prevGazeRad = new Float32Array(2);

  private lastMode: number = 0;
  private fadeStartMs = -1;
  private hasSample = false;
  private reducedMotion = false;

  setReducedMotion(enabled: boolean): void {
    this.reducedMotion = Boolean(enabled);
  }

  /** Notify mode change (m=0 Speaking <-> m=1 Listening) to trigger a 150 ms crossfade. */
  notifyModeChange(nextMode: number, nowMs: number): void {
    const norm = nextMode > 0.5 ? 1 : 0;
    if (norm !== this.lastMode && this.hasSample) {
      this.prevBs.set(this.currBs);
      this.prevNeck.set(this.currNeck);
      this.prevGazeRad.set(this.currGazeRad);
      this.fadeStartMs = nowMs;
    }
    this.lastMode = norm;
  }

  /**
   * Apply a raw 59-dim neural prediction into ParaMe's `FaceFrame` buffers with clamping,
   * blink fusion, gaze-to-ARKit projection, and optional 150 ms mode crossfade.
   */
  applyPrediction(
    raw: DyadicRawFrame,
    nowMs: number,
    out: FaceFrame
  ): void {
    // 1. Blendshapes + blink micro-timing fusion
    const nextBs = this.currBs;
    for (let i = 0; i < ARKIT_COUNT; i += 1) {
      nextBs[i] = clampUnit(raw.blendshapes[i] ?? 0);
    }
    const blMicro = clampUnit(raw.blinkMicro[0] ?? 0);
    const brMicro = clampUnit(raw.blinkMicro[1] ?? 0);
    nextBs[IDX.eyeBlinkLeft] = Math.max(nextBs[IDX.eyeBlinkLeft], blMicro);
    nextBs[IDX.eyeBlinkRight] = Math.max(nextBs[IDX.eyeBlinkRight], brMicro);

    // 2. Neck Euler YXZ radians clamped
    const yaw = this.reducedMotion
      ? 0
      : clampRange(raw.neckPose[0] ?? 0, -LIMITS.neckYawRad, LIMITS.neckYawRad);
    const pitch = this.reducedMotion
      ? 0
      : clampRange(raw.neckPose[1] ?? 0, -LIMITS.neckPitchRad, LIMITS.neckPitchRad);
    const roll = this.reducedMotion
      ? 0
      : clampRange(raw.neckPose[2] ?? 0, -LIMITS.neckRollRad, LIMITS.neckRollRad);
    this.currNeck[0] = yaw;
    this.currNeck[1] = pitch;
    this.currNeck[2] = roll;

    // 3. Gaze degrees -> radians clamped
    const gazeYawRad = clampRange(
      (raw.gazeOffset[0] ?? 0) * DEG_TO_RAD,
      -LIMITS.gazeYawRad,
      LIMITS.gazeYawRad
    );
    const gazePitchRad = clampRange(
      (raw.gazeOffset[1] ?? 0) * DEG_TO_RAD,
      -LIMITS.gazePitchRad,
      LIMITS.gazePitchRad
    );
    this.currGazeRad[0] = gazeYawRad;
    this.currGazeRad[1] = gazePitchRad;

    // Project gaze onto ARKit eyeLook* channels so SplatFaceRenderer reflects gaze too.
    const yawNorm = clampUnit(Math.abs(gazeYawRad) / LIMITS.gazeYawRad);
    if (gazeYawRad > 0) {
      nextBs[IDX.eyeLookInLeft] = Math.max(nextBs[IDX.eyeLookInLeft], yawNorm);
      nextBs[IDX.eyeLookOutRight] = Math.max(nextBs[IDX.eyeLookOutRight], yawNorm);
    } else if (gazeYawRad < 0) {
      nextBs[IDX.eyeLookOutLeft] = Math.max(nextBs[IDX.eyeLookOutLeft], yawNorm);
      nextBs[IDX.eyeLookInRight] = Math.max(nextBs[IDX.eyeLookInRight], yawNorm);
    }
    const pitchNorm = clampUnit(Math.abs(gazePitchRad) / LIMITS.gazePitchRad);
    if (gazePitchRad > 0) {
      nextBs[IDX.eyeLookUpLeft] = Math.max(nextBs[IDX.eyeLookUpLeft], pitchNorm);
      nextBs[IDX.eyeLookUpRight] = Math.max(nextBs[IDX.eyeLookUpRight], pitchNorm);
    } else if (gazePitchRad < 0) {
      nextBs[IDX.eyeLookDownLeft] = Math.max(nextBs[IDX.eyeLookDownLeft], pitchNorm);
      nextBs[IDX.eyeLookDownRight] = Math.max(nextBs[IDX.eyeLookDownRight], pitchNorm);
    }

    this.hasSample = true;

    // 4. Smooth cosine crossfade over CROSSFADE_DURATION_MS on mode transitions
    let alpha = 1.0;
    if (this.fadeStartMs >= 0) {
      const elapsed = nowMs - this.fadeStartMs;
      if (elapsed >= CROSSFADE_DURATION_MS) {
        this.fadeStartMs = -1;
      } else if (elapsed > 0) {
        const u = elapsed / CROSSFADE_DURATION_MS;
        alpha = 0.5 - 0.5 * Math.cos(Math.PI * u);
      } else {
        alpha = 0;
      }
    }

    const inv = 1 - alpha;
    for (let i = 0; i < ARKIT_COUNT; i += 1) {
      out.blendshapes[i] = clampUnit(this.prevBs[i] * inv + this.currBs[i] * alpha);
    }
    const outYaw = this.prevNeck[0] * inv + this.currNeck[0] * alpha;
    const outPitch = this.prevNeck[1] * inv + this.currNeck[1] * alpha;
    const outRoll = this.prevNeck[2] * inv + this.currNeck[2] * alpha;
    if (this.reducedMotion) {
      out.head[0] = 0;
      out.head[1] = 0;
      out.head[2] = 0;
      out.head[3] = 1;
    } else {
      eulerYxzToQuat(outYaw, outPitch, outRoll, out.head);
    }

    const gy = this.prevGazeRad[0] * inv + this.currGazeRad[0] * alpha;
    const gp = this.prevGazeRad[1] * inv + this.currGazeRad[1] * alpha;
    out.eyeL[0] = gy;
    out.eyeL[1] = gp;
    out.eyeR[0] = gy;
    out.eyeR[1] = gp;
  }

  reset(): void {
    this.currBs.fill(0);
    this.currNeck.fill(0);
    this.currGazeRad.fill(0);
    this.prevBs.fill(0);
    this.prevNeck.fill(0);
    this.prevGazeRad.fill(0);
    this.fadeStartMs = -1;
    this.hasSample = false;
  }
}
