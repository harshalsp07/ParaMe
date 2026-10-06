/** @jest-environment node */
import {
  buildMicConstraints,
  computeRmsDbfs,
  recommendNoiseMode,
  shouldDisableAutoGainControl,
} from '../lib/audio/room-calibration';

describe('room-calibration', () => {
  it('computes RMS dBFS and recommends noisy_room above -34 dBFS', () => {
    const quiet = new Float32Array(256).fill(0.002); // ~ -54 dBFS
    expect(computeRmsDbfs(quiet)).toBeLessThan(-45);
    expect(recommendNoiseMode(computeRmsDbfs(quiet))).toBe('auto');

    const loud = new Float32Array(256).fill(0.05); // ~ -26 dBFS
    expect(computeRmsDbfs(loud)).toBeGreaterThan(-34);
    expect(recommendNoiseMode(computeRmsDbfs(loud))).toBe('noisy_room');
  });

  it('handles silent/empty frames without NaN or -Infinity crash', () => {
    expect(computeRmsDbfs(new Float32Array(0))).toBe(-100);
    expect(computeRmsDbfs(new Float32Array(32))).toBe(-100);
  });

  it('disables AGC on mobile devices to avoid echo-loop pumping and avoids double denoising when cloud BVC is active', () => {
    expect(shouldDisableAutoGainControl('Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X)')).toBe(true);
    expect(shouldDisableAutoGainControl('Mozilla/5.0 (Linux; Android 14; Pixel 8)')).toBe(true);
    expect(shouldDisableAutoGainControl('Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36')).toBe(false);

    const mobileCloud = buildMicConstraints({
      cloudBvcActive: true,
      userAgent: 'Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X)',
    });
    expect(mobileCloud.echoCancellation).toBe(true);
    expect(mobileCloud.autoGainControl).toBe(false);
    expect(mobileCloud.noiseSuppression).toBe(false);

    const desktopSelfHosted = buildMicConstraints({
      cloudBvcActive: false,
      userAgent: 'Mozilla/5.0 (X11; Linux x86_64)',
    });
    expect(desktopSelfHosted.echoCancellation).toBe(true);
    expect(desktopSelfHosted.autoGainControl).toBe(true);
    expect(desktopSelfHosted.noiseSuppression).toBe(true);
  });
});
