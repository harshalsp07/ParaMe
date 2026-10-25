/** @jest-environment jsdom */
import React from 'react';
import { render, screen, fireEvent } from '@testing-library/react';
import '@testing-library/jest-dom';
import { StudioModeToggle } from '@/components/dashboard/StudioModeToggle';
import { LaunchReadinessStrip } from '@/components/dashboard/LaunchReadinessStrip';

describe('Simple / Pro Studio progressive disclosure toggle', () => {
  beforeEach(() => {
    window.localStorage.clear();
  });

  it('defaults to Simple mode and switches cleanly to Pro Studio', () => {
    render(<StudioModeToggle />);
    const simpleBtn = screen.getByRole('button', { name: /simple/i });
    const proBtn = screen.getByRole('button', { name: /pro/i });

    expect(simpleBtn).toHaveAttribute('aria-pressed', 'true');
    expect(proBtn).toHaveAttribute('aria-pressed', 'false');

    fireEvent.click(proBtn);
    expect(proBtn).toHaveAttribute('aria-pressed', 'true');
    expect(window.localStorage.getItem('parame:studio-mode')).toBe('pro');
  });
});

describe('LaunchReadinessStrip', () => {
  it('displays completion percentage and links to missing steps', () => {
    render(
      <LaunchReadinessStrip
        handle="harshal"
        hasFace={true}
        hasVoice={false}
        memoriesCount={5}
        isPublic={true}
      />
    );
    expect(screen.getByText('80%')).toBeInTheDocument();
    expect(screen.getByText('4 of 5 setup steps complete')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: /voice model active/i })).toHaveAttribute(
      'href',
      '/dashboard/voice'
    );
  });
});
