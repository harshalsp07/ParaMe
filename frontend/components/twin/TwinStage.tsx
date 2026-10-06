'use client';

import * as React from 'react';
import { ReticleFrame } from '@/components/ui/reticle-frame';
import { cn } from '@/lib/utils';
import {
  cacheRendererKind,
  createAdaptiveQualityMonitor,
  pickRendererKind,
  type RendererKind,
} from '@/lib/twin/capabilities';
import type { AvatarAsset, FaceFrame, FaceRenderer, FaceRendererStats } from '@/lib/twin/renderer';
import { TelemetryStrip } from './TelemetryStrip';
import { VuRibbon } from './VuRibbon';
import { SceneBackdrop } from './SceneBackdrop';
import type { RimLightingUniforms } from '@/lib/twin/relight-sampler';
import type { SceneId } from '@/lib/twin/scenes';

const FRAME_BUFFER_LENGTH = 60;
const GAZE_THROTTLE_MS = 33;
const STATS_REPORT_INTERVAL_MS = 250;
const FALLBACK_STAGE_WIDTH = 400;
const FALLBACK_STAGE_HEIGHT = 520;

export type ModeName = 'idle' | 'listening' | 'thinking' | 'speaking' | 'singing';

export const MODE_NAME_TO_ID: Readonly<Record<ModeName, number>> = {
  idle: 0,
  listening: 1,
  thinking: 2,
  speaking: 3,
  singing: 4,
};

/**
 * Matches the real `twin-core::Animator` WASM exports in `twin-core/pkg/twin_core.d.ts`
 * and `TwinAnimator` in `frontend/lib/twin/wasm-loader.ts`.
 */
export interface AnimatorHandle {
  tick(nowMs: number, out60: Float32Array): void;
  set_mode(mode: number): void;
  set_gaze_target(x: number, y: number): void;
  set_reduced_motion(enabled: boolean): void;
  set_mood?: (mood: string, intensity: number) => void;
  set_glance_override_deg?: (deg: number) => void;
  push_visitor_audio_features?: (rms: number, pitchSlope: number) => void;
}

export interface RendererStats extends FaceRendererStats {
  kind: RendererKind;
  dpr: number;
  avgFrameMs: number;
  fallbackTriggered: boolean;
}

export interface RendererFallbackEvent {
  from: RendererKind;
  to: RendererKind;
  reason: string;
}

export interface TwinStageProps {
  asset: AvatarAsset;
  fallbackGlbUrl: string;
  animator: AnimatorHandle;
  energy: number;
  mode: ModeName;
  mood?: string;
  moodIntensity?: number;
  showTelemetry?: boolean;
  onRendererStats?: (stats: RendererStats) => void;
  onRendererFallback?: (event: RendererFallbackEvent) => void;
  onCanvasReady?: (canvas: HTMLCanvasElement | null) => void;
  rendererOverride?: RendererKind;
  alt?: string;
  /** `'framed'` keeps the 4:5 portrait frame with VU bar; `'call'` fills the full call viewport. */
  variant?: 'framed' | 'call';
  sceneId?: SceneId | string;
  className?: string;
}

function clampNdc(value: number): number {
  if (!Number.isFinite(value)) {
    return 0;
  }
  if (value <= -1) {
    return -1;
  }
  return value >= 1 ? 1 : value;
}

function isAbortError(err: unknown): boolean {
  return err instanceof Error && err.name === 'AbortError';
}

function isDeadFallbackUrl(url: string | null | undefined): boolean {
  if (!url) {
    return true;
  }
  return url.includes('models.readyplayer.me');
}

