import type { Metadata } from 'next';
import Link from 'next/link';

export const dynamic = 'force-dynamic';

interface PostcardPageProps {
  params: Promise<{ postcardId: string }>;
}

export async function generateMetadata({ params }: PostcardPageProps): Promise<Metadata> {
  const { postcardId } = await params;
  return {
    title: `Interactive 3D Postcard · ParaMe`,
    description: `Rotate, replay, and remix interactive 3D digital twin postcard ${postcardId.slice(0, 8)}.`,
  };
}

export default async function PostcardPage({ params }: PostcardPageProps) {
  const { postcardId } = await params;
  const apiBase = (process.env.API_BASE_URL || process.env.NEXT_PUBLIC_API_URL || '').replace(/\/$/, '');
  let postcard: { title: string; handle: string; display_name: string; duration_ms: number; remix_count: number } | null = null;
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
    <main className="flex min-h-[100dvh] flex-col items-center justify-center bg-void p-6 text-ink-primary">
      <div className="w-full max-w-lg space-y-5 rounded-[var(--radius-card)] border border-hairline bg-chassis p-8 text-center">
        <div className="caliper-label">INTERACTIVE 3D POSTCARD</div>
        <h1 className="text-2xl font-semibold">
          {postcard ? postcard.title : '3D Postcard'}
        </h1>
        <p className="text-[13px] text-ink-secondary">
          {postcard
            ? `By ${postcard.display_name} (@${postcard.handle}) · ${Math.round(postcard.duration_ms / 1000)}s · ${postcard.remix_count} remixes`
            : 'Open or create an interactive 3D postcard inside ParaMe Studio.'}
        </p>
        <div className="flex flex-wrap justify-center gap-3">
          <Link
            href={postcard ? `/u/${postcard.handle}` : '/'}
            className="caliper-btn-signal inline-flex"
          >
            {postcard ? `Talk to @${postcard.handle}` : 'Explore ParaMe'}
          </Link>
          <Link
            href="/dashboard"
            className="inline-flex items-center rounded-[var(--radius-control)] border border-strong bg-well px-4 py-2 text-[12px] font-medium text-ink-primary hover:bg-raised"
          >
            Remix with Your Twin
          </Link>
        </div>
      </div>
    </main>
  );
}
