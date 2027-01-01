/** @jest-environment jsdom */
import React from 'react';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import '@testing-library/jest-dom';
import {
  createStageAnimator,
  parseArkitTrackPayload,
  sampleArkitTrack,
} from '@/lib/twin/stage-media';
import { PostcardPlayer } from '@/components/twin/PostcardPlayer';
import { DualTwinStage } from '@/components/twin/DualTwinStage';

jest.mock('@/components/twin/TwinStage', () => ({
  TwinStage: ({ alt, mode, framing, sceneId }: { alt?: string; mode: string; framing?: string; sceneId?: string }) => (
    <div data-testid="mock-twin-stage" data-mode={mode} data-framing={framing} data-scene={sceneId}>
      {alt}
    </div>
  ),
}));

describe('stage-media, PostcardPlayer, and DualTwinStage', () => {
  test('parses and samples ARKit-52 array and object tracks and drives animator', () => {
    const arrTrack = parseArkitTrackPayload({
      fps: 25,
      frames: [new Array(52).fill(0).map((_, i) => (i === 24 ? 0.6 : 0))],
    });
    expect(arrTrack).not.toBeNull();
    expect(arrTrack?.fps).toBe(25);
    const out60 = new Float32Array(60);
    const energy = sampleArkitTrack(arrTrack!, 0, out60);
    expect(out60[24]).toBeCloseTo(0.6, 5);
    expect(energy).toBeCloseTo(0.6, 5);

    const objTrack = parseArkitTrackPayload([{ jawOpen: 0.4, mouthSmileLeft: 0.5 }]);
    expect(objTrack).not.toBeNull();
    const anim = createStageAnimator(() => ({
      modeId: 3,
      timeMs: 0,
      playing: true,
      track: objTrack,
    }));
    const frame = new Float32Array(60);
    anim.tick(500, frame);
    expect(frame[24]).toBeCloseTo(0.4, 5);
    expect(frame[43]).toBeCloseTo(0.5, 5);
  });

  test('PostcardPlayer renders a real TwinStage with director controls and remix flow', async () => {
    global.fetch = jest.fn().mockResolvedValue({
      ok: true,
      json: async () => ({ remix_count: 4 }),
    }) as unknown as typeof fetch;

    render(
      <PostcardPlayer
        postcardId="pc-1234"
        title="Studio Hello"
        handle="harshal"
        displayName="Harshal Patel"
        durationMs={6000}
        initialRemixCount={3}
        apiBaseUrl="https://api.test"
      />
    );

    const stage = screen.getByTestId('mock-twin-stage');
    expect(stage).toHaveTextContent('Harshal Patel 3D postcard');
    expect(stage).toHaveAttribute('data-mode', 'idle');

    fireEvent.click(screen.getByRole('button', { name: /play postcard/i }));
    expect(stage).toHaveAttribute('data-mode', 'speaking');

    fireEvent.click(screen.getByRole('button', { name: /remix with your twin/i }));
    await waitFor(() => expect(screen.getByText('4')).toBeInTheDocument());
  });

  test('DualTwinStage renders two real TwinStages and arbitrates turns', async () => {
    global.fetch = jest.fn().mockResolvedValue({
      ok: true,
      json: async () => ({
        done: false,
        turn_index: 1,
        speaker: 'guest',
        handle: 'maya',
        stereo_pan: 0.35,
      }),
    }) as unknown as typeof fetch;

    render(
      <DualTwinStage
        stageId="st-12345678"
        hostHandle="harshal"
        guestHandle="maya"
        topic="AI Design"
        mode="debate"
        turnCap={6}
        apiBaseUrl="https://api.test"
      />
    );

    const stages = screen.getAllByTestId('mock-twin-stage');
    expect(stages).toHaveLength(2);
    expect(stages[0]).toHaveAttribute('data-mode', 'speaking');
    expect(stages[1]).toHaveAttribute('data-mode', 'listening');

    fireEvent.click(screen.getByRole('button', { name: /advance turn/i }));
    await waitFor(() => expect(stages[1]).toHaveAttribute('data-mode', 'speaking'));
    expect(stages[0]).toHaveAttribute('data-mode', 'listening');
    expect(screen.getByText(/#1 · @maya \(\+0.35\)/i)).toBeInTheDocument();
  });
});
