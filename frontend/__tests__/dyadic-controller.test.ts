/** @jest-environment node */
import { DyadicBrainController } from '@/lib/dyadic-brain/controller';
import { DYADIC_MODE, isDyadicBrainEnabled } from '@/lib/dyadic-brain/config';

class FakeWorker {
  onmessage: ((ev: MessageEvent) => void) | null = null;
  onerror: ((ev: ErrorEvent) => void) | null = null;
  posted: unknown[] = [];
  terminated = false;

  private readonly mode: 'ok' | 'fail';
  constructor(mode: 'ok' | 'fail' = 'ok') {
    this.mode = mode;
  }

  postMessage(msg: { type: string }) {
    this.posted.push(msg);
    if (msg.type === 'init') {
      queueMicrotask(() => {
        if (this.mode === 'fail') {
          this.onmessage?.({ data: { type: 'error', message: 'model missing' } } as MessageEvent);
        } else {
          this.onmessage?.({ data: { type: 'ready', backend: 'wasm', hasCompanion: true } } as MessageEvent);
        }
      });
    } else if (msg.type === 'step') {
      queueMicrotask(() => {
        const bs = new Float32Array(52);
        bs[24] = 0.55;
        this.onmessage?.({
          data: {
            type: 'prediction',
            blendshapes: bs,
            neckPose: new Float32Array([0.05, 0.02, 0]),
            gazeOffset: new Float32Array([2, 1]),
            blinkMicro: new Float32Array([0, 0]),
            inferenceMs: 1.2,
            backend: 'wasm',
            emotionProbs: new Float32Array([0.1, 0.7, 0, 0, 0.1, 0.1]),
            vadProb: 0.9,
            eotProb: 0.15,
            backchannelProb: 0.25,
          },
        } as MessageEvent);
      });
    }
  }

  terminate() {
    this.terminated = true;
  }
}

describe('DyadicBrainController lifecycle & fallback', () => {
  it('stays disabled by default unless NEXT_PUBLIC_DYADIC_BRAIN=true', async () => {
    const prev = process.env.NEXT_PUBLIC_DYADIC_BRAIN;
    delete process.env.NEXT_PUBLIC_DYADIC_BRAIN;
    expect(isDyadicBrainEnabled()).toBe(false);
    const ctrl = new DyadicBrainController({ createWorker: () => new FakeWorker('ok') as unknown as Worker });
    expect(await ctrl.init()).toBe(false);
    expect(ctrl.getBackend()).toBe('fallback');
    if (prev !== undefined) {
      process.env.NEXT_PUBLIC_DYADIC_BRAIN = prev;
    }
  });

  it('falls back cleanly when worker init fails', async () => {
    const ctrl = new DyadicBrainController({
      enabled: true,
      createWorker: () => new FakeWorker('fail') as unknown as Worker,
    });
    expect(await ctrl.init()).toBe(false);
    expect(ctrl.isActive()).toBe(false);
    expect(ctrl.getBackend()).toBe('fallback');
    expect(ctrl.snapshotTelemetry().error).toContain('model missing');
    ctrl.dispose();
  });

  it('streams mel frames, updates telemetry, switches mode, and disposes cleanly', async () => {
    const fake = new FakeWorker('ok');
    let gotJaw = 0;
    const ctrl = new DyadicBrainController({
      enabled: true,
      createWorker: () => fake as unknown as Worker,
      onFrame: (frame) => {
        gotJaw = frame.blendshapes[24];
      },
    });
    expect(await ctrl.init()).toBe(true);
    expect(ctrl.isActive()).toBe(true);
    ctrl.setMode(DYADIC_MODE.LISTENING, 10);
    ctrl.pushMelFrame(new Float32Array(80));
    await new Promise((r) => setTimeout(r, 10));

    expect(gotJaw).toBeCloseTo(0.55, 5);
    expect(ctrl.snapshotTelemetry().vadProb).toBeCloseTo(0.9, 5);
    expect(ctrl.snapshotTelemetry().eotProb).toBeCloseTo(0.15, 5);
    ctrl.dispose();
    expect(fake.terminated).toBe(true);
  });
});
