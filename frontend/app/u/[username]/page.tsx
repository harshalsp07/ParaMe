import React from 'react';
import { cookies } from 'next/headers';
import PublicTwinClient from '@/components/PublicTwinClient';
import type { AvatarMetadataResponse, Persona } from '@/lib/api';
import { VISITOR_COOKIE_NAME, isValidVisitorCookieFormat } from '@/lib/twin/visitor';

const API_BASE =
  process.env.API_BASE_URL ||
  process.env.NEXT_PUBLIC_API_URL ||
  'https://api.harshalsp.com';

export const revalidate = 60;

async function fetchJsonCached<T>(url: string): Promise<T | null> {
  try {
    const res = await fetch(url, {
      next: { revalidate: 60 },
      headers: { Accept: 'application/json' },
    });
    if (!res.ok) {
      return null;
    }
    return (await res.json()) as T;
  } catch {
    return null;
  }
}

export default async function PublicTwinPage({
  params,
  searchParams,
}: {
  params: Promise<{ username: string }>;
  searchParams?: Promise<{ song?: string }>;
}) {
  const { username } = await params;
  const resolvedSearch = searchParams ? await searchParams : {};
  const valid = /^[a-zA-Z0-9_-]+$/.test(username);
  if (!valid) {
    return (
      <div className="min-h-screen bg-void text-ink-primary flex items-center justify-center p-6">
        <div className="text-center space-y-3 rounded-[var(--radius-card)] border border-hairline bg-chassis px-8 py-6">
          <div className="caliper-label text-state-error">INVALID HANDLE</div>
          <h1 className="text-lg font-semibold text-ink-primary">Twin URL Not Valid</h1>
          <p className="text-ink-secondary text-sm">
            The requested digital twin address contains unsupported characters.
          </p>
        </div>
      </div>
    );
  }

  const handle = username.toLowerCase();
  const [persona, avatarMeta, cookieStore] = await Promise.all([
    fetchJsonCached<Persona>(`${API_BASE}/api/personas/${encodeURIComponent(handle)}`),
    fetchJsonCached<AvatarMetadataResponse>(
      `${API_BASE}/api/avatars/${encodeURIComponent(handle)}`
    ),
    cookies(),
  ]);

  const visitorCookie = cookieStore.get(VISITOR_COOKIE_NAME)?.value;
  const hasVisitorCookie = isValidVisitorCookieFormat(visitorCookie);
  const initialSongId =
    typeof resolvedSearch?.song === 'string' && resolvedSearch.song.trim()
      ? resolvedSearch.song.trim()
      : null;

  return (
    <PublicTwinClient
      username={handle}
      initialPersona={persona}
      initialAvatar={avatarMeta}
      initialHasVisitorCookie={hasVisitorCookie}
      initialSongId={initialSongId}
    />
  );
}
