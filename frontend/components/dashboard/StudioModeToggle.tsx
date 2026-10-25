'use client';

import React, { useEffect, useState } from 'react';
import { Sliders, Sparkles } from 'lucide-react';
import { cn } from '@/lib/utils';

export type StudioMode = 'simple' | 'pro';
const STORAGE_KEY = 'parame:studio-mode';
const EVENT_NAME = 'parame:studio-mode-change';

export function useStudioMode(): [StudioMode, (next: StudioMode) => void] {
  const [mode, setMode] = useState<StudioMode>('simple');

  useEffect(() => {
    try {
      const saved = window.localStorage.getItem(STORAGE_KEY);
      if (saved === 'pro' || saved === 'simple') setMode(saved);
    } catch {
      // Ignore unavailable storage.
    }
    const handler = (ev: Event) => {
      const detail = (ev as CustomEvent<StudioMode>).detail;
      if (detail === 'pro' || detail === 'simple') setMode(detail);
    };
    window.addEventListener(EVENT_NAME, handler);
    return () => window.removeEventListener(EVENT_NAME, handler);
  }, []);

  const update = (next: StudioMode) => {
    setMode(next);
    try {
      window.localStorage.setItem(STORAGE_KEY, next);
      window.dispatchEvent(new CustomEvent<StudioMode>(EVENT_NAME, { detail: next }));
    } catch {
      // Ignore unavailable storage.
    }
  };

  return [mode, update];
}

export function StudioModeToggle({ className }: { className?: string }) {
  const [mode, setMode] = useStudioMode();

  return (
    <div
      role="group"
      aria-label="Interface complexity mode"
      className={cn(
        'grid grid-cols-2 rounded-[8px] border border-hairline bg-well p-0.5',
        className
      )}
    >
      <button
        type="button"
        onClick={() => setMode('simple')}
        aria-pressed={mode === 'simple'}
        className={cn(
          'flex items-center justify-center gap-1 rounded-[6px] px-2 py-1 font-mono text-[10px] uppercase tracking-[0.06em] transition-colors',
          mode === 'simple'
            ? 'bg-raised text-ink-primary font-semibold'
            : 'text-ink-muted hover:text-ink-secondary'
        )}
      >
        <Sparkles className="h-3 w-3" aria-hidden="true" />
        <span>Simple</span>
      </button>
      <button
        type="button"
        onClick={() => setMode('pro')}
        aria-pressed={mode === 'pro'}
        className={cn(
          'flex items-center justify-center gap-1 rounded-[6px] px-2 py-1 font-mono text-[10px] uppercase tracking-[0.06em] transition-colors',
          mode === 'pro'
            ? 'bg-signal text-signal-ink font-semibold'
            : 'text-ink-muted hover:text-ink-secondary'
        )}
      >
        <Sliders className="h-3 w-3" aria-hidden="true" />
        <span>Pro</span>
      </button>
    </div>
  );
}
