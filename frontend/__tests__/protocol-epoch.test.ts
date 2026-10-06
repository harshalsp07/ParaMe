/** @jest-environment node */
import { parseTwinStateMessage } from '../lib/twin/protocol';
import { VoiceBus } from '../lib/twin/voice-bus';

describe('twin protocol & VoiceBus epoch guard', () => {
  it('parses legacy and additive WP-2 twin.state messages safely', () => {
    const mood = parseTwinStateMessage({ type: 'mood', mood: 'warm', intensity: 0.8 });
    expect(mood?.type).toBe('mood');

    const flush = parseTwinStateMessage({ type: 'audio_epoch_flush', epoch: 3 });
    expect(flush).toEqual({ type: 'audio_epoch_flush', epoch: 3 });

    const card = parseTwinStateMessage({
      type: 'show_card',
      card_id: 'c1',
      card_type: 'repo',
      payload: { title: 'pavtar' },
      glance_deg: 12,
    });
    expect(card?.type).toBe('show_card');

    expect(parseTwinStateMessage({ type: 'unknown_future_event' })).toBeNull();
  });

  it('drops stale generation_epoch sentences after audio_epoch_flush', async () => {
    const bus = new VoiceBus({ enableWorkletLipSync: false });
    bus.handleEpochFlush(2);
    expect(bus.getActiveEpoch()).toBe(2);

    const dropped = await bus.playSentence(new ArrayBuffer(16), 'audio/mpeg', undefined, 1);
    expect(dropped).toBeUndefined();
    expect(bus.getActiveEpoch()).toBe(2);
  });
});
