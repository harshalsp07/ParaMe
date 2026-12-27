'use client';

import * as React from 'react';
import type { RoomBackdropMetadata } from '@/lib/api';
import {
  BACKGROUND_CROSSFADE_MS,
  BackgroundFpsWatchdog,
  chooseInitialBackgroundTier,
  detectBackgroundCapability,
  type BackgroundTier,
} from '@/lib/twin/background-engine';
import type { CustomRoomHandle } from '@/lib/twin/room-splat-loader';
import { computeEdgeRimLighting, type RimLightingUniforms } from '@/lib/twin/relight-sampler';
import { computeSolarLightingState, getSceneById, type SceneId } from '@/lib/twin/scenes';
import { cn } from '@/lib/utils';

export interface SceneBackdropProps {
  sceneId: SceneId | string;
  customRoom?: RoomBackdropMetadata | null;
  pointerOffset?: { x: number; y: number };
  onRimLightingChange?: (rim: RimLightingUniforms) => void;
  className?: string;
}

interface Particle {
  x: number;
  y: number;
  vx: number;
  vy: number;
  size: number;
  alpha: number;
}

function createParticles(kind: string, w: number, h: number): Particle[] {
  const count = kind === 'rain_glass' ? 42 : kind === 'dust_motes' ? 24 : 18;
  const list: Particle[] = [];
  for (let i = 0; i < count; i += 1) {
    const seed = ((i + 1) * 9301 + 49297) % 233280;
    const r = seed / 233280;
    const r2 = ((seed * 31 + 17) % 233280) / 233280;
    if (kind === 'rain_glass') {
      list.push({
        x: r * w,
        y: r2 * h,
        vx: -0.15,
        vy: 1.8 + r * 2.2,
        size: 10 + r2 * 18,
        alpha: 0.1 + r * 0.14,
      });
    } else if (kind === 'cloud_drift') {
      list.push({
        x: r * w,
        y: r2 * h * 0.55,
        vx: 0.16 + r * 0.18,
        vy: 0,
        size: 60 + r2 * 90,
        alpha: 0.04 + r * 0.04,
      });
    } else {
      list.push({
        x: r * w,
        y: r2 * h,
        vx: (r - 0.5) * 0.18,
        vy: -0.08 - r2 * 0.16,
        size: 1.2 + r * 2.0,
        alpha: 0.14 + r2 * 0.22,
      });
    }
  }
  return list;
}

