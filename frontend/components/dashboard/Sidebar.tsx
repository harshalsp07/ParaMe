'use client';

import React, { useState } from 'react';
import Link from 'next/link';
import { UserButton } from '@clerk/nextjs';
import {
  Activity,
  Bot,
  Camera,
  Database,
  ExternalLink,
  Menu,
  Mic,
  Music2,
  Sliders,
  X,
} from 'lucide-react';
import { cn } from '@/lib/utils';

export type DashboardSection =
  | 'overview'
  | 'face'
  | 'voice'
  | 'memories'
  | 'personality'
  | 'songs'
  | 'channels';

interface NavItem {
  id: DashboardSection;
  label: string;
  href: string;
  icon: React.ComponentType<{ className?: string }>;
  inlineTab?: 'overview' | 'personality' | 'channels';
}

const NAV_ITEMS: NavItem[] = [
  { id: 'overview', label: 'Overview', href: '/dashboard', icon: Activity, inlineTab: 'overview' },
  { id: 'face', label: 'Face Studio', href: '/dashboard/face', icon: Camera },
  { id: 'voice', label: 'Voice Studio', href: '/dashboard/voice', icon: Mic },
  { id: 'memories', label: 'Memory Vault', href: '/dashboard/memories', icon: Database },
  {
    id: 'personality',
    label: 'Personality',
    href: '/dashboard?tab=personality',
    icon: Sliders,
    inlineTab: 'personality',
  },
  { id: 'songs', label: 'Songs', href: '/dashboard/songs', icon: Music2 },
  {
    id: 'channels',
    label: 'Channels',
    href: '/dashboard?tab=channels',
    icon: Bot,
    inlineTab: 'channels',
  },
];

export interface SidebarProps {
  active: DashboardSection;
  handle?: string | null;
  email?: string | null;
  onSelectTab?: (tab: 'overview' | 'personality' | 'channels') => void;
}

