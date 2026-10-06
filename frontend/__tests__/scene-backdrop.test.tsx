/** @jest-environment jsdom */
import React from 'react';
import { render, screen, fireEvent } from '@testing-library/react';
import '@testing-library/jest-dom';
import { SceneBackdrop } from '@/components/twin/SceneBackdrop';
import { ScenePicker } from '@/components/twin/ScenePicker';

describe('SceneBackdrop and ScenePicker', () => {
  it('renders Tier B studio backdrop WebP image matching active scene', () => {
    const { container } = render(<SceneBackdrop sceneId="warm_atelier" />);
    const img = container.querySelector('img');
    expect(img).not.toBeNull();
    expect(img?.getAttribute('src')).toBe('/images/scenes/warm-atelier.webp');
  });

  it('renders sentence-case scene pills and optional ambience toggle', () => {
    const onSelect = jest.fn();
    const onToggleAmbience = jest.fn();
    render(
      <ScenePicker
        activeSceneId="warm_atelier"
        onSelect={onSelect}
        ambienceEnabled={false}
        onToggleAmbience={onToggleAmbience}
      />
    );

    fireEvent.click(screen.getByRole('button', { name: /monsoon studio/i }));
    expect(onSelect).toHaveBeenCalledWith('monsoon_studio');

    const ambBtn = screen.getByRole('button', { name: /play room ambience/i });
    fireEvent.click(ambBtn);
    expect(onToggleAmbience).toHaveBeenCalledTimes(1);
  });
});
