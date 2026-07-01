/** @jest-environment jsdom */
import fs from 'fs';
import path from 'path';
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
    expect(seenMeshSignal).toBe(meshAbort.signal);
    meshAbort.abort();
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
});
