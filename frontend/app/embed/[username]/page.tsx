import React from 'react';
import { notFound } from 'next/navigation';
import PublicTwinClient from '@/components/PublicTwinClient';
import type { AvatarMetadataResponse, Persona } from '@/lib/api';

const API_BASE =
  process.env.API_BASE_URL ||
  process.env.NEXT_PUBLIC_API_URL ||
  'https://api.harshalsp.com';

export const dynamic = 'force-dynamic';

type EmbedSearchParams = Promise<{
  theme?: string;
  scene?: string;
  greeting?: string;
  prompt?: string;
  compact?: string;
}>;

async function fetchWithStatus<T>(
  url: string
): Promise<{ data: T | null; status: number }> {
  try {
    const res = await fetch(url, {
      cache: 'no-store',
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

export default async function EmbedTwinPage({
  params,
  searchParams,
}: {
  params: Promise<{ username: string }>;
  searchParams: EmbedSearchParams;
}) {
  const { username } = await params;
  if (!/^[a-zA-Z0-9_-]+$/.test(username)) {
    notFound();
  }
  const handle = username.toLowerCase();
  const sp = await searchParams;
  const theme = sp?.theme === 'ceramic' ? 'ceramic' : sp?.theme === 'obsidian' ? 'obsidian' : null;
  const scene = typeof sp?.scene === 'string' ? sp.scene : null;
  const greeting = typeof sp?.greeting === 'string' ? sp.greeting : null;
  const prompt = typeof sp?.prompt === 'string' ? sp.prompt : null;
  const compact = sp?.compact === '1' || sp?.compact === 'true';

  const [personaRes, avatarRes] = await Promise.all([
    fetchWithStatus<Persona>(`${API_BASE}/api/personas/${encodeURIComponent(handle)}`),
    fetchWithStatus<AvatarMetadataResponse>(
      `${API_BASE}/api/avatars/${encodeURIComponent(handle)}`
    ),
  ]);

  if (personaRes.status === 404) {
    notFound();
  }

  return (
    <div
      data-theme={theme === 'ceramic' ? 'ceramic' : undefined}
      className="h-[100dvh] w-full overflow-hidden bg-void text-ink-primary"
    >
      <PublicTwinClient
        username={handle}
        initialPersona={personaRes.data}
        initialAvatar={avatarRes.data}
        initialTheme={theme}
        initialScene={scene}
        initialGreeting={greeting}
        initialPrompt={prompt}
        compact={compact}
        isEmbed
      />
    </div>
  );
}
