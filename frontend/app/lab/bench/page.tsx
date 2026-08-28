'use client';

import * as React from 'react';
import Link from 'next/link';
import { useRouter, useSearchParams } from 'next/navigation';
import { Copy, Check, Play, RotateCcw, Square } from 'lucide-react';
import { ErrorBoundary } from '@/components/error-boundary';
import {
  TwinStage,
  type AnimatorHandle,
  type RendererFallbackEvent,
  type RendererStats,
} from '@/components/twin/TwinStage';
import { api, type AvatarMetadataResponse, type Persona } from '@/lib/api';
import {
  pickRendererKind,
  type RendererKind,
} from '@/lib/twin/capabilities';
import type { AvatarAsset } from '@/lib/twin/renderer';
import {
  ARKIT_COUNT,
  ARKIT_NAMES,
  TWIN_CORE_WASM_URL,
  loadTwinCore,
} from '@/lib/twin/wasm-loader';
import { cn } from '@/lib/utils';

const SWEEP_DURATION_MS = 20_000;
const WASM_GZIP_BUDGET_BYTES = 120 * 1024;
const DEFAULT_HANDLE = 'harshal';
const DEFAULT_FALLBACK_GLB_URL =
  'https://models.readyplayer.me/64b58e72e1858a74e548ab09.glb';

const ARKIT_INDEX = Object.fromEntries(
  ARKIT_NAMES.map((name, idx) => [name, idx])
) as Readonly<Record<(typeof ARKIT_NAMES)[number], number>>;

interface ByteSizeProbe {
  bytes: number | null;
  source: 'content-length' | 'gzip-stream' | 'unavailable';
  rawBytes?: number | null;
  note?: string;
}

interface WebGl2Info {
  supported: boolean;
  version: string;
  vendor: string;
  renderer: string;
}

interface SweepSnapshot {
  elapsedMs: number;
  phase: string;
  jawOpen: number;
  smile: number;
  browInnerUp: number;
  blink: number;
  headYawDeg: number;
}

function clamp01(value: number): number {
  if (value <= 0) return 0;
  return value >= 1 ? 1 : value;
}

function smoothPulse(t: number, start: number, end: number): number {
  if (t <= start || t >= end) return 0;
  const u = (t - start) / (end - start);
  return 0.5 - 0.5 * Math.cos(u * Math.PI * 2);
}

function percentile(values: number[], pct: number): number | null {
  if (values.length === 0) return null;
  const sorted = values.slice().sort((a, b) => a - b);
  if (sorted.length === 1) return sorted[0];
  const rank = (pct / 100) * (sorted.length - 1);
  const low = Math.floor(rank);
  const high = Math.ceil(rank);
  if (low === high) return sorted[low];
  const weight = rank - low;
  return sorted[low] * (1 - weight) + sorted[high] * weight;
}

function formatBytes(bytes: number | null): string {
  if (bytes === null || !Number.isFinite(bytes)) return 'N/A';
  if (bytes >= 1024 * 1024) {
    return `${(bytes / (1024 * 1024)).toFixed(2)} MB (${bytes.toLocaleString()} B)`;
  }
  if (bytes >= 1024) {
    return `${(bytes / 1024).toFixed(1)} KiB (${bytes.toLocaleString()} B)`;
  }
  return `${bytes.toLocaleString()} B`;
}

function probeSweepPhase(progress01: number): string {
  if (progress01 < 0.2) return 'JAW / VISEME OPEN';
  if (progress01 < 0.4) return 'SMILE / CHEEK SQUINT';
  if (progress01 < 0.6) return 'BROW ARTICULATION';
  if (progress01 < 0.8) return 'PUCKER / FUNNEL / BLINK';
  return 'HEAD POSE / GAZE SWEEP';
}

