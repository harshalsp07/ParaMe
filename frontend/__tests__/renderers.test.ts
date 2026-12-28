/** @jest-environment jsdom */
import fs from 'fs';
import path from 'path';
import * as THREE from 'three';
import { ARKIT_COUNT, ARKIT_NAMES } from '@/lib/twin/wasm-loader';
import type { AvatarAsset, FaceFrame, FaceRenderer } from '@/lib/twin/renderer';
import {
  MeshFaceRenderer,
  TALKING_HEAD_ARKIT_ALIASES,
  applyTalkingHeadCurve,
  type MeshFaceRendererOptions,
} from '@/lib/twin/mesh-renderer';
import {
  SplatFaceRenderer,
  type GaussianSplatRendererModule,
  type SplatRendererInstance,
} from '@/lib/twin/splat-renderer';

function makeFrame(fillValue = 0.5): FaceFrame {
  const blendshapes = new Float32Array(ARKIT_COUNT);
  for (let i = 0; i < ARKIT_COUNT; i += 1) {
    blendshapes[i] = Math.min(1, Math.max(0, fillValue * ((i % 10) / 10 + 0.1)));
  }
  return {
    blendshapes,
    head: new Float32Array([0, 0.1, 0, Math.sqrt(1 - 0.01)]),
    eyeL: new Float32Array([0.12, -0.05]),
    eyeR: new Float32Array([0.11, -0.04]),
  };
}

function makeFakeWebGLRenderer() {
  const domElement = document.createElement('canvas');
  return {
    domElement,
    outputColorSpace: '',
    toneMapping: 0,
    toneMappingExposure: 1,
    setSize: jest.fn(),
    setPixelRatio: jest.fn(),
    render: jest.fn(),
    dispose: jest.fn(),
  };
}

interface FakeMorphMesh {
  isMesh: true;
  name: string;
  morphTargetDictionary: Record<string, number>;
  morphTargetInfluences: number[];
  geometry: { dispose: jest.Mock };
  material: { dispose: jest.Mock };
  traverse: (cb: (node: unknown) => void) => void;
}

interface FakeBone {
  isBone: true;
  name: string;
  quaternion: {
    x: number;
    y: number;
    z: number;
    w: number;
    clone: () => FakeBone['quaternion'];
    copy: (q: FakeBone['quaternion']) => FakeBone['quaternion'];
    multiply: (q: FakeBone['quaternion']) => FakeBone['quaternion'];
    setFromEuler: (e: { x: number; y: number; z: number }) => FakeBone['quaternion'];
    slerp: (q: FakeBone['quaternion'], t: number) => FakeBone['quaternion'];
    normalize: () => FakeBone['quaternion'];
  };
  rotation: { x: number; y: number; z: number };
}

function makeFakeQuat(): FakeBone['quaternion'] {
  const q: FakeBone['quaternion'] = {
    x: 0,
    y: 0,
    z: 0,
    w: 1,
    clone() {
      const copy = makeFakeQuat();
      copy.x = q.x;
      copy.y = q.y;
      copy.z = q.z;
      copy.w = q.w;
      return copy;
    },
    copy(other: typeof q) {
      q.x = other.x;
      q.y = other.y;
      q.z = other.z;
      q.w = other.w;
      return q;
    },
    multiply(other: typeof q) {
      const ax = q.x, ay = q.y, az = q.z, aw = q.w;
      const bx = other.x, by = other.y, bz = other.z, bw = other.w;
      q.x = ax * bw + aw * bx + ay * bz - az * by;
      q.y = ay * bw + aw * by + az * bx - ax * bz;
      q.z = az * bw + aw * bz + ax * by - ay * bx;
      q.w = aw * bw - ax * bx - ay * by - az * bz;
      return q;
    },
    setFromEuler(e: { x: number; y: number; z: number }) {
      const cx = Math.cos(e.x / 2), sx = Math.sin(e.x / 2);
      const cy = Math.cos(e.y / 2), sy = Math.sin(e.y / 2);
      const cz = Math.cos(e.z / 2), sz = Math.sin(e.z / 2);
      q.x = sx * cy * cz + cx * sy * sz;
      q.y = cx * sy * cz - sx * cy * sz;
      q.z = cx * cy * sz + sx * sy * cz;
      q.w = cx * cy * cz - sx * sy * sz;
      return q;
    },
    slerp(target: typeof q, t: number) {
      q.x = q.x + (target.x - q.x) * t;
      q.y = q.y + (target.y - q.y) * t;
      q.z = q.z + (target.z - q.z) * t;
      q.w = q.w + (target.w - q.w) * t;
      return q.normalize();
    },
    normalize() {
      const len = Math.hypot(q.x, q.y, q.z, q.w) || 1;
      q.x /= len;
      q.y /= len;
      q.z /= len;
      q.w /= len;
      return q;
    },
  };
  return q;
}

