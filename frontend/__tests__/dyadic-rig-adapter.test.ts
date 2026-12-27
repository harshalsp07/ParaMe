/** @jest-environment node */
import fs from 'fs';
import path from 'path';
import { ARKIT_NAMES } from '@/lib/twin/wasm-loader';
import { createEmptyFaceFrame } from '@/lib/twin/renderer';
import {
  CROSSFADE_DURATION_MS,
  DyadicRigAdapter,
  eulerYxzToQuat,
} from '@/lib/dyadic-brain/rig-adapter';

const RIG_SCHEMA_PATH = path.resolve(__dirname, '../../ml/configs/rig_schema.json');

describe('DyadicRigAdapter contract mapping & crossfading', () => {
  it('matches canonical ARKit-52 order in ml/configs/rig_schema.json', () => {
    const schema = JSON.parse(fs.readFileSync(RIG_SCHEMA_PATH, 'utf8'));
    expect(Array.from(ARKIT_NAMES)).toEqual(schema.arkit_blendshapes);
  });

  it('produces unit-length quaternion matching YXZ identity and rotations', () => {
    const q = new Float32Array(4);
    eulerYxzToQuat(0, 0, 0, q);
    expect(Array.from(q)).toEqual([0, 0, 0, 1]);

    eulerYxzToQuat(0.3, -0.2, 0.1, q);
    const norm = Math.hypot(q[0], q[1], q[2], q[3]);
    expect(Math.abs(norm - 1)).toBeLessThan(1e-5);
  });

  it('clamps out-of-range outputs, fuses blink_micro, and projects gaze onto eyeLook*', () => {
    const adapter = new DyadicRigAdapter();
    const out = createEmptyFaceFrame();
    const bs = new Float32Array(52);
    bs[24] = 2.5; // jawOpen over 1.0
    bs[8] = 0.2;  // eyeBlinkLeft < micro
    adapter.applyPrediction(
      {
        blendshapes: bs,
        neckPose: new Float32Array([5.0, -5.0, 5.0]),
        gazeOffset: new Float32Array([50, 40]), // +yaw right, +pitch up, over limits
        blinkMicro: new Float32Array([0.9, 0.85]),
      },
      100,
      out
    );

    expect(out.blendshapes[24]).toBe(1.0);
    expect(out.blendshapes[8]).toBeCloseTo(0.9, 5);
    expect(out.blendshapes[9]).toBeCloseTo(0.85, 5);
    expect(out.eyeL[0]).toBeCloseTo(0.45, 5); // clamped rad
    expect(out.eyeL[1]).toBeCloseTo(0.35, 5);
    expect(out.blendshapes[12]).toBe(1.0); // eyeLookInLeft
    expect(out.blendshapes[15]).toBe(1.0); // eyeLookOutRight
    expect(out.blendshapes[16]).toBe(1.0); // eyeLookUpLeft
  });

  it('smoothly crossfades across m=0 <-> m=1 transitions over 150ms', () => {
    const adapter = new DyadicRigAdapter();
    const out = createEmptyFaceFrame();
    const speakBs = new Float32Array(52);
    speakBs[24] = 0.8;
    const listenBs = new Float32Array(52);
    listenBs[24] = 0.0;

    adapter.applyPrediction(
      {
        blendshapes: speakBs,
        neckPose: new Float32Array(3),
        gazeOffset: new Float32Array(2),
        blinkMicro: new Float32Array(2),
      },
      0,
      out
    );
    expect(out.blendshapes[24]).toBeCloseTo(0.8, 5);

    adapter.notifyModeChange(1, 100);
    adapter.applyPrediction(
      {
        blendshapes: listenBs,
        neckPose: new Float32Array(3),
        gazeOffset: new Float32Array(2),
        blinkMicro: new Float32Array(2),
      },
      100 + CROSSFADE_DURATION_MS / 2,
      out
    );
    expect(out.blendshapes[24]).toBeCloseTo(0.4, 2);

    adapter.applyPrediction(
      {
        blendshapes: listenBs,
        neckPose: new Float32Array(3),
        gazeOffset: new Float32Array(2),
        blinkMicro: new Float32Array(2),
      },
      100 + CROSSFADE_DURATION_MS + 10,
      out
    );
    expect(out.blendshapes[24]).toBeCloseTo(0.0, 5);
  });

  it('zeros head quaternion under reduced motion while preserving lip-sync', () => {
    const adapter = new DyadicRigAdapter();
    adapter.setReducedMotion(true);
    const out = createEmptyFaceFrame();
    const bs = new Float32Array(52);
    bs[24] = 0.6;
    adapter.applyPrediction(
      {
        blendshapes: bs,
        neckPose: new Float32Array([0.4, 0.3, 0.2]),
        gazeOffset: new Float32Array(2),
        blinkMicro: new Float32Array(2),
      },
      50,
      out
    );
    expect(Array.from(out.head)).toEqual([0, 0, 0, 1]);
    expect(out.blendshapes[24]).toBeCloseTo(0.6, 5);
  });
});