export function SceneBackdrop({
  sceneId,
  customRoom = null,
  pointerOffset = { x: 0, y: 0 },
  onRimLightingChange,
  className,
}: SceneBackdropProps) {
  const scene = getSceneById(sceneId);
  const canvasRef = React.useRef<HTMLCanvasElement | null>(null);
  const customHostRef = React.useRef<HTMLDivElement | null>(null);
  const customHandleRef = React.useRef<CustomRoomHandle | null>(null);
  const [tier, setTier] = React.useState<BackgroundTier>('B');
  const [reducedMotion, setReducedMotion] = React.useState(false);
  const [solar, setSolar] = React.useState(() => computeSolarLightingState());
  const [imgFailed, setImgFailed] = React.useState(false);
  const [customStatus, setCustomStatus] = React.useState<
    'idle' | 'loading' | 'ready' | 'fallback_img' | 'error'
  >('idle');
  const [customFallbackImg, setCustomFallbackImg] = React.useState<string | null>(null);

  React.useEffect(() => {
    setImgFailed(false);
  }, [scene.id]);

  // Detect capabilities cleanly on client (Tier A when custom room splat exists on capable GPU).
  React.useEffect(() => {
    const cap = detectBackgroundCapability();
    const initial = chooseInitialBackgroundTier(cap);
    const hasRoomAsset = Boolean(customRoom?.splat_url || scene.splatUrl);
    setTier(initial === 'A' && !hasRoomAsset ? 'B' : initial);

    if (typeof window !== 'undefined' && typeof window.matchMedia === 'function') {
      const mql = window.matchMedia('(prefers-reduced-motion: reduce)');
      setReducedMotion(mql.matches);
      const onChange = (e: MediaQueryListEvent) => setReducedMotion(e.matches);
      mql.addEventListener?.('change', onChange);
      return () => mql.removeEventListener?.('change', onChange);
    }
    return undefined;
  }, [customRoom?.splat_url, scene.splatUrl]);

  // Mount real lazy Three.js WebGL Gaussian renderer for creator-uploaded .spz/.sog rooms.
  React.useEffect(() => {
    const splatUrl = customRoom?.splat_url ?? null;
    const format = customRoom?.format ?? null;
    if (!splatUrl || !format || tier === 'C') {
      setCustomStatus('idle');
      setCustomFallbackImg(null);
      return undefined;
    }
    const host = customHostRef.current;
    if (!host) {
      return undefined;
    }
    const ac = new AbortController();
    let mounted = true;
    setCustomStatus('loading');
    setCustomFallbackImg(null);

    void import('@/lib/twin/room-splat-loader').then(({ mountCustomRoomBackdrop }) =>
      mountCustomRoomBackdrop(host, {
        format,
        url: splatUrl,
        signal: ac.signal,
        onReady: () => {
          if (mounted) setCustomStatus('ready');
        },
        onFallbackImage: (imgUrl) => {
          if (mounted) {
            setCustomFallbackImg(imgUrl);
            setCustomStatus('fallback_img');
          }
        },
        onError: () => {
          if (mounted) setCustomStatus('error');
        },
      }).then((handle) => {
        if (!mounted || ac.signal.aborted) {
          handle?.dispose();
          return;
        }
        customHandleRef.current = handle;
        handle?.setReducedMotion(reducedMotion);
      })
    );

    return () => {
      mounted = false;
      ac.abort();
      customHandleRef.current?.dispose();
      customHandleRef.current = null;
    };
  }, [customRoom?.splat_url, customRoom?.format, tier, reducedMotion]);

  // Update pointer parallax and reduced-motion state on active WebGL room without remounting.
  React.useEffect(() => {
    customHandleRef.current?.setPointerOffset(pointerOffset.x, pointerOffset.y);
  }, [pointerOffset.x, pointerOffset.y]);

  React.useEffect(() => {
    customHandleRef.current?.setReducedMotion(reducedMotion);
  }, [reducedMotion]);

  // Update commercial-safe client-side solar lighting every 60 s for Local Daylight scene.
  React.useEffect(() => {
    if (scene.atmosphereShader !== 'solar_mirror') {
      return undefined;
    }
    setSolar(computeSolarLightingState());
    const id = window.setInterval(() => setSolar(computeSolarLightingState()), 60_000);
    return () => window.clearInterval(id);
  }, [scene.atmosphereShader]);

  // Compute warm-clamped CALIPER edge rim lighting for TwinStage when scene loads.
  React.useEffect(() => {
    if (!onRimLightingChange) {
      return;
    }
    const baseHex = scene.atmosphereShader === 'solar_mirror' ? solar.keyColorHex : scene.keyColorHex;
    const r = parseInt(baseHex.slice(1, 3), 16) || 242;
    const g = parseInt(baseHex.slice(3, 5), 16) || 239;
    const b = parseInt(baseHex.slice(5, 7), 16) || 230;
    const sample = new Uint8ClampedArray([
      r, g, b, 255, r, g, b, 255,
      r, g, b, 255, r, g, b, 255,
    ]);
    onRimLightingChange(computeEdgeRimLighting(sample, 2, 2));
  }, [onRimLightingChange, scene.atmosphereShader, scene.keyColorHex, solar.keyColorHex]);

  // Lightweight 30 fps GPU-friendly atmospheric overlay (pauses when hidden or reduced-motion).
  React.useEffect(() => {
    if (tier === 'C' || reducedMotion) {
      return undefined;
    }
    const canvas = canvasRef.current;
    if (!canvas) {
      return undefined;
    }
    const ctx = canvas.getContext('2d');
    if (!ctx) {
      return undefined;
    }

    let rafId = 0;
    let lastDraw = 0;
    let stopped = false;
    const watchdog = new BackgroundFpsWatchdog(tier);

    const resize = () => {
      const parent = canvas.parentElement;
      const w = parent ? parent.clientWidth : window.innerWidth;
      const h = parent ? parent.clientHeight : window.innerHeight;
      canvas.width = Math.max(1, Math.min(960, Math.round(w * 0.75)));
      canvas.height = Math.max(1, Math.min(540, Math.round(h * 0.75)));
    };
    resize();
    let particles = createParticles(scene.atmosphereShader, canvas.width, canvas.height);

    const draw = (nowMs: number) => {
      if (stopped) {
        return;
      }
      if (!document.hidden && nowMs - lastDraw >= 33) {
        const dt = lastDraw > 0 ? nowMs - lastDraw : 33;
        lastDraw = nowMs;
        const nextTier = watchdog.recordFrame(nowMs, dt > 0 ? 1000 / dt : 30);
        if (nextTier !== tier) {
          setTier(nextTier);
          return;
        }

        const { width, height } = canvas;
        ctx.clearRect(0, 0, width, height);
        const rgb =
          scene.atmosphereShader === 'rain_glass'
            ? '200,162,122'
            : scene.atmosphereShader === 'cloud_drift'
              ? '242,239,230'
              : '240,180,41';

        for (let i = 0; i < particles.length; i += 1) {
          const p = particles[i];
          p.x += p.vx;
          p.y += p.vy;
          if (p.x < -p.size) p.x = width + p.size;
          if (p.x > width + p.size) p.x = -p.size;
          if (p.y < -p.size) p.y = height + p.size;
          if (p.y > height + p.size) p.y = -p.size;

          if (scene.atmosphereShader === 'rain_glass') {
            ctx.strokeStyle = `rgba(${rgb},${p.alpha})`;
            ctx.lineWidth = 1;
            ctx.beginPath();
            ctx.moveTo(p.x, p.y);
            ctx.lineTo(p.x - 1.5, p.y + p.size);
            ctx.stroke();
          } else {
            ctx.fillStyle = `rgba(${rgb},${p.alpha})`;
            ctx.beginPath();
            ctx.arc(p.x, p.y, p.size, 0, Math.PI * 2);
            ctx.fill();
          }
        }
      }
      rafId = window.requestAnimationFrame(draw);
    };

    const onResize = () => {
      resize();
      particles = createParticles(scene.atmosphereShader, canvas.width, canvas.height);
    };
    window.addEventListener('resize', onResize);
    rafId = window.requestAnimationFrame(draw);

    return () => {
      stopped = true;
      window.cancelAnimationFrame(rafId);
      window.removeEventListener('resize', onResize);
    };
  }, [scene.atmosphereShader, tier, reducedMotion]);

  const tx = reducedMotion ? 0 : Math.max(-12, Math.min(12, -pointerOffset.x * 10));
  const ty = reducedMotion ? 0 : Math.max(-8, Math.min(8, -pointerOffset.y * 6));
  const keyColor = scene.atmosphereShader === 'solar_mirror' ? solar.keyColorHex : scene.keyColorHex;
  const ambientDim = scene.atmosphereShader === 'solar_mirror' ? Math.max(0.28, 0.72 - solar.ambientIntensity * 0.4) : 0.42;

  const resolvedImageUrl = customFallbackImg ?? scene.backdropImageUrl;
  const customRoomActive = Boolean(customRoom?.splat_url);

  return (
    <div
      data-testid="scene-backdrop"
      data-scene-id={scene.id}
      data-background-tier={tier}
      data-custom-room={customRoomActive ? 'true' : 'false'}
      data-custom-room-status={customStatus}
      aria-hidden="true"
      className={cn('pointer-events-none absolute inset-0 overflow-hidden bg-void', className)}
    >
      {!imgFailed && resolvedImageUrl ? (
        // eslint-disable-next-line @next/next/no-img-element
        <img
          key={resolvedImageUrl}
          src={resolvedImageUrl}
          alt=""
          loading="lazy"
          fetchPriority="low"
          decoding="async"
          onError={() => setImgFailed(true)}
          className="absolute inset-0 h-full w-full object-cover object-center"
          style={{
            transform: `scale(1.06) translate3d(${tx}px, ${ty}px, 0)`,
            transition: reducedMotion
              ? 'none'
              : `opacity ${BACKGROUND_CROSSFADE_MS}ms cubic-bezier(0.2, 0, 0, 1), transform 180ms cubic-bezier(0.2, 0, 0, 1)`,
            opacity: customStatus === 'ready' ? 0.18 : tier === 'C' ? 0.45 : 0.62,
          }}
        />
      ) : (
        <div className="absolute inset-0 caliper-dot-grid opacity-70" />
      )}

      {/* Real WebGL Gaussian room host for creator-uploaded .spz / .sog rooms */}
      <div
        ref={customHostRef}
        data-testid="custom-room-webgl-host"
        className="absolute inset-0 h-full w-full transition-opacity duration-500"
        style={{ opacity: customStatus === 'ready' ? 0.88 : 0 }}
      />

      {/* Calibrated warm key/rim glow matching scene mood (zero cool/blue/violet hues) */}
      <div
        className="absolute inset-0"
        style={{
          background: `radial-gradient(ellipse 66% 70% at 50% 42%, color-mix(in srgb, ${keyColor} 14%, transparent) 0%, rgba(11,11,10,${ambientDim}) 58%, rgba(11,11,10,0.92) 100%)`,
          transition: reducedMotion ? 'none' : `opacity ${BACKGROUND_CROSSFADE_MS}ms cubic-bezier(0.2, 0, 0, 1)`,
        }}
      />

      {/* Lightweight particle/atmosphere canvas (disabled in Tier C or reduced-motion) */}
      {tier !== 'C' && !reducedMotion && (
        <canvas
          ref={canvasRef}
          className="absolute inset-0 h-full w-full opacity-90"
        />
      )}
    </div>
  );
}