function writeDeterministicArkitFrame(elapsedMs: number, out60: Float32Array): SweepSnapshot {
  out60.fill(0);
  const cycleMs = elapsedMs % SWEEP_DURATION_MS;
  const p = cycleMs / SWEEP_DURATION_MS;

  const jawOpen = clamp01(
    smoothPulse(p, 0.0, 0.2) * 0.95 +
      smoothPulse(p, 0.6, 0.8) * 0.25 +
      Math.max(0, Math.sin(p * Math.PI * 16)) * 0.1
  );
  const smile = clamp01(smoothPulse(p, 0.18, 0.44));
  const cheekSquint = clamp01(smile * 0.65);
  const browInnerUp = clamp01(smoothPulse(p, 0.38, 0.54));
  const browDown = clamp01(smoothPulse(p, 0.52, 0.64));
  const pucker = clamp01(smoothPulse(p, 0.62, 0.73));
  const funnel = clamp01(smoothPulse(p, 0.71, 0.82));
  const cheekPuff = clamp01(smoothPulse(p, 0.76, 0.86) * 0.7);
  const blink = clamp01(
    smoothPulse(p, 0.08, 0.105) +
      smoothPulse(p, 0.33, 0.355) +
      smoothPulse(p, 0.58, 0.605) +
      smoothPulse(p, 0.84, 0.865)
  );

  out60[ARKIT_INDEX.jawOpen] = jawOpen;
  out60[ARKIT_INDEX.mouthSmileLeft] = smile;
  out60[ARKIT_INDEX.mouthSmileRight] = smile;
  out60[ARKIT_INDEX.cheekSquintLeft] = cheekSquint;
  out60[ARKIT_INDEX.cheekSquintRight] = cheekSquint;
  out60[ARKIT_INDEX.browInnerUp] = browInnerUp;
  out60[ARKIT_INDEX.browOuterUpLeft] = clamp01(browInnerUp * 0.8);
  out60[ARKIT_INDEX.browOuterUpRight] = clamp01(browInnerUp * 0.8);
  out60[ARKIT_INDEX.browDownLeft] = browDown;
  out60[ARKIT_INDEX.browDownRight] = browDown;
  out60[ARKIT_INDEX.mouthPucker] = pucker;
  out60[ARKIT_INDEX.mouthFunnel] = funnel;
  out60[ARKIT_INDEX.cheekPuff] = cheekPuff;
  out60[ARKIT_INDEX.eyeBlinkLeft] = blink;
  out60[ARKIT_INDEX.eyeBlinkRight] = blink;

  // Deterministic head quaternion [x, y, z, w] over 52..56
  const yawRad = Math.sin(p * Math.PI * 2) * (p > 0.78 ? 0.28 : 0.11);
  const pitchRad = Math.sin(p * Math.PI * 4) * (p > 0.78 ? 0.14 : 0.05);
  const cy = Math.cos(yawRad * 0.5);
  const sy = Math.sin(yawRad * 0.5);
  const cp = Math.cos(pitchRad * 0.5);
  const sp = Math.sin(pitchRad * 0.5);
  out60[ARKIT_COUNT] = sp * cy;
  out60[ARKIT_COUNT + 1] = cp * sy;
  out60[ARKIT_COUNT + 2] = -sp * sy;
  out60[ARKIT_COUNT + 3] = cp * cy;

  // Deterministic eye gaze [yaw, pitch] for left (56..58) and right (58..60)
  const gazeX = Math.sin(p * Math.PI * 6) * 0.22;
  const gazeY = Math.cos(p * Math.PI * 4) * 0.14;
  out60[ARKIT_COUNT + 4] = gazeX;
  out60[ARKIT_COUNT + 5] = gazeY;
  out60[ARKIT_COUNT + 6] = gazeX;
  out60[ARKIT_COUNT + 7] = gazeY;

  return {
    elapsedMs: Math.min(elapsedMs, SWEEP_DURATION_MS),
    phase: probeSweepPhase(p),
    jawOpen,
    smile,
    browInnerUp,
    blink,
    headYawDeg: (yawRad * 180) / Math.PI,
  };
}

function readWebGl2Info(): WebGl2Info {
  if (typeof document === 'undefined') {
    return { supported: false, version: 'SSR', vendor: 'N/A', renderer: 'N/A' };
  }
  try {
    const canvas = document.createElement('canvas');
    const gl = canvas.getContext('webgl2');
    if (!gl) {
      return {
        supported: false,
        version: 'Unsupported',
        vendor: 'N/A',
        renderer: 'N/A',
      };
    }
    try {
      const debugExt = gl.getExtension('WEBGL_debug_renderer_info');
      const vendor = debugExt
        ? String(gl.getParameter(debugExt.UNMASKED_VENDOR_WEBGL) ?? 'Unknown')
        : String(gl.getParameter(gl.VENDOR) ?? 'Unknown');
      const renderer = debugExt
        ? String(gl.getParameter(debugExt.UNMASKED_RENDERER_WEBGL) ?? 'Unknown')
        : String(gl.getParameter(gl.RENDERER) ?? 'Unknown');
      const version = String(gl.getParameter(gl.VERSION) ?? 'WebGL2');
      return { supported: true, version, vendor, renderer };
    } finally {
      gl.getExtension('WEBGL_lose_context')?.loseContext();
    }
  } catch {
    return {
      supported: false,
      version: 'Probe failed',
      vendor: 'N/A',
      renderer: 'N/A',
    };
  }
}

