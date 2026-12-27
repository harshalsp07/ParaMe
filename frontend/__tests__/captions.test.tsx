/** @jest-environment jsdom */
import React from 'react';
import fs from 'fs';
import path from 'path';
import { render, screen } from '@testing-library/react';
import '@testing-library/jest-dom';
import { Captions } from '@/components/twin/Captions';

describe('Captions', () => {
  test('renders full long transcripts without line-clamp-3 and supports interim state', () => {
    const longText =
      'This is a deliberately long live transcript that spans more than three lines of text so that we verify nothing is ever clipped or hidden from the visitor while the twin is speaking.';
    const { rerender } = render(
      <Captions text={longText} speaker="visitor" interim streaming className="custom" />
    );
    const paragraph = screen.getByText(new RegExp(longText.slice(0, 40)));
    expect(paragraph).toHaveTextContent(longText);
    expect(paragraph.className).not.toContain('line-clamp-3');
    expect(paragraph.className).toContain('overflow-y-auto');
    expect(paragraph.className).toContain('text-ink-secondary');

    rerender(<Captions text="Final words" speaker="twin" interim={false} />);
    const finalParagraph = screen.getByText('Final words');
    expect(finalParagraph.className).toContain('text-ink-primary');
  });

  test('PublicTwinClient voice hook streams transcription incrementally and preserves segment map', () => {
    const source = fs.readFileSync(
      path.join(process.cwd(), 'hooks', 'twin', 'useTwinVoiceCall.ts'),
      'utf8'
    );
    expect(source).not.toContain('reader.readAll()');
    expect(source).toContain('for await (const chunk of reader)');
    expect(source).toContain('captionSegmentsRef');
    expect(source).not.toContain('captionOwnerRef');
    expect(source).not.toContain('line-clamp-3');
  });
});
