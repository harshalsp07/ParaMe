/** @jest-environment jsdom */
import React from 'react';
import { render, screen, fireEvent } from '@testing-library/react';
import '@testing-library/jest-dom';
import { MemoryGraphView } from '@/components/memory/MemoryGraphView';
import { ConsolidateDialog } from '@/components/memory/ConsolidateDialog';
import { ThemeToggle } from '@/components/ThemeToggle';

describe('Memory OS UI components & ThemeToggle', () => {
  beforeEach(() => {
    window.localStorage.clear();
    document.documentElement.removeAttribute('data-theme');
  });

  it('renders MemoryGraphView nodes and selects node details', () => {
    render(
      <MemoryGraphView
        nodes={[
          {
            id: 'n1',
            label: 'Ship honest software',
            memory_type: 'core_value',
            is_pinned: true,
            salience: 0.95,
            entity_tags: ['craft'],
            visibility: 'public',
            expired: false,
          },
          {
            id: 'n2',
            label: 'Built voice agent in Pune',
            memory_type: 'experience',
            is_pinned: false,
            salience: 0.7,
            entity_tags: ['audio'],
            visibility: 'public',
            expired: false,
          },
        ]}
        edges={[
          { id: 'e1', source: 'n1', target: 'n2', relation: 'supports', expired: false },
        ]}
      />
    );

    const node = screen.getByRole('button', { name: /core_value: Ship honest software/i });
    fireEvent.click(node);
    expect(screen.getByText('Pinned')).toBeInTheDocument();
    expect(screen.getByText('#craft')).toBeInTheDocument();
    expect(screen.getByText(/Connections: 1/i)).toBeInTheDocument();
  });

  it('renders ConsolidateDialog with pinned immunity notice and apply callback', async () => {
    const onApply = jest.fn(() => Promise.resolve());
    render(
      <ConsolidateDialog
        open
        loading={false}
        error={null}
        plan={{
          dry_run: true,
          proposed_scenes: [
            {
              title: 'Voice Sprint',
              summary: 'Notes from voice work',
              entity_tags: ['audio'],
              member_count: 3,
              member_ids: ['a', 'b', 'c'],
            },
          ],
          duplicate_candidates: [],
          decay_candidates: [],
        }}
        onClose={jest.fn()}
        onApply={onApply}
      />
    );

    expect(screen.getByText(/immune to merging and decay/i)).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: /apply selected/i }));
    await screen.findByText(/immune to merging and decay/i);
    expect(onApply).toHaveBeenCalledWith({
      apply_clusters: true,
      merge_pairs: [],
      expire_ids: [],
    });
  });

  it('toggles Obsidian Matte and Ceramic Lab themes', () => {
    render(<ThemeToggle />);
    const btn = screen.getByRole('button', { name: /switch to light theme/i });
    fireEvent.click(btn);
    expect(document.documentElement.getAttribute('data-theme')).toBe('ceramic');
    expect(window.localStorage.getItem('parame:theme')).toBe('ceramic');

    fireEvent.click(screen.getByRole('button', { name: /switch to dark theme/i }));
    expect(document.documentElement.getAttribute('data-theme')).toBeNull();
    expect(window.localStorage.getItem('parame:theme')).toBe('obsidian');
  });
});
