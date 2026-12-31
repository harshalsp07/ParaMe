import React from 'react';
import { cn } from '@/lib/utils';

export interface BrandMarkProps {
  className?: string;
  size?: number;
}

/**
 * ParaMe twin-echo emblem: two interlocking parallel capsules representing
 * the original person ("Me") and their synchronized digital twin ("Para").
 */
export function BrandMark({ className, size = 28 }: BrandMarkProps) {
  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 32 32"
      fill="none"
      xmlns="http://www.w3.org/2000/svg"
      aria-hidden="true"
      className={cn('shrink-0', className)}
    >
      {/* Back echo / twin wave (vermilion signal) */}
      <path
        d="M17.5 6C23.299 6 28 10.4772 28 16C28 21.5228 23.299 26 17.5 26"
        stroke="var(--accent-signal)"
        strokeWidth="3.2"
        strokeLinecap="round"
      />
      <path
        d="M18 11.2C20.9 11.6 23 13.6 23 16C23 18.4 20.9 20.4 18 20.8"
        stroke="var(--accent-signal)"
        strokeWidth="2.1"
        strokeLinecap="round"
        strokeOpacity="0.82"
      />
      {/* Front anchor form / person silhouette */}
      <rect x="4" y="6" width="10.5" height="20" rx="5.25" fill="var(--ink-primary)" />
      {/* Aperture iris dot — live focal point */}
      <circle cx="9.25" cy="13.5" r="2.15" fill="var(--bg-void)" />
      {/* Subtle acoustic link line */}
      <path d="M9.25 19.5H13.5" stroke="var(--bg-void)" strokeWidth="1.9" strokeLinecap="round" />
    </svg>
  );
}

export interface BrandWordmarkProps {
  className?: string;
  markSize?: number;
  subtitle?: string;
}

export function BrandWordmark({ className, markSize = 26, subtitle }: BrandWordmarkProps) {
  return (
    <span className={cn('inline-flex items-center gap-2.5', className)}>
      <BrandMark size={markSize} />
      <span className="inline-flex flex-col leading-none">
        <span className="text-[15px] font-semibold tracking-[-0.03em] text-ink-primary">
          Para<span className="text-ink-secondary font-medium">Me</span>
        </span>
        {subtitle && (
          <span className="mt-1 font-mono text-[10px] uppercase tracking-[0.09em] text-ink-muted">
            {subtitle}
          </span>
        )}
      </span>
    </span>
  );
}
