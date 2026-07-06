import * as React from 'react';
import { cn } from '@/lib/utils';

export interface ReticleFrameProps extends React.HTMLAttributes<HTMLDivElement> {
  active?: boolean;
  className?: string;
  children: React.ReactNode;
}

export function ReticleFrame({
  active = false,
  className,
  children,
  ...props
}: ReticleFrameProps) {
  const tickColor = active
    ? 'border-[var(--accent-signal)]'
    : 'border-[var(--border-strong)]';

  return (
    <div className={cn('relative', className)} {...props}>
      <span
        aria-hidden="true"
        className={cn(
          'pointer-events-none absolute top-0 left-0 z-10 h-[10px] w-[10px] border-t border-l transition-colors duration-150 ease-detent',
          tickColor
        )}
      />
      <span
        aria-hidden="true"
        className={cn(
          'pointer-events-none absolute top-0 right-0 z-10 h-[10px] w-[10px] border-t border-r transition-colors duration-150 ease-detent',
          tickColor
        )}
      />
      <span
        aria-hidden="true"
        className={cn(
          'pointer-events-none absolute bottom-0 left-0 z-10 h-[10px] w-[10px] border-b border-l transition-colors duration-150 ease-detent',
          tickColor
        )}
      />
      <span
        aria-hidden="true"
        className={cn(
          'pointer-events-none absolute bottom-0 right-0 z-10 h-[10px] w-[10px] border-b border-r transition-colors duration-150 ease-detent',
          tickColor
        )}
      />
      {children}
    </div>
  );
}
