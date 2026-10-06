/** @jest-environment jsdom */
import React from 'react';
import { fireEvent, render, screen } from '@testing-library/react';
import '@testing-library/jest-dom';
import { NoiseModePill } from '../components/twin/NoiseModePill';

describe('NoiseModePill', () => {
  it('renders 3-way selector and dispatches mode changes', () => {
    const onChange = jest.fn();
    render(
      <NoiseModePill
        mode="auto"
        onChange={onChange}
        ambientDb={-42}
        pttActive={false}
      />
    );

    expect(screen.getByRole('button', { name: /auto/i })).toHaveAttribute('aria-pressed', 'true');
    fireEvent.click(screen.getByRole('button', { name: /noisy room/i }));
    expect(onChange).toHaveBeenCalledWith('noisy_room');

    fireEvent.click(screen.getByRole('button', { name: /hold-to-talk/i }));
    expect(onChange).toHaveBeenCalledWith('push_to_talk');
  });

  it('shows echo warning when flagged', () => {
    render(
      <NoiseModePill
        mode="noisy_room"
        onChange={jest.fn()}
        echoWarning={true}
      />
    );
    expect(screen.getByText(/echo detected/i)).toBeInTheDocument();
  });
});
