import { buildDirectorCameraScript } from '@/lib/twin/ai-director';
import { CINEMA_SPEAKING_DUCK_DB, dbToLinearGain, normalizeCinemaCue } from '@/lib/twin/living-cinema';
import { DEFAULT_SLOT_TRANSFORMS, resolveAnchorTransform } from '@/lib/twin/prop-anchor-engine';
import {
  PUPPET_FRAME_BYTES,
  decodePuppetFrame,
  encodePuppetFrame,
  isAuthorizedPuppetSender,
} from '@/lib/twin/puppet-bridge';

describe('Phase 3 creative libs', () => {
  it('encodes/decodes 59-byte puppet frames and restricts sender to owner: prefix', () => {
    expect(isAuthorizedPuppetSender('owner:harshal')).toBe(true);
    expect(isAuthorizedPuppetSender('visitor:anon')).toBe(false);
    expect(isAuthorizedPuppetSender(null)).toBe(false);

    const bs = new Float32Array(52);
    bs[24] = 0.8;
    const encoded = encodePuppetFrame({
      blendshapes: bs,
      headYxzRad: [0.25, -0.1, 0.05],
      timestampMs: 1234,
    });
    expect(encoded.byteLength).toBe(PUPPET_FRAME_BYTES);
    const decoded = decodePuppetFrame(encoded);
    expect(decoded).not.toBeNull();
    expect(decoded!.blendshapes[24]).toBeCloseTo(0.8, 2);
    expect(decoded!.headYxzRad[0]).toBeCloseTo(0.25, 2);
    expect(decodePuppetFrame(new Uint8Array(10))).toBeNull();
  });

  it('builds AI Director camera cuts, Living Cinema ducking, and prop anchor transforms', () => {
    const cuts = buildDirectorCameraScript(
      [
        { tMs: 1800, energy: 0.9, emotion: 'laugh' },
        { tMs: 2100, energy: 0.85 }, // debounced inside 1400ms cooldown
        { tMs: 3600, energy: 0.6 },
      ],
      5000
    );
    expect(cuts[0].shot).toBe('establishing');
    expect(cuts.some((c) => c.shot === 'hero_close')).toBe(true);
    expect(cuts.some((c) => c.shot === 'medium_close')).toBe(true);
    expect(cuts[cuts.length - 1].shot).toBe('orbit_reveal');

    const cue = normalizeCinemaCue({ sceneId: 'rainy_cafe', spzUrl: 'https://r2.test/r.spz' });
    expect(cue.speakingGain).toBeCloseTo(dbToLinearGain(CINEMA_SPEAKING_DUCK_DB), 4);
    expect(cue.speakingGain).toBeLessThan(0.25);

    expect(resolveAnchorTransform('head_eyes')).toEqual(DEFAULT_SLOT_TRANSFORMS.head_eyes);
    expect(resolveAnchorTransform('unknown_slot')).toEqual(DEFAULT_SLOT_TRANSFORMS.room_floor);
    expect(resolveAnchorTransform('hand_right', { scale: 99 }).scale).toBe(5);
  });
});
