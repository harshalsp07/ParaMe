/** @jest-environment jsdom */
import React from 'react';
import fs from 'fs';
import path from 'path';
import { render, act, waitFor } from '@testing-library/react';
import '@testing-library/jest-dom';
import {
  RENDERER_STORAGE_KEY,
  createAdaptiveQualityMonitor,
  pickRendererKind,
} from '@/lib/twin/capabilities';
import type { AvatarAsset, FaceFrame, FaceRenderer, FaceRendererStats } from '@/lib/twin/renderer';
import { TwinStage, type AnimatorHandle, type ModeName } from '@/components/twin/TwinStage';
import { VuRibbon } from '@/components/twin/VuRibbon';
import { TelemetryStrip } from '@/components/twin/TelemetryStrip';

// --- Mock renderer modules so tests never require real WebGL contexts ---
interface MockRendererRecord {
  kind: 'splat' | 'mesh';
  container: HTMLElement;
  canvas: HTMLCanvasElement;
  load: jest.Mock<Promise<void>, [AvatarAsset, AbortSignal]>;
  apply: jest.Mock<void, [FaceFrame]>;
  resize: jest.Mock<void, [number, number, number]>;
  render: jest.Mock<void, []>;
  stats: jest.Mock<FaceRendererStats, []>;
  dispose: jest.Mock<void, []>;
}

const mockRendererInstances: MockRendererRecord[] = [];
let mockLoadImpl: ((kind: 'splat' | 'mesh', asset: AvatarAsset, signal: AbortSignal) => Promise<void>) | null =
  null;

function createMockRenderer(kind: 'splat' | 'mesh', container: HTMLElement): FaceRenderer {
  const canvas = document.createElement('canvas');
  canvas.dataset.rendererKind = kind;
  container.appendChild(canvas);

  const rec: MockRendererRecord = {
    kind,
    container,
    canvas,
    load: jest.fn(async (asset: AvatarAsset, signal: AbortSignal) => {
      if (mockLoadImpl) {
        await mockLoadImpl(kind, asset, signal);
      }
    }),
    apply: jest.fn(),
    resize: jest.fn(),
    render: jest.fn(),
    stats: jest.fn(() => ({ fps: 60, drawMs: 2.1, ...(kind === 'splat' ? { splats: 42000 } : {}) })),
    dispose: jest.fn(() => {
      if (canvas.parentNode === container) {
        container.removeChild(canvas);
      }
    }),
  };

  mockRendererInstances.push(rec);
  return rec;
}

jest.mock('@/lib/twin/mesh-renderer', () => ({
  MeshFaceRenderer: jest.fn().mockImplementation((container: HTMLElement) => createMockRenderer('mesh', container)),
}));

jest.mock('@/lib/twin/splat-renderer', () => ({
  SplatFaceRenderer: jest.fn().mockImplementation((container: HTMLElement) => createMockRenderer('splat', container)),
}));

function makeAnimator(): jest.Mocked<AnimatorHandle> {
  return {
    tick: jest.fn((_nowMs: number, out60: Float32Array) => {
      out60[55] = 1; // unit quaternion w
    }),
    set_mode: jest.fn(),
    set_gaze_target: jest.fn(),
    set_reduced_motion: jest.fn(),
    set_mood: jest.fn(),
  };
}

function setNavigatorProp<K extends string>(key: K, value: unknown): () => void {
  const desc = Object.getOwnPropertyDescriptor(window.navigator, key);
  Object.defineProperty(window.navigator, key, {
    value,
    configurable: true,
    writable: true,
  });
  return () => {
    if (desc) {
      Object.defineProperty(window.navigator, key, desc);
    } else {
      delete (window.navigator as unknown as Record<string, unknown>)[key];
    }
  };
}

function mockWebGL2(available: boolean): jest.SpyInstance {
  return jest.spyOn(HTMLCanvasElement.prototype, 'getContext').mockImplementation(((contextId: string) => {
    if (contextId === 'webgl2') {
      return available ? ({} as RenderingContext) : null;
    }
    return null;
  }) as typeof HTMLCanvasElement.prototype.getContext);
}

