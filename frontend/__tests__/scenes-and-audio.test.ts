/** @jest-environment node */
import {
  SCENES,
  computeSolarLightingState,
  getSceneById,
} from '../lib/twin/scenes';
import {
  chooseInitialBackgroundTier,
  stepDownBackgroundTier,
} from '../lib/twin/background-engine';
import { computeEdgeRimLighting } from '../lib/twin/relight-sampler';
import { computeAmbientDuckGain } from '../lib/audio/spatial-room-audio';

describe('WP-4 scenes, background engine, relight sampler, and spatial room audio', () => {
  it('defines all 4 CALIPER-warm scenes and computes commercial-safe solar lighting client-side', () => {
    expect(SCENES.map((s) => s.id)).toEqual([
      'warm_atelier',
      'monsoon_studio',
      'golden_rooftop',
      'live_local_mirror',
    ]);
    expect(getSceneById('unknown').id).toBe('warm_atelier');

    const noon = computeSolarLightingState(new Date('2026-06-21T12:00:00Z'), 0);
    const midnight = computeSolarLightingState(new Date('2026-06-21T00:00:00Z'), 0);
    expect(noon.elevationDeg).toBeGreaterThan(midnight.elevationDeg);
    expect(noon.ambientIntensity).toBeGreaterThan(midnight.ambientIntensity);
    expect(noon.externalApiUsed).toBe(false);
  });

  it('selects background tier by capability and steps down A -> B -> C on < 28 FPS', () => {
    expect(
      chooseInitialBackgroundTier({ webgl2: true, deviceMemoryGb: 8, isIos: false })
    ).toBe('A');
    expect(
      chooseInitialBackgroundTier({ webgl2: true, deviceMemoryGb: 8, isIos: true })
    ).toBe('B');
    expect(
      chooseInitialBackgroundTier({ webgl2: true, deviceMemoryGb: 2, isIos: false })
    ).toBe('B');
    expect(
      chooseInitialBackgroundTier({ webgl2: false, deviceMemoryGb: 8, isIos: false })
    ).toBe('C');

    expect(stepDownBackgroundTier('A', 24)).toBe('B');
    expect(stepDownBackgroundTier('B', 20)).toBe('C');
    expect(stepDownBackgroundTier('C', 15)).toBe('C');
    expect(stepDownBackgroundTier('A', 55)).toBe('A');
  });

  it('clamps rim light intensity strictly to 0.06..0.12 from 16x8 edge luminance', () => {
    const dark = new Uint8ClampedArray(16 * 8 * 4).fill(0);
    const darkRim = computeEdgeRimLighting(dark, 16, 8);
    expect(darkRim.uRimLeftIntensity).toBeGreaterThanOrEqual(0.06);
    expect(darkRim.uRimLeftIntensity).toBeLessThanOrEqual(0.12);

    const bright = new Uint8ClampedArray(16 * 8 * 4).fill(255);
    const brightRim = computeEdgeRimLighting(bright, 16, 8);
    expect(brightRim.uRimRightIntensity).toBeGreaterThanOrEqual(0.06);
    expect(brightRim.uRimRightIntensity).toBeLessThanOrEqual(0.12);
    expect(brightRim.uRimRightIntensity).toBeGreaterThan(darkRim.uRimRightIntensity);
  });

  it('ducks ambient loop by -10 dB when twin is speaking', () => {
    const idleGain = computeAmbientDuckGain(false);
    const speakingGain = computeAmbientDuckGain(true);
    expect(speakingGain).toBeLessThan(idleGain);
    const dbDrop = 20 * Math.log10(speakingGain / idleGain);
    expect(dbDrop).toBeCloseTo(-10, 1);
  });
});
