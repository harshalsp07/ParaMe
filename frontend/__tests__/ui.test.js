/** @jest-environment jsdom */
import React from 'react';
import { render, screen } from '@testing-library/react';
import { Button } from '@/components/ui/button';
import { Badge } from '@/components/ui/badge';
import { Card } from '@/components/ui/card';
import { Input } from '@/components/ui/input';
import { cn } from '@/lib/utils';

describe('cn()', () => {
  it('merges class names', () => {
    const result = cn('px-4', 'py-2', undefined, false, 'rounded');
    expect(result).toBe('px-4 py-2 rounded');
  });

  it('resolves tailwind conflicts', () => {
    const result = cn('px-4', 'px-8');
    expect(result).toBe('px-8');
  });
});

describe('CALIPER UI primitives', () => {
  it('renders Button with signal primary variant by default and no rounded-full', () => {
    render(<Button>Click me</Button>);
    const btn = screen.getByRole('button', { name: /click me/i });
    expect(btn).toBeInTheDocument();
    expect(btn.className).toContain('bg-signal');
    expect(btn.className).toContain('rounded-control');
    expect(btn.className).not.toContain('rounded-full');
    expect(btn.className).not.toContain('amber-');
  });

  it('renders Button ghost variant with CALIPER border tokens', () => {
    render(<Button variant="ghost">Ghost</Button>);
    const btn = screen.getByRole('button', { name: /ghost/i });
    expect(btn.className).toContain('border-strong');
    expect(btn.className).toContain('text-ink-primary');
  });

  it('renders Badge, Card, and Input with CALIPER tokens and no rounded-full', () => {
    render(
      <Card data-testid="card">
        <Badge data-testid="badge" variant="success">Live</Badge>
        <Input data-testid="input" placeholder="Handle" />
      </Card>
    );
    expect(screen.getByTestId('card').className).toContain('bg-chassis');
    expect(screen.getByTestId('card').className).toContain('rounded-card');
    expect(screen.getByTestId('badge').className).toContain('rounded-badge');
    expect(screen.getByTestId('badge').className).not.toContain('rounded-full');
    expect(screen.getByTestId('input').className).toContain('rounded-control');
    expect(screen.getByTestId('input').className).not.toContain('amber-');
  });
});