export function Sidebar({ active, handle, email, onSelectTab }: SidebarProps) {
  const [mobileOpen, setMobileOpen] = useState(false);

  const renderNavLink = (item: NavItem) => {
    const Icon = item.icon;
    const isActive = active === item.id;
    const baseClasses = cn(
      'flex w-full items-center gap-2.5 rounded-[8px] border px-3 py-2 text-[12px] font-medium transition-colors duration-150 ease-detent',
      isActive
        ? 'border-signal bg-signal-wash text-ink-primary'
        : 'border-transparent text-ink-secondary hover:border-hairline hover:bg-raised hover:text-ink-primary'
    );

    if (item.inlineTab && onSelectTab) {
      return (
        <button
          key={item.id}
          type="button"
          onClick={() => {
            onSelectTab(item.inlineTab!);
            setMobileOpen(false);
          }}
          aria-current={isActive ? 'page' : undefined}
          className={baseClasses}
        >
          <Icon className={cn('h-4 w-4 shrink-0', isActive ? 'text-signal' : 'text-ink-muted')} />
          <span className="truncate">{item.label}</span>
          {isActive && (
            <span className="ml-auto h-1.5 w-1.5 rounded-[2px] bg-signal" aria-hidden="true" />
          )}
        </button>
      );
    }

    return (
      <Link
        key={item.id}
        href={item.href}
        onClick={() => setMobileOpen(false)}
        aria-current={isActive ? 'page' : undefined}
        className={baseClasses}
      >
        <Icon className={cn('h-4 w-4 shrink-0', isActive ? 'text-signal' : 'text-ink-muted')} />
        <span className="truncate">{item.label}</span>
        {isActive && (
          <span className="ml-auto h-1.5 w-1.5 rounded-[2px] bg-signal" aria-hidden="true" />
        )}
      </Link>
    );
  };

  return (
    <>
      {/* Mobile top segmented bar */}
      <div className="sticky top-0 z-40 border-b border-hairline bg-chassis lg:hidden">
        <div className="flex items-center justify-between px-4 py-3">
          <Link href="/" className="flex items-center gap-2.5">
            <span className="flex h-7 w-7 items-center justify-center rounded-[6px] border border-strong bg-void font-mono text-xs font-semibold text-ink-primary">
              <span className="mr-0.5 h-1.5 w-1.5 rounded-[1px] bg-signal" />
              P
            </span>
            <span className="font-mono text-xs uppercase tracking-[0.08em] text-ink-primary">
              Operate
            </span>
          </Link>

          <div className="flex items-center gap-2">
            <UserButton afterSignOutUrl="/" />
            <button
              type="button"
              data-testid="sidebar-mobile-toggle"
              aria-expanded={mobileOpen}
              aria-label="Toggle navigation drawer"
              onClick={() => setMobileOpen((prev) => !prev)}
              className="inline-flex h-8 w-8 items-center justify-center rounded-[8px] border border-strong bg-well text-ink-primary hover:bg-raised"
            >
              {mobileOpen ? <X className="h-4 w-4" /> : <Menu className="h-4 w-4" />}
            </button>
          </div>
        </div>

        <div className="flex items-center gap-1 overflow-x-auto border-t border-hairline px-3 py-2">
          {NAV_ITEMS.map((item) => {
            const isActive = active === item.id;
            if (item.inlineTab && onSelectTab) {
              return (
                <button
                  key={item.id}
                  type="button"
                  onClick={() => {
                    onSelectTab(item.inlineTab!);
                    setMobileOpen(false);
                  }}
                  className={cn(
                    'whitespace-nowrap rounded-[6px] border px-2.5 py-1 font-mono text-[10px] uppercase tracking-[0.06em] transition-colors',
                    isActive
                      ? 'border-signal bg-signal text-signal-ink font-semibold'
                      : 'border-hairline bg-well text-ink-secondary'
                  )}
                >
                  {item.label}
                </button>
              );
            }
            return (
              <Link
                key={item.id}
                href={item.href}
                className={cn(
                  'whitespace-nowrap rounded-[6px] border px-2.5 py-1 font-mono text-[10px] uppercase tracking-[0.06em] transition-colors',
                  isActive
                    ? 'border-signal bg-signal text-signal-ink font-semibold'
                    : 'border-hairline bg-well text-ink-secondary'
                )}
              >
                {item.label}
              </Link>
            );
          })}
        </div>

        {mobileOpen && (
          <nav
            aria-label="Operate navigation drawer"
            className="space-y-1 border-t border-hairline bg-chassis p-3"
          >
            {NAV_ITEMS.map(renderNavLink)}
            {handle && (
              <Link
                href={`/u/${handle}`}
                target="_blank"
                className="mt-2 flex items-center justify-between rounded-[8px] border border-strong bg-well px-3 py-2 font-mono text-[11px] uppercase tracking-[0.06em] text-ink-primary"
              >
                <span>Live Twin /u/{handle}</span>
                <ExternalLink className="h-3.5 w-3.5 text-signal" />
              </Link>
            )}
          </nav>
        )}
      </div>

      {/* Desktop 220px obsidian rail */}
      <aside className="hidden lg:sticky lg:top-0 lg:flex lg:h-screen lg:w-[220px] lg:shrink-0 lg:flex-col lg:border-r lg:border-hairline lg:bg-chassis">
        <div className="flex items-center justify-between border-b border-hairline px-4 py-4">
          <Link href="/" className="flex items-center gap-2.5">
            <span className="flex h-7 w-7 items-center justify-center rounded-[6px] border border-strong bg-void font-mono text-xs font-semibold text-ink-primary">
              <span className="mr-0.5 h-1.5 w-1.5 rounded-[1px] bg-signal" />
              P
            </span>
            <div className="leading-tight">
              <div className="text-xs font-semibold tracking-tight text-ink-primary">ParaMe</div>
              <div className="font-mono text-[10px] uppercase tracking-[0.08em] text-ink-muted">
                Operate
              </div>
            </div>
          </Link>
        </div>

        <nav aria-label="Operate navigation" className="flex-1 space-y-1 overflow-y-auto p-3">
          {NAV_ITEMS.map(renderNavLink)}
        </nav>

        <div className="space-y-3 border-t border-hairline p-3">
          {handle && (
            <Link
              href={`/u/${handle}`}
              target="_blank"
              className="flex items-center justify-between rounded-[8px] border border-strong bg-well px-3 py-2 font-mono text-[10px] uppercase tracking-[0.06em] text-ink-primary transition-colors hover:border-signal"
            >
              <span className="truncate">/u/{handle}</span>
              <ExternalLink className="h-3 w-3 shrink-0 text-signal" />
            </Link>
          )}
          <div className="flex items-center gap-2.5 px-1">
            <UserButton afterSignOutUrl="/" />
            <div className="min-w-0 flex-1">
              <div className="truncate text-[11px] font-medium text-ink-primary">
                {handle ? `@${handle}` : 'Creator'}
              </div>
              {email && (
                <div className="truncate font-mono text-[10px] text-ink-muted">{email}</div>
              )}
            </div>
          </div>
        </div>
      </aside>
    </>
  );
}
