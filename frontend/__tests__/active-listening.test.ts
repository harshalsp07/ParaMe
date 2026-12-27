import { ActiveListeningEngine } from '@/lib/dyadic-brain/active-listening';

describe('ActiveListeningEngine', () => {
  it('mirrors subtle warmth, triggers cooldown-gated backchannels, and exposes EoT hints', () => {
    const engine = new ActiveListeningEngine(4000);

    const first = engine.evaluate({
      vad: 0.9,
      eot: 0.2,
      backchannel: 0.85,
      emotion6d: [0.1, 0.8, 0.0, 0.0, 0.2, 0.1],
      timestampMs: 5000,
    });
    expect(first.dominantEmotion).toBe('happy');
    expect(first.smileMirror).toBeCloseTo(0.36, 2);
    expect(first.triggerBackchannel).toBe(true);
    expect(first.backchannelClipKey).toBe('mm_hmm');
    expect(first.nodIntensity).toBeCloseTo(0.65, 2);

    // Within cooldown window: suppresses duplicate backchannel
    const second = engine.evaluate({
      vad: 0.9,
      eot: 0.3,
      backchannel: 0.95,
      emotion6d: [0.1, 0.2, 0.0, 0.0, 0.8, 0.1],
      timestampMs: 6500,
    });
    expect(second.triggerBackchannel).toBe(false);
    expect(second.dominantEmotion).toBe('surprised');
    expect(second.browLift).toBeGreaterThan(0.3);

    // High EoT suppresses backchannel because visitor is finishing their turn
    const ending = engine.evaluate({
      vad: 0.8,
      eot: 0.9,
      backchannel: 0.95,
      emotion6d: [0.7, 0.1, 0.0, 0.0, 0.0, 0.2],
      timestampMs: 12000,
    });
    expect(ending.triggerBackchannel).toBe(false);
    expect(ending.eotHint).toBe(0.9);
  });
});
