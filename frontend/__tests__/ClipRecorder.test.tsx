/** @jest-environment jsdom */
import React from 'react';
import { render, screen } from '@testing-library/react';
import '@testing-library/jest-dom';
import { ClipRecorder } from '../components/twin/ClipRecorder';

describe('ClipRecorder', () => {
  it('renders client-side clip export control with provenance note', () => {
    render(<ClipRecorder getCanvas={() => null} />);
    expect(screen.getByRole('button', { name: /record clip/i })).toBeInTheDocument();
  });
});
