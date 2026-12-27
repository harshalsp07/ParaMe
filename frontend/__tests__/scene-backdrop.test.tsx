/** @jest-environment jsdom */
import React from 'react';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import '@testing-library/jest-dom';
import { SceneBackdrop } from '@/components/twin/SceneBackdrop';
import { ScenePicker } from '@/components/twin/ScenePicker';

describe('SceneBackdrop and ScenePicker', () => {
  const originalGetContext = HTMLCanvasElement.prototype.getContext;

  beforeEach(() => {
    jest.spyOn(HTMLCanvasElement.prototype, 'getContext').mockReturnValue(null);
  });

  afterEach(() => {
    jest.restoreAllMocks();
    HTMLCanvasElement.prototype.getContext = originalGetContext;
  });

  it('renders Tier B studio backdrop WebP image matching active scene', () => {
    const { container } = render(<SceneBackdrop sceneId="warm_atelier" />);
    const img = container.querySelector('img');
    expect(img).not.toBeNull();
    expect(img?.getAttribute('src')).toBe('/images/scenes/warm-atelier.webp');
    const host = screen.getByTestId('scene-backdrop');
    expect(host).toHaveAttribute('data-custom-room', 'false');
  });

  it('mounts custom .spz room backdrop and falls back cleanly on fetch error', async () => {
    const prevFetch = global.fetch;
    global.fetch = jest.fn(async () => ({ ok: false, status: 404 })) as unknown as typeof fetch;
    try {
      render(
        <SceneBackdrop
          sceneId="warm_atelier"
          customRoom={{
            id: 'r-1',
            name: 'Sunlit Loft',
            format: 'spz',
            splat_url: 'https://cdn.example.com/scenes/harshal/loft.spz',
          }}
        />
      );
      const host = screen.getByTestId('scene-backdrop');
      expect(host).toHaveAttribute('data-custom-room', 'true');
      await waitFor(() => {
        expect(host).toHaveAttribute('data-custom-room-status', 'idle');
      });
    } finally {
      global.fetch = prevFetch;
    }
  });

  it('renders sentence-case scene pills, creator custom room chip, and ambience toggle', () => {
    const onSelect = jest.fn();
    const onSelectCustomRoom = jest.fn();
    const onToggleAmbience = jest.fn();
    render(
      <ScenePicker
        activeSceneId="warm_atelier"
        customRoom={{
          id: 'r-1',
          name: 'Sunlit Loft',
          format: 'sog',
          splat_url: 'https://cdn.example.com/scenes/harshal/loft.sog',
        }}
        customRoomActive
        onSelectCustomRoom={onSelectCustomRoom}
        onSelect={onSelect}
        ambienceEnabled={false}
        onToggleAmbience={onToggleAmbience}
      />
    );

    const customBtn = screen.getByRole('button', { name: /sunlit loft/i });
    expect(customBtn).toHaveAttribute('aria-pressed', 'true');
    fireEvent.click(customBtn);
    expect(onSelectCustomRoom).toHaveBeenCalledTimes(1);

    fireEvent.click(screen.getByRole('button', { name: /monsoon studio/i }));
    expect(onSelect).toHaveBeenCalledWith('monsoon_studio');

    const ambBtn = screen.getByRole('button', { name: /play room ambience/i });
    fireEvent.click(ambBtn);
    expect(onToggleAmbience).toHaveBeenCalledTimes(1);
  });
});
