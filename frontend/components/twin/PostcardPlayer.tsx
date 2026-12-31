'use client';

import * as React from 'react';
import Link from 'next/link';
import { buildDirectorCameraScript } from '@/lib/twin/ai-director';
import { resolveAnchorTransform } from '@/lib/twin/prop-anchor-engine';

export interface PostcardPlayerProps {
  postcardId: string;
  title: string;
  handle: string;
  displayName: string;
  durationMs: number;
  initialRemixCount: number;
  apiBaseUrl: string;
}

export function PostcardPlayer({
  postcardId,
  title,
  handle,
  displayName,
  durationMs,
  initialRemixCount,
  apiBaseUrl,
}: PostcardPlayerProps) {
  const [yawDeg, setYawDeg] = React.useState(0);
  const [dragging, setDragging] = React.useState(false);
  const [remixCount, setRemixCount] = React.useState(initialRemixCount);
  const [remixing, setRemixing] = React.useState(false);
  const [remixError, setRemixError] = React.useState<string | null>(null);
  const startXRef = React.useRef(0);
  const startYawRef = React.useRef(0);

  const clampYaw = React.useCallback((deg: number) => Math.max(-55, Math.min(55, Math.round(deg))), []);

  const cameraScript = React.useMemo(
    () =>
      buildDirectorCameraScript(
        [
          { tMs: Math.round(durationMs * 0.35), energy: 0.85, emotion: 'laugh' },
          { tMs: Math.round(durationMs * 0.7), energy: 0.6 },
        ],
        Math.max(3000, durationMs || 4000)
      ),
    [durationMs]
  );
  const propAnchor = React.useMemo(() => resolveAnchorTransform('head_eyes'), []);

  const handleRemix = React.useCallback(async () => {
    setRemixing(true);
    setRemixError(null);
    try {
      const base = apiBaseUrl.replace(/\/$/, '');
      if (!base) {
        setRemixError('Remix API is not configured in this preview.');
        return;
      }
      const res = await fetch(`${base}/api/postcards/${encodeURIComponent(postcardId)}/remix`, {
        method: 'POST',
      });
      if (!res.ok) {
        setRemixError('Could not record remix right now. Please try again.');
        return;
      }
      const data = (await res.json()) as { remix_count?: number };
      if (typeof data.remix_count === 'number') {
        setRemixCount(data.remix_count);
        return;
      }
      setRemixError('Server returned an unexpected remix response.');
    } catch {
      setRemixError('Network error while remixing postcard. Please try again.');
    } finally {
      setRemixing(false);
    }
  }, [apiBaseUrl, postcardId]);

  return (
    <main className="flex min-h-[100dvh] flex-col items-center justify-center bg-void p-6 text-ink-primary">
      <div className="w-full max-w-xl space-y-5 rounded-[var(--radius-card)] border border-hairline bg-chassis p-8 text-center">
        <div className="caliper-label">INTERACTIVE POSTCARD · BETA PREVIEW</div>
        <h1 className="text-2xl font-semibold">{title}</h1>
        <p className="text-[13px] text-ink-secondary">
          By {displayName} (@{handle}) · {Math.max(1, Math.round((durationMs || 4000) / 1000))}s ·{' '}
          {remixCount} remixes
        </p>

        <div
          role="group"
          aria-label="Drag or use buttons to rotate postcard preview"
          onPointerDown={(e) => {
            setDragging(true);
            startXRef.current = e.clientX;
            startYawRef.current = yawDeg;
          }}
          onPointerMove={(e) => {
            if (!dragging) return;
            const next = startYawRef.current + (e.clientX - startXRef.current) * 0.4;
            setYawDeg(clampYaw(next));
          }}
          onPointerUp={() => setDragging(false)}
          onPointerLeave={() => setDragging(false)}
          className="flex h-44 cursor-grab select-none flex-col items-center justify-center gap-2 rounded-[var(--radius-card)] border border-strong bg-well px-4 active:cursor-grabbing"
        >
          <span
            className="font-mono text-sm font-semibold text-ink-primary transition-transform"
            style={{ transform: `perspective(420px) rotateY(${yawDeg}deg)` }}
          >
            @{handle} · {yawDeg}°
          </span>
          <span className="font-mono text-[10px] uppercase tracking-[0.08em] text-ink-muted">
            Preview · {cameraScript.length} planned cuts · slot scale {propAnchor.scale}
          </span>
        </div>

        <div className="flex flex-wrap justify-center gap-2">
          <button
            type="button"
            onClick={() => setYawDeg((d) => clampYaw(d - 15))}
            className="caliper-btn-ghost px-3 py-1.5 text-xs"
          >
            Rotate Left
          </button>
          <button
            type="button"
            onClick={() => setYawDeg(0)}
            disabled={yawDeg === 0}
            className="caliper-btn-ghost px-3 py-1.5 text-xs"
          >
            Reset
          </button>
          <button
            type="button"
            onClick={() => setYawDeg((d) => clampYaw(d + 15))}
            className="caliper-btn-ghost px-3 py-1.5 text-xs"
          >
            Rotate Right
          </button>
        </div>

        {remixError && (
          <p role="alert" className="text-xs text-state-error">
            {remixError}
          </p>
        )}

        <div className="flex flex-wrap justify-center gap-3">
          <Link href={`/u/${handle}`} className="caliper-btn-signal inline-flex">
            Talk to @{handle}
          </Link>
          <button
            type="button"
            disabled={remixing}
            onClick={() => void handleRemix()}
            className="inline-flex items-center rounded-[var(--radius-control)] border border-strong bg-well px-4 py-2 text-[12px] font-medium text-ink-primary hover:bg-raised disabled:opacity-60"
          >
            {remixing ? 'Remixing…' : 'Remix with Your Twin'}
          </button>
        </div>
      </div>
    </main>
  );
}
