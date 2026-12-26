import React from 'react';
import type { Metadata } from 'next';
import Link from 'next/link';
import { notFound } from 'next/navigation';
import type { AvatarMetadataResponse, Persona, SongRecord } from '@/lib/api';
import { SongPageClient } from '@/components/twin/SongPageClient';
import { BrandWordmark } from '@/components/BrandMark';

const API_BASE =
  process.env.API_BASE_URL ||
  process.env.NEXT_PUBLIC_API_URL ||
  'https://api.harshalsp.com';

const VALID_HANDLE_RE = /^[a-zA-Z0-9_-]+$/;

function isReadySongForHandle(
  song: SongRecord | null,
  handle: string
): song is SongRecord {
  return Boolean(
    song &&
      song.status === 'ready' &&
      song.persona_handle?.toLowerCase() === handle
  );
}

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

function guessAudioMimeType(url: string): string {
  const lower = url.toLowerCase();
  if (lower.endsWith('.opus')) {
    return 'audio/ogg; codecs=opus';
  }
  if (lower.endsWith('.wav')) {
    return 'audio/wav';
  }
  if (lower.endsWith('.ogg')) {
    return 'audio/ogg';
  }
  return 'audio/mpeg';
}

function formatDurationLabel(durationS: number | null): string | null {
  if (typeof durationS !== 'number' || !Number.isFinite(durationS) || durationS <= 0) {
    return null;
  }
  const rounded = Math.round(durationS);
  const mins = Math.floor(rounded / 60);
  const secs = rounded % 60;
  return `${mins}:${String(secs).padStart(2, '0')}`;
}

export async function generateMetadata({
  params,
}: {
  params: Promise<{ username: string; id: string }>;
}): Promise<Metadata> {
  const { username, id } = await params;
  if (!VALID_HANDLE_RE.test(username) || !id.trim()) {
    return {
      title: 'Track not found | ParaMe',
    };
  }
  const handle = username.toLowerCase();

  const [songRes, avatarRes] = await Promise.all([
    fetchWithStatus<SongRecord>(`${API_BASE}/api/songs/${encodeURIComponent(id)}`),
    fetchWithStatus<AvatarMetadataResponse>(
      `${API_BASE}/api/avatars/${encodeURIComponent(handle)}`
    ),
  ]);

  const song = songRes.data;
  if (!isReadySongForHandle(song, handle)) {
    return {
      title: `Track not found — /u/${handle} | ParaMe`,
    };
  }

  const songTitle = song.title?.trim() || 'Untitled track';
  const durationLabel = formatDurationLabel(song.duration_s);
  const ogTitle = `${songTitle} — /u/${handle}`;
  const description = durationLabel
    ? `Original AI twin track (${durationLabel}) performed by /u/${handle} on ParaMe.`
    : `Original AI twin track performed by /u/${handle} on ParaMe.`;

  const previewImage =
    song.cover_url || avatarRes.data?.active?.preview_url || null;

  return {
    title: `${ogTitle} | ParaMe`,
    description,
    twitter: {
      card: previewImage ? 'summary_large_image' : 'summary',
      title: ogTitle,
      description,
      ...(previewImage ? { images: [previewImage] } : {}),
    },
    openGraph: {
      type: 'music.song',
      title: ogTitle,
      description,
      ...(typeof song.duration_s === 'number' && Number.isFinite(song.duration_s)
        ? { duration: Math.round(song.duration_s) }
        : {}),
      ...(previewImage
        ? {
            images: [{ url: previewImage, alt: `${songTitle} cover` }],
          }
        : {}),
      ...(song.mix_url
        ? {
            audio: [
              {
                url: song.mix_url,
                type: guessAudioMimeType(song.mix_url),
              },
            ],
          }
        : {}),
    },
  };
}

export default async function ShareableSongPage({
  params,
}: {
  params: Promise<{ username: string; id: string }>;
}) {
  const { username, id } = await params;
  if (!VALID_HANDLE_RE.test(username) || !id.trim()) {
    notFound();
  }

  const handle = username.toLowerCase();
  const [songRes, personaRes, avatarRes] = await Promise.all([
    fetchWithStatus<SongRecord>(`${API_BASE}/api/songs/${encodeURIComponent(id)}`),
    fetchWithStatus<Persona>(`${API_BASE}/api/personas/${encodeURIComponent(handle)}`),
    fetchWithStatus<AvatarMetadataResponse>(
      `${API_BASE}/api/avatars/${encodeURIComponent(handle)}`
    ),
  ]);

  if (songRes.status === 404 || !isReadySongForHandle(songRes.data, handle)) {
    notFound();
  }

  return (
    <div className="min-h-screen bg-void text-ink-primary flex flex-col">
      <header className="border-b border-hairline bg-chassis px-6 py-4">
        <div className="mx-auto flex max-w-6xl items-center justify-between gap-4">
          <Link href="/" className="inline-flex items-center">
            <BrandWordmark markSize={24} />
          </Link>
          <div className="flex items-center gap-3">
            <Link
              href={`/u/${encodeURIComponent(handle)}?action=talk`}
              className="caliper-btn-signal text-xs"
            >
              Talk to /u/{handle}
            </Link>
          </div>
        </div>
      </header>

      <main className="mx-auto w-full max-w-6xl flex-1 px-6 py-12">
        <SongPageClient
          song={songRes.data}
          handle={handle}
          persona={personaRes.data}
          avatar={avatarRes.data}
        />
      </main>
    </div>
  );
}
