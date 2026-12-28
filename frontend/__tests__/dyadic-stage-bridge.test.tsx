/** @jest-environment jsdom */
import { renderHook, act } from '@testing-library/react';
import { useDyadicStageBridge } from '@/hooks/twin/useDyadicStageBridge';
import type { LipSyncFrame, PlaybackState } from '@/lib/twin/voice-bus';

const mockAnimator = {
  free: jest.fn(),
  push_arkit_override: jest.fn(),
  push_prosody: jest.fn(),
  push_visemes: jest.fn(),
  set_gaze_target: jest.fn(),
  set_mode: jest.fn(),
  set_mood: jest.fn(),
  set_reduced_motion: jest.fn(),
  tick: jest.fn(),
};

let frameCb: ((frame: LipSyncFrame) => void) | null = null;
let stateCb: ((state: PlaybackState) => void) | null = null;

const mockVoiceBus = {
  onFrame: jest.fn((cb: (frame: LipSyncFrame) => void) => {
    frameCb = cb;
    return () => {
      if (frameCb === cb) frameCb = null;
    };
  }),
  onPlaybackState: jest.fn((cb: (state: PlaybackState) => void) => {
    stateCb = cb;
    return () => {
      if (stateCb === cb) stateCb = null;
    };
  }),
  getActiveAudioStream: jest.fn(() => null),
};

jest.mock('@/lib/twin/voice-bus', () => ({
  VoiceBus: jest.fn(() => mockVoiceBus),
}));

jest.mock('@/lib/twin/wasm-loader', () => ({
  loadTwinCore: jest.fn(() =>
    Promise.resolve({
      Animator: jest.fn(() => mockAnimator),
      ExpressionTimeline: jest.fn(),
      Mode: { Idle: 0, Listening: 1, Thinking: 2, Speaking: 3, Singing: 4 },
      ARKIT_COUNT: 52,
      VISEME_COUNT: 15,
      OUTPUT_COUNT: 60,
    })
  ),
}));

describe('useDyadicStageBridge lip-sync state hygiene', () => {
  beforeEach(() => {
    jest.clearAllMocks();
    frameCb = null;
    stateCb = null;
  });

  it('clears ARKit song override when switching back to HeadAudio/phoneme speech and zeroes visemes on idle', async () => {
    renderHook(() =>
      useDyadicStageBridge({
        activePanel: 'none',
        callState: 'idle',
        isStreaming: false,
        isTyping: false,
        isSinging: false,
        mood: 'neutral',
      })
    );

    await act(async () => {
      await Promise.resolve();
      await Promise.resolve();
    });

    const arkit = new Float32Array(52);
    arkit[24] = 0.25;
    const visemes = new Float32Array(15);
    visemes[10] = 0.7;

    // 1. Song frame sets override_blend = 1
    act(() => {
      stateCb?.('singing');
      frameCb?.({ tMs: 100, source: 'arkit', visemes: new Float32Array(15), arkit, energy: 0.3 });
    });
    expect(mockAnimator.push_arkit_override).toHaveBeenLastCalledWith(100, arkit, 1);

    // 2. Subsequent VoiceBus HeadAudio speech frame MUST clear override_blend back to 0
    act(() => {
      stateCb?.('speaking');
      frameCb?.({ tMs: 200, source: 'headaudio', visemes, arkit: null, energy: 0.4 });
    });
    expect(mockAnimator.push_arkit_override).toHaveBeenLastCalledWith(
      200,
      expect.any(Float32Array),
      0
    );
    expect(mockAnimator.push_visemes).toHaveBeenLastCalledWith(200, visemes);

    // 3. Returning to idle zeroes visemes and prosody so mouth closes cleanly
    act(() => {
      stateCb?.('idle');
    });
    const lastVisemesCall = mockAnimator.push_visemes.mock.calls.at(-1);
    expect(Array.from(lastVisemesCall[1] as Float32Array).every((v) => v === 0)).toBe(true);
    const lastProsodyCall = mockAnimator.push_prosody.mock.calls.at(-1);
    expect(lastProsodyCall[1]).toBe(0);
  });
});