export function TwinStage({
  asset,
  fallbackGlbUrl,
  animator,
  energy,
  mode,
  mood,
  moodIntensity = 0.6,
  showTelemetry = false,
  onRendererStats,
  onRendererFallback,
  onCanvasReady,
  rendererOverride,
  alt,
  variant = 'framed',
  sceneId = 'warm_atelier',
  className,
}: TwinStageProps) {
  const [pointerOffset, setPointerOffset] = React.useState<{ x: number; y: number }>({ x: 0, y: 0 });
  const [rimLight, setRimLight] = React.useState<RimLightingUniforms | null>(null);
  const stageRef = React.useRef<HTMLDivElement | null>(null);
  const canvasHostRef = React.useRef<HTMLDivElement | null>(null);

  const animatorRef = React.useRef<AnimatorHandle>(animator);
  const onStatsRef = React.useRef(onRendererStats);
  const onFallbackRef = React.useRef(onRendererFallback);
  const onCanvasReadyRef = React.useRef(onCanvasReady);
  const showTelemetryRef = React.useRef(showTelemetry);
  const fallbackTriggeredRef = React.useRef(false);
  const reducedMotionRef = React.useRef(false);
  const lastGazeSentMsRef = React.useRef(0);

  animatorRef.current = animator;
  onStatsRef.current = onRendererStats;
  onFallbackRef.current = onRendererFallback;
  onCanvasReadyRef.current = onCanvasReady;
  showTelemetryRef.current = showTelemetry;

  const assetKind = asset.kind;
  const assetUrl = asset.url;
  const assetIrisUrl = asset.irisUrl;
  const assetPreviewUrl = asset.previewUrl;
  const hasSplatAsset = assetKind === 'splat';
  const [activeKind, setActiveKind] = React.useState<RendererKind>(() =>
    hasSplatAsset ? (rendererOverride ?? 'splat') : 'mesh'
  );
  const [firstFrameReady, setFirstFrameReady] = React.useState(false);
  const [telemetry, setTelemetry] = React.useState<RendererStats | null>(null);
  const [probeResolved, setProbeResolved] = React.useState(false);

  // Resolve client capabilities once per asset kind / override change.
  React.useEffect(() => {
    fallbackTriggeredRef.current = false;
    const chosen = pickRendererKind(hasSplatAsset, rendererOverride ? { force: rendererOverride } : undefined);
    setActiveKind(chosen);
    setProbeResolved(true);
  }, [hasSplatAsset, assetUrl, rendererOverride]);

  // Forward mode changes directly to the live animator without remounting the canvas.
  React.useEffect(() => {
    animatorRef.current.set_mode(MODE_NAME_TO_ID[mode]);
  }, [mode, animator]);

  // Forward mood changes directly to the live animator without remounting the canvas.
  React.useEffect(() => {
    if (mood !== undefined && typeof animatorRef.current.set_mood === 'function') {
      animatorRef.current.set_mood(mood, moodIntensity);
    }
  }, [mood, moodIntensity, animator]);

  // Subscribe to prefers-reduced-motion and forward updates to animator.
  React.useEffect(() => {
    if (typeof window === 'undefined' || typeof window.matchMedia !== 'function') {
      return;
    }
    const mql = window.matchMedia('(prefers-reduced-motion: reduce)');
    reducedMotionRef.current = mql.matches;
    animatorRef.current.set_reduced_motion(mql.matches);

    const onChange = (event: MediaQueryListEvent) => {
      reducedMotionRef.current = event.matches;
      animatorRef.current.set_reduced_motion(event.matches);
    };

    if (typeof mql.addEventListener === 'function') {
      mql.addEventListener('change', onChange);
      return () => mql.removeEventListener('change', onChange);
    }
    if (typeof mql.addListener === 'function') {
      mql.addListener(onChange);
      return () => mql.removeListener(onChange);
    }
    return undefined;
  }, [animator]);

  // Persistent renderer + single requestAnimationFrame loop.
  React.useEffect(() => {
    if (!probeResolved) {
      return;
    }
    const host = canvasHostRef.current;
    if (!host) {
      return;
    }

    const abortController = new AbortController();
    const { signal } = abortController;

    let disposed = false;
    let rafId: number | null = null;
    let renderer: FaceRenderer | null = null;
    let resizeObserver: ResizeObserver | null = null;
    let reportedFirstFrame = false;
    let lastTickMs: number | null = null;
    let lastStatsMs = 0;

    setFirstFrameReady(false);

    const initialDpr =
      typeof window !== 'undefined' && Number.isFinite(window.devicePixelRatio)
        ? Math.min(Math.max(window.devicePixelRatio, 1), 2)
        : 1;
    const qualityMonitor = createAdaptiveQualityMonitor(initialDpr);

    // Pre-allocated zero-copy FaceFrame views over the 60-float WASM output buffer.
    const frameBuf = new Float32Array(FRAME_BUFFER_LENGTH);
    const faceFrame: FaceFrame = {
      blendshapes: frameBuf.subarray(0, 52),
      head: frameBuf.subarray(52, 56),
      eyeL: frameBuf.subarray(56, 58),
      eyeR: frameBuf.subarray(58, 60),
    };

    const getHostSize = () => ({
      width: host.clientWidth > 0 ? host.clientWidth : FALLBACK_STAGE_WIDTH,
      height: host.clientHeight > 0 ? host.clientHeight : FALLBACK_STAGE_HEIGHT,
    });

    const triggerFallbackToMesh = (reason: string) => {
      if (disposed || activeKind !== 'splat') {
        return;
      }
      if (reason === 'low-fps-3s' && isDeadFallbackUrl(fallbackGlbUrl)) {
        return;
      }
      disposed = true;
      if (rafId !== null) {
        window.cancelAnimationFrame(rafId);
        rafId = null;
      }
      abortController.abort();
      cacheRendererKind('mesh');
      fallbackTriggeredRef.current = true;
      setActiveKind('mesh');
      onFallbackRef.current?.({ from: 'splat', to: 'mesh', reason });
    };

    const tick = (nowMs: number) => {
      if (disposed || !renderer) {
        return;
      }

      const now = Number.isFinite(nowMs) ? nowMs : performance.now();
      const dtMs = lastTickMs === null ? 0 : now - lastTickMs;
      lastTickMs = now;

      animatorRef.current.tick(now, frameBuf);
      renderer.apply(faceFrame);
      renderer.render();

      const sceneReady = typeof renderer.isReady === 'function' ? renderer.isReady() : true;
      if (sceneReady && !reportedFirstFrame) {
        reportedFirstFrame = true;
        setFirstFrameReady(true);
        const canvasEl = host.querySelector('canvas');
        onCanvasReadyRef.current?.(canvasEl instanceof HTMLCanvasElement ? canvasEl : null);
      }

      if (sceneReady) {
        const quality = qualityMonitor.sample(dtMs);
        if (quality.shouldDropDpr) {
          const { width, height } = getHostSize();
          renderer.resize(width, height, quality.dpr);
        }

        if (activeKind === 'splat' && quality.shouldFallback) {
          triggerFallbackToMesh('low-fps-3s');
          return;
        }

        if (now - lastStatsMs >= STATS_REPORT_INTERVAL_MS) {
          lastStatsMs = now;
          const base = renderer.stats();
          const effectiveFps = base.fps > 0 ? base.fps : quality.rollingFps;
          const snapshot: RendererStats = {
            kind: activeKind,
            fps: effectiveFps,
            drawMs: base.drawMs,
            ...(base.splats !== undefined ? { splats: base.splats } : {}),
            dpr: quality.dpr,
            avgFrameMs: quality.avgFrameMs,
            fallbackTriggered: fallbackTriggeredRef.current,
          };
          onStatsRef.current?.(snapshot);
          if (showTelemetryRef.current) {
            setTelemetry(snapshot);
          }
        }
      }

      rafId = window.requestAnimationFrame(tick);
    };

    const mount = async () => {
      try {
        let nextRenderer: FaceRenderer;
        let loadAsset: AvatarAsset;

        if (activeKind === 'splat' && assetKind === 'splat') {
          // Keep gaussian-splat-renderer-for-lam strictly out of the main bundle.
          const { SplatFaceRenderer } = await import('@/lib/twin/splat-renderer');
          if (disposed || signal.aborted) {
            return;
          }
          nextRenderer = new SplatFaceRenderer(host);
          loadAsset = {
            kind: 'splat',
            url: assetUrl,
            ...(assetIrisUrl ? { irisUrl: assetIrisUrl } : {}),
            ...(assetPreviewUrl ? { previewUrl: assetPreviewUrl } : {}),
          };
        } else {
          const { MeshFaceRenderer } = await import('@/lib/twin/mesh-renderer');
          if (disposed || signal.aborted) {
            return;
          }
          nextRenderer = new MeshFaceRenderer(host);
          loadAsset =
            assetKind === 'glb'
              ? {
                  kind: 'glb',
                  url: assetUrl,
                  ...(assetPreviewUrl ? { previewUrl: assetPreviewUrl } : {}),
                }
              : {
                  kind: 'glb',
                  url: fallbackGlbUrl,
                  ...(assetPreviewUrl ? { previewUrl: assetPreviewUrl } : {}),
                };
        }

        renderer = nextRenderer;
        const { width, height } = getHostSize();
        renderer.resize(width, height, qualityMonitor.getDpr());

        if (typeof ResizeObserver === 'function') {
          resizeObserver = new ResizeObserver(() => {
            if (disposed || !renderer) {
              return;
            }
            const next = getHostSize();
            renderer.resize(next.width, next.height, qualityMonitor.getDpr());
          });
          resizeObserver.observe(host);
        }

        await renderer.load(loadAsset, signal);
        if (disposed || signal.aborted) {
          return;
        }

        animatorRef.current.set_reduced_motion(reducedMotionRef.current);
        lastTickMs = null;
        rafId = window.requestAnimationFrame(tick);
      } catch (err) {
        if (disposed || signal.aborted || isAbortError(err)) {
          return;
        }
        if (activeKind === 'splat') {
          triggerFallbackToMesh('splat-load-error');
        } else {
          console.warn('TwinStage: mesh renderer failed to load avatar', err);
        }
      }
    };

    void mount();

    return () => {
      disposed = true;
      abortController.abort();
      if (rafId !== null) {
        window.cancelAnimationFrame(rafId);
        rafId = null;
      }
      if (resizeObserver) {
        resizeObserver.disconnect();
        resizeObserver = null;
      }
      if (renderer) {
        renderer.dispose();
        renderer = null;
      }
      onCanvasReadyRef.current?.(null);
    };
  }, [probeResolved, activeKind, assetKind, assetUrl, assetIrisUrl, assetPreviewUrl, fallbackGlbUrl]);

  const handlePointerMove = React.useCallback((event: React.PointerEvent<HTMLDivElement>) => {
    const now = typeof performance !== 'undefined' ? performance.now() : Date.now();
    if (now - lastGazeSentMsRef.current < GAZE_THROTTLE_MS) {
      return;
    }
    const el = stageRef.current;
    if (!el) {
      return;
    }
    const rect = el.getBoundingClientRect();
    if (rect.width <= 0 || rect.height <= 0) {
      return;
    }
    lastGazeSentMsRef.current = now;
    const x = clampNdc(((event.clientX - rect.left) / rect.width) * 2 - 1);
    const y = clampNdc(-(((event.clientY - rect.top) / rect.height) * 2 - 1));
    animatorRef.current.set_gaze_target(x, y);
  }, []);

  const handlePointerLeave = React.useCallback(() => {
    lastGazeSentMsRef.current = 0;
    animatorRef.current.set_gaze_target(0, 0);
  }, []);

  const isActive = mode === 'speaking' || mode === 'singing' || mode === 'listening';

  if (variant === 'call') {
    return (
      <div className={cn('relative h-full w-full overflow-hidden bg-void', className)}>
        <div
          ref={stageRef}
          onPointerMove={(e) => {
            handlePointerMove(e);
            if (!reducedMotionRef.current && stageRef.current) {
              const rect = stageRef.current.getBoundingClientRect();
              if (rect.width > 0 && rect.height > 0) {
                setPointerOffset({
                  x: clampNdc(((e.clientX - rect.left) / rect.width) * 2 - 1),
                  y: clampNdc(((e.clientY - rect.top) / rect.height) * 2 - 1),
                });
              }
            }
          }}
          onPointerLeave={() => {
            handlePointerLeave();
            setPointerOffset({ x: 0, y: 0 });
          }}
          className="relative h-full w-full overflow-hidden bg-void"
          style={
            rimLight
              ? ({
                  '--scene-rim-left': rimLight.uRimLeftColor,
                  '--scene-rim-right': rimLight.uRimRightColor,
                } as React.CSSProperties)
              : undefined
          }
        >
          {/* Real layered studio backdrop (Poly Haven CC0 + atmosphere + solar mirror) */}
          <SceneBackdrop
            sceneId={sceneId}
            pointerOffset={pointerOffset}
            onRimLightingChange={setRimLight}
          />

          {/* Subtle warm edge rim light tint derived from sampled backdrop edges */}
          {rimLight && (
            <div
              aria-hidden="true"
              className="pointer-events-none absolute inset-0 z-[1]"
              style={{
                background: `radial-gradient(ellipse 40% 60% at 14% 48%, color-mix(in srgb, ${rimLight.uRimLeftColor} ${Math.round(rimLight.uRimLeftIntensity * 100)}%, transparent) 0%, transparent 70%), radial-gradient(ellipse 40% 60% at 86% 48%, color-mix(in srgb, ${rimLight.uRimRightColor} ${Math.round(rimLight.uRimRightIntensity * 100)}%, transparent) 0%, transparent 70%)`,
              }}
            />
          )}
          {/* Subtle cinema portrait reticle corners inset from viewport edges */}
          <span
            aria-hidden="true"
            className={cn(
              'pointer-events-none absolute left-4 top-16 z-10 h-4 w-4 border-l border-t transition-colors duration-200 ease-detent sm:left-6',
              isActive ? 'border-signal' : 'border-strong'
            )}
          />
          <span
            aria-hidden="true"
            className={cn(
              'pointer-events-none absolute right-4 top-16 z-10 h-4 w-4 border-r border-t transition-colors duration-200 ease-detent sm:right-6',
              isActive ? 'border-signal' : 'border-strong'
            )}
          />
          <span
            aria-hidden="true"
            className={cn(
              'pointer-events-none absolute bottom-24 left-4 z-10 h-4 w-4 border-b border-l transition-colors duration-200 ease-detent sm:left-6',
              isActive ? 'border-signal' : 'border-strong'
            )}
          />
          <span
            aria-hidden="true"
            className={cn(
              'pointer-events-none absolute bottom-24 right-4 z-10 h-4 w-4 border-b border-r transition-colors duration-200 ease-detent sm:right-6',
              isActive ? 'border-signal' : 'border-strong'
            )}
          />

          {/* Persistent full-bleed WebGL mounting node */}
          <div
            ref={canvasHostRef}
            className="absolute inset-0 z-[2] h-full w-full transition-opacity duration-[220ms] ease-detent"
            style={{ opacity: firstFrameReady ? 1 : 0 }}
          />

          {/* Seamless studio poster WebP matching the live camera crop */}
          {asset.previewUrl ? (
            // eslint-disable-next-line @next/next/no-img-element
            <img
              src={asset.previewUrl}
              alt={alt ?? ''}
              fetchPriority="high"
              loading="eager"
              decoding="sync"
              className="pointer-events-none absolute inset-0 z-[2] h-full w-full object-contain object-center transition-opacity duration-[220ms] ease-detent"
              style={{ opacity: firstFrameReady ? 0 : 1 }}
            />
          ) : (
            <div
              aria-hidden="true"
              className="pointer-events-none absolute inset-0 z-[2] flex items-center justify-center caliper-dot-grid transition-opacity duration-[220ms] ease-detent"
              style={{ opacity: firstFrameReady ? 0 : 1 }}
            >
              <span className="caliper-label">STAGE READY</span>
            </div>
          )}

          {/* Soft bottom legibility scrim so live captions and call dock sit effortlessly */}
          <div
            aria-hidden="true"
            className="pointer-events-none absolute inset-x-0 bottom-0 z-[3] h-48 bg-gradient-to-t from-void via-[color-mix(in_srgb,var(--bg-void)_72%,transparent)] to-transparent"
          />
          {/* Subtle top legibility scrim */}
          <div
            aria-hidden="true"
            className="pointer-events-none absolute inset-x-0 top-0 z-[3] h-24 bg-gradient-to-b from-[color-mix(in_srgb,var(--bg-void)_80%,transparent)] to-transparent"
          />

          {showTelemetry && (
            <div className="pointer-events-none absolute right-5 top-20 z-20">
              <TelemetryStrip stats={telemetry} />
            </div>
          )}
        </div>
      </div>
    );
  }

  return (
    <div className={cn('w-full', className)}>
      <ReticleFrame
        active={isActive}
        className="overflow-hidden border border-hairline bg-void"
      >
        <div
          ref={stageRef}
          onPointerMove={handlePointerMove}
          onPointerLeave={handlePointerLeave}
          className="relative aspect-[4/5] w-full overflow-hidden bg-well"
        >
          {/* Persistent WebGL mounting node; cross-fades in once first frame renders */}
          <div
            ref={canvasHostRef}
            className="absolute inset-0 h-full w-full transition-opacity duration-[180ms] ease-detent"
            style={{ opacity: firstFrameReady ? 1 : 0 }}
          />

          {/* Immediate eager LCP poster WebP; cross-fades out over 180ms */}
          {asset.previewUrl ? (
            // eslint-disable-next-line @next/next/no-img-element
            <img
              src={asset.previewUrl}
              alt={alt ?? ''}
              fetchPriority="high"
              loading="eager"
              decoding="sync"
              className="pointer-events-none absolute inset-0 h-full w-full object-cover transition-opacity duration-[180ms] ease-detent"
              style={{ opacity: firstFrameReady ? 0 : 1 }}
            />
          ) : (
            <div
              aria-hidden="true"
              className="pointer-events-none absolute inset-0 flex items-center justify-center bg-well caliper-dot-grid transition-opacity duration-[180ms] ease-detent"
              style={{ opacity: firstFrameReady ? 0 : 1 }}
            >
              <span className="caliper-label">STAGE READY</span>
            </div>
          )}
        </div>
      </ReticleFrame>

      <VuRibbon energy={energy} mode={mode} />

      {showTelemetry && <TelemetryStrip stats={telemetry} />}
    </div>
  );
}
