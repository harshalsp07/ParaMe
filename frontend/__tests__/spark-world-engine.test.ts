/** @jest-environment jsdom */
import {
  DynamicQualityGuard,
  SPLAT_LOD_BUDGETS,
  pickSplatLodBudget,
  shouldUseSparkEngine,
} from '@/lib/twin/spark-world-engine';

describe('spark-world-engine LoD budgets and DynamicQualityGuard', () => {
  it('selects right-sized LoD budgets per hardware tier', () => {
    expect(pickSplatLodBudget('desktop')).toBe(SPLAT_LOD_BUDGETS.desktop);
    expect(pickSplatLodBudget('mid_mobile')).toBe(SPLAT_LOD_BUDGETS.mid_mobile);
    expect(pickSplatLodBudget('low_end')).toBe(SPLAT_LOD_BUDGETS.low_end);
    expect(SPLAT_LOD_BUDGETS.desktop).toBe(250_000);
    expect(SPLAT_LOD_BUDGETS.mid_mobile).toBe(90_000);
    expect(SPLAT_LOD_BUDGETS.low_end).toBe(35_000);
  });

  it('degrades smoothly on sustained frame drops and respects WebGL2 availability', () => {
    expect(shouldUseSparkEngine({ webgl2: false })).toBe(false);
    expect(shouldUseSparkEngine({ webgl2: true, reducedPower: true })).toBe(false);
    expect(shouldUseSparkEngine({ webgl2: true })).toBe(true);

    const guard = new DynamicQualityGuard({ initialDpr: 2.0, minFrameSamples: 3, targetFrameMs: 18.0 });
    expect(guard.snapshot().dpr).toBe(2.0);
    expect(guard.snapshot().tier).toBe('full');

    // Three slow frames (~30ms / 33 FPS) trigger step-down: DPR 2.0 -> 1.5
    guard.pushFrameMs(30);
    guard.pushFrameMs(30);
    expect(guard.pushFrameMs(30).dpr).toBe(1.5);

    // Continued pressure steps down DPR 1.5 -> 1.0 -> lod0 -> ml_30hz -> mesh_fallback
    for (let i = 0; i < 3; i++) guard.pushFrameMs(32);
    expect(guard.snapshot().dpr).toBe(1.0);
    for (let i = 0; i < 3; i++) guard.pushFrameMs(34);
    expect(guard.snapshot().lod).toBe('lod0');
    for (let i = 0; i < 3; i++) guard.pushFrameMs(35);
    expect(guard.snapshot().mlHz).toBe(30);
    for (let i = 0; i < 3; i++) guard.pushFrameMs(40);
    expect(guard.snapshot().tier).toBe('mesh_fallback');

    // Good frames allow step back up cleanly? Keep floor hysteresis stable.
    expect(guard.snapshot().dpr).toBe(1.0);
  });
});
