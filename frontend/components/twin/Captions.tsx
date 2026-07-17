'use client';

import * as React from 'react';
import { cn } from '@/lib/utils';

export interface CaptionsProps {
  text: string;
  speaker?: 'twin' | 'visitor' | null;
  streaming?: boolean;
  className?: string;
}

export function Captions({
  text,
  speaker = 'twin',
  streaming = false,
  className,
}: CaptionsProps) {
  const trimmed = text.trim();
  if (!trimmed) {
    return null;
  }

  return (
    <div
      role="status"
      aria-live="polite"
      aria-atomic="false"
      className={cn(
        'w-full border border-hairline bg-[color-mix(in_srgb,var(--bg-chassis)_95%,transparent)] px-4 py-2.5 rounded-[var(--radius-control)]',
        className
      )}
    >
      <div className="flex items-start gap-2.5">
        <span
          className={cn(
            'mt-0.5 shrink-0 font-mono text-[10px] uppercase tracking-[0.08em]',
            speaker === 'visitor' ? 'text-oxide' : 'text-signal'
          )}
        >
          {speaker === 'visitor' ? 'YOU' : 'TWIN'}
        </span>
        <p className="text-[13px] leading-relaxed text-ink-primary">
          {trimmed}
          {streaming && (
            <span
              aria-hidden="true"
              className="ml-1 inline-block h-3 w-[2px] align-middle bg-signal"
            />
          )}
        </p>
      </div>
    </div>
  );
}
