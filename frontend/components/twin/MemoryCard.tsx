'use client';

import * as React from 'react';
import { X, ArrowUpRight } from 'lucide-react';
import type { MemoryRecord } from '@/lib/api';
import { cn } from '@/lib/utils';

export interface MemoryCardProps {
  memory: MemoryRecord;
  onAsk: (prompt: string) => void;
  onDismiss: () => void;
  className?: string;
}

export function buildMemoryPromptLabel(memory: MemoryRecord): string {
  const shortCaption = memory.caption.trim().split(/[.!?]/)[0]?.slice(0, 28).trim();
  const year = memory.date ? memory.date.match(/\d{4}/)?.[0] : undefined;
  const shortYear = year ? ` '${year.slice(2)}` : '';
  if (shortCaption) {
    return `Ask about ${shortCaption}${shortYear && !shortCaption.includes(year ?? '') ? shortYear : ''}`;
  }
  return 'Ask about this memory';
}

export function MemoryCard({
  memory,
  onAsk,
  onDismiss,
  className,
}: MemoryCardProps) {
  const promptLabel = buildMemoryPromptLabel(memory);

  return (
    <aside
      aria-label="Recalled memory"
      className={cn(
        'group w-60 overflow-hidden rounded-[var(--radius-card)] border border-strong bg-chassis transition-opacity duration-150 ease-detent',
        className
      )}
    >
      <div className="relative aspect-[4/3] w-full overflow-hidden bg-well">
        {memory.image_url ? (
          // eslint-disable-next-line @next/next/no-img-element
          <img
            src={memory.image_url}
            alt={memory.caption || 'Recalled memory photo'}
            width={480}
            height={360}
            className="h-full w-full object-cover"
          />
        ) : (
          <div className="flex h-full w-full items-center justify-center caliper-dot-grid px-4 text-center">
            <span className="caliper-label">MEMORY LOG</span>
          </div>
        )}

        <button
          type="button"
          onClick={onDismiss}
          aria-label="Dismiss memory card"
          className="absolute right-2 top-2 inline-flex h-8 w-8 items-center justify-center rounded-[var(--radius-badge)] border border-strong bg-[var(--scrim-surface)] text-ink-secondary transition-colors duration-150 ease-detent hover:text-ink-primary"
        >
          <X className="h-3.5 w-3.5" aria-hidden="true" />
        </button>

        <div className="absolute inset-x-2 bottom-2 opacity-0 transition-opacity duration-150 ease-detent group-hover:opacity-100 group-focus-within:opacity-100">
          <button
            type="button"
            onClick={() => onAsk(`${promptLabel}?`)}
            className="inline-flex w-full items-center justify-between gap-1.5 rounded-[var(--radius-badge)] border border-[color-mix(in_srgb,var(--accent-signal)_60%,transparent)] bg-[color-mix(in_srgb,var(--bg-void)_90%,transparent)] px-2.5 py-1.5 font-mono text-[10px] uppercase tracking-[0.06em] text-ink-primary hover:bg-signal hover:text-signal-ink"
          >
            <span className="truncate">{promptLabel}</span>
            <ArrowUpRight className="h-3 w-3 shrink-0" aria-hidden="true" />
          </button>
        </div>
      </div>

      <div className="space-y-1 p-3">
        <div className="flex items-center justify-between gap-2">
          <span className="font-mono text-[10px] uppercase tracking-[0.08em] text-oxide">
            MEMORY
          </span>
          {memory.date && (
            <span className="font-mono text-[10px] tabular-nums text-ink-muted">
              {memory.date}
            </span>
          )}
        </div>
        <p className="line-clamp-2 text-[12px] leading-snug text-ink-secondary">
          {memory.caption || 'Shared photo memory'}
        </p>
      </div>
    </aside>
  );
}