function makeFakeBone(name: string): FakeBone {
  return {
    isBone: true,
    name,
    quaternion: makeFakeQuat(),
    rotation: { x: 0, y: 0, z: 0 },
  };
}

function makeFakeGltfScene(morphNames: readonly string[], boneNames: readonly string[] = ['Head', 'LeftEye', 'RightEye']) {
  const dict: Record<string, number> = {};
  morphNames.forEach((name, idx) => {
    dict[name] = idx;
  });
  const mesh: FakeMorphMesh = {
    isMesh: true,
    name: 'Wolf3D_Head',
    morphTargetDictionary: dict,
    morphTargetInfluences: new Array(morphNames.length).fill(0),
    geometry: { dispose: jest.fn() },
    material: { dispose: jest.fn() },
    traverse: (cb) => cb(mesh),
  };
  const bones = boneNames.map(makeFakeBone);
  const scene = {
    position: { set: jest.fn() },
    parent: null as unknown,
    traverse(cb: (node: unknown) => void) {
      cb(scene);
      cb(mesh);
      bones.forEach((b) => cb(b));
    },
  };
  return { scene, mesh, bones };
}

function makeAbortError(): Error {
  const err = new Error('The operation was aborted.');
  err.name = 'AbortError';
  return err;
}

describe('FaceRenderer implementations', () => {
  test('test_mesh_renderer_maps_all_52_arkit_names_without_throw', async () => {
    const container = document.createElement('div');
    const fakeRenderer = makeFakeWebGLRenderer();
    const { scene, mesh, bones } = makeFakeGltfScene(ARKIT_NAMES);

    const options: MeshFaceRendererOptions = {
      createRenderer: () => fakeRenderer as unknown as NonNullable<ReturnType<NonNullable<MeshFaceRendererOptions['createRenderer']>>>,
      enablePmrem: false,
      fetchFn: jest.fn().mockResolvedValue({
        ok: true,
        arrayBuffer: async () => new ArrayBuffer(16),
      }) as unknown as typeof fetch,
      parseGltf: jest.fn().mockResolvedValue({ scene }),
    };

    const renderer: FaceRenderer = new MeshFaceRenderer(container, options);
    const controller = new AbortController();
    const asset: AvatarAsset = { kind: 'glb', url: 'https://cdn.example.com/avatar.glb' };

    await renderer.load(asset, controller.signal);

    const frame = makeFrame(0.8);
    expect(() => renderer.apply(frame)).not.toThrow();

    ARKIT_NAMES.forEach((name, idx) => {
      const targetIdx = mesh.morphTargetDictionary[name];
      expect(targetIdx).toBeDefined();
      const expected = applyTalkingHeadCurve(name, frame.blendshapes[idx]);
      expect(mesh.morphTargetInfluences[targetIdx]).toBeCloseTo(expected, 5);
    });

    // Head and eye bones were rotated without throwing
    const headBone = bones.find((b) => b.name === 'Head')!;
    expect(headBone.quaternion.y).not.toBe(0);

    // Alias mapping check: mouthCheekPuff / eyesClosed / mouthOpen exist
    expect(TALKING_HEAD_ARKIT_ALIASES.cheekPuff).toContain('mouthCheekPuff');
    expect(TALKING_HEAD_ARKIT_ALIASES.jawOpen).toContain('mouthOpen');
    expect(TALKING_HEAD_ARKIT_ALIASES.eyeBlinkLeft).toContain('eyesClosed');

    renderer.dispose();
  });

  test('test_mesh_renderer_maps_avaturn_and_rpm_aliases_without_throw', async () => {
    const container = document.createElement('div');
    const fakeRenderer = makeFakeWebGLRenderer();
    const { scene, mesh } = makeFakeGltfScene(['mouthCheekPuff', 'mouthOpen', 'eyesClosed']);

    const renderer = new MeshFaceRenderer(container, {
      createRenderer: () => fakeRenderer as unknown as NonNullable<ReturnType<NonNullable<MeshFaceRendererOptions['createRenderer']>>>,
      enablePmrem: false,
      fetchFn: jest.fn().mockResolvedValue({
        ok: true,
        arrayBuffer: async () => new ArrayBuffer(8),
      }) as unknown as typeof fetch,
      parseGltf: jest.fn().mockResolvedValue({ scene }),
    });

    await renderer.load({ kind: 'glb', url: 'https://cdn.example.com/rpm.glb' }, new AbortController().signal);

    const frame = makeFrame(0);
    frame.blendshapes[ARKIT_NAMES.indexOf('cheekPuff')] = 0.65;
    frame.blendshapes[ARKIT_NAMES.indexOf('jawOpen')] = 0.5;
    frame.blendshapes[ARKIT_NAMES.indexOf('eyeBlinkLeft')] = 0.7;
    frame.blendshapes[ARKIT_NAMES.indexOf('eyeBlinkRight')] = 0.3;

    renderer.apply(frame);

    expect(mesh.morphTargetInfluences[mesh.morphTargetDictionary.mouthCheekPuff]).toBeCloseTo(
      applyTalkingHeadCurve('cheekPuff', 0.65),
      5
    );
    expect(mesh.morphTargetInfluences[mesh.morphTargetDictionary.mouthOpen]).toBeCloseTo(
      applyTalkingHeadCurve('jawOpen', 0.5),
      5
    );
    // Combined eyesClosed averages left and right blink weights
    expect(mesh.morphTargetInfluences[mesh.morphTargetDictionary.eyesClosed]).toBeCloseTo(0.5, 5);

    renderer.dispose();
  });

  test('test_mesh_renderer_apply_does_not_recreate_webgl_context', async () => {
    const container = document.createElement('div');
    const createRenderer = jest.fn(() => makeFakeWebGLRenderer());
    const first = makeFakeGltfScene(ARKIT_NAMES);
    const second = makeFakeGltfScene(ARKIT_NAMES);
    const parseGltf = jest
      .fn()
      .mockResolvedValueOnce({ scene: first.scene })
      .mockResolvedValueOnce({ scene: second.scene });

    const renderer = new MeshFaceRenderer(container, {
      createRenderer: createRenderer as unknown as MeshFaceRendererOptions['createRenderer'],
      enablePmrem: false,
      fetchFn: jest.fn().mockResolvedValue({
        ok: true,
        arrayBuffer: async () => new ArrayBuffer(16),
      }) as unknown as typeof fetch,
      parseGltf,
    });

    expect(createRenderer).toHaveBeenCalledTimes(1);
    const firstRendererInstance = createRenderer.mock.results[0].value;

    await renderer.load({ kind: 'glb', url: 'https://cdn.example.com/a.glb' }, new AbortController().signal);
    for (let i = 0; i < 120; i += 1) {
      renderer.apply(makeFrame((i % 10) / 10));
      renderer.render();
    }
    renderer.resize(640, 480, 1.5);
    await renderer.load({ kind: 'glb', url: 'https://cdn.example.com/b.glb' }, new AbortController().signal);
    renderer.apply(makeFrame(0.4));
    renderer.render();

    // F4 fix: WebGLRenderer created once, never torn down across frames or model swaps
    expect(createRenderer).toHaveBeenCalledTimes(1);
    expect(firstRendererInstance.dispose).not.toHaveBeenCalled();
    expect(first.mesh.geometry.dispose).toHaveBeenCalledTimes(1);
    expect(first.mesh.material.dispose).toHaveBeenCalledTimes(1);
    expect(firstRendererInstance.setPixelRatio).toHaveBeenCalledWith(1.5);
    expect(firstRendererInstance.setSize).toHaveBeenCalledWith(640, 480, false);

    const stats = renderer.stats();
    expect(typeof stats.fps).toBe('number');
    expect(typeof stats.drawMs).toBe('number');

    renderer.dispose();
    expect(firstRendererInstance.dispose).toHaveBeenCalledTimes(1);
  });

  test('test_splat_renderer_is_lazy_imported_not_in_main_bundle', async () => {
    const splatSourcePath = path.resolve(__dirname, '../lib/twin/splat-renderer.ts');
    const splatSource = fs.readFileSync(splatSourcePath, 'utf8');

    // No static import from gaussian-splat-renderer-for-lam or three
    expect(splatSource).not.toMatch(/^\s*import\s+[\s\S]*?from\s+['"]gaussian-splat-renderer-for-lam['"]/m);
    expect(splatSource).not.toMatch(/^\s*import\s+[\s\S]*?from\s+['"]three['"]/m);
    expect(splatSource).toMatch(/import\(\s*['"]gaussian-splat-renderer-for-lam['"]\s*\)/);

    const rendererSource = fs.readFileSync(path.resolve(__dirname, '../lib/twin/renderer.ts'), 'utf8');
    expect(rendererSource).not.toMatch(/from\s+['"]gaussian-splat-renderer-for-lam['"]/);
    expect(rendererSource).not.toMatch(/import\(\s*['"]gaussian-splat-renderer-for-lam['"]\s*\)/);
    expect(rendererSource).not.toMatch(/from\s+['"]three['"]/);

    let capturedGetExpressionData: (() => Record<string, number>) | undefined;
    const mockInstance: SplatRendererInstance = {
      viewer: {
        gaussianSplatCount: 42000,
        selfDrivenModeRunning: true,
        renderer: { setPixelRatio: jest.fn(), setSize: jest.fn() },
        camera: { aspect: 1, updateProjectionMatrix: jest.fn() },
        render: jest.fn(),
      },
      dispose: jest.fn(),
      render: jest.fn(),
    };
    const getInstance = jest.fn(async (_el, _url, options) => {
      capturedGetExpressionData = options?.getExpressionData;
      return mockInstance;
    });
    const loadModule = jest.fn<Promise<GaussianSplatRendererModule>, []>().mockResolvedValue({
      GaussianSplatRenderer: { getInstance },
    });

    const container = document.createElement('div');
    const splatRenderer = new SplatFaceRenderer(container, { loadModule });

    // Constructing the wrapper does NOT trigger the dynamic import
    expect(loadModule).not.toHaveBeenCalled();

    // irisUrl is optional (Task 13 ruling)
    await splatRenderer.load(
      { kind: 'splat', url: 'https://cdn.example.com/head.zip' },
      new AbortController().signal
    );

    expect(loadModule).toHaveBeenCalledTimes(1);
    expect(getInstance).toHaveBeenCalledTimes(1);
    expect(getInstance).toHaveBeenCalledWith(
      container,
      'https://cdn.example.com/head.zip',
      expect.objectContaining({
        backgroundColor: '0x0b0b0a',
        getExpressionData: expect.any(Function),
      })
    );

    const frame = makeFrame(0.9);
    splatRenderer.apply(frame);
    const expr = capturedGetExpressionData?.();
    expect(expr).toBeDefined();
    ARKIT_NAMES.forEach((name, idx) => {
      expect(expr?.[name]).toBeCloseTo(frame.blendshapes[idx], 5);
    });

    // Upstream LAM mutates the returned expression object in-place (jawOpen *= 1.2);
    // verify repeated reads return a fresh snapshot without compounding.
    if (expr) {
      expr.jawOpen = expr.jawOpen * 1.2;
      expr.mouthClose = expr.mouthClose * 0.2;
    }
    const exprAfterMutation = capturedGetExpressionData?.();
    const jawIdx = ARKIT_NAMES.indexOf('jawOpen');
    const closeIdx = ARKIT_NAMES.indexOf('mouthClose');
    expect(exprAfterMutation?.jawOpen).toBeCloseTo(frame.blendshapes[jawIdx], 5);
    expect(exprAfterMutation?.mouthClose).toBeCloseTo(frame.blendshapes[closeIdx], 5);

    // setMode maps TwinStage modes onto LAM chatState values
    const getChatState = getInstance.mock.calls[0][2]?.getChatState;
    splatRenderer.setMode('listening');
    expect(getChatState?.()).toBe('Listening');
    splatRenderer.setMode('thinking');
    expect(getChatState?.()).toBe('Thinking');
    splatRenderer.setMode('speaking');
    expect(getChatState?.()).toBe('Responding');
    splatRenderer.setMode('singing');
    expect(getChatState?.()).toBe('Responding');
    splatRenderer.setMode('idle');
    expect(getChatState?.()).toBe('Idle');

    // Does not spawn duplicate rAF loops when upstream is already self-driven
    splatRenderer.render();
    expect(mockInstance.render).not.toHaveBeenCalled();

    splatRenderer.resize(800, 600, 1.25);
    expect(mockInstance.viewer?.renderer?.setPixelRatio).toHaveBeenCalledWith(1.25);
    expect(mockInstance.viewer?.renderer?.setSize).toHaveBeenCalledWith(800, 600, false);
    expect(splatRenderer.stats().splats).toBe(42000);

    splatRenderer.dispose();
    splatRenderer.dispose(); // idempotent
    expect(mockInstance.dispose).toHaveBeenCalledTimes(1);
  });

  test('test_abort_signal_cancels_asset_fetch_and_disposes', async () => {
    // 1. MeshFaceRenderer forwards AbortSignal to fetch and throws AbortError without loading
    const meshContainer = document.createElement('div');
    const fakeWebGL = makeFakeWebGLRenderer();
    let seenMeshSignal: AbortSignal | undefined;
    const meshFetch = jest.fn((_url: RequestInfo | URL, init?: RequestInit) => {
      seenMeshSignal = init?.signal ?? undefined;
      return new Promise<Response>((_resolve, reject) => {
        init?.signal?.addEventListener('abort', () => reject(makeAbortError()), { once: true });
      });
    });

    const meshRenderer = new MeshFaceRenderer(meshContainer, {
      createRenderer: () => fakeWebGL as unknown as NonNullable<ReturnType<NonNullable<MeshFaceRendererOptions['createRenderer']>>>,
      enablePmrem: false,
      fetchFn: meshFetch as unknown as typeof fetch,
      parseGltf: jest.fn(),
    });

    const meshAbort = new AbortController();
    const meshLoadPromise = meshRenderer.load(
      { kind: 'glb', url: 'https://cdn.example.com/slow.glb' },
      meshAbort.signal
    );
    expect(seenMeshSignal).toBeDefined();
    expect(seenMeshSignal?.aborted).toBe(false);
    meshAbort.abort();
    expect(seenMeshSignal?.aborted).toBe(true);
    await expect(meshLoadPromise).rejects.toMatchObject({ name: 'AbortError' });
    meshRenderer.dispose();
    expect(fakeWebGL.dispose).toHaveBeenCalledTimes(1);

    // 2. SplatFaceRenderer cancels optional irisUrl fetch and disposes late getInstance resolution
    const splatContainer = document.createElement('div');
    const lateInstance: SplatRendererInstance = {
      dispose: jest.fn(),
      render: jest.fn(),
    };
    let resolveLate!: (val: SplatRendererInstance) => void;
    let markGetInstanceCalled!: () => void;
    const getInstanceCalled = new Promise<void>((resolve) => {
      markGetInstanceCalled = resolve;
    });
    const splatLoadModule = jest.fn<Promise<GaussianSplatRendererModule>, []>().mockResolvedValue({
      GaussianSplatRenderer: {
        getInstance: () => {
          markGetInstanceCalled();
          return new Promise<SplatRendererInstance>((resolve) => {
            resolveLate = resolve;
          });
        },
      },
    });
    const irisFetch = jest.fn((_url: RequestInfo | URL, init?: RequestInit) => {
      return new Promise<Response>((_resolve, reject) => {
        init?.signal?.addEventListener('abort', () => reject(makeAbortError()), { once: true });
      });
    });

    const splatRenderer = new SplatFaceRenderer(splatContainer, {
      loadModule: splatLoadModule,
      fetchFn: irisFetch as unknown as typeof fetch,
    });

    const splatAbort = new AbortController();
    const splatLoadPromise = splatRenderer.load(
      {
        kind: 'splat',
        url: 'https://cdn.example.com/head.zip',
        irisUrl: 'https://cdn.example.com/iris_occlusion.json',
      },
      splatAbort.signal
    );

    await getInstanceCalled;
    splatAbort.abort();
    await expect(splatLoadPromise).rejects.toMatchObject({ name: 'AbortError' });

    // Late resolution after abort MUST be disposed immediately
    resolveLate(lateInstance);
    await new Promise((r) => setTimeout(r, 0));
    expect(lateInstance.dispose).toHaveBeenCalledTimes(1);
    splatRenderer.dispose();
  });

  test('test_splat_renderer_serializes_swap_and_late_abort_on_shared_canvas', async () => {
    const events: string[] = [];

    let finishViewerDisposeA!: () => void;
    const instanceA: SplatRendererInstance = {
      viewer: {
        selfDrivenModeRunning: true,
        dispose: () =>
          new Promise<void>((resolve) => {
            events.push('viewerDisposeStart:A');
            finishViewerDisposeA = () => {
              events.push('viewerDisposeEnd:A');
              resolve();
            };
          }),
      },
      dispose: () => {
        events.push('dispose:A');
      },
    };
    const instanceB: SplatRendererInstance = {
      viewer: { selfDrivenModeRunning: true, dispose: jest.fn() },
      dispose: jest.fn(() => {
        events.push('dispose:B');
      }),
    };

    const getInstance = jest.fn(async (_el: HTMLElement, url: string) => {
      events.push(`getInstance:${url}`);
      return url.includes('a.zip') ? instanceA : instanceB;
    });

    const renderer = new SplatFaceRenderer(document.createElement('div'), {
      loadModule: async () => ({ GaussianSplatRenderer: { getInstance } }),
    });

    // Scenario A: swap A -> B must finish A.dispose() and A.viewer.dispose() BEFORE B's getInstance()
    await renderer.load({ kind: 'splat', url: 'https://cdn.example.com/a.zip' }, new AbortController().signal);
    const swapPromise = renderer.load(
      { kind: 'splat', url: 'https://cdn.example.com/b.zip' },
      new AbortController().signal
    );

    await new Promise((r) => setTimeout(r, 0));
    expect(events).toEqual(['getInstance:https://cdn.example.com/a.zip', 'dispose:A', 'viewerDisposeStart:A']);

    finishViewerDisposeA();
    await swapPromise;
    expect(events).toEqual([
      'getInstance:https://cdn.example.com/a.zip',
      'dispose:A',
      'viewerDisposeStart:A',
      'viewerDisposeEnd:A',
      'getInstance:https://cdn.example.com/b.zip',
    ]);

    renderer.dispose();
    await new Promise((r) => setTimeout(r, 0));

    // Scenario B: abort load #1, start load #2, resolve load #1 late -> load #2 waits for late #1 full disposal
    const abortEvents: string[] = [];
    let resolveLate1!: (inst: SplatRendererInstance) => void;
    let finishLateViewerDispose1!: () => void;
    const late1: SplatRendererInstance = {
      viewer: {
        selfDrivenModeRunning: true,
        dispose: () =>
          new Promise<void>((resolve) => {
            abortEvents.push('viewerDisposeStart:1');
            finishLateViewerDispose1 = () => {
              abortEvents.push('viewerDisposeEnd:1');
              resolve();
            };
          }),
      },
      dispose: () => {
        abortEvents.push('dispose:1');
      },
    };
    const inst2: SplatRendererInstance = {
      viewer: { selfDrivenModeRunning: true, dispose: jest.fn() },
      dispose: jest.fn(),
    };

    const renderer2 = new SplatFaceRenderer(document.createElement('div'), {
      loadModule: async () => ({
        GaussianSplatRenderer: {
          getInstance: (_el: HTMLElement, url: string) => {
            abortEvents.push(`getInstance:${url}`);
            if (url.includes('1.zip')) {
              return new Promise<SplatRendererInstance>((resolve) => {
                resolveLate1 = resolve;
              });
            }
            return Promise.resolve(inst2);
          },
        },
      }),
    });

    const ac1 = new AbortController();
    const load1 = renderer2.load({ kind: 'splat', url: 'https://cdn.example.com/1.zip' }, ac1.signal);
    await new Promise((r) => setTimeout(r, 0));
    expect(abortEvents).toEqual(['getInstance:https://cdn.example.com/1.zip']);

    ac1.abort();
    await expect(load1).rejects.toMatchObject({ name: 'AbortError' });

    const load2 = renderer2.load(
      { kind: 'splat', url: 'https://cdn.example.com/2.zip' },
      new AbortController().signal
    );
    await new Promise((r) => setTimeout(r, 0));
    // load2 MUST NOT call getInstance while load1 is still in flight
    expect(abortEvents).toEqual(['getInstance:https://cdn.example.com/1.zip']);

    resolveLate1(late1);
    await new Promise((r) => setTimeout(r, 0));
    // load2 MUST STILL wait until late1.viewer.dispose() finishes
    expect(abortEvents).toEqual([
      'getInstance:https://cdn.example.com/1.zip',
      'dispose:1',
      'viewerDisposeStart:1',
    ]);

    finishLateViewerDispose1();
    await load2;
    expect(abortEvents).toEqual([
      'getInstance:https://cdn.example.com/1.zip',
      'dispose:1',
      'viewerDisposeStart:1',
      'viewerDisposeEnd:1',
      'getInstance:https://cdn.example.com/2.zip',
    ]);

    renderer2.dispose();
  });

  test('test_mesh_renderer_disposes_env_render_target_and_pbr_textures', async () => {
    const fakeRenderTarget = {
      texture: { dispose: jest.fn() },
      dispose: jest.fn(),
    } as unknown as THREE.WebGLRenderTarget;
    const fromSceneSpy = jest
      .spyOn(THREE.PMREMGenerator.prototype, 'fromScene')
      .mockReturnValue(fakeRenderTarget);
    const pmremDisposeSpy = jest
      .spyOn(THREE.PMREMGenerator.prototype, 'dispose')
      .mockImplementation(() => undefined);

    // Instance passing `instanceof THREE.WebGLRenderer` without creating a real WebGL context
    const fakeThreeRenderer = Object.create(THREE.WebGLRenderer.prototype) as THREE.WebGLRenderer;
    const domElement = document.createElement('canvas');
    Object.defineProperty(fakeThreeRenderer, 'outputColorSpace', {
      value: '',
      writable: true,
      configurable: true,
    });
    Object.assign(fakeThreeRenderer, {
      domElement,
      toneMapping: 0,
      toneMappingExposure: 1,
      setSize: jest.fn(),
      setPixelRatio: jest.fn(),
      render: jest.fn(),
      compile: jest.fn(),
      dispose: jest.fn(),
      extensions: { get: jest.fn(() => null) },
      capabilities: { isWebGL2: true },
      getContext: jest.fn(() => null),
    });

    const sharedTex = { dispose: jest.fn() };
    const normalMap = { dispose: jest.fn() };
    const roughnessMap = { dispose: jest.fn() };
    const metalnessMap = { dispose: jest.fn() };
    const emissiveMap = { dispose: jest.fn() };
    const aoMap = { dispose: jest.fn() };

    const first = makeFakeGltfScene(ARKIT_NAMES);
    Object.assign(first.mesh.material, {
      map: sharedTex,
      normalMap,
      roughnessMap,
      metalnessMap,
      emissiveMap,
      aoMap,
      lightMap: sharedTex, // duplicate reference must only be disposed once
    });
    const second = makeFakeGltfScene(ARKIT_NAMES);

    try {
      const renderer = new MeshFaceRenderer(document.createElement('div'), {
        createRenderer: () => fakeThreeRenderer,
        enablePmrem: true,
        fetchFn: jest.fn().mockResolvedValue({
          ok: true,
          arrayBuffer: async () => new ArrayBuffer(8),
        }) as unknown as typeof fetch,
        parseGltf: jest
          .fn()
          .mockResolvedValueOnce({ scene: first.scene })
          .mockResolvedValueOnce({ scene: second.scene }),
      });

      await renderer.load({ kind: 'glb', url: 'https://cdn.example.com/a.glb' }, new AbortController().signal);
      await renderer.load({ kind: 'glb', url: 'https://cdn.example.com/b.glb' }, new AbortController().signal);

      expect(sharedTex.dispose).toHaveBeenCalledTimes(1);
      expect(normalMap.dispose).toHaveBeenCalledTimes(1);
      expect(roughnessMap.dispose).toHaveBeenCalledTimes(1);
      expect(metalnessMap.dispose).toHaveBeenCalledTimes(1);
      expect(emissiveMap.dispose).toHaveBeenCalledTimes(1);
      expect(aoMap.dispose).toHaveBeenCalledTimes(1);

      renderer.dispose();
      expect(fromSceneSpy).toHaveBeenCalledTimes(1);
      expect(fakeRenderTarget.dispose).toHaveBeenCalledTimes(1);
      expect(pmremDisposeSpy).toHaveBeenCalledTimes(1);
    } finally {
      fromSceneSpy.mockRestore();
      pmremDisposeSpy.mockRestore();
    }
  });

  test('test_mesh_renderer_overlapping_load_discards_stale_scene', async () => {
    const modelA = makeFakeGltfScene(['jawOpen']);
    const modelB = makeFakeGltfScene(['jawOpen']);
    let resolveParseA!: (val: { scene: typeof modelA.scene }) => void;

    const parseGltf = jest.fn((_buf: ArrayBuffer, url: string) => {
      if (url.includes('a.glb')) {
        return new Promise<{ scene: typeof modelA.scene }>((resolve) => {
          resolveParseA = resolve;
        });
      }
      return Promise.resolve({ scene: modelB.scene });
    });

    const renderer = new MeshFaceRenderer(document.createElement('div'), {
      createRenderer: () => makeFakeWebGLRenderer() as unknown as NonNullable<ReturnType<NonNullable<MeshFaceRendererOptions['createRenderer']>>>,
      enablePmrem: false,
      fetchFn: jest.fn().mockResolvedValue({
        ok: true,
        arrayBuffer: async () => new ArrayBuffer(8),
      }) as unknown as typeof fetch,
      parseGltf,
    });

    // External signal A is NOT aborted — overlapping load B must supersede and discard A
    let markParseAStarted!: () => void;
    const parseAStarted = new Promise<void>((resolve) => {
      markParseAStarted = resolve;
    });
    parseGltf.mockImplementation((_buf: ArrayBuffer, url: string) => {
      if (url.includes('a.glb')) {
        markParseAStarted();
        return new Promise<{ scene: typeof modelA.scene }>((resolve) => {
          resolveParseA = resolve;
        });
      }
      return Promise.resolve({ scene: modelB.scene });
    });

    const loadA = renderer.load({ kind: 'glb', url: 'https://cdn.example.com/a.glb' }, new AbortController().signal);
    const loadAResult = loadA.then(
      () => null,
      (err: unknown) => err
    );
    await parseAStarted;

    const loadB = renderer.load({ kind: 'glb', url: 'https://cdn.example.com/b.glb' }, new AbortController().signal);

    await loadB;
    resolveParseA({ scene: modelA.scene });
    expect(await loadAResult).toMatchObject({ name: 'AbortError' });

    expect(modelA.mesh.geometry.dispose).toHaveBeenCalledTimes(1);
    expect(modelA.mesh.material.dispose).toHaveBeenCalledTimes(1);
    expect(modelB.mesh.geometry.dispose).not.toHaveBeenCalled();

    const frame = makeFrame(0);
    frame.blendshapes[ARKIT_NAMES.indexOf('jawOpen')] = 0.6;
    renderer.apply(frame);
    expect(modelB.mesh.morphTargetInfluences[0]).toBeCloseTo(applyTalkingHeadCurve('jawOpen', 0.6), 5);
    expect(modelA.mesh.morphTargetInfluences[0]).toBe(0);

    renderer.dispose();
  });

  test('test_mesh_renderer_binds_split_cheekPuff_left_and_right_aliases', async () => {
    const { scene, mesh } = makeFakeGltfScene(['cheekPuff_L', 'cheekPuff_R']);

    const renderer = new MeshFaceRenderer(document.createElement('div'), {
      createRenderer: () => makeFakeWebGLRenderer() as unknown as NonNullable<ReturnType<NonNullable<MeshFaceRendererOptions['createRenderer']>>>,
      enablePmrem: false,
      fetchFn: jest.fn().mockResolvedValue({
        ok: true,
        arrayBuffer: async () => new ArrayBuffer(8),
      }) as unknown as typeof fetch,
      parseGltf: jest.fn().mockResolvedValue({ scene }),
    });

    await renderer.load({ kind: 'glb', url: 'https://cdn.example.com/split.glb' }, new AbortController().signal);

    const frame = makeFrame(0);
    frame.blendshapes[ARKIT_NAMES.indexOf('cheekPuff')] = 0.72;
    renderer.apply(frame);

    const expected = applyTalkingHeadCurve('cheekPuff', 0.72);
    expect(mesh.morphTargetInfluences[mesh.morphTargetDictionary.cheekPuff_L]).toBeCloseTo(expected, 5);
    expect(mesh.morphTargetInfluences[mesh.morphTargetDictionary.cheekPuff_R]).toBeCloseTo(expected, 5);

    renderer.dispose();
  });

  test('test_splat_renderer_forces_instant_reveal_and_waits_for_sorted_splats', async () => {
    const viewer = {
      gaussianSplatCount: 20018,
      sceneRevealMode: 0,
      splatRenderCount: 0,
      lastSplatSortCount: 0,
      renderer: { setPixelRatio: jest.fn(), setSize: jest.fn() },
      camera: {
        aspect: 1,
        fov: 45,
        position: { set: jest.fn() },
        lookAt: jest.fn(),
        updateProjectionMatrix: jest.fn(),
      },
      controls: { target: { set: jest.fn() }, update: jest.fn() },
      render: jest.fn(),
      dispose: jest.fn(),
    };
    const fakeInstance: SplatRendererInstance = {
      viewer,
      render: jest.fn(),
      dispose: jest.fn(),
    };
    const mockMod: GaussianSplatRendererModule = {
      GaussianSplatRenderer: {
        getInstance: jest.fn(async (_container, _url, opts) => {
          opts?.loadProgress?.(1);
          return fakeInstance;
        }),
      },
    };
    const renderer = new SplatFaceRenderer(document.createElement('div'), {
      loadModule: async () => mockMod,
    });

    await renderer.load({ kind: 'splat', url: 'https://cdn.example.com/head-v2.zip' }, new AbortController().signal);
    expect(viewer.sceneRevealMode).toBe(2);
    // Still holds poster visible while zero splats have been sorted.
    expect(renderer.isReady()).toBe(false);

    // Once upstream LAM finishes sorting splats, renderer becomes ready and stays latched.
    viewer.splatRenderCount = 18000;
    viewer.lastSplatSortCount = 1;
    expect(renderer.isReady()).toBe(true);

    viewer.splatRenderCount = 0;
    expect(renderer.isReady()).toBe(true);

    renderer.dispose();
  });
});
