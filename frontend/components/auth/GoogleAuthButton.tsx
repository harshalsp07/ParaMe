'use client';

import React, { useEffect, useState } from 'react';
import { Loader2 } from 'lucide-react';
import { authClient, clearCachedAuthToken } from '@/lib/auth-client';

export interface GoogleAuthButtonProps {
  callbackURL: string;
  label?: string;
  onError?: (message: string) => void;
}

function GoogleMark() {
  return (
    <svg width="16" height="16" viewBox="0 0 24 24" aria-hidden="true" className="shrink-0">
      <path
        fill="#EA4335"
        d="M12 10.2v3.9h5.45c-.24 1.25-.96 2.31-2.05 3.02l3.31 2.57c1.93-1.78 3.04-4.4 3.04-7.5 0-.72-.06-1.41-.19-2.08H12Z"
      />
      <path
        fill="#34A853"
        d="M12 22c2.75 0 5.06-.91 6.75-2.46l-3.31-2.57c-.91.61-2.08.98-3.44.98-2.64 0-4.88-1.78-5.68-4.18H2.9v2.63C4.58 19.74 8.03 22 12 22Z"
      />
      <path
        fill="#FBBC05"
        d="M6.32 13.77A6.04 6.04 0 0 1 6 12c0-.61.11-1.2.32-1.77V7.6H2.9A9.97 9.97 0 0 0 2 12c0 1.61.39 3.13 1.07 4.4l3.25-2.63Z"
      />
      <path
        fill="#4285F4"
        d="M12 6.05c1.5 0 2.84.52 3.9 1.53l2.92-2.92C17.05 3.02 14.74 2 12 2 8.03 2 4.58 4.26 2.9 7.6l3.42 2.63c.8-2.4 3.04-4.18 5.68-4.18Z"
      />
    </svg>
  );
}

export function GoogleAuthButton({
  callbackURL,
  label = 'Continue with Google',
  onError,
}: GoogleAuthButtonProps) {
  const [loading, setLoading] = useState(false);
  const [configured, setConfigured] = useState<boolean | null>(null);

  useEffect(() => {
    let active = true;
    fetch('/api/auth/providers', { cache: 'no-store' })
      .then((res) => (res.ok ? res.json() : null))
      .then((data: { google?: unknown } | null) => {
        if (active && typeof data?.google === 'boolean') {
          setConfigured(data.google);
        }
      })
      .catch(() => {
        // Leave unknown; server will respond accurately on click.
      });
    return () => {
      active = false;
    };
  }, []);

  const handleClick = async () => {
    if (configured === false) {
      onError?.(
        'Google OAuth is wired up but needs GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET set in Cloudflare Worker secrets.'
      );
      return;
    }

    setLoading(true);
    try {
      clearCachedAuthToken();
      const result = await authClient.signIn.social({
        provider: 'google',
        callbackURL,
      });
      if (result?.error) {
        onError?.(
          result.error.message ||
            'Google sign-in is not available right now. Check OAuth credentials or sign in with email.'
        );
        setLoading(false);
      }
    } catch {
      onError?.('Unable to start Google sign-in. Please try again or use email.');
      setLoading(false);
    }
  };

  return (
    <button
      type="button"
      onClick={handleClick}
      disabled={loading}
      className="flex w-full items-center justify-center gap-2.5 rounded-control border border-strong bg-chassis px-4 py-2.5 text-sm font-medium text-ink-primary transition-colors duration-150 hover:bg-well disabled:cursor-not-allowed disabled:opacity-60"
    >
      {loading ? <Loader2 className="h-4 w-4 animate-spin text-ink-secondary" /> : <GoogleMark />}
      <span>{label}</span>
    </button>
  );
}
