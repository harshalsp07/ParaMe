'use client';

import React, { useState } from 'react';
import Link from 'next/link';
import { ArrowRight, Menu, X } from 'lucide-react';
import { BrandWordmark } from '@/components/BrandMark';
import { ThemeToggle } from '@/components/ThemeToggle';
import { cn } from '@/lib/utils';

export type SiteRoute = 'home' | 'about' | 'docs' | 'benchmarks' | 'trust';

export interface SiteHeaderProps {
  active?: SiteRoute;
  featuredHandle?: string;
}

interface NavLinkItem {
  label: string;
  href: string;
  route?: SiteRoute;
  anchor?: boolean;
}

export function SiteHeader({ active = 'home', featuredHandle = 'harshal' }: SiteHeaderProps) {
  const [mobileOpen, setMobileOpen] = useState(false);

  const navItems: NavLinkItem[] = [
    { label: 'Face', href: active === 'home' ? '#face' : '/#face', anchor: active === 'home' },
    { label: 'Voice', href: active === 'home' ? '#voice' : '/#voice', anchor: active === 'home' },
    { label: 'Singing', href: active === 'home' ? '#sing' : '/#sing', anchor: active === 'home' },
    { label: 'About', href: '/about', route: 'about' },
    { label: 'Docs', href: '/docs', route: 'docs' },
  ];

  return (
    <header className="sticky top-0 z-50 px-3 pt-3 sm:px-6 pointer-events-none">
      <div className="pointer-events-auto mx-auto max-w-7xl">
        <div
          className={cn(
            'flex items-center justify-between gap-3 rounded-full border border-strong',
            'bg-[color-mix(in_srgb,var(--bg-chassis)_90%,transparent)] px-3 py-2 sm:px-4',
            'backdrop-blur-xl'
          )}
          style={{ boxShadow: 'var(--shadow-floating)' }}
        >
          {/* Twin-echo mark + wordmark */}
          <Link
            href="/"
            aria-label="ParaMe home"
            className="inline-flex shrink-0 items-center rounded-full px-1.5 py-1 transition-opacity duration-150 hover:opacity-90"
          >
            <BrandWordmark markSize={24} />
          </Link>

          {/* Segmented center navigation rail */}
          <nav
            aria-label="Primary navigation"
            className="hidden items-center gap-0.5 rounded-full border border-hairline bg-[color-mix(in_srgb,var(--bg-well)_82%,transparent)] p-1 md:flex"
          >
            {navItems.map((item) => {
              const isActive = item.route !== undefined && item.route === active;
              const cls = cn(
                'rounded-full px-3.5 py-1.5 text-[12.5px] font-medium transition-colors duration-150 ease-detent whitespace-nowrap',
                isActive
                  ? 'bg-raised text-ink-primary shadow-[inset_0_0_0_1px_var(--border-hairline)]'
                  : 'text-ink-secondary hover:text-ink-primary'
              );
              if (item.anchor) {
                return (
                  <a key={item.label} href={item.href} className={cls}>
                    {item.label}
                  </a>
                );
              }
              return (
                <Link
                  key={item.label}
                  href={item.href}
                  aria-current={isActive ? 'page' : undefined}
                  className={cls}
                >
                  {item.label}
                </Link>
              );
            })}
          </nav>

          {/* Right actions */}
          <div className="flex items-center gap-1.5 sm:gap-2">
            <ThemeToggle compact className="hidden rounded-full sm:inline-flex" />
            <Link
              href="/sign-in"
              className="hidden rounded-full px-3 py-1.5 text-[12.5px] font-medium text-ink-secondary transition-colors duration-150 hover:bg-well hover:text-ink-primary sm:inline-flex"
            >
              Sign in
            </Link>
            <Link
              href="/dashboard/onboarding"
              className="hidden rounded-full border border-strong bg-transparent px-3.5 py-1.5 text-[12.5px] font-medium text-ink-primary transition-colors duration-150 hover:bg-well lg:inline-flex"
            >
              Build yours
            </Link>
            <Link
              href={`/u/${featuredHandle}?action=talk`}
              className="group inline-flex items-center gap-1.5 rounded-full bg-signal px-3.5 py-2 text-[12.5px] font-semibold leading-none text-signal-ink transition-colors duration-150 hover:bg-signal-hover"
            >
              <span className="whitespace-nowrap">Talk to Harshal</span>
              <ArrowRight
                className="h-3.5 w-3.5 transition-transform duration-150 group-hover:translate-x-0.5"
                aria-hidden="true"
              />
            </Link>
            <button
              type="button"
              onClick={() => setMobileOpen((prev) => !prev)}
              aria-expanded={mobileOpen}
              aria-label={mobileOpen ? 'Close navigation menu' : 'Open navigation menu'}
              className="inline-flex h-8 w-8 items-center justify-center rounded-full border border-strong bg-well text-ink-primary transition-colors hover:bg-raised md:hidden"
            >
              {mobileOpen ? <X className="h-4 w-4" /> : <Menu className="h-4 w-4" />}
            </button>
          </div>
        </div>

        {/* Mobile dropdown panel */}
        {mobileOpen && (
          <nav
            aria-label="Mobile navigation"
            className="mt-2 rounded-[20px] border border-strong bg-[color-mix(in_srgb,var(--bg-chassis)_96%,transparent)] p-3 backdrop-blur-xl md:hidden"
            style={{ boxShadow: 'var(--shadow-floating)' }}
          >
            <div className="grid grid-cols-2 gap-1.5">
              {navItems.map((item) => {
                const isActive = item.route !== undefined && item.route === active;
                const cls = cn(
                  'rounded-[12px] px-3.5 py-2.5 text-sm font-medium transition-colors',
                  isActive
                    ? 'bg-raised text-ink-primary'
                    : 'text-ink-secondary hover:bg-well hover:text-ink-primary'
                );
                if (item.anchor) {
                  return (
                    <a
                      key={item.label}
                      href={item.href}
                      onClick={() => setMobileOpen(false)}
                      className={cls}
                    >
                      {item.label}
                    </a>
                  );
                }
                return (
                  <Link
                    key={item.label}
                    href={item.href}
                    onClick={() => setMobileOpen(false)}
                    aria-current={isActive ? 'page' : undefined}
                    className={cls}
                  >
                    {item.label}
                  </Link>
                );
              })}
            </div>
            <div className="mt-3 flex flex-wrap items-center gap-2 border-t border-hairline pt-3">
              <ThemeToggle className="rounded-[12px]" />
              <Link
                href="/benchmarks"
                onClick={() => setMobileOpen(false)}
                className="rounded-[12px] border border-hairline px-3 py-2 text-xs font-medium text-ink-secondary hover:bg-well hover:text-ink-primary"
              >
                Benchmarks
              </Link>
              <Link
                href="/trust"
                onClick={() => setMobileOpen(false)}
                className="rounded-[12px] border border-hairline px-3 py-2 text-xs font-medium text-ink-secondary hover:bg-well hover:text-ink-primary"
              >
                Trust
              </Link>
              <Link
                href="/sign-in"
                onClick={() => setMobileOpen(false)}
                className="flex-1 rounded-[12px] border border-strong py-2 text-center text-sm font-medium text-ink-primary hover:bg-well"
              >
                Sign in
              </Link>
              <Link
                href="/dashboard/onboarding"
                onClick={() => setMobileOpen(false)}
                className="flex-1 rounded-[12px] bg-raised py-2 text-center text-sm font-medium text-ink-primary hover:bg-well"
              >
                Build yours
              </Link>
            </div>
          </nav>
        )}
      </div>
    </header>
  );
}
