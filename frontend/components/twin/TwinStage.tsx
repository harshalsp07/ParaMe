'use client';

import * as React from 'react';
import { ReticleFrame } from '@/components/ui/reticle-frame';
import { cn } from '@/lib/utils';
import {
  cacheRendererKind,
  createAdaptiveQualityMonitor,
  pickRendererKind,
  resetRendererPreference,
  type RendererKind,
} from '@/lib/twin/capabilities';
import type { AvatarAsset, FaceFrame, FaceRenderer, FaceRendererStats } from '@/lib/twin/renderer';
import { TelemetryStrip } from './TelemetryStrip';
import { VuRibbon } from './VuRibbon';
import { SceneBackdrop } from './SceneBackdrop';
import type { RoomBackdropMetadata } from '@/lib/api';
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

const DEFAULT_SAFE_GLB_URL = '/models/default-avatar.glb';

export type FramingMode = 'portrait' | 'bust';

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
  onResetRenderer?: () => void;
  rendererOverride?: 'auto' | RendererKind;
  framing?: FramingMode;
  enableOrbit?: boolean;
  resetViewSignal?: number;
  alt?: string;
  /** `'framed'` keeps the 4:5 portrait frame with VU bar; `'call'` fills the full call viewport. */
  variant?: 'framed' | 'call';
  /** Defers heavy 3D WebGL bundle import until user interaction or post-load idle (improves LCP/TBT/JS budget). */
  deferEngineUntilInteraction?: boolean;
  sceneId?: SceneId | string;
  customRoom?: RoomBackdropMetadata | null;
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

