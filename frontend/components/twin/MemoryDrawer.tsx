'use client';

import * as React from 'react';
import { X, ArrowUpRight } from 'lucide-react';
import type { MemoryRecord } from '@/lib/api';
import { cn } from '@/lib/utils';
import { buildMemoryPromptLabel } from './MemoryCard';

export interface MemoryDrawerProps {
  memories: MemoryRecord[];
  loading?: boolean;
  onAsk: (prompt: string) => void;
  onClose: () => void;
  className?: string;
}

export function MemoryDrawer({
  memories,
  loading = false,
  onAsk,
  onClose,
  className,
}: MemoryDrawerProps) {
  return (
    <section
      aria-label="Public memories"
      className={cn(
        'flex h-full min-h-[280px] flex-col overflow-hidden bg-chassis',
        className
      )}
    >
      <header className="flex items-center justify-between border-b border-hairline px-4 py-3">
        <div className="flex items-center gap-2">
          <span className="caliper-label text-ink-primary">MEMORIES</span>
          <span className="rounded-[var(--radius-badge)] bg-well px-1.5 py-0.5 font-mono text-[10px] tabular-nums text-oxide">
            {memories.length}
          </span>
        </div>
        <button
          type="button"
          onClick={onClose}
          aria-label="Close memories"
          className="inline-flex h-7 w-7 items-center justify-center rounded-[var(--radius-badge)] border border-hairline text-ink-secondary transition-colors duration-150 ease-detent hover:border-strong hover:text-ink-primary"
        >
          <X className="h-3.5 w-3.5" aria-hidden="true" />
        </button>
      </header>

      <div className="flex-1 overflow-y-auto overscroll-contain p-4">
        {loading ? (
          <div className="py-12 text-center font-mono text-[11px] uppercase tracking-[0.08em] text-ink-muted">
            Loading memories…
          </div>
        ) : memories.length === 0 ? (
          <div className="flex h-full flex-col items-center justify-center gap-2 py-12 text-center">
            <span className="caliper-label">NO MEMORIES YET</span>
            <p className="max-w-xs text-[13px] text-ink-secondary">
              As you talk or type, recalled moments and photos will appear here so you can revisit them.
            </p>
          </div>
        ) : (
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
            {memories.map((memory) => {
              const prompt = buildMemoryPromptLabel(memory);
              return (
                <article
                  key={memory.id}
                  className="overflow-hidden rounded-[var(--radius-control)] border border-hairline bg-well transition-colors duration-150 ease-detent hover:border-strong"
                >
                  {memory.image_url && (
                    <div className="aspect-[16/10] w-full overflow-hidden bg-void">
                      {/* eslint-disable-next-line @next/next/no-img-element */}
                      <img
                        src={memory.image_url}
                        alt={memory.caption || 'Memory photo'}
                        width={640}
                        height={400}
                        className="h-full w-full object-cover"
                      />
                    </div>
                  )}
                  <div className="space-y-2 p-3">
                    {memory.date && (
                      <div className="font-mono text-[10px] uppercase tracking-[0.08em] tabular-nums text-ink-muted">
                        {memory.date}
                      </div>
                    )}
                    <p className="text-[12px] leading-relaxed text-ink-secondary">
                      {memory.caption || 'Shared moment'}
                    </p>
                    <button
                      type="button"
                      onClick={() => onAsk(`${prompt}?`)}
                      className="inline-flex items-center gap-1 font-mono text-[10px] uppercase tracking-[0.06em] text-signal hover:text-signal-hover"
                    >
                      <span>{prompt}</span>
                      <ArrowUpRight className="h-3 w-3" aria-hidden="true" />
                    </button>
                  </div>
                </article>
              );
            })}
          </div>
        )}
      </div>
    </section>
  );
}
