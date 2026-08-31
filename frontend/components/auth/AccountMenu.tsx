'use client';

import * as React from 'react';
import Link from 'next/link';
import { useRouter } from 'next/navigation';
import { LogOut, LayoutDashboard, User } from 'lucide-react';
import { useAuth, useUser } from '@/lib/auth-client';
import { cn } from '@/lib/utils';

export interface AccountMenuProps {
  afterSignOutUrl?: string;
  align?: 'left' | 'right';
  className?: string;
}

function getInitials(name: string, email: string): string {
  const source = name.trim() || email.split('@')[0] || 'U';
  const parts = source.split(/\s+/).filter(Boolean);
  if (parts.length >= 2) {
    return `${parts[0][0]}${parts[1][0]}`.toUpperCase();
  }
  return source.slice(0, 2).toUpperCase();
}

export function AccountMenu({
  afterSignOutUrl = '/',
  align = 'right',
  className,
}: AccountMenuProps) {
  const { user, isLoaded } = useUser();
  const { signOut } = useAuth();
  const router = useRouter();
  const [open, setOpen] = React.useState(false);
  const [signingOut, setSigningOut] = React.useState(false);
  const menuRef = React.useRef<HTMLDivElement>(null);

  React.useEffect(() => {
    if (!open) return;
    const onPointerDown = (e: MouseEvent) => {
      if (menuRef.current && !menuRef.current.contains(e.target as Node)) {
        setOpen(false);
      }
    };
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setOpen(false);
    };
    document.addEventListener('mousedown', onPointerDown);
    document.addEventListener('keydown', onKeyDown);
    return () => {
      document.removeEventListener('mousedown', onPointerDown);
      document.removeEventListener('keydown', onKeyDown);
    };
  }, [open]);

  if (!isLoaded) {
    return (
      <div
        className={cn(
          'h-8 w-8 rounded-full border border-hairline bg-well',
          className
        )}
        aria-hidden="true"
      />
    );
  }

  if (!user) {
    return (
      <Link
        href="/sign-in"
        className={cn(
          'inline-flex h-8 w-8 items-center justify-center rounded-full border border-strong bg-well text-ink-secondary transition-colors hover:bg-raised hover:text-ink-primary',
          className
        )}
        aria-label="Sign in"
      >
        <User className="h-3.5 w-3.5" />
      </Link>
    );
  }

  const initials = getInitials(user.name, user.email);

  const handleSignOut = async () => {
    setSigningOut(true);
    try {
      await signOut();
      setOpen(false);
      router.push(afterSignOutUrl);
      router.refresh();
    } finally {
      setSigningOut(false);
    }
  };

  return (
    <div ref={menuRef} className={cn('relative', className)}>
      <button
        type="button"
        onClick={() => setOpen((prev) => !prev)}
        aria-expanded={open}
        aria-haspopup="menu"
        aria-label={`Account menu for ${user.name}`}
        className="relative flex h-8 w-8 items-center justify-center rounded-full border border-strong bg-well font-mono text-[11px] font-semibold tracking-tight text-ink-primary transition-colors duration-150 ease-detent hover:border-signal hover:bg-raised"
      >
        <span>{initials}</span>
        <span
          className="absolute bottom-0 right-0 h-2 w-2 rounded-full border border-chassis bg-state-live"
          aria-hidden="true"
        />
      </button>

      {open && (
        <div
          role="menu"
          className={cn(
            'absolute z-50 mt-2 w-56 rounded-card border border-strong bg-chassis p-1.5 shadow-[0_14px_34px_rgba(0,0,0,0.45)]',
            align === 'left' ? 'left-0 bottom-full mb-2 mt-0' : 'right-0 top-full'
          )}
        >
          <div className="border-b border-hairline px-2.5 py-2">
            <div className="truncate text-xs font-semibold text-ink-primary">{user.name}</div>
            <div className="truncate text-[11px] text-ink-muted">{user.email}</div>
          </div>

          <div className="py-1">
            <Link
              href="/dashboard"
              role="menuitem"
              onClick={() => setOpen(false)}
              className="flex w-full items-center gap-2 rounded-[8px] px-2.5 py-2 text-xs text-ink-secondary transition-colors hover:bg-raised hover:text-ink-primary"
            >
              <LayoutDashboard className="h-3.5 w-3.5 text-ink-muted" />
              <span>Dashboard</span>
            </Link>
            <button
              type="button"
              role="menuitem"
              disabled={signingOut}
              onClick={() => void handleSignOut()}
              className="flex w-full items-center gap-2 rounded-[8px] px-2.5 py-2 text-xs text-ink-secondary transition-colors hover:bg-raised hover:text-state-error disabled:opacity-50"
            >
              <LogOut className="h-3.5 w-3.5" />
              <span>{signingOut ? 'Signing out…' : 'Sign out'}</span>
            </button>
          </div>
        </div>
      )}
    </div>
  );
}