function resolveSafeFallbackGlbUrl(url: string | null | undefined): string {
  return isDeadFallbackUrl(url) ? DEFAULT_SAFE_GLB_URL : url!;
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
  onResetRenderer,
  rendererOverride,
  framing = 'portrait',
  enableOrbit = false,
  resetViewSignal = 0,
  alt,
  variant = 'framed',
  deferEngineUntilInteraction = false,
  sceneId = 'warm_atelier',
  customRoom = null,
  className,
}: TwinStageProps) {
  const [pointerOffset, setPointerOffset] = React.useState<{ x: number; y: number }>({ x: 0, y: 0 });
  const [rimLight, setRimLight] = React.useState<RimLightingUniforms | null>(null);
  const stageRef = React.useRef<HTMLDivElement | null>(null);
  const canvasHostRef = React.useRef<HTMLDivElement | null>(null);

  const animatorRef = React.useRef<AnimatorHandle>(animator);
  const rendererInstanceRef = React.useRef<FaceRenderer | null>(null);
  const modeRef = React.useRef<ModeName>(mode);
  const framingRef = React.useRef<FramingMode>(framing);
  const enableOrbitRef = React.useRef<boolean>(enableOrbit);
  const onStatsRef = React.useRef(onRendererStats);
  const onFallbackRef = React.useRef(onRendererFallback);
  const onCanvasReadyRef = React.useRef(onCanvasReady);
  const showTelemetryRef = React.useRef(showTelemetry);
  const fallbackTriggeredRef = React.useRef(false);
  const reducedMotionRef = React.useRef(false);
  const lastGazeSentMsRef = React.useRef(0);

  animatorRef.current = animator;
  modeRef.current = mode;
  framingRef.current = framing;
  enableOrbitRef.current = enableOrbit;
  onStatsRef.current = onRendererStats;
  onFallbackRef.current = onRendererFallback;
  onCanvasReadyRef.current = onCanvasReady;
  showTelemetryRef.current = showTelemetry;

  const assetKind = asset.kind;
  const assetUrl = asset.url;
  const assetIrisUrl = asset.irisUrl;
  const assetPreviewUrl = asset.previewUrl;
  const hasSplatAsset = assetKind === 'splat';
  const forcedRenderer: RendererKind | undefined =
    rendererOverride && rendererOverride !== 'auto' ? rendererOverride : undefined;
  const shouldDefer = Boolean(deferEngineUntilInteraction && assetPreviewUrl);
  const [activeKind, setActiveKind] = React.useState<RendererKind>(() =>
    hasSplatAsset ? (forcedRenderer ?? 'splat') : 'mesh'
  );
  const [firstFrameReady, setFirstFrameReady] = React.useState(false);
  const [telemetry, setTelemetry] = React.useState<RendererStats | null>(null);
  const [probeResolved, setProbeResolved] = React.useState(false);
  const [engineActivated, setEngineActivated] = React.useState(!shouldDefer);
  const [stageError, setStageError] = React.useState<string | null>(null);
  const [contextLost, setContextLost] = React.useState(false);
  const [retryNonce, setRetryNonce] = React.useState(0);

  // Immediately mount WebGL when no poster preview exists instead of stalling 10s.
  React.useEffect(() => {
    if (!shouldDefer && !engineActivated) {
      setEngineActivated(true);
    }
  }, [shouldDefer, engineActivated]);

  // When deferred (with a poster preview), wake the 3D engine on user intent or post-load idle.
  React.useEffect(() => {
    if (engineActivated || !shouldDefer || typeof window === 'undefined') {
      return undefined;
    }
    let activated = false;
    let fallbackTimer: number | null = null;
    const activate = () => {
      if (activated) {
        return;
      }
      activated = true;
      setEngineActivated(true);
      cleanup();
    };
    const onPointerMove = (ev: Event) => {
      const pe = ev as PointerEvent;
      if (pe.movementX === 0 && pe.movementY === 0) {
        return;
      }
      activate();
    };
    const events: Array<keyof WindowEventMap> = [
      'pointerdown',
      'touchstart',
      'keydown',
      'scroll',
    ];
    const onLoad = () => {
      // Give initial paint/network-quiet plenty of room on slower devices/networks
      // before opportunistically warming the multi-MB 3D engine for motionless viewers.
      fallbackTimer = window.setTimeout(activate, 10_000);
    };
    const cleanup = () => {
      window.removeEventListener('pointermove', onPointerMove);
      for (const ev of events) {
        window.removeEventListener(ev, activate);
      }
      window.removeEventListener('load', onLoad);
      if (fallbackTimer !== null) {
        window.clearTimeout(fallbackTimer);
        fallbackTimer = null;
      }
    };
    window.addEventListener('pointermove', onPointerMove, { passive: true });
    for (const ev of events) {
      window.addEventListener(ev, activate, { passive: true, once: true });
    }
    if (document.readyState === 'complete') {
      onLoad();
    } else {
      window.addEventListener('load', onLoad, { once: true });
    }
    return cleanup;
  }, [engineActivated, shouldDefer]);

  // Also wake immediately if the twin becomes active (talk/chat/sing/listening).
  React.useEffect(() => {
    if (!engineActivated && mode !== 'idle') {
      setEngineActivated(true);
    }
  }, [engineActivated, mode]);

  // Resolve client capabilities once per asset kind / override change.
  React.useEffect(() => {
    fallbackTriggeredRef.current = false;
    setStageError(null);
    setContextLost(false);
    const chosen = pickRendererKind(hasSplatAsset, forcedRenderer ? { force: forcedRenderer } : undefined);
    setActiveKind(chosen);
    setProbeResolved(true);
  }, [hasSplatAsset, assetUrl, forcedRenderer]);

  // Forward live framing, orbit, and view reset updates without remounting WebGL.
  React.useEffect(() => {
    const active = rendererInstanceRef.current as
      | (FaceRenderer & { setFraming?: (mode: FramingMode) => void })
      | null;
    active?.setFraming?.(framing);
  }, [framing]);

  React.useEffect(() => {
    const active = rendererInstanceRef.current as
      | (FaceRenderer & { setOrbitEnabled?: (enabled: boolean) => void })
      | null;
    active?.setOrbitEnabled?.(enableOrbit);
  }, [enableOrbit]);

  React.useEffect(() => {
    if (resetViewSignal <= 0) {
      return;
    }
    const active = rendererInstanceRef.current as
      | (FaceRenderer & { resetView?: () => void })
      | null;
    active?.resetView?.();
  }, [resetViewSignal]);

  // Forward mode changes directly to the live animator and renderer without remounting the canvas.
  React.useEffect(() => {
    animatorRef.current.set_mode(MODE_NAME_TO_ID[mode]);
    rendererInstanceRef.current?.setMode?.(mode);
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
    if (!probeResolved || !engineActivated) {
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
    setStageError(null);
    setContextLost(false);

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
      cacheRendererKind('mesh', { source: 'auto' });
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
          nextRenderer = new MeshFaceRenderer(host, {
            framing: framingRef.current,
            enableOrbit: enableOrbitRef.current,
            onContextLost: () => {
              if (!disposed) {
                setContextLost(true);
              }
            },
            onContextRestored: () => {
              if (!disposed) {
                setContextLost(false);
              }
            },
          });
          const safeFallbackUrl = resolveSafeFallbackGlbUrl(fallbackGlbUrl);
          loadAsset =
            assetKind === 'glb' && !isDeadFallbackUrl(assetUrl)
              ? {
                  kind: 'glb',
                  url: assetUrl,
                  ...(assetPreviewUrl ? { previewUrl: assetPreviewUrl } : {}),
                }
              : {
                  kind: 'glb',
                  url: safeFallbackUrl,
                  ...(assetPreviewUrl ? { previewUrl: assetPreviewUrl } : {}),
                };
        }

        renderer = nextRenderer;
        rendererInstanceRef.current = nextRenderer;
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

        try {
          await renderer.load(loadAsset, signal);
        } catch (loadErr) {
          if (disposed || signal.aborted || isAbortError(loadErr)) {
            return;
          }
          if (activeKind !== 'splat' && loadAsset.url !== DEFAULT_SAFE_GLB_URL) {
            console.warn(
              'TwinStage: custom GLB failed to load, falling back to default avatar',
              loadErr
            );
            await renderer.load(
              {
                kind: 'glb',
                url: DEFAULT_SAFE_GLB_URL,
                ...(assetPreviewUrl ? { previewUrl: assetPreviewUrl } : {}),
              },
              signal
            );
          } else {
            throw loadErr;
          }
        }
        if (disposed || signal.aborted) {
          return;
        }

        animatorRef.current.set_reduced_motion(reducedMotionRef.current);
        nextRenderer.setMode?.(modeRef.current);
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
          setStageError(
            err instanceof Error ? err.message : 'Unable to load the 3D avatar mesh.'
          );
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
        if (rendererInstanceRef.current === renderer) {
          rendererInstanceRef.current = null;
        }
        renderer.dispose();
        renderer = null;
      }
      onCanvasReadyRef.current?.(null);
    };
  }, [probeResolved, engineActivated, activeKind, assetKind, assetUrl, assetIrisUrl, assetPreviewUrl, fallbackGlbUrl, retryNonce]);

  const handleRetry = React.useCallback(() => {
    setStageError(null);
    setContextLost(false);
    setRetryNonce((n) => n + 1);
  }, []);

  const handleResetRenderer = React.useCallback(() => {
    resetRendererPreference();
    setStageError(null);
    setContextLost(false);
    fallbackTriggeredRef.current = false;
    setActiveKind(pickRendererKind(hasSplatAsset, forcedRenderer ? { force: forcedRenderer } : undefined));
    onResetRenderer?.();
    setRetryNonce((n) => n + 1);
  }, [hasSplatAsset, forcedRenderer, onResetRenderer]);

  const errorBanner =
    stageError || contextLost ? (
      <div
        role="alert"
        className="absolute inset-x-4 bottom-4 z-30 flex flex-col gap-2.5 rounded-control border border-[color-mix(in_srgb,var(--state-error)_45%,transparent)] bg-[color-mix(in_srgb,var(--bg-chassis)_94%,transparent)] p-3.5 text-left backdrop-blur-sm"
      >
        <div className="space-y-1">
          <div className="caliper-label text-state-error">
            {contextLost ? 'WEBGL CONTEXT LOST' : '3D STAGE ERROR'}
          </div>
          <p className="text-xs leading-snug text-ink-secondary">
            {contextLost
              ? 'Your browser paused the 3D canvas. Retry to restore rendering.'
              : stageError}
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            onClick={handleRetry}
            className="caliper-btn-ghost !px-3 !py-1 !text-[11px]"
          >
            Retry
          </button>
          <button
            type="button"
            onClick={handleResetRenderer}
            className="caliper-btn-ghost !px-3 !py-1 !text-[11px]"
          >
            Reset renderer
          </button>
        </div>
      </div>
    ) : null;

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
    const isPortraitStage = true;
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
          className="relative flex h-full w-full items-center justify-center overflow-hidden bg-void px-4 pb-24 pt-16 sm:px-8 sm:pb-28 sm:pt-20"
          style={
            rimLight
              ? ({
                  '--scene-rim-left': rimLight.uRimLeftColor,
                  '--scene-rim-right': rimLight.uRimRightColor,
                } as React.CSSProperties)
              : undefined
          }
        >
          {/* Full-bleed layered studio backdrop (Poly Haven CC0 + atmosphere + solar mirror) */}
          <SceneBackdrop
            sceneId={sceneId}
            customRoom={customRoom}
            pointerOffset={pointerOffset}
            onRimLightingChange={setRimLight}
          />

          {/* Calibrated edge rim light ambience derived from sampled backdrop */}
          {rimLight && (
            <div
              aria-hidden="true"
              className="pointer-events-none absolute inset-0 z-[1]"
              style={{
                background: `radial-gradient(ellipse 46% 65% at 14% 48%, color-mix(in srgb, ${rimLight.uRimLeftColor} ${Math.round(rimLight.uRimLeftIntensity * 100)}%, transparent) 0%, transparent 72%), radial-gradient(ellipse 46% 65% at 86% 48%, color-mix(in srgb, ${rimLight.uRimRightColor} ${Math.round(rimLight.uRimRightIntensity * 100)}%, transparent) 0%, transparent 72%)`,
              }}
            />
          )}

          {/* Soft vignette scrims keeping top bar and dock legible */}
          <div
            aria-hidden="true"
            className="pointer-events-none absolute inset-x-0 top-0 z-[2] h-28 bg-gradient-to-b from-[color-mix(in_srgb,var(--bg-void)_82%,transparent)] to-transparent"
          />
          <div
            aria-hidden="true"
            className="pointer-events-none absolute inset-x-0 bottom-0 z-[2] h-40 bg-gradient-to-t from-[color-mix(in_srgb,var(--bg-void)_88%,transparent)] via-[color-mix(in_srgb,var(--bg-void)_52%,transparent)] to-transparent"
          />

          {/* Cinema Portrait Aperture: eliminates harsh black vertical cuts and lets live transparent 3D splat sit in the room */}
          {isPortraitStage && (
            <div
              className={cn(
                'relative z-[4] flex h-auto w-full max-w-[380px] max-h-full aspect-[4/5] items-center justify-center overflow-hidden rounded-[22px] border transition-[border-color,box-shadow,background-color] duration-300 ease-detent sm:h-full sm:w-auto sm:max-w-full sm:max-h-[680px]',
                isActive
                  ? 'border-[color-mix(in_srgb,var(--accent-signal)_58%,transparent)] shadow-[0_28px_80px_color-mix(in_srgb,var(--ink-primary)_12%,transparent),0_2px_0_color-mix(in_srgb,var(--ink-primary)_6%,transparent)_inset]'
                  : firstFrameReady
                    ? 'border-hairline shadow-none'
                    : 'border-strong shadow-[0_24px_72px_color-mix(in_srgb,var(--ink-primary)_10%,transparent),0_1px_0_color-mix(in_srgb,var(--ink-primary)_5%,transparent)_inset]'
              )}
              style={{
                backgroundColor: firstFrameReady ? 'transparent' : 'var(--bg-void)',
                ...(energy > 0.02
                  ? {
                      boxShadow: `0 28px 80px color-mix(in srgb, var(--bg-void) 56%, transparent), 0 0 0 ${Math.min(2, Math.round(energy * 3))}px color-mix(in srgb, var(--accent-signal) ${Math.round(Math.min(55, 22 + energy * 45))}%, transparent)`,
                    }
                  : {}),
              }}
            >
              {/* Subtle corner caliper ticks inside portrait frame */}
              <span
                aria-hidden="true"
                className={cn(
                  'pointer-events-none absolute left-3 top-3 z-20 h-3 w-3 border-l border-t transition-colors duration-200 ease-detent',
                  isActive ? 'border-signal' : 'border-strong'
                )}
              />
              <span
                aria-hidden="true"
                className={cn(
                  'pointer-events-none absolute right-3 top-3 z-20 h-3 w-3 border-r border-t transition-colors duration-200 ease-detent',
                  isActive ? 'border-signal' : 'border-strong'
                )}
              />
              <span
                aria-hidden="true"
                className={cn(
                  'pointer-events-none absolute bottom-3 left-3 z-20 h-3 w-3 border-b border-l transition-colors duration-200 ease-detent',
                  isActive ? 'border-signal' : 'border-strong'
                )}
              />
              <span
                aria-hidden="true"
                className={cn(
                  'pointer-events-none absolute bottom-3 right-3 z-20 h-3 w-3 border-b border-r transition-colors duration-200 ease-detent',
                  isActive ? 'border-signal' : 'border-strong'
                )}
              />

              {/* Subtle matching room warmth behind transparent WebGL splat */}
              <div
                aria-hidden="true"
                className="pointer-events-none absolute inset-0 z-0 transition-opacity duration-300 ease-detent"
                style={{
                  opacity: firstFrameReady ? 0 : 0.72,
                  background: `radial-gradient(ellipse 85% 75% at 50% 35%, color-mix(in srgb, ${rimLight?.uRimLeftColor ?? 'var(--accent-oxide)'} 18%, var(--bg-chassis)) 0%, var(--bg-void) 82%)`,
                }}
              />

              {/* Persistent WebGL mounting node */}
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
                  className="pointer-events-none absolute inset-0 z-[1] h-full w-full object-cover object-top transition-opacity duration-[220ms] ease-detent"
                  style={{ opacity: firstFrameReady ? 0 : 1 }}
                />
              ) : (
                <div
                  aria-hidden="true"
                  className="pointer-events-none absolute inset-0 z-[1] flex items-center justify-center caliper-dot-grid transition-opacity duration-[220ms] ease-detent"
                  style={{ opacity: firstFrameReady ? 0 : 1 }}
                >
                  <span className="caliper-label">STAGE READY</span>
                </div>
              )}

              {/* Subtle bottom inner scrim to ground shoulders smoothly */}
              <div
                aria-hidden="true"
                className="pointer-events-none absolute inset-x-0 bottom-0 z-[3] h-16 bg-gradient-to-t from-[color-mix(in_srgb,var(--bg-void)_44%,transparent)] to-transparent"
              />
              {errorBanner}
            </div>
          )}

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
        className="overflow-hidden rounded-[var(--radius-card)] border border-hairline bg-void"
      >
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
          className="relative aspect-[4/5] w-full overflow-hidden bg-well"
        >
          {/* Real studio backdrop behind the framed twin preview (responds live to sceneId!) */}
          <SceneBackdrop
            sceneId={sceneId}
            customRoom={customRoom}
            pointerOffset={pointerOffset}
            onRimLightingChange={setRimLight}
          />

          {/* Subtle theme-aware scrim under poster so blend keeps contrast against bright backdrops */}
          <div
            aria-hidden="true"
            className="pointer-events-none absolute inset-0 z-[1] transition-opacity duration-300 ease-detent"
            style={{
              backgroundColor: 'color-mix(in srgb, var(--bg-void) 38%, transparent)',
              opacity: firstFrameReady ? 0 : 1,
            }}
          />

          {/* Subtle warm edge rim light tint derived from sampled scene */}
          {rimLight && (
            <div
              aria-hidden="true"
              className="pointer-events-none absolute inset-0 z-[1]"
              style={{
                background: `radial-gradient(ellipse 65% 58% at 22% 42%, color-mix(in srgb, ${rimLight.uRimLeftColor} ${Math.round(rimLight.uRimLeftIntensity * 90)}%, transparent) 0%, transparent 72%), radial-gradient(ellipse 65% 58% at 78% 42%, color-mix(in srgb, ${rimLight.uRimRightColor} ${Math.round(rimLight.uRimRightIntensity * 90)}%, transparent) 0%, transparent 72%)`,
              }}
            />
          )}

          {/* Persistent WebGL mounting node; cross-fades in once first frame renders */}
          <div
            ref={canvasHostRef}
            className="absolute inset-0 z-[3] h-full w-full transition-opacity duration-[180ms] ease-detent"
            style={{ opacity: firstFrameReady ? 1 : 0 }}
          />

          {/* Immediate eager LCP poster WebP; uses lighten blend over dark room until live transparent splat mounts */}
          {asset.previewUrl ? (
            // eslint-disable-next-line @next/next/no-img-element
            <img
              src={asset.previewUrl}
              alt={alt ?? ''}
              fetchPriority="high"
              loading="eager"
              decoding="sync"
              className="pointer-events-none absolute inset-0 z-[2] h-full w-full object-cover object-top transition-opacity duration-[180ms] ease-detent"
              style={{
                opacity: firstFrameReady ? 0 : 1,
              }}
            />
          ) : (
            <div
              aria-hidden="true"
              className="pointer-events-none absolute inset-0 z-[2] flex items-center justify-center bg-well/60 caliper-dot-grid transition-opacity duration-[180ms] ease-detent"
              style={{ opacity: firstFrameReady ? 0 : 1 }}
            >
              <span className="caliper-label">STAGE READY</span>
            </div>
          )}

          {/* Subtle bottom vignette + scene-derived rim wash inside portrait frame */}
          <div
            aria-hidden="true"
            className="pointer-events-none absolute inset-x-0 bottom-0 z-[4] h-16 bg-gradient-to-t from-[color-mix(in_srgb,var(--bg-void)_58%,transparent)] to-transparent"
          />
          {errorBanner}
          {rimLight && (
            <div
              aria-hidden="true"
              className="pointer-events-none absolute inset-0 z-[4] transition-opacity duration-300 ease-detent"
              style={{
                boxShadow: `inset 0 0 64px color-mix(in srgb, ${rimLight.uRimLeftColor} 22%, transparent)`,
                opacity: firstFrameReady ? 0.35 : 0.65,
              }}
            />
          )}
        </div>
      </ReticleFrame>

      <VuRibbon energy={energy} mode={mode} />

      {showTelemetry && <TelemetryStrip stats={telemetry} />}
    </div>
  );
}
