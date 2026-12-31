'use client';

import React, { useEffect, useState } from 'react';
import { Moon, Sun } from 'lucide-react';
import { cn } from '@/lib/utils';

const THEME_STORAGE_KEY = 'parame:theme';

export type CaliperTheme = 'obsidian' | 'ceramic';

export function applyCaliperTheme(theme: CaliperTheme): void {
  if (typeof document === 'undefined') {
    return;
  }
  const root = document.documentElement;
  root.classList.add('theme-switching');
  if (theme === 'ceramic') {
    root.setAttribute('data-theme', 'ceramic');
    root.classList.remove('dark');
  } else {
    root.removeAttribute('data-theme');
    root.classList.add('dark');
  }
  // Force style recalc before removing the transition suppressor so all tokens snap cleanly.
  void root.offsetHeight;
  if (typeof window !== 'undefined' && typeof window.requestAnimationFrame === 'function') {
    window.requestAnimationFrame(() => root.classList.remove('theme-switching'));
  } else {
    root.classList.remove('theme-switching');
  }
  try {
    window.localStorage.setItem(THEME_STORAGE_KEY, theme);
  } catch {
    // Ignore storage quota errors in private browsing.
  }
}

export interface ThemeToggleProps {
  className?: string;
  compact?: boolean;
}

export function ThemeToggle({ className, compact = false }: ThemeToggleProps) {
  const [theme, setTheme] = useState<CaliperTheme>('obsidian');

  useEffect(() => {
    try {
      const saved = window.localStorage.getItem(THEME_STORAGE_KEY);
      if (saved === 'ceramic' || saved === 'obsidian') {
        setTheme(saved);
        applyCaliperTheme(saved);
        return;
      }
    } catch {
      // Ignore storage access errors.
    }
    const attr = document.documentElement.getAttribute('data-theme');
    setTheme(attr === 'ceramic' ? 'ceramic' : 'obsidian');
  }, []);

  const toggle = () => {
    const next: CaliperTheme = theme === 'obsidian' ? 'ceramic' : 'obsidian';
    setTheme(next);
    applyCaliperTheme(next);
  };

  return (
    <button
      type="button"
      onClick={toggle}
      aria-label={theme === 'obsidian' ? 'Switch to light theme' : 'Switch to dark theme'}
      title={theme === 'obsidian' ? 'Ceramic Lab (light)' : 'Obsidian Matte (dark)'}
      className={cn(
        'inline-flex items-center gap-1.5 rounded-[8px] border border-hairline bg-well px-2.5 py-1.5 text-[11px] font-medium text-ink-secondary transition-colors duration-150 ease-detent hover:border-strong hover:text-ink-primary',
        className
      )}
    >
      {theme === 'obsidian' ? (
        <Sun className="h-3.5 w-3.5 text-oxide" aria-hidden="true" />
      ) : (
        <Moon className="h-3.5 w-3.5 text-signal" aria-hidden="true" />
      )}
      {!compact && <span>{theme === 'obsidian' ? 'Ceramic' : 'Obsidian'}</span>}
    </button>
  );
}