function mockMatchMedia(reducedMotion: boolean) {
  let listener: ((e: MediaQueryListEvent) => void) | null = null;
  const mql = {
    matches: reducedMotion,
    media: '(prefers-reduced-motion: reduce)',
    onchange: null,
    addEventListener: jest.fn((event: string, cb: (e: MediaQueryListEvent) => void) => {
      if (event === 'change') {
        listener = cb;
      }
    }),
    removeEventListener: jest.fn((event: string) => {
      if (event === 'change') {
        listener = null;
      }
    }),
    addListener: jest.fn(),
    removeListener: jest.fn(),
    dispatchEvent: jest.fn(),
  };

  Object.defineProperty(window, 'matchMedia', {
    writable: true,
    configurable: true,
    value: jest.fn(() => mql),
  });

  return {
    mql,
    emitChange(nextMatches: boolean) {
      mql.matches = nextMatches;
      listener?.({ matches: nextMatches } as MediaQueryListEvent);
    },
  };
}

function installManualRaf() {
  let nextId = 1;
  const callbacks = new Map<number, FrameRequestCallback>();

  const reqSpy = jest.spyOn(window, 'requestAnimationFrame').mockImplementation((cb: FrameRequestCallback) => {
    const id = nextId++;
    callbacks.set(id, cb);
    return id;
  });
  const cancelSpy = jest.spyOn(window, 'cancelAnimationFrame').mockImplementation((id: number) => {
    callbacks.delete(id);
  });

  return {
    flushFrame(timestampMs: number) {
      const pending = Array.from(callbacks.values());
      callbacks.clear();
      for (const cb of pending) {
        cb(timestampMs);
      }
    },
    pendingCount() {
      return callbacks.size;
    },
    restore() {
      reqSpy.mockRestore();
      cancelSpy.mockRestore();
    },
  };
}

