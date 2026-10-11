'use client';

import * as React from 'react';
import Link from 'next/link';
import { ArrowUpRight } from 'lucide-react';
import type { AvatarMetadataResponse, Persona } from '@/lib/api';
import type { AvatarAsset } from '@/lib/twin/renderer';
import { loadTwinCore, type TwinAnimator } from '@/lib/twin/wasm-loader';
import { ErrorBoundary } from '@/components/error-boundary';
import { ReticleFrame } from '@/components/ui/reticle-frame';
import { TwinStage, type AnimatorHandle, type ModeName } from '@/components/twin/TwinStage';
import {
  HERO_MOODS,
  InteractiveStageControls,
  type HeroMoodOption,
} from '@/components/landing/InteractiveStageControls';
import type { SceneId } from '@/lib/twin/scenes';

const DEFAULT_FALLBACK_GLB_URL = '/models/default-avatar.glb';

function isDeadFallbackUrl(url: string | null | undefined): boolean {
  if (!url) return true;
  return url.includes('models.readyplayer.me');
}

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
  const [sceneId, setSceneId] = React.useState<SceneId>('warm_atelier');
  const [activeMood, setActiveMood] = React.useState<HeroMoodOption>(HERO_MOODS[0]);

  const handleSelectMood = React.useCallback((option: HeroMoodOption) => {
    setActiveMood(option);
    animatorProxyRef.current?.set_mood?.(option.mood, option.intensity);
  }, []);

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

  const hasLiveAsset = Boolean(
    avatar?.active?.url || !isDeadFallbackUrl(persona?.avatar_glb_url || avatar?.fallback_glb_url)
  );

  React.useEffect(() => {
    if (!hasLiveAsset) return;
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
  }, [hasLiveAsset]);

  const fallbackGlbUrl =
    avatar?.fallback_glb_url || persona?.avatar_glb_url || DEFAULT_FALLBACK_GLB_URL;
  const asset = React.useMemo(
    () => resolveStageAsset(avatar, fallbackGlbUrl),
    [avatar, fallbackGlbUrl]
  );
  const displayName = persona?.display_name || handle;

  return (
    <div className="space-y-3">
      <div className="flex items-center justify-between text-xs text-ink-muted">
        <span className="inline-flex items-center gap-2 font-mono text-[11px] uppercase tracking-[0.06em]">
          <span
            className={`h-1.5 w-1.5 rounded-full ${hasLiveAsset ? 'bg-state-live' : 'bg-ink-muted'}`}
            aria-hidden="true"
          />
          <span>AI twin · /u/{handle}</span>
        </span>
        <span className="font-mono text-[11px] uppercase tracking-[0.06em]">
          {hasLiveAsset ? (asset.kind === 'splat' ? 'Gaussian splat' : '3D mesh') : 'Awaiting portrait'}
        </span>
      </div>

      {hasLiveAsset ? (
        <ErrorBoundary>
          <TwinStage
            asset={asset}
            fallbackGlbUrl={fallbackGlbUrl}
            animator={animatorProxyRef.current}
            energy={activeMood.mode === 'listening' ? 0.18 : 0}
            mode={activeMood.mode as ModeName}
            mood={activeMood.mood}
            moodIntensity={activeMood.intensity}
            sceneId={sceneId}
            alt={`${displayName} digital twin preview`}
          />
        </ErrorBoundary>
      ) : (
        <ReticleFrame className="aspect-[4/5] w-full max-w-[440px] mx-auto bg-chassis flex flex-col items-center justify-center p-8 text-center">
          <div className="space-y-5 max-w-[260px]">
            <div className="mx-auto flex h-14 w-14 items-center justify-center rounded-full border border-strong bg-well">
              <span className="h-2.5 w-2.5 rounded-full bg-signal" aria-hidden="true" />
            </div>
            <div className="space-y-2">
              <p className="text-sm font-semibold text-ink-primary">
                No 3D portrait published yet
              </p>
              <p className="text-xs leading-relaxed text-ink-secondary">
                Upload a front-facing portrait in Face Studio to generate {displayName}&apos;s live Gaussian splat head.
              </p>
            </div>
            <Link href="/dashboard/face" className="caliper-btn-ghost">
              <span>Open Face Studio</span>
              <ArrowUpRight className="h-3.5 w-3.5" aria-hidden="true" />
            </Link>
          </div>
        </ReticleFrame>
      )}

      {hasLiveAsset && (
        <InteractiveStageControls
          sceneId={sceneId}
          moodId={activeMood.id}
          onSelectScene={setSceneId}
          onSelectMood={handleSelectMood}
        />
      )}
    </div>
  );
}