async function probeRemoteByteSize(url: string): Promise<ByteSizeProbe> {
  try {
    const head = await fetch(url, { method: 'HEAD' });
    if (!head.ok) {
      return { bytes: null, source: 'unavailable', note: `HTTP ${head.status}` };
    }
    const len = head.headers.get('content-length');
    if (len !== null) {
      const parsed = Number(len);
      if (Number.isFinite(parsed) && parsed > 0) {
        return { bytes: parsed, source: 'content-length' };
      }
    }
    return { bytes: null, source: 'unavailable', note: 'Missing Content-Length' };
  } catch {
    return { bytes: null, source: 'unavailable', note: 'HEAD blocked or CORS' };
  }
}

async function probeWasmGzipSize(url: string): Promise<ByteSizeProbe> {
  try {
    const head = await fetch(url, { method: 'HEAD' });
    const encoding = head.headers.get('content-encoding') || '';
    const headLen = head.headers.get('content-length');
    if (head.ok && encoding.toLowerCase().includes('gzip') && headLen) {
      const gzBytes = Number(headLen);
      if (Number.isFinite(gzBytes) && gzBytes > 0) {
        return { bytes: gzBytes, source: 'content-length' };
      }
    }

    const res = await fetch(url);
    if (!res.ok) {
      return { bytes: null, source: 'unavailable', note: `HTTP ${res.status}` };
    }
    const buf = await res.arrayBuffer();
    const rawBytes = buf.byteLength;

    if (typeof CompressionStream === 'function') {
      const stream = new Blob([buf])
        .stream()
        .pipeThrough(new CompressionStream('gzip'));
      const gzBuf = await new Response(stream).arrayBuffer();
      return { bytes: gzBuf.byteLength, rawBytes, source: 'gzip-stream' };
    }

    return {
      bytes: null,
      rawBytes,
      source: 'unavailable',
      note: 'CompressionStream unavailable',
    };
  } catch {
    return { bytes: null, source: 'unavailable', note: 'Fetch failed' };
  }
}

