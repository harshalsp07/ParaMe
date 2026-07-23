import React from 'react';
import { notFound } from 'next/navigation';
import PublicTwinClient from '@/components/PublicTwinClient';
import type { AvatarMetadataResponse, Persona } from '@/lib/api';

const API_BASE =
  process.env.API_BASE_URL ||
  process.env.NEXT_PUBLIC_API_URL ||
  'https://api.harshalsp.com';

export const revalidate = 60;

async function fetchWithStatus<T>(
  url: string
): Promise<{ data: T | null; status: number }> {
  try {
    const res = await fetch(url, {
      next: { revalidate: 60 },
      headers: { Accept: 'application/json' },
    });
    if (!res.ok) {
      return { data: null, status: res.status };
    }
    return { data: (await res.json()) as T, status: res.status };
  } catch {
    return { data: null, status: 0 };
  }
}

export default async function PublicTwinPage({
  params,
  searchParams,
}: {
  params: Promise<{ username: string }>;
  searchParams?: Promise<{ song?: string; action?: string }>;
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
  const [personaRes, avatarRes] = await Promise.all([
    fetchWithStatus<Persona>(`${API_BASE}/api/personas/${encodeURIComponent(handle)}`),
    fetchWithStatus<AvatarMetadataResponse>(
      `${API_BASE}/api/avatars/${encodeURIComponent(handle)}`
    ),
  ]);

  if (personaRes.status === 404) {
    notFound();
  }

  const initialSongId =
    typeof resolvedSearch?.song === 'string' && resolvedSearch.song.trim()
      ? resolvedSearch.song.trim()
      : null;
  const initialAction =
    typeof resolvedSearch?.action === 'string' && resolvedSearch.action.trim()
      ? resolvedSearch.action.trim().toLowerCase()
      : null;

  return (
    <PublicTwinClient
      username={handle}
      initialPersona={personaRes.data}
      initialAvatar={avatarRes.data}
      initialSongId={initialSongId}
      initialAction={initialAction}
    />
  );
}