describe('capabilities probe and adaptive quality monitor', () => {
  const cleanups: Array<() => void> = [];

  beforeEach(() => {
    localStorage.clear();
    window.history.replaceState({}, '', '/');
    mockRendererInstances.length = 0;
    mockLoadImpl = null;
  });

  afterEach(() => {
    while (cleanups.length > 0) {
      cleanups.pop()?.();
    }
    jest.restoreAllMocks();
  });

  it('test_no_webgl2_forces_mesh', () => {
    mockWebGL2(false);
    cleanups.push(setNavigatorProp('deviceMemory', 8));
    cleanups.push(setNavigatorProp('connection', { saveData: false }));

    const kind = pickRendererKind(true);
    expect(kind).toBe('mesh');
    expect(localStorage.getItem(RENDERER_STORAGE_KEY)).toBe('mesh');

    // Even if localStorage previously cached 'splat', missing WebGL2 forces mesh.
    localStorage.setItem(RENDERER_STORAGE_KEY, 'splat');
    expect(pickRendererKind(true)).toBe('mesh');
  });

  it('test_save_data_forces_mesh', () => {
    mockWebGL2(true);
    cleanups.push(setNavigatorProp('deviceMemory', 8));
    cleanups.push(setNavigatorProp('connection', { saveData: true }));

    expect(pickRendererKind(true)).toBe('mesh');
    expect(localStorage.getItem(RENDERER_STORAGE_KEY)).toBe('mesh');
  });

  it('forces mesh when deviceMemory < 3 or when hasSplatAsset is false', () => {
    mockWebGL2(true);
    cleanups.push(setNavigatorProp('connection', { saveData: false }));
    cleanups.push(setNavigatorProp('deviceMemory', 2));

    expect(pickRendererKind(true)).toBe('mesh');
    expect(localStorage.getItem(RENDERER_STORAGE_KEY)).toBe('mesh');

    localStorage.clear();
    cleanups.push(setNavigatorProp('deviceMemory', 8));
    expect(pickRendererKind(false)).toBe('mesh');
    expect(pickRendererKind(true)).toBe('splat');
    expect(localStorage.getItem(RENDERER_STORAGE_KEY)).toBe('splat');
  });

  it('respects URL ?renderer=mesh|splat, explicit force option, and cached downgrade', () => {
    mockWebGL2(true);
    cleanups.push(setNavigatorProp('deviceMemory', 8));
    cleanups.push(setNavigatorProp('connection', { saveData: false }));

    localStorage.setItem(RENDERER_STORAGE_KEY, 'mesh');
    expect(pickRendererKind(true)).toBe('mesh');

    window.history.replaceState({}, '', '/u/demo?renderer=splat');
    expect(pickRendererKind(true)).toBe('splat');
    expect(localStorage.getItem(RENDERER_STORAGE_KEY)).toBe('mesh');

    window.history.replaceState({}, '', '/u/demo?renderer=mesh');
    expect(pickRendererKind(true)).toBe('mesh');

    expect(pickRendererKind(true, { force: 'splat' })).toBe('splat');
    expect(pickRendererKind(true, { force: 'mesh' })).toBe('mesh');
    expect(pickRendererKind(false, { force: 'splat' })).toBe('mesh');
  });

  it('drops DPR to 1.0 when rolling 60-frame average exceeds 22 ms', () => {
    const monitor = createAdaptiveQualityMonitor(2.0);
    let last = monitor.sample(25);
    for (let i = 1; i < 59; i += 1) {
      last = monitor.sample(25);
      expect(last.shouldDropDpr).toBe(false);
    }

    last = monitor.sample(25);
    expect(last.shouldDropDpr).toBe(true);
    expect(last.dpr).toBe(1.0);
    expect(last.avgFrameMs).toBeCloseTo(25, 1);

    // Subsequent frames keep DPR at 1.0 without re-triggering.
    const next = monitor.sample(25);
    expect(next.shouldDropDpr).toBe(false);
    expect(next.dpr).toBe(1.0);
  });

  it('resets the 3s low-fps fallback timer when fps recovers above 24', () => {
    const monitor = createAdaptiveQualityMonitor(1.5);
    for (let i = 0; i < 50; i += 1) {
      // 50 ms frame = 20 fps (< 24 fps) for 2.5 s
      expect(monitor.sample(50).shouldFallback).toBe(false);
    }
    // Recover above 24 fps with fast 16 ms frames
    for (let i = 0; i < 40; i += 1) {
      expect(monitor.sample(16).shouldFallback).toBe(false);
    }
    // Drop below 24 fps again for 2.5 s — should still not trigger because timer reset
    for (let i = 0; i < 50; i += 1) {
      expect(monitor.sample(50).shouldFallback).toBe(false);
    }
  });

  it('never fires DPR drop and mesh fallback on the same frame and lets DPR 1.0 recover', () => {
    const monitor = createAdaptiveQualityMonitor(2.0);
    for (let i = 0; i < 59; i += 1) {
      const s = monitor.sample(50);
      expect(s.shouldDropDpr).toBe(false);
      expect(s.shouldFallback).toBe(false);
    }

    // Frame 60 drops DPR to 1.0 without firing fallback on the same frame.
    const dropSample = monitor.sample(50);
    expect(dropSample.shouldDropDpr).toBe(true);
    expect(dropSample.dpr).toBe(1.0);
    expect(dropSample.shouldFallback).toBe(false);

    // Recovering at DPR 1.0 avoids fallback altogether.
    for (let i = 0; i < 60; i += 1) {
      const s = monitor.sample(16);
      expect(s.shouldDropDpr).toBe(false);
      expect(s.shouldFallback).toBe(false);
    }
  });
});

