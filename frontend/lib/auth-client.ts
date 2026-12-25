'use client';

import * as React from 'react';
import { createAuthClient } from 'better-auth/react';
import { jwtClient } from 'better-auth/client/plugins';

export const authClient = createAuthClient({
  plugins: [jwtClient()],
  sessionOptions: {
    refetchOnWindowFocus: false,
    refetchInterval: 0,
  },
});

export interface CompatUser {
  id: string;
  email: string;
  name: string;
  firstName: string;
  fullName: string;
  username: string | null;
  imageUrl: string | null;
  primaryEmailAddress: { emailAddress: string };
}

interface CachedToken {
  token: string;
  expMs: number;
}

const TOKEN_SKEW_MS = 60_000;
let cachedToken: CachedToken | null = null;
let inflightTokenPromise: Promise<string | null> | null = null;

function parseJwtExpMs(token: string): number | null {
  try {
    const parts = token.split('.');
    if (parts.length !== 3) return null;
    const base64 = parts[1].replace(/-/g, '+').replace(/_/g, '/');
    const padded = base64 + '='.repeat((4 - (base64.length % 4)) % 4);
    const payload = JSON.parse(atob(padded)) as { exp?: unknown };
    if (typeof payload.exp === 'number' && Number.isFinite(payload.exp)) {
      return payload.exp * 1000;
    }
    return null;
  } catch {
    return null;
  }
}

export function clearCachedAuthToken(): void {
  cachedToken = null;
  inflightTokenPromise = null;
}

export async function fetchAuthToken(forceRefresh = false): Promise<string | null> {
  if (typeof window === 'undefined') {
    return null;
  }

  const now = Date.now();
  if (!forceRefresh && cachedToken && cachedToken.expMs - TOKEN_SKEW_MS > now) {
    return cachedToken.token;
  }

  if (!forceRefresh && inflightTokenPromise) {
    return inflightTokenPromise;
  }

  let currentPromise: Promise<string | null> | null = null;
  const promise = (async (): Promise<string | null> => {
    try {
      const res = await fetch('/api/auth/token', {
        method: 'GET',
        credentials: 'include',
        headers: { Accept: 'application/json' },
      });
      if (!res.ok) {
        cachedToken = null;
        return null;
      }
      const data = (await res.json()) as { token?: unknown };
      if (typeof data.token !== 'string' || !data.token.trim()) {
        cachedToken = null;
        return null;
      }
      const token = data.token.trim();
      const expMs = parseJwtExpMs(token) ?? now + 10 * 60_000;
      cachedToken = { token, expMs };
      return token;
    } catch {
      return null;
    } finally {
      if (inflightTokenPromise === currentPromise) {
        inflightTokenPromise = null;
      }
    }
  })();

  currentPromise = promise;
  inflightTokenPromise = promise;
  return promise;
}

function mapCompatUser(raw: {
  id: string;
  email: string;
  name?: string | null;
  image?: string | null;
}): CompatUser {
  const displayName = (raw.name || raw.email.split('@')[0] || 'Creator').trim();
  const firstName = displayName.split(/\s+/)[0] || displayName;
  return {
    id: raw.id,
    email: raw.email,
    name: displayName,
    firstName,
    fullName: displayName,
    username: null,
    imageUrl: raw.image ?? null,
    primaryEmailAddress: { emailAddress: raw.email },
  };
}

export function useUser(): {
  isLoaded: boolean;
  isSignedIn: boolean;
  user: CompatUser | null;
} {
  const { data, isPending } = authClient.useSession();
  const rawId = data?.user?.id ?? null;
  const rawEmail = data?.user?.email ?? null;
  const rawName = data?.user?.name ?? null;
  const rawImage = data?.user?.image ?? null;
  const user = React.useMemo(
    () =>
      rawId && rawEmail
        ? mapCompatUser({ id: rawId, email: rawEmail, name: rawName, image: rawImage })
        : null,
    [rawId, rawEmail, rawName, rawImage]
  );

  return {
    isLoaded: !isPending,
    isSignedIn: Boolean(user),
    user,
  };
}

export function useAuth(): {
  isLoaded: boolean;
  isSignedIn: boolean;
  userId: string | null;
  getToken: () => Promise<string | null>;
  signOut: () => Promise<void>;
} {
  const { data, isPending } = authClient.useSession();
  const getToken = React.useCallback(() => fetchAuthToken(false), []);
  const signOut = React.useCallback(async () => {
    clearCachedAuthToken();
    await authClient.signOut();
  }, []);

  return {
    isLoaded: !isPending,
    isSignedIn: Boolean(data?.user),
    userId: data?.user?.id ?? null,
    getToken,
    signOut,
  };
}
