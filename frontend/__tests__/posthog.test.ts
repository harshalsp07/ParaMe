/** @jest-environment node */
import { isDoNotTrackEnabled, sanitizeEventProps } from '../lib/telemetry/posthog';

describe('posthog telemetry helper', () => {
  it('respects DNT and strips transcript/PII fields', () => {
    expect(isDoNotTrackEnabled({ doNotTrack: '1' })).toBe(true);
    expect(isDoNotTrackEnabled({ doNotTrack: '0' })).toBe(false);

    const cleaned = sanitizeEventProps({
      scene_id: 'warm_atelier',
      transcript: 'should be removed',
      email: 'user@example.com',
      message: 'private text',
      latency_ms: 412,
    });
    expect(cleaned).toEqual({ scene_id: 'warm_atelier', latency_ms: 412 });
  });
});
