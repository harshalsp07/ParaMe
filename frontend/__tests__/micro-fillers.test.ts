/** @jest-environment node */
import {
  DEFAULT_MICRO_FILLERS,
  THINKING_FILLER_DELAY_MS,
  MicroFillerScheduler,
} from '../lib/twin/micro-fillers';

describe('MicroFillerScheduler', () => {
  beforeEach(() => {
    jest.useFakeTimers();
  });

  afterEach(() => {
    jest.useRealTimers();
  });

  it('plays a filler only after 700ms of THINKING and cancels on epoch change', () => {
    const played: Array<{ url: string; epoch: number }> = [];
    const scheduler = new MicroFillerScheduler({
      fillers: DEFAULT_MICRO_FILLERS,
      onPlay: (url, epoch) => played.push({ url, epoch }),
    });

    scheduler.scheduleThinking(1);
    jest.advanceTimersByTime(THINKING_FILLER_DELAY_MS - 50);
    expect(played).toHaveLength(0);

    jest.advanceTimersByTime(60);
    expect(played).toHaveLength(1);
    expect(played[0].epoch).toBe(1);

    // Cancelled before 700ms on new turn.
    scheduler.scheduleThinking(2);
    jest.advanceTimersByTime(300);
    scheduler.cancel(2);
    jest.advanceTimersByTime(600);
    expect(played).toHaveLength(1);
  });
});
