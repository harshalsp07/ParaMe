import type { Metadata } from 'next';
import { PostcardPlayer } from '@/components/twin/PostcardPlayer';
import { fetchPublicStageAvatar } from '@/lib/twin/stage-media';

export const dynamic = 'force-dynamic';

interface PostcardPageProps {
  params: Promise<{ postcardId: string }>;
}

export async function generateMetadata({ params }: PostcardPageProps): Promise<Metadata> {
  const { postcardId } = await params;
  return {
    title: 'Interactive 3D Postcard · ParaMe',
    description: `Rotate, replay, and remix interactive 3D digital twin postcard ${postcardId.slice(0, 8)}.`,
  };
}

export default async function PostcardPage({ params }: PostcardPageProps) {
  const { postcardId } = await params;
  const apiBase = (process.env.API_BASE_URL || process.env.NEXT_PUBLIC_API_URL || '').replace(/\/$/, '');
  const publicApiBase = (process.env.NEXT_PUBLIC_API_URL || '').replace(/\/$/, '');
  let postcard: {
    title: string;
    handle: string;
    display_name: string;
    duration_ms: number;
    remix_count: number;
    audio_url?: string | null;
    arkit_track_url?: string | null;
    room_spz_url?: string | null;
  } | null = null;
  if (apiBase) {
    try {
      const res = await fetch(`${apiBase}/api/postcards/${encodeURIComponent(postcardId)}`, {
        cache: 'no-store',
      });
      if (res.ok) {
        postcard = await res.json();
      }
    } catch {
      postcard = null;
    }
  }

  const handle = postcard?.handle ?? 'harshal';
  const avatar = await fetchPublicStageAvatar(apiBase, handle);

  return (
    <PostcardPlayer
      postcardId={postcardId}
      title={postcard?.title ?? '3D Postcard'}
      handle={handle}
      displayName={postcard?.display_name ?? 'ParaMe Creator'}
      durationMs={postcard?.duration_ms ?? 4000}
      initialRemixCount={postcard?.remix_count ?? 0}
      apiBaseUrl={publicApiBase}
      avatarAsset={avatar.asset}
      fallbackGlbUrl={avatar.fallbackGlbUrl}
      audioUrl={postcard?.audio_url ?? null}
      arkitTrackUrl={postcard?.arkit_track_url ?? null}
      roomSpzUrl={postcard?.room_spz_url ?? null}
      roomBackdrop={avatar.roomBackdrop}
    />
  );
}
