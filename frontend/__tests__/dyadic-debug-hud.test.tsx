/** @jest-environment jsdom */
import '@testing-library/jest-dom';
import fs from 'fs';
import path from 'path';
import React from 'react';
import { fireEvent, render, screen } from '@testing-library/react';
import { DyadicDebugHud } from '@/components/twin/DyadicDebugHud';
import { DYADIC_MODE } from '@/lib/dyadic-brain/config';

const BANNED_TOKENS = [
  'd4af37', 'f5d77f', 'amber-', 'gold',
  'blue-', 'indigo-', 'violet-', 'purple-', 'cyan-', 'fuchsia-', 'slate-',
];

describe('DyadicDebugHud', () => {
  it('toggles open and renders live telemetry', () => {
    const bs = new Float32Array(52);
    bs[24] = 0.65;
    render(
      React.createElement(DyadicDebugHud, {
        telemetry: {
          active: true,
          backend: 'webgpu',
          mode: DYADIC_MODE.LISTENING,
          fps: 60,
          inferenceMs: 1.42,
          emotionProbs: new Float32Array([0.2, 0.5, 0.1, 0, 0.1, 0.1]),
          vadProb: 0.88,
          eotProb: 0.31,
          backchannelProb: 0.44,
          blendshapes: bs,
          error: null,
        },
      })
    );

    const toggle = screen.getByRole('button', { name: /DYADIC · WEBGPU/i });
    expect(toggle).toHaveTextContent('1.42 MS');
    fireEvent.click(toggle);

    const region = screen.getByRole('region', { name: 'Dyadic Brain Debug HUD' });
    expect(region).toHaveTextContent('m=1 LISTEN');
    expect(region).toHaveTextContent('0.88');
    expect(region).toHaveTextContent('0.31');
    expect(region).toHaveTextContent('0.44');
    expect(region).toHaveTextContent('jawOpen');
  });

  it('uses zero banned design tokens', () => {
    const src = fs
      .readFileSync(path.resolve(__dirname, '../components/twin/DyadicDebugHud.tsx'), 'utf8')
      .toLowerCase();
    for (const token of BANNED_TOKENS) {
      expect(src).not.toContain(token);
    }
  });
});
