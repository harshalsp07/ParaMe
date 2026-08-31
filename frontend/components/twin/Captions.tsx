'use client';

import * as React from 'react';
import { cn } from '@/lib/utils';

export interface CaptionsProps {
  text: string;
  speaker?: 'twin' | 'visitor' | null;
  streaming?: boolean;
  interim?: boolean;
  className?: string;
}

export function Captions({
  text,
  speaker = 'twin',
  streaming = false,
  interim = false,
  className,
}: CaptionsProps) {
  const trimmed = text.trim();
  const bodyRef = React.useRef<HTMLParagraphElement | null>(null);

  React.useEffect(() => {
    const el = bodyRef.current;
    if (el && typeof el.scrollHeight === 'number') {
      el.scrollTop = el.scrollHeight;
    }
  }, [trimmed]);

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
        <p
          ref={bodyRef}
          className={cn(
            'max-h-[28vh] overflow-y-auto whitespace-pre-wrap break-words pr-1 text-[14px] leading-relaxed transition-colors duration-150',
            interim ? 'text-ink-secondary' : 'text-ink-primary'
          )}
        >
          {trimmed}
          {(streaming || interim) && (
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