describe('TwinStage, VuRibbon, and TelemetryStrip', () => {
  const cleanups: Array<() => void> = [];

  beforeEach(() => {
    localStorage.clear();
    window.history.replaceState({}, '', '/');
    mockRendererInstances.length = 0;
    mockLoadImpl = null;
    mockWebGL2(true);
    cleanups.push(setNavigatorProp('deviceMemory', 8));
    cleanups.push(setNavigatorProp('connection', { saveData: false }));
    Object.defineProperty(window, 'devicePixelRatio', { value: 2, configurable: true, writable: true });
    // Minimal ResizeObserver mock for jsdom
    (global as unknown as Record<string, unknown>).ResizeObserver = class {
      observe = jest.fn();
      disconnect = jest.fn();
      unobserve = jest.fn();
    };
  });

  afterEach(() => {
    while (cleanups.length > 0) {
      cleanups.pop()?.();
    }
    jest.restoreAllMocks();
  });

  it('test_low_fps_3s_triggers_fallback_callback', async () => {
    mockMatchMedia(false);
    const raf = installManualRaf();
    cleanups.push(() => raf.restore());

    const animator = makeAnimator();
    const onFallback = jest.fn();
    const asset: AvatarAsset = {
      kind: 'splat',
      url: 'https://cdn.example/twin.splat',
      previewUrl: 'https://cdn.example/poster.webp',
    };

    const { container } = render(
      React.createElement(TwinStage, {
        asset,
        fallbackGlbUrl: 'https://cdn.example/fallback.glb',
        animator,
        energy: 0.25,
        mode: 'idle',
        onRendererFallback: onFallback,
      })
    );

    await waitFor(() => {
      expect(mockRendererInstances).toHaveLength(1);
      expect(mockRendererInstances[0].kind).toBe('splat');
      expect(mockRendererInstances[0].load).toHaveBeenCalledTimes(1);
    });

    // Phase 1: 60 frames at 50 ms (3.0 s, 20 fps) on DPR 2.0 -> drops DPR to 1.0 WITHOUT falling back.
    await act(async () => {
      raf.flushFrame(100);
      for (let t = 150; t <= 3100; t += 50) {
        raf.flushFrame(t);
      }
    });

    expect(mockRendererInstances[0].resize).toHaveBeenCalledWith(expect.any(Number), expect.any(Number), 1.0);
    expect(onFallback).not.toHaveBeenCalled();
    expect(mockRendererInstances).toHaveLength(1);
    expect(localStorage.getItem(RENDERER_STORAGE_KEY)).toBe('splat');

    // Phase 2: Another 3.0 s at 50 ms (20 fps) AFTER DPR already dropped to 1.0 -> triggers fallback.
    await act(async () => {
      for (let t = 3150; t <= 6200; t += 50) {
        raf.flushFrame(t);
      }
    });

    await waitFor(() => {
      expect(onFallback).toHaveBeenCalledTimes(1);
      expect(onFallback).toHaveBeenCalledWith(
        expect.objectContaining({
          from: 'splat',
          to: 'mesh',
        })
      );
      expect(mockRendererInstances).toHaveLength(2);
      expect(mockRendererInstances[1].kind).toBe('mesh');
      expect(mockRendererInstances[1].load).toHaveBeenCalledWith(
        expect.objectContaining({ kind: 'glb', url: 'https://cdn.example/fallback.glb' }),
        expect.any(AbortSignal)
      );
    });

    // Old splat renderer was disposed and mesh canvas is now mounted
    expect(mockRendererInstances[0].dispose).toHaveBeenCalledTimes(1);
    expect(localStorage.getItem(RENDERER_STORAGE_KEY)).toBe('mesh');
    expect(container.querySelector('canvas[data-renderer-kind="mesh"]')).toBeInTheDocument();
  });

  it('waits for renderer.isReady() before arming low-fps fallback and ignores dead RPM fallback on low-fps', async () => {
    mockMatchMedia(false);
    const raf = installManualRaf();
    cleanups.push(() => raf.restore());

    const animator = makeAnimator();
    const onFallback = jest.fn();
    let readyFlag = false;
    const origMock = jest.requireMock('@/lib/twin/splat-renderer') as {
      SplatFaceRenderer: jest.Mock;
    };
    const prevImpl = origMock.SplatFaceRenderer.getMockImplementation();
    origMock.SplatFaceRenderer.mockImplementation((container: HTMLElement) => {
      const r = createMockRenderer('splat', container);
      r.isReady = () => readyFlag;
      return r;
    });

    try {
      render(
        React.createElement(TwinStage, {
          asset: {
            kind: 'splat',
            url: 'https://cdn.example/head.zip',
          },
          fallbackGlbUrl: 'https://models.readyplayer.me/64b58e72e1858a74e548ab09.glb',
          animator,
          energy: 0,
          mode: 'idle',
          onRendererFallback: onFallback,
        })
      );

      await waitFor(() => {
        expect(mockRendererInstances).toHaveLength(1);
      });

      // Slow frames while isReady() === false must not trigger fallback.
      await act(async () => {
        for (let t = 100; t <= 8000; t += 50) {
          raf.flushFrame(t);
        }
      });
      expect(onFallback).not.toHaveBeenCalled();

      // Even after readyFlag turns true, low-fps-3s must not kill splat for a dead RPM fallback.
      readyFlag = true;
      await act(async () => {
        for (let t = 8050; t <= 16000; t += 50) {
          raf.flushFrame(t);
        }
      });
      expect(onFallback).not.toHaveBeenCalled();
      expect(localStorage.getItem(RENDERER_STORAGE_KEY)).toBe('splat');
    } finally {
      if (prevImpl) {
        origMock.SplatFaceRenderer.mockImplementation(prevImpl);
      }
    }
  });

  it('test_mood_and_mode_changes_never_remount_canvas', async () => {
    mockMatchMedia(false);
    const raf = installManualRaf();
    cleanups.push(() => raf.restore());

    const animator = makeAnimator();
    const asset: AvatarAsset = {
      kind: 'glb',
      url: 'https://cdn.example/avatar.glb',
      previewUrl: 'https://cdn.example/poster.webp',
    };

    const { container, rerender } = render(
      React.createElement(TwinStage, {
        asset,
        fallbackGlbUrl: 'https://cdn.example/avatar.glb',
        animator,
        energy: 0,
        mode: 'idle' as ModeName,
        mood: 'neutral',
      })
    );

    await waitFor(() => {
      expect(mockRendererInstances).toHaveLength(1);
    });

    const initialCanvas = container.querySelector('canvas');
    expect(initialCanvas).not.toBeNull();
    const initialRenderer = mockRendererInstances[0];

    const sequence: Array<{ mode: ModeName; mood: string; energy: number }> = [
      { mode: 'listening', mood: 'warm', energy: 0.2 },
      { mode: 'thinking', mood: 'thoughtful', energy: 0.4 },
      { mode: 'speaking', mood: 'happy', energy: 0.85 },
      { mode: 'singing', mood: 'enthusiastic', energy: 0.65 },
      { mode: 'idle', mood: 'neutral', energy: 0 },
    ];

    for (const step of sequence) {
      rerender(
        React.createElement(TwinStage, {
          asset,
          fallbackGlbUrl: 'https://cdn.example/avatar.glb',
          animator,
          energy: step.energy,
          mode: step.mode,
          mood: step.mood,
        })
      );
    }

    // Same exact canvas node and renderer instance throughout every mode/mood/energy change
    expect(mockRendererInstances).toHaveLength(1);
    expect(initialRenderer.dispose).not.toHaveBeenCalled();
    expect(container.querySelector('canvas')).toBe(initialCanvas);

    // Animator received the mode and mood updates
    expect(animator.set_mode).toHaveBeenCalledWith(0);
    expect(animator.set_mode).toHaveBeenCalledWith(1);
    expect(animator.set_mode).toHaveBeenCalledWith(2);
    expect(animator.set_mode).toHaveBeenCalledWith(3);
    expect(animator.set_mode).toHaveBeenCalledWith(4);
    expect(animator.set_mood).toHaveBeenCalledWith('happy', 0.6);
  });

  it('renders eager LCP poster img immediately and cross-fades out after first rendered frame', async () => {
    const mm = mockMatchMedia(true);
    const raf = installManualRaf();
    cleanups.push(() => raf.restore());

    const animator = makeAnimator();
    const asset: AvatarAsset = {
      kind: 'glb',
      url: 'https://cdn.example/avatar.glb',
      previewUrl: 'https://cdn.example/poster.webp',
    };

    const { container } = render(
      React.createElement(TwinStage, {
        asset,
        fallbackGlbUrl: 'https://cdn.example/avatar.glb',
        animator,
        energy: 0.3,
        mode: 'speaking',
        showTelemetry: true,
      })
    );

    const img = container.querySelector('img[src="https://cdn.example/poster.webp"]');
    expect(img).toBeInTheDocument();
    expect(img).toHaveAttribute('fetchpriority', 'high');
    expect(img).toHaveAttribute('loading', 'eager');
    expect(img).toHaveStyle({ opacity: '1' });

    // Reduced motion immediately forwarded and tracks media-query changes
    expect(animator.set_reduced_motion).toHaveBeenCalledWith(true);
    act(() => {
      mm.emitChange(false);
    });
    expect(animator.set_reduced_motion).toHaveBeenCalledWith(false);

    await waitFor(() => {
      expect(mockRendererInstances).toHaveLength(1);
    });

    await act(async () => {
      raf.flushFrame(100);
    });

    expect(img).toHaveStyle({ opacity: '0' });
    expect(container.querySelector('[role="meter"]')).toBeInTheDocument();

    // All four ReticleFrame corner ticks must stack above the opaque stage container.
    const ticks = container.querySelectorAll('span[aria-hidden="true"].pointer-events-none.absolute');
    expect(ticks).toHaveLength(4);
    ticks.forEach((tick) => {
      expect(tick).toHaveClass('z-10');
    });
  });

  it('renders VuRibbon meter and TelemetryStrip readouts', () => {
    const { getByRole, getByText } = render(
      React.createElement(
        React.Fragment,
        null,
        React.createElement(VuRibbon, { energy: 0.72, mode: 'speaking' }),
        React.createElement(TelemetryStrip, {
          stats: {
            kind: 'mesh',
            fps: 58.4,
            drawMs: 3.2,
            avgFrameMs: 17.1,
            dpr: 1.0,
            splats: 42500,
            fallbackTriggered: true,
          },
        })
      )
    );

    const meter = getByRole('meter');
    expect(meter).toHaveAttribute('aria-valuenow', '72');
    expect(getByText('SPEAK')).toBeInTheDocument();
    expect(getByText('MESH')).toBeInTheDocument();
    expect(getByText('58 FPS')).toBeInTheDocument();
    expect(getByText('42.5K')).toBeInTheDocument();
    const fbBadge = getByText('FB');
    expect(fbBadge).toBeInTheDocument();
    expect(fbBadge.className).not.toContain('border-state-warn/40');
    expect(fbBadge.className).toContain('border-[color-mix(in_srgb,var(--state-warn)_40%,transparent)]');
  });

  it('keeps SplatFaceRenderer lazily imported and enforces zero banned CALIPER colors', () => {
    const root = path.resolve(__dirname, '..');
    const twinStageSrc = fs.readFileSync(path.join(root, 'components/twin/TwinStage.tsx'), 'utf8');

    // No static top-level import of splat-renderer or gaussian-splat-renderer-for-lam
    expect(twinStageSrc).not.toMatch(/^\s*import\s+.*splat-renderer/m);
    expect(twinStageSrc).not.toMatch(/^\s*import\s+.*gaussian-splat-renderer-for-lam/m);
    expect(twinStageSrc).toMatch(/import\(\s*['"]@\/lib\/twin\/splat-renderer['"]\s*\)/);

    const bannedTokens = [
      'd4af37',
      'f5d77f',
      'amber-',
      'gold',
      'blue-',
      'indigo-',
      'violet-',
      'purple-',
      'cyan-',
      'fuchsia-',
      'slate-',
    ];
    const files = [
      'lib/twin/capabilities.ts',
      'components/twin/TwinStage.tsx',
      'components/twin/VuRibbon.tsx',
      'components/twin/TelemetryStrip.tsx',
    ];
    for (const rel of files) {
      const content = fs.readFileSync(path.join(root, rel), 'utf8').toLowerCase();
      for (const token of bannedTokens) {
        expect(content).not.toContain(token);
      }
    }
  });
});
