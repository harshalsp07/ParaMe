import React from 'react';
import ReactDOM from 'react-dom';
import type { Metadata } from 'next';
import { notFound } from 'next/navigation';
import PublicTwinClient from '@/components/PublicTwinClient';
import type { AvatarMetadataResponse, Persona } from '@/lib/api';

const API_BASE =
  process.env.API_BASE_URL ||
  process.env.NEXT_PUBLIC_API_URL ||
  'https://api.harshalsp.com';
const APP_URL = process.env.NEXT_PUBLIC_APP_URL || 'https://parame.harshalsp.com';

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

export async function generateMetadata({
  params,
}: {
  params: Promise<{ username: string }>;
}): Promise<Metadata> {
  const { username } = await params;
  if (!/^[a-zA-Z0-9_-]+$/.test(username)) {
    return { title: 'Twin not found | ParaMe' };
  }
  const handle = username.toLowerCase();
  const [personaRes, avatarRes] = await Promise.all([
    fetchWithStatus<Persona>(`${API_BASE}/api/personas/${encodeURIComponent(handle)}`),
    fetchWithStatus<AvatarMetadataResponse>(
      `${API_BASE}/api/avatars/${encodeURIComponent(handle)}`
    ),
  ]);
  if (personaRes.status === 404 || !personaRes.data) {
    return { title: `Twin not found — @${handle} | ParaMe` };
  }
  const name = personaRes.data.display_name?.trim() || handle;
  const title = `${name} (@${handle}) — AI Twin | ParaMe`;
  const description =
    personaRes.data.bio?.trim().slice(0, 180) ||
    `Talk, chat, and explore songs with ${name}'s interactive 3D AI digital twin on ParaMe.`;
  const previewImage = avatarRes.data?.active?.preview_url || undefined;
  const canonicalUrl = `${APP_URL}/u/${encodeURIComponent(handle)}`;
  return {
    title,
    description,
    alternates: { canonical: canonicalUrl },
    openGraph: {
      type: 'profile',
      title,
      description,
      url: canonicalUrl,
      ...(previewImage ? { images: [{ url: previewImage, alt: `${name}'s AI twin` }] } : {}),
    },
    twitter: {
      card: previewImage ? 'summary_large_image' : 'summary',
      title,
      description,
      ...(previewImage ? { images: [previewImage] } : {}),
    },
  };
}

export default async function PublicTwinPage({
  params,
  searchParams,
}: {
  params: Promise<{ username: string }>;
  searchParams?: Promise<{
    song?: string;
    action?: string;
    prompt?: string;
    scene?: string;
    theme?: string;
  }>;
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
  const initialPrompt =
    typeof resolvedSearch?.prompt === 'string' && resolvedSearch.prompt.trim()
      ? resolvedSearch.prompt.trim().slice(0, 400)
      : null;
  const initialScene =
    typeof resolvedSearch?.scene === 'string' && resolvedSearch.scene.trim()
      ? resolvedSearch.scene.trim().toLowerCase()
      : null;
  const initialTheme =
    typeof resolvedSearch?.theme === 'string' && resolvedSearch.theme.trim()
      ? resolvedSearch.theme.trim().toLowerCase()
      : null;

  const previewUrl = avatarRes.data?.active?.preview_url || null;
  ReactDOM.preconnect(API_BASE, { crossOrigin: 'anonymous' });
  if (previewUrl) {
    try {
      ReactDOM.preconnect(new URL(previewUrl).origin, { crossOrigin: 'anonymous' });
    } catch {
      // Ignore invalid preview URL origin.
    }
    ReactDOM.preload(previewUrl, { as: 'image', fetchPriority: 'high' });
  }

  return (
    <PublicTwinClient
      username={handle}
      initialPersona={personaRes.data}
      initialAvatar={avatarRes.data}
      initialSongId={initialSongId}
      initialAction={initialAction}
      initialPrompt={initialPrompt}
      initialScene={initialScene}
      initialTheme={initialTheme}
    />
  );
}