function resolveAvatarAsset(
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

function BenchLabInner() {
  const router = useRouter();
  const searchParams = useSearchParams();

  const handleParam = (searchParams.get('handle') || DEFAULT_HANDLE).trim().toLowerCase();
  const rendererParam = searchParams.get('renderer');
  const rendererOverride: RendererKind | undefined =
    rendererParam === 'mesh' || rendererParam === 'splat' ? rendererParam : undefined;

  const [persona, setPersona] = React.useState<Persona | null>(null);
  const [avatarMeta, setAvatarMeta] = React.useState<AvatarMetadataResponse | null>(null);
  const [loadingAsset, setLoadingAsset] = React.useState(true);
  const [assetError, setAssetError] = React.useState<string | null>(null);

  const [userAgent, setUserAgent] = React.useState('—');
  const [webglInfo, setWebglInfo] = React.useState<WebGl2Info>({
    supported: false,
    version: 'Probing...',
    vendor: '—',
    renderer: '—',
  });
  const [wasmReady, setWasmReady] = React.useState<'loading' | 'ready' | 'unavailable'>('loading');
  const [wasmSize, setWasmSize] = React.useState<ByteSizeProbe>({
    bytes: null,
    source: 'unavailable',
  });
  const [lamSize, setLamSize] = React.useState<ByteSizeProbe>({
    bytes: null,
    source: 'unavailable',
  });

  const [sweepState, setSweepState] = React.useState<'running' | 'complete' | 'stopped'>('running');
  const [sweepRunId, setSweepRunId] = React.useState(0);
  const [elapsedMs, setElapsedMs] = React.useState(0);
  const [sweepSnapshot, setSweepSnapshot] = React.useState<SweepSnapshot>({
    elapsedMs: 0,
    phase: 'JAW / VISEME OPEN',
    jawOpen: 0,
    smile: 0,
    browInnerUp: 0,
    blink: 0,
    headYawDeg: 0,
  });

  const [latestStats, setLatestStats] = React.useState<RendererStats | null>(null);
  const [fallbackEvent, setFallbackEvent] = React.useState<RendererFallbackEvent | null>(null);
  const [fpsSamples, setFpsSamples] = React.useState<number[]>([]);
  const [drawSamples, setDrawSamples] = React.useState<number[]>([]);
  const [copied, setCopied] = React.useState(false);

  const sweepStartMsRef = React.useRef<number | null>(null);
  const sweepStateRef = React.useRef<'running' | 'complete' | 'stopped'>('running');
  const reducedMotionRef = React.useRef(false);
  const lastUiSyncRef = React.useRef(0);
  const fpsSamplesRef = React.useRef<number[]>([]);
  const drawSamplesRef = React.useRef<number[]>([]);

  sweepStateRef.current = sweepState;

  // Deterministic 20 s ARKit expression sweep animator
  const benchAnimator = React.useMemo<AnimatorHandle>(() => {
    return {
      tick(nowMs: number, out60: Float32Array) {
        if (sweepStateRef.current !== 'running') {
          writeDeterministicArkitFrame(0, out60);
          return;
        }
        if (sweepStartMsRef.current === null) {
          sweepStartMsRef.current = nowMs;
        }
        const elapsed = Math.max(0, nowMs - sweepStartMsRef.current);
        const snap = writeDeterministicArkitFrame(
          reducedMotionRef.current ? 0 : elapsed,
          out60
        );

        if (nowMs - lastUiSyncRef.current >= 120 || elapsed >= SWEEP_DURATION_MS) {
          lastUiSyncRef.current = nowMs;
          setElapsedMs(Math.min(elapsed, SWEEP_DURATION_MS));
          setSweepSnapshot(snap);
        }

        if (elapsed >= SWEEP_DURATION_MS && sweepStateRef.current === 'running') {
          sweepStateRef.current = 'complete';
          setSweepState('complete');
          setElapsedMs(SWEEP_DURATION_MS);
        }
      },
      set_mode() {
        // Bench drives a deterministic expression sweep independent of chat mode.
      },
      set_gaze_target() {
        // Ignore pointer gaze so every run stays deterministic.
      },
      set_reduced_motion(enabled: boolean) {
        reducedMotionRef.current = enabled;
      },
      set_mood() {
        // Ignored during deterministic sweep.
      },
    };
  }, []);

  // Client environment probes & WASM gzip size check
  React.useEffect(() => {
    setUserAgent(typeof navigator !== 'undefined' ? navigator.userAgent : 'Unknown');
    setWebglInfo(readWebGl2Info());

    let active = true;
    void probeWasmGzipSize(TWIN_CORE_WASM_URL).then((probe) => {
      if (active) setWasmSize(probe);
    });

    void loadTwinCore()
      .then(() => {
        if (active) setWasmReady('ready');
      })
      .catch(() => {
        if (active) setWasmReady('unavailable');
      });

    return () => {
      active = false;
    };
  }, []);

  // Fetch active persona and avatar metadata
  React.useEffect(() => {
    let active = true;
    setLoadingAsset(true);
    setAssetError(null);

    void Promise.all([api.getPersona(handleParam), api.avatars.getPublic(handleParam)]).then(
      ([personaRes, avatarRes]) => {
        if (!active) return;
        if (personaRes.data) {
          setPersona(personaRes.data);
        } else if (personaRes.error) {
          setAssetError(`Persona unavailable (${personaRes.error}); using fallback GLB.`);
        }
        if (avatarRes.data) {
          setAvatarMeta(avatarRes.data);
        }
        setLoadingAsset(false);
      }
    );

    return () => {
      active = false;
    };
  }, [handleParam]);

  const fallbackGlbUrl =
    avatarMeta?.fallback_glb_url ||
    persona?.avatar_glb_url ||
    DEFAULT_FALLBACK_GLB_URL;
  const stageAsset = React.useMemo(
    () => resolveAvatarAsset(avatarMeta, fallbackGlbUrl),
    [avatarMeta, fallbackGlbUrl]
  );

  // Probe LAM .zip byte size when active asset is a splat archive
  React.useEffect(() => {
    let active = true;
    if (stageAsset.kind !== 'splat') {
      setLamSize({ bytes: null, source: 'unavailable', note: 'Active avatar is GLB mesh' });
      return;
    }
    void probeRemoteByteSize(stageAsset.url).then((probe) => {
      if (active) setLamSize(probe);
    });
    return () => {
      active = false;
    };
  }, [stageAsset.kind, stageAsset.url]);

  const chosenRenderer = React.useMemo(
    () =>
      pickRendererKind(
        stageAsset.kind === 'splat',
        rendererOverride ? { force: rendererOverride } : undefined
      ),
    [stageAsset.kind, rendererOverride]
  );

  const resetAndStartSweep = React.useCallback(() => {
    sweepStartMsRef.current = null;
    lastUiSyncRef.current = 0;
    fpsSamplesRef.current = [];
    drawSamplesRef.current = [];
    setFpsSamples([]);
    setDrawSamples([]);
    setElapsedMs(0);
    setFallbackEvent(null);
    sweepStateRef.current = 'running';
    setSweepState('running');
    setSweepRunId((prev) => prev + 1);
  }, []);

  const stopSweep = React.useCallback(() => {
    sweepStateRef.current = 'stopped';
    setSweepState('stopped');
  }, []);

  const handleStats = React.useCallback((stats: RendererStats) => {
    setLatestStats(stats);
    if (sweepStateRef.current !== 'running') {
      return;
    }
    if (Number.isFinite(stats.fps) && stats.fps > 0) {
      fpsSamplesRef.current.push(stats.fps);
      setFpsSamples(fpsSamplesRef.current.slice());
    }
    if (Number.isFinite(stats.drawMs) && stats.drawMs >= 0) {
      drawSamplesRef.current.push(stats.drawMs);
      setDrawSamples(drawSamplesRef.current.slice());
    }
  }, []);

  const handleFallback = React.useCallback((event: RendererFallbackEvent) => {
    setFallbackEvent(event);
  }, []);

  const setRendererParam = (next: 'auto' | RendererKind) => {
    const params = new URLSearchParams(searchParams.toString());
    if (next === 'auto') {
      params.delete('renderer');
    } else {
      params.set('renderer', next);
    }
    const qs = params.toString();
    router.replace(qs ? `/lab/bench?${qs}` : '/lab/bench');
    resetAndStartSweep();
  };

  const fpsP50 = percentile(fpsSamples, 50);
  const fpsP10 = percentile(fpsSamples, 10);
  const drawP50 = percentile(drawSamples, 50);
  const drawP95 = percentile(drawSamples, 95);
  const progressPct = Math.min(100, (elapsedMs / SWEEP_DURATION_MS) * 100);
  const wasmWithinBudget =
    wasmSize.bytes !== null ? wasmSize.bytes <= WASM_GZIP_BUDGET_BYTES : null;

  const summaryPayload = React.useMemo(
    () => ({
      handle: handleParam,
      sweepDurationMs: SWEEP_DURATION_MS,
      sweepState,
      sampleCount: fpsSamples.length,
      requestedRenderer: rendererOverride ?? 'auto',
      chosenRenderer: latestStats?.kind ?? chosenRenderer,
      fallbackEvent,
      fps: {
        p50: fpsP50 !== null ? Number(fpsP50.toFixed(1)) : null,
        p10: fpsP10 !== null ? Number(fpsP10.toFixed(1)) : null,
      },
      drawMs: {
        p50: drawP50 !== null ? Number(drawP50.toFixed(2)) : null,
        p95: drawP95 !== null ? Number(drawP95.toFixed(2)) : null,
      },
      assets: {
        kind: stageAsset.kind,
        lamZipBytes: lamSize.bytes,
        wasmGzipBytes: wasmSize.bytes,
        wasmRawBytes: wasmSize.rawBytes ?? null,
      },
      webgl2: webglInfo,
      userAgent,
    }),
    [
      handleParam,
      sweepState,
      fpsSamples.length,
      rendererOverride,
      latestStats?.kind,
      chosenRenderer,
      fallbackEvent,
      fpsP50,
      fpsP10,
      drawP50,
      drawP95,
      stageAsset.kind,
      lamSize.bytes,
      wasmSize.bytes,
      wasmSize.rawBytes,
      webglInfo,
      userAgent,
    ]
  );

  const handleCopyJson = async () => {
    try {
      await navigator.clipboard.writeText(JSON.stringify(summaryPayload, null, 2));
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1800);
    } catch {
      // Clipboard may be unavailable in restricted contexts.
    }
  };

  return (
    <div className="min-h-screen bg-void text-ink-primary">
      <header className="sticky top-0 z-30 border-b border-hairline bg-[color-mix(in_srgb,var(--bg-void)_92%,transparent)] backdrop-blur-md">
        <div className="mx-auto flex h-14 max-w-7xl items-center justify-between gap-4 px-4 sm:px-6">
          <div className="flex min-w-0 items-center gap-3">
            <Link
              href="/"
              className="shrink-0 font-mono text-[11px] font-semibold uppercase tracking-[0.12em] text-ink-muted transition-colors duration-150 ease-detent hover:text-ink-primary"
            >
              ParaMe
            </Link>
            <span aria-hidden="true" className="h-3.5 w-px bg-border-hairline" />
            <h1 className="truncate font-mono text-[12px] font-semibold uppercase tracking-[0.1em] text-ink-primary">
              Lab / Bench
            </h1>
            <span className="hidden rounded-[var(--radius-badge)] border border-hairline bg-chassis px-2 py-0.5 font-mono text-[10px] uppercase tracking-[0.08em] text-oxide sm:inline-flex">
              @{handleParam}
            </span>
          </div>

          <div className="flex items-center gap-2">
            <span
              className={cn(
                'inline-flex items-center gap-1.5 rounded-[var(--radius-badge)] border px-2 py-0.5 font-mono text-[10px] uppercase tracking-[0.08em]',
                sweepState === 'running'
                  ? 'border-[color-mix(in_srgb,var(--state-live)_45%,transparent)] bg-[color-mix(in_srgb,var(--state-live)_10%,transparent)] text-state-live'
                  : sweepState === 'complete'
                    ? 'border-strong bg-chassis text-ink-primary'
                    : 'border-[color-mix(in_srgb,var(--state-warn)_45%,transparent)] bg-[color-mix(in_srgb,var(--state-warn)_10%,transparent)] text-state-warn'
              )}
            >
              <span
                aria-hidden="true"
                className={cn(
                  'h-1.5 w-1.5 rounded-full',
                  sweepState === 'running'
                    ? 'bg-state-live'
                    : sweepState === 'complete'
                      ? 'bg-signal'
                      : 'bg-state-warn'
                )}
              />
              {sweepState}
            </span>
            <Link href={`/u/${encodeURIComponent(handleParam)}`} className="caliper-btn-ghost py-1.5 text-[12px]">
              Open Twin
            </Link>
          </div>
        </div>
      </header>

      <main className="mx-auto grid max-w-7xl gap-6 px-4 py-6 sm:px-6 lg:grid-cols-12">
        {/* Left column: Stage + Sweep controls */}
        <section className="space-y-4 lg:col-span-5">
          {assetError && (
            <div
              role="status"
              className="rounded-[var(--radius-control)] border border-[color-mix(in_srgb,var(--state-warn)_45%,transparent)] bg-[color-mix(in_srgb,var(--state-warn)_10%,transparent)] px-3.5 py-2.5 text-[12px] text-state-warn"
            >
              {assetError}
            </div>
          )}

          {fallbackEvent && (
            <div
              role="status"
              className="rounded-[var(--radius-control)] border border-[color-mix(in_srgb,var(--state-warn)_45%,transparent)] bg-[color-mix(in_srgb,var(--state-warn)_10%,transparent)] px-3.5 py-2.5 font-mono text-[11px] text-state-warn"
            >
              FALLBACK {fallbackEvent.from.toUpperCase()} -&gt; {fallbackEvent.to.toUpperCase()} ({fallbackEvent.reason})
            </div>
          )}

          <ErrorBoundary
            fallback={
              <div className="flex aspect-[4/5] w-full flex-col items-center justify-center gap-2 rounded-[var(--radius-card)] border border-hairline bg-chassis p-6 text-center">
                <span className="caliper-label text-state-error">STAGE ERROR</span>
                <p className="text-[13px] text-ink-secondary">
                  Avatar stage failed to mount in this browser context.
                </p>
              </div>
            }
          >
            {loadingAsset ? (
              <div className="flex aspect-[4/5] w-full items-center justify-center rounded-[var(--radius-card)] border border-hairline bg-well caliper-dot-grid">
                <span className="caliper-label">LOADING AVATAR</span>
              </div>
            ) : (
              <TwinStage
                key={`${sweepRunId}-${rendererOverride ?? 'auto'}-${stageAsset.url}`}
                asset={stageAsset}
                fallbackGlbUrl={fallbackGlbUrl}
                animator={benchAnimator}
                energy={sweepState === 'running' ? sweepSnapshot.jawOpen : 0}
                mode={sweepState === 'running' ? 'speaking' : 'idle'}
                showTelemetry
                rendererOverride={rendererOverride}
                onRendererStats={handleStats}
                onRendererFallback={handleFallback}
                alt={`Benchmark stage for ${persona?.display_name ?? handleParam}`}
              />
            )}
          </ErrorBoundary>

          {/* Sweep timeline + controls */}
          <div className="caliper-panel space-y-3 p-4">
            <div className="flex items-center justify-between gap-2">
              <span className="caliper-label">20s ARKit Expression Sweep</span>
              <span className="font-mono text-[11px] tabular-nums text-ink-secondary">
                {(elapsedMs / 1000).toFixed(1)} / {(SWEEP_DURATION_MS / 1000).toFixed(1)} s
              </span>
            </div>

            <div className="h-1.5 w-full overflow-hidden rounded-full bg-well">
              <div
                className="h-full bg-signal transition-[width] duration-150 ease-detent"
                style={{ width: `${progressPct}%` }}
              />
            </div>

            <div className="flex flex-wrap items-center justify-between gap-2 text-[11px] font-mono text-ink-muted">
              <span>PHASE: {sweepSnapshot.phase}</span>
              <span className="tabular-nums">{fpsSamples.length} SAMPLES</span>
            </div>

            <div className="grid grid-cols-5 gap-2 border-t border-hairline pt-3 font-mono text-[10px] tabular-nums">
              <div>
                <div className="text-ink-muted">JAW</div>
                <div className="text-ink-primary">{sweepSnapshot.jawOpen.toFixed(2)}</div>
              </div>
              <div>
                <div className="text-ink-muted">SMILE</div>
                <div className="text-ink-primary">{sweepSnapshot.smile.toFixed(2)}</div>
              </div>
              <div>
                <div className="text-ink-muted">BROW</div>
                <div className="text-ink-primary">{sweepSnapshot.browInnerUp.toFixed(2)}</div>
              </div>
              <div>
                <div className="text-ink-muted">BLINK</div>
                <div className="text-ink-primary">{sweepSnapshot.blink.toFixed(2)}</div>
              </div>
              <div>
                <div className="text-ink-muted">YAW</div>
                <div className="text-ink-primary">{sweepSnapshot.headYawDeg.toFixed(1)}deg</div>
              </div>
            </div>

            <div className="flex flex-wrap items-center gap-2 pt-1">
              <button
                type="button"
                onClick={resetAndStartSweep}
                className="caliper-btn-signal"
              >
                {sweepState === 'running' ? (
                  <>
                    <RotateCcw className="h-3.5 w-3.5" aria-hidden="true" />
                    Restart 20s
                  </>
                ) : (
                  <>
                    <Play className="h-3.5 w-3.5" aria-hidden="true" />
                    Run 20s Sweep
                  </>
                )}
              </button>

              {sweepState === 'running' && (
                <button type="button" onClick={stopSweep} className="caliper-btn-ghost">
                  <Square className="h-3.5 w-3.5" aria-hidden="true" />
                  Stop
                </button>
              )}

              <button type="button" onClick={() => void handleCopyJson()} className="caliper-btn-ghost ml-auto">
                {copied ? (
                  <>
                    <Check className="h-3.5 w-3.5 text-state-live" aria-hidden="true" />
                    Copied JSON
                  </>
                ) : (
                  <>
                    <Copy className="h-3.5 w-3.5" aria-hidden="true" />
                    Copy JSON
                  </>
                )}
              </button>
            </div>
          </div>
        </section>

        {/* Right column: Renderer toggle + Frame metrics + Asset sizes + Environment */}
        <section className="space-y-4 lg:col-span-7">
          {/* Renderer A/B Switch */}
          <div className="caliper-panel space-y-3 p-5">
            <div className="flex flex-wrap items-center justify-between gap-3">
              <div>
                <div className="caliper-label">Renderer A/B Toggle</div>
                <p className="mt-1 text-[13px] text-ink-secondary">
                  Force <code className="font-mono text-ink-primary">?renderer=mesh</code> or{' '}
                  <code className="font-mono text-ink-primary">?renderer=splat</code> to compare
                  backends on the same deterministic sweep.
                </p>
              </div>
              <div
                role="group"
                aria-label="Force renderer backend"
                className="inline-flex rounded-[var(--radius-control)] border border-hairline bg-well p-1"
              >
                {(['auto', 'splat', 'mesh'] as const).map((option) => {
                  const active = (rendererOverride ?? 'auto') === option;
                  return (
                    <button
                      key={option}
                      type="button"
                      onClick={() => setRendererParam(option)}
                      aria-pressed={active}
                      className={cn(
                        'rounded-[var(--radius-badge)] px-3 py-1.5 font-mono text-[11px] uppercase tracking-[0.08em] transition-colors duration-150 ease-detent',
                        active
                          ? 'bg-signal text-signal-ink font-semibold'
                          : 'text-ink-secondary hover:text-ink-primary'
                      )}
                    >
                      {option}
                    </button>
                  );
                })}
              </div>
            </div>
          </div>

          {/* Primary KPI grid */}
          <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
            <div className="caliper-panel p-4">
              <div className="caliper-label">FPS p50</div>
              <div className="mt-2 font-mono text-2xl font-semibold tabular-nums text-ink-primary">
                {fpsP50 !== null ? fpsP50.toFixed(1) : '--'}
              </div>
              <div className="mt-1 font-mono text-[11px] text-ink-muted">median frame rate</div>
            </div>

            <div className="caliper-panel p-4">
              <div className="caliper-label">FPS p10</div>
              <div className="mt-2 font-mono text-2xl font-semibold tabular-nums text-ink-primary">
                {fpsP10 !== null ? fpsP10.toFixed(1) : '--'}
              </div>
              <div className="mt-1 font-mono text-[11px] text-ink-muted">low-tail floor</div>
            </div>

            <div className="caliper-panel p-4">
              <div className="caliper-label">drawMs p50</div>
              <div className="mt-2 font-mono text-2xl font-semibold tabular-nums text-ink-primary">
                {drawP50 !== null ? `${drawP50.toFixed(2)}` : '--'}
              </div>
              <div className="mt-1 font-mono text-[11px] text-ink-muted">median draw (ms)</div>
            </div>

            <div className="caliper-panel p-4">
              <div className="caliper-label">drawMs p95</div>
              <div className="mt-2 font-mono text-2xl font-semibold tabular-nums text-ink-primary">
                {drawP95 !== null ? `${drawP95.toFixed(2)}` : '--'}
              </div>
              <div className="mt-1 font-mono text-[11px] text-ink-muted">tail draw (ms)</div>
            </div>
          </div>

          {/* Renderer & Asset Budget Readout */}
          <div className="caliper-panel divide-y divide-border-hairline overflow-hidden">
            <div className="flex flex-wrap items-center justify-between gap-2 px-5 py-3.5">
              <span className="caliper-label">Chosen Renderer</span>
              <span className="font-mono text-[12px] uppercase tracking-[0.06em] text-ink-primary">
                {latestStats?.kind ?? chosenRenderer}
                {rendererOverride ? ` (forced: ${rendererOverride})` : ' (auto)'}
                {latestStats?.fallbackTriggered ? ' · fallback active' : ''}
              </span>
            </div>

            <div className="flex flex-wrap items-center justify-between gap-2 px-5 py-3.5">
              <span className="caliper-label">Avatar Asset Kind</span>
              <span className="font-mono text-[12px] uppercase tracking-[0.06em] text-ink-primary">
                {stageAsset.kind}
              </span>
            </div>

            <div className="flex flex-wrap items-center justify-between gap-2 px-5 py-3.5">
              <span className="caliper-label">LAM .zip Byte Size</span>
              <span className="font-mono text-[12px] tabular-nums text-ink-primary">
                {lamSize.bytes !== null ? formatBytes(lamSize.bytes) : `Unavailable (${lamSize.note ?? 'n/a'})`}
              </span>
            </div>

            <div className="flex flex-wrap items-center justify-between gap-2 px-5 py-3.5">
              <span className="caliper-label">WASM Gzipped Size</span>
              <span className="flex items-center gap-2 font-mono text-[12px] tabular-nums text-ink-primary">
                <span>
                  {wasmSize.bytes !== null
                    ? formatBytes(wasmSize.bytes)
                    : wasmSize.rawBytes
                      ? `Raw ${formatBytes(wasmSize.rawBytes)} (${wasmSize.note ?? 'gz n/a'})`
                      : `Unavailable (${wasmSize.note ?? 'n/a'})`}
                </span>
                {wasmWithinBudget !== null && (
                  <span
                    className={cn(
                      'rounded-[var(--radius-badge)] border px-1.5 py-0.5 text-[10px] uppercase tracking-[0.08em]',
                      wasmWithinBudget
                        ? 'border-[color-mix(in_srgb,var(--state-live)_45%,transparent)] text-state-live'
                        : 'border-[color-mix(in_srgb,var(--state-error)_45%,transparent)] text-state-error'
                    )}
                  >
                    {wasmWithinBudget ? 'PASS <=120 KiB' : 'OVER BUDGET'}
                  </span>
                )}
              </span>
            </div>

            <div className="flex flex-wrap items-center justify-between gap-2 px-5 py-3.5">
              <span className="caliper-label">twin-core WASM Init</span>
              <span className="font-mono text-[12px] uppercase tracking-[0.06em] text-ink-secondary">
                {wasmReady}
              </span>
            </div>
          </div>

          {/* Device & WebGL2 Environment */}
          <div className="caliper-panel space-y-3 p-5">
            <div className="caliper-label">Device &amp; WebGL2 Diagnostics</div>
            <dl className="space-y-2.5 text-[12px]">
              <div className="grid gap-1 sm:grid-cols-4">
                <dt className="font-mono text-[11px] uppercase tracking-[0.06em] text-ink-muted">
                  WebGL2
                </dt>
                <dd className="font-mono text-ink-primary sm:col-span-3">
                  {webglInfo.supported ? webglInfo.version : `Unavailable (${webglInfo.version})`}
                </dd>
              </div>
              <div className="grid gap-1 sm:grid-cols-4">
                <dt className="font-mono text-[11px] uppercase tracking-[0.06em] text-ink-muted">
                  GL Vendor
                </dt>
                <dd className="break-words font-mono text-ink-secondary sm:col-span-3">
                  {webglInfo.vendor}
                </dd>
              </div>
              <div className="grid gap-1 sm:grid-cols-4">
                <dt className="font-mono text-[11px] uppercase tracking-[0.06em] text-ink-muted">
                  GL Renderer
                </dt>
                <dd className="break-words font-mono text-ink-secondary sm:col-span-3">
                  {webglInfo.renderer}
                </dd>
              </div>
              <div className="grid gap-1 sm:grid-cols-4">
                <dt className="font-mono text-[11px] uppercase tracking-[0.06em] text-ink-muted">
                  User Agent
                </dt>
                <dd className="break-all font-mono text-[11px] text-ink-secondary sm:col-span-3">
                  {userAgent}
                </dd>
              </div>
            </dl>
          </div>
        </section>
      </main>
    </div>
  );
}

export default function BenchLabPage() {
  return (
    <React.Suspense
      fallback={
        <div className="flex min-h-screen items-center justify-center bg-void text-ink-muted">
          <span className="caliper-label">INITIALIZING BENCH LAB</span>
        </div>
      }
    >
      <BenchLabInner />
    </React.Suspense>
  );
}
