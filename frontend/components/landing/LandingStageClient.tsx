'use client';

import * as React from 'react';
import type { AvatarMetadataResponse, Persona } from '@/lib/api';
import type { AvatarAsset } from '@/lib/twin/renderer';
import { loadTwinCore, type TwinAnimator } from '@/lib/twin/wasm-loader';
import { ErrorBoundary } from '@/components/error-boundary';
import { TwinStage, type AnimatorHandle } from '@/components/twin/TwinStage';

const DEFAULT_FALLBACK_GLB_URL =
  'https://models.readyplayer.me/64b58e72e1858a74e548ab09.glb';

export interface LandingStageClientProps {
  persona: Partial<Persona> | null;
  avatar: AvatarMetadataResponse | null;
  handle: string;
}

function createNoopAnimator(): AnimatorHandle {
  return {
    tick(_nowMs: number, out60: Float32Array) {
      out60.fill(0);
    },
    set_mode() {
      // No-op until twin-core WASM loads.
    },
    set_gaze_target() {
      // No-op until twin-core WASM loads.
    },
    set_reduced_motion() {
      // No-op until twin-core WASM loads.
    },
    set_mood() {
      // No-op until twin-core WASM loads.
    },
  };
}

function resolveStageAsset(
  avatar: AvatarMetadataResponse | null,
  fallbackGlbUrl: string
): AvatarAsset {
  if (avatar?.active?.url) {
    return {
      kind: avatar.active.kind === 'splat' ? 'splat' : 'glb',
      url: avatar.active.url,
      ...(avatar.active.iris_url ? { irisUrl: avatar.active.iris_url } : {}),
      ...(avatar.active.preview_url ? { previewUrl: avatar.active.preview_url } : {}),
    };
  }
  return {
    kind: 'glb',
    url: fallbackGlbUrl,
  };
}

export function LandingStageClient({
  persona,
  avatar,
  handle,
}: LandingStageClientProps) {
  const wasmAnimatorRef = React.useRef<TwinAnimator | null>(null);
  const animatorProxyRef = React.useRef<AnimatorHandle | null>(null);

  if (!animatorProxyRef.current) {
    const noop = createNoopAnimator();
    animatorProxyRef.current = {
      tick: (nowMs, out60) => (wasmAnimatorRef.current ?? noop).tick(nowMs, out60),
      set_mode: (m) => (wasmAnimatorRef.current ?? noop).set_mode(m),
      set_gaze_target: (x, y) => (wasmAnimatorRef.current ?? noop).set_gaze_target(x, y),
      set_reduced_motion: (enabled) =>
        (wasmAnimatorRef.current ?? noop).set_reduced_motion(enabled),
      set_mood: (mood, intensity) => {
        (wasmAnimatorRef.current ?? noop).set_mood?.(mood, intensity);
      },
    };
  }

  React.useEffect(() => {
    let active = true;
    void loadTwinCore()
      .then((twinCore) => {
        if (!active) {
          return;
        }
        const instance = new twinCore.Animator(42);
        instance.set_mode(0);
        wasmAnimatorRef.current = instance;
      })
      .catch(() => {
        // Stay gracefully on the poster + noop animator when WASM is unavailable.
      });
    return () => {
      active = false;
      if (wasmAnimatorRef.current) {
        try {
          wasmAnimatorRef.current.free();
        } catch {
          // Ignore double-free.
        }
        wasmAnimatorRef.current = null;
      }
    };
  }, []);

  const fallbackGlbUrl =
    avatar?.fallback_glb_url || persona?.avatar_glb_url || DEFAULT_FALLBACK_GLB_URL;
  const asset = React.useMemo(
    () => resolveStageAsset(avatar, fallbackGlbUrl),
    [avatar, fallbackGlbUrl]
  );
  const displayName = persona?.display_name || handle;

  return (
    <div className="space-y-3">
      <div className="flex items-center justify-between font-mono text-[11px] uppercase tracking-[0.08em] text-ink-muted">
        <span className="inline-flex items-center gap-2">
          <span className="h-1.5 w-1.5 rounded-full bg-state-live" aria-hidden="true" />
          <span>AI TWIN · /u/{handle}</span>
        </span>
        <span>{asset.kind === 'splat' ? 'LAM SPLAT / IDLE' : 'GLB MESH / IDLE'}</span>
      </div>

      <ErrorBoundary>
        <TwinStage
          asset={asset}
          fallbackGlbUrl={fallbackGlbUrl}
          animator={animatorProxyRef.current}
          energy={0}
          mode="idle"
          alt={`${displayName} digital twin preview`}
        />
      </ErrorBoundary>

      <div className="flex items-center justify-between font-mono text-[10px] uppercase tracking-[0.08em] text-ink-muted">
        <span>POSTER LCP -&gt; LAZY {asset.kind === 'splat' ? 'SPLAT' : 'MESH'}</span>
        <span>ARKIT-52 / WASM</span>
      </div>
    </div>
  );
}
