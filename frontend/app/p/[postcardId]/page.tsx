import type { Metadata } from 'next';
import { PostcardPlayer } from '@/components/twin/PostcardPlayer';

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

  return (
    <PostcardPlayer
      postcardId={postcardId}
      title={postcard?.title ?? '3D Postcard'}
      handle={postcard?.handle ?? 'harshal'}
      displayName={postcard?.display_name ?? 'ParaMe Creator'}
      durationMs={postcard?.duration_ms ?? 4000}
      initialRemixCount={postcard?.remix_count ?? 0}
      apiBaseUrl={publicApiBase}
    />
  );
}
