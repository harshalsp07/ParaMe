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
        'w-full border border-hairline bg-[color-mix(in_srgb,var(--bg-void)_84%,transparent)] px-4 py-2.5 backdrop-blur-md rounded-[var(--radius-control)] shadow-[0_8px_24px_rgba(0,0,0,0.45)]',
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
        <p className="line-clamp-3 text-[14px] leading-relaxed text-ink-primary">
          {trimmed}
          {streaming && (
            <span
              aria-hidden="true"
              className="ml-1 inline-block h-3.5 w-[2px] align-middle bg-signal"
            />
          )}
        </p>
      </div>
    </div>
  );
}
