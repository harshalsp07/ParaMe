/**
 * Persistent Three.js GLB face renderer using `met4citizen/TalkingHead` (MIT)
 * morph-target naming/curve conventions for ARKit-52 compatibility across
 * Avaturn and Ready Player Me GLBs.
 *
 * Fixes F4: the WebGLRenderer, Scene, Camera, warm neutral studio lighting, and
 * procedural softbox PMREM environment are created once and reused across every
 * mood, call state, frame, and avatar swap until `dispose()` is called.
 */

import * as THREE from 'three';
import type { GLTFLoader as GLTFLoaderType } from 'three/examples/jsm/loaders/GLTFLoader.js';
import type { DRACOLoader as DRACOLoaderType } from 'three/examples/jsm/loaders/DRACOLoader.js';
import { ARKIT_COUNT, ARKIT_NAMES, type ArkitName } from './wasm-loader';
import {
  clampRange,
  clampUnit,
  createAbortError,
  createFrameStatsTracker,
  type AvatarAsset,
  type FaceFrame,
  type FaceRenderer,
  type FaceRendererStats,
} from './renderer';

/** Warm neutral studio colors (zero blue/indigo/violet/purple/cyan, zero legacy gold). */
const STUDIO_COLORS = {
  hemiSky: 0xfff8ee,
  hemiGround: 0x2a241e,
  key: 0xfff3e0,
  fill: 0xf5e6c8,
  rim: 0xeed7a1,
  softboxTop: 0xfffaf0,
  softboxSide: 0xf3eadc,
  softboxBounce: 0x2b2620,
} as const;

const DRACO_DECODER_PATH = 'https://www.gstatic.com/draco/versioned/decoders/1.5.6/';
const MAX_EYE_YAW_RAD = 0.45;
const MAX_EYE_PITCH_RAD = 0.35;
const NECK_QUAT_SHARE = 0.25;
const MAX_ORBIT_YAW_RAD = 0.85;
const MAX_ORBIT_PITCH_RAD = 0.4;
const ORBIT_SENSITIVITY = 0.0065;

export type FramingMode = 'portrait' | 'bust';

export interface AvatarFramingResult {
  position: THREE.Vector3;
  target: THREE.Vector3;
  near: number;
  far: number;
}

/**
 * Computes deterministic portrait/bust camera framing from an avatar's world `Box3`.
 * Handles both head/bust GLBs (`height <= 0.55 m`, e.g., `default-avatar.glb` around `y = 1.65`)
 * and full-body origin-centered GLBs (e.g., Avaturn / Ready Player Me ~1.7 m tall).
 */
export function computeAvatarFraming(
  bounds: THREE.Box3,
  mode: FramingMode,
  fovDeg: number,
  aspect: number
): AvatarFramingResult {
  const size = new THREE.Vector3();
  const center = new THREE.Vector3();
  bounds.getSize(size);
  bounds.getCenter(center);

  const safeHeight = Math.max(size.y, 0.25);
  const safeWidth = Math.max(size.x, 0.18);
  const safeAspect = Number.isFinite(aspect) && aspect > 0.1 ? aspect : 0.77;
  const tanHalfFov = Math.tan(THREE.MathUtils.degToRad(Math.max(10, Math.min(fovDeg, 90)) * 0.5));

  let targetY: number;
  let frameHeight: number;
  if (safeHeight <= 0.55) {
    // Bust/head-only mesh
    if (mode === 'portrait') {
      targetY = bounds.max.y - safeHeight * 0.38;
      frameHeight = safeHeight * 0.82;
    } else {
      targetY = center.y + safeHeight * 0.04;
      frameHeight = safeHeight * 1.18;
    }
  } else {
    // Full-body or torso+head rig
    if (mode === 'portrait') {
      targetY = bounds.max.y - safeHeight * 0.11;
      frameHeight = safeHeight * 0.24;
    } else {
      targetY = bounds.max.y - safeHeight * 0.17;
      frameHeight = safeHeight * 0.38;
    }
  }

  const distV = (frameHeight * 0.5) / tanHalfFov;
  const effectiveWidth = safeHeight <= 0.55 ? safeWidth * 1.15 : safeWidth * 0.65;
  const distH = (effectiveWidth * 0.5) / (tanHalfFov * safeAspect);
  const dist = Math.max(0.35, distV, distH);

  return {
    position: new THREE.Vector3(center.x, targetY, center.z + dist),
    target: new THREE.Vector3(center.x, targetY, center.z),
    near: Math.max(0.02, Math.min(0.1, dist * 0.05)),
    far: Math.max(20, dist * 12),
  };
}

/**
 * TalkingHead (MIT) ARKit-52 alias map for Ready Player Me, Avaturn, Mixamo,
 * and VRoid/VRM-exported GLB morph targets.
 */
export const TALKING_HEAD_ARKIT_ALIASES: Readonly<Partial<Record<ArkitName, readonly string[]>>> = {
  cheekPuff: ['mouthCheekPuff', 'cheekPuff_L', 'cheekPuff_R'],
  eyeBlinkLeft: ['eyeBlink_L', 'blinkLeft', 'eyesClosed'],
  eyeBlinkRight: ['eyeBlink_R', 'blinkRight', 'eyesClosed'],
  eyeSquintLeft: ['eyeSquint_L'],
  eyeSquintRight: ['eyeSquint_R'],
  eyeWideLeft: ['eyeWide_L'],
  eyeWideRight: ['eyeWide_R'],
  jawOpen: ['mouthOpen'],
  mouthClose: ['lipsClosed'],
  mouthFrownLeft: ['mouthFrown_L'],
  mouthFrownRight: ['mouthFrown_R'],
  mouthFunnel: ['viseme_O'],
  mouthPucker: ['viseme_U'],
  mouthSmileLeft: ['mouthSmile_L', 'mouthSmile'],
  mouthSmileRight: ['mouthSmile_R', 'mouthSmile'],
  mouthStretchLeft: ['mouthStretch_L'],
  mouthStretchRight: ['mouthStretch_R'],
  browDownLeft: ['browDown_L'],
  browDownRight: ['browDown_R'],
  browOuterUpLeft: ['browOuterUp_L'],
  browOuterUpRight: ['browOuterUp_R'],
  noseSneerLeft: ['noseSneer_L'],
  noseSneerRight: ['noseSneer_R'],
};

/**
 * Soft-limit curve parameters adapted from `met4citizen/TalkingHead` (MIT) to keep
 * extreme blendshape combinations natural without clipping eyelids or teeth.
 */
interface MorphCurve {
  scale: number;
  limit: number;
}

const DEFAULT_MORPH_CURVE: MorphCurve = { scale: 1.0, limit: 1.0 };

const TALKING_HEAD_MORPH_CURVES: Readonly<Partial<Record<ArkitName, MorphCurve>>> = {
  jawOpen: { scale: 1.0, limit: 0.92 },
  mouthFunnel: { scale: 0.95, limit: 0.9 },
  mouthPucker: { scale: 0.95, limit: 0.9 },
  mouthSmileLeft: { scale: 0.95, limit: 0.9 },
  mouthSmileRight: { scale: 0.95, limit: 0.9 },
  eyeLookDownLeft: { scale: 1.0, limit: 0.85 },
  eyeLookDownRight: { scale: 1.0, limit: 0.85 },
  eyeLookUpLeft: { scale: 1.0, limit: 0.85 },
  eyeLookUpRight: { scale: 1.0, limit: 0.85 },
  eyeLookInLeft: { scale: 1.0, limit: 0.85 },
  eyeLookInRight: { scale: 1.0, limit: 0.85 },
  eyeLookOutLeft: { scale: 1.0, limit: 0.85 },
  eyeLookOutRight: { scale: 1.0, limit: 0.85 },
  tongueOut: { scale: 0.85, limit: 0.8 },
};

export function applyTalkingHeadCurve(name: ArkitName, rawWeight: number): number {
  const curve = TALKING_HEAD_MORPH_CURVES[name] ?? DEFAULT_MORPH_CURVE;
  const clamped = clampUnit(rawWeight);
  const scaled = clamped * curve.scale;
  return scaled > curve.limit ? curve.limit : scaled;
}

interface MorphMeshLike {
  isMesh?: boolean;
  morphTargetDictionary?: Record<string, number>;
  morphTargetInfluences?: number[];
}

interface QuatLike {
  x: number;
  y: number;
  z: number;
  w: number;
  clone(): QuatLike;
  copy(other: QuatLike): QuatLike;
  multiply(other: QuatLike): QuatLike;
  setFromEuler(euler: { x: number; y: number; z: number }): QuatLike;
  slerp(target: QuatLike, t: number): QuatLike;
  normalize(): QuatLike;
}

interface BoneLike {
  isBone?: boolean;
  name: string;
  quaternion: QuatLike;
}

interface BoundMorphSlot {
  influences: number[];
  morphIndex: number;
  arkitIndex: number;
  arkitName: ArkitName;
  /** Non-negative when this slot averages two ARKit channels (e.g. `eyesClosed`, `mouthSmile`). */
  pairedArkitIndex: number;
  pairedArkitName: ArkitName | null;
}

interface BoundRig {
  head: { bone: BoneLike; rest: QuatLike } | null;
  neck: { bone: BoneLike; rest: QuatLike } | null;
  eyeL: { bone: BoneLike; rest: QuatLike } | null;
  eyeR: { bone: BoneLike; rest: QuatLike } | null;
}

export interface WebGLRendererLike {
  domElement: HTMLCanvasElement;
  outputColorSpace: string;
  toneMapping: number;
  toneMappingExposure: number;
  setSize(width: number, height: number, updateStyle?: boolean): void;
  setPixelRatio(value: number): void;
  render(scene: THREE.Scene, camera: THREE.Camera): void;
  dispose(): void;
}

export interface ParsedGltfLike {
  scene: THREE.Object3D | {
    position?: { set(x: number, y: number, z: number): void };
    parent?: unknown;
    traverse(callback: (node: unknown) => void): void;
  };
}

export interface MeshFaceRendererOptions {
  createRenderer?: () => WebGLRendererLike;
  fetchFn?: typeof fetch;
  parseGltf?: (buffer: ArrayBuffer, url: string) => Promise<ParsedGltfLike>;
  nowMs?: () => number;
  enablePmrem?: boolean;
  dracoDecoderPath?: string;
  framing?: FramingMode;
  enableOrbit?: boolean;
  onContextLost?: () => void;
  onContextRestored?: () => void;
}

const ARKIT_INDEX_BY_NAME: Readonly<Record<string, number>> = Object.fromEntries(
  ARKIT_NAMES.map((name, idx) => [name, idx])
);

const EYE_LEFT_BONE_RE = /^(lefteye|eye_l|eyel|eyeleft|mixamoriglefteye|def-eye\.l)$/i;
const EYE_RIGHT_BONE_RE = /^(righteye|eye_r|eyer|eyeright|mixamorigrighteye|def-eye\.r)$/i;
const HEAD_BONE_RE = /^(head|mixamorighead|def-head|bip01_head|j_bip_c_head)$/i;
const NECK_BONE_RE = /^(neck|mixamorigneck|def-neck|bip01_neck|j_bip_c_neck)$/i;

function defaultCreateRenderer(): WebGLRendererLike {
  return new THREE.WebGLRenderer({
    antialias: true,
    alpha: true,
    powerPreference: 'high-performance',
  });
}

function buildSoftboxEnvironment(renderer: THREE.WebGLRenderer): {
  renderTarget: THREE.WebGLRenderTarget;
  pmrem: THREE.PMREMGenerator;
} {
  const pmrem = new THREE.PMREMGenerator(renderer);
  const envScene = new THREE.Scene();

  const shell = new THREE.Mesh(
    new THREE.BoxGeometry(10, 10, 10),
    new THREE.MeshBasicMaterial({ color: STUDIO_COLORS.softboxBounce, side: THREE.BackSide })
  );
  envScene.add(shell);

  const overheadPanel = new THREE.Mesh(
    new THREE.PlaneGeometry(6, 4),
    new THREE.MeshBasicMaterial({ color: STUDIO_COLORS.softboxTop })
  );
  overheadPanel.position.set(0, 4.8, 1);
  overheadPanel.rotation.x = Math.PI / 2;
  envScene.add(overheadPanel);

  const keyPanel = new THREE.Mesh(
    new THREE.PlaneGeometry(4, 4),
    new THREE.MeshBasicMaterial({ color: STUDIO_COLORS.softboxSide })
  );
  keyPanel.position.set(4.5, 1.5, 2.5);
  keyPanel.lookAt(0, 0, 0);
  envScene.add(keyPanel);

  const target = pmrem.fromScene(envScene, 0.04);

  envScene.traverse((obj) => {
    const mesh = obj as THREE.Mesh;
    if (mesh.isMesh) {
      mesh.geometry.dispose();
      if (Array.isArray(mesh.material)) {
        mesh.material.forEach((m) => m.dispose());
      } else {
        mesh.material.dispose();
      }
    }
  });

  return { renderTarget: target, pmrem };
}

const PBR_TEXTURE_FIELDS = [
  'map',
  'normalMap',
  'roughnessMap',
  'metalnessMap',
  'emissiveMap',
  'aoMap',
  'bumpMap',
  'alphaMap',
  'displacementMap',
  'lightMap',
  'specularMap',
  'envMap',
] as const;

type DisposableMaterialLike = { dispose?: () => void } & Partial<
  Record<(typeof PBR_TEXTURE_FIELDS)[number], { dispose?: () => void } | null>
>;

function disposeObjectTree(root: unknown): void {
  if (!root || typeof (root as { traverse?: unknown }).traverse !== 'function') {
    return;
  }
  const seenGeoms = new Set<{ dispose(): void }>();
  const seenMaterials = new Set<{ dispose(): void }>();
  const seenTextures = new Set<{ dispose(): void }>();

  (root as { traverse(cb: (node: unknown) => void): void }).traverse((node) => {
    const candidate = node as {
      geometry?: { dispose?: () => void };
      material?: DisposableMaterialLike | DisposableMaterialLike[];
    };
    if (candidate.geometry && typeof candidate.geometry.dispose === 'function') {
      seenGeoms.add(candidate.geometry as { dispose(): void });
    }
    if (candidate.material) {
      const list = Array.isArray(candidate.material) ? candidate.material : [candidate.material];
      for (const mat of list) {
        if (!mat) {
          continue;
        }
        if (typeof mat.dispose === 'function') {
          seenMaterials.add(mat as { dispose(): void });
        }
        for (const field of PBR_TEXTURE_FIELDS) {
          const tex = mat[field];
          if (tex && typeof tex.dispose === 'function') {
            seenTextures.add(tex as { dispose(): void });
          }
        }
      }
    }
  });

  seenTextures.forEach((t) => t.dispose());
  seenMaterials.forEach((m) => m.dispose());
  seenGeoms.forEach((g) => g.dispose());
}

function findDictionaryIndexCaseInsensitive(
  dict: Record<string, number>,
  candidate: string
): number | undefined {
  if (candidate in dict) {
    return dict[candidate];
  }
  const lower = candidate.toLowerCase();
  for (const key in dict) {
    if (Object.prototype.hasOwnProperty.call(dict, key) && key.toLowerCase() === lower) {
      return dict[key];
    }
  }
  return undefined;
}

function bindMorphTargets(root: ParsedGltfLike['scene']): BoundMorphSlot[] {
  const slots: BoundMorphSlot[] = [];
  const usedPerMesh = new WeakMap<MorphMeshLike, Set<number>>();

  root.traverse((node) => {
    const mesh = node as MorphMeshLike;
    if (!mesh || !mesh.isMesh || !mesh.morphTargetDictionary || !mesh.morphTargetInfluences) {
      return;
    }
    const dict = mesh.morphTargetDictionary;
    const influences = mesh.morphTargetInfluences;
    let used = usedPerMesh.get(mesh);
    if (!used) {
      used = new Set<number>();
      usedPerMesh.set(mesh, used);
    }

    const bindSlot = (
      morphIndex: number,
      arkitName: ArkitName,
      pairedName: ArkitName | null = null
    ) => {
      if (used!.has(morphIndex)) {
        return;
      }
      used!.add(morphIndex);
      slots.push({
        influences,
        morphIndex,
        arkitIndex: ARKIT_INDEX_BY_NAME[arkitName],
        arkitName,
        pairedArkitIndex: pairedName ? ARKIT_INDEX_BY_NAME[pairedName] : -1,
        pairedArkitName: pairedName,
      });
    };

    for (const arkitName of ARKIT_NAMES) {
      const exactIdx = findDictionaryIndexCaseInsensitive(dict, arkitName);
      if (exactIdx !== undefined) {
        bindSlot(exactIdx, arkitName);
        continue;
      }
      const aliases = TALKING_HEAD_ARKIT_ALIASES[arkitName];
      if (!aliases) {
        continue;
      }
      for (const alias of aliases) {
        const aliasIdx = findDictionaryIndexCaseInsensitive(dict, alias);
        if (aliasIdx === undefined) {
          continue;
        }
        if (alias === 'eyesClosed') {
          bindSlot(aliasIdx, 'eyeBlinkLeft', 'eyeBlinkRight');
        } else if (alias === 'mouthSmile') {
          bindSlot(aliasIdx, 'mouthSmileLeft', 'mouthSmileRight');
        } else {
          bindSlot(aliasIdx, arkitName);
        }
        const isSplitLateralAlias =
          !arkitName.endsWith('Left') &&
          !arkitName.endsWith('Right') &&
          (alias.endsWith('_L') || alias.endsWith('_R'));
        if (!isSplitLateralAlias) {
          break;
        }
      }
    }
  });

  return slots;
}

function bindRigBones(root: ParsedGltfLike['scene']): BoundRig {
  const rig: BoundRig = { head: null, neck: null, eyeL: null, eyeR: null };
  root.traverse((node) => {
    const bone = node as BoneLike;
    if (!bone || !bone.isBone || !bone.quaternion || typeof bone.name !== 'string') {
      return;
    }
    if (!rig.head && HEAD_BONE_RE.test(bone.name)) {
      rig.head = { bone, rest: bone.quaternion.clone() };
    } else if (!rig.neck && NECK_BONE_RE.test(bone.name)) {
      rig.neck = { bone, rest: bone.quaternion.clone() };
    } else if (!rig.eyeL && EYE_LEFT_BONE_RE.test(bone.name)) {
      rig.eyeL = { bone, rest: bone.quaternion.clone() };
    } else if (!rig.eyeR && EYE_RIGHT_BONE_RE.test(bone.name)) {
      rig.eyeR = { bone, rest: bone.quaternion.clone() };
    }
  });
  return rig;
}

export class MeshFaceRenderer implements FaceRenderer {
  private readonly container: HTMLElement;
  private readonly renderer: WebGLRendererLike;
  private readonly scene: THREE.Scene;
  private readonly camera: THREE.PerspectiveCamera;
  private readonly fetchFn?: typeof fetch;
  private readonly nowMs: () => number;
  private readonly parseGltfFn?: (buffer: ArrayBuffer, url: string) => Promise<ParsedGltfLike>;
  private readonly dracoDecoderPath: string;
  private readonly statsTracker = createFrameStatsTracker();

  private pmremGenerator: THREE.PMREMGenerator | null = null;
  private envRenderTarget: THREE.WebGLRenderTarget | null = null;
  private dracoLoader: DRACOLoaderType | null = null;
  private gltfLoader: GLTFLoaderType | null = null;

  private activeModel: ParsedGltfLike['scene'] | null = null;
  private morphSlots: BoundMorphSlot[] = [];
  private rig: BoundRig = { head: null, neck: null, eyeL: null, eyeR: null };
  private activeLoadController: AbortController | null = null;
  private loadGeneration = 0;

  private readonly tmpHeadDelta = new THREE.Quaternion();
  private readonly tmpIdentity = new THREE.Quaternion(0, 0, 0, 1);
  private readonly tmpNeckDelta = new THREE.Quaternion();
  private readonly tmpEyeDelta = new THREE.Quaternion();
  private readonly tmpEuler = new THREE.Euler(0, 0, 0, 'YXZ');
  private readonly tmpOrbitOffset = new THREE.Vector3();
  private readonly tmpOrbitEuler = new THREE.Euler(0, 0, 0, 'YXZ');

  private framing: FramingMode;
  private orbitEnabled: boolean;
  private orbitYaw = 0;
  private orbitPitch = 0;
  private baseTarget = new THREE.Vector3(0, 1.62, 0);
  private baseDistance = 0.68;
  private modelBounds: THREE.Box3 | null = null;
  private draggingPointerId: number | null = null;
  private lastPointerX = 0;
  private lastPointerY = 0;
  private contextLost = false;
  private readonly onContextLostCb?: () => void;
  private readonly onContextRestoredCb?: () => void;

  private disposed = false;

  constructor(container: HTMLElement, options: MeshFaceRendererOptions = {}) {
    this.container = container;
    this.fetchFn = options.fetchFn;
    this.nowMs = options.nowMs ?? (() => (typeof performance !== 'undefined' ? performance.now() : Date.now()));
    this.parseGltfFn = options.parseGltf;
    this.dracoDecoderPath = options.dracoDecoderPath ?? DRACO_DECODER_PATH;
    this.framing = options.framing ?? 'portrait';
    this.orbitEnabled = options.enableOrbit === true;
    this.onContextLostCb = options.onContextLost;
    this.onContextRestoredCb = options.onContextRestored;

    const width = container.clientWidth || 400;
    const height = container.clientHeight || 520;

    this.scene = new THREE.Scene();
    this.camera = new THREE.PerspectiveCamera(35, width / height, 0.05, 20);
    this.camera.position.set(0, this.baseTarget.y, this.baseDistance);
    this.camera.lookAt(this.baseTarget);

    this.renderer = (options.createRenderer ?? defaultCreateRenderer)();
    this.renderer.outputColorSpace = THREE.SRGBColorSpace;
    this.renderer.toneMapping = THREE.ACESFilmicToneMapping;
    this.renderer.toneMappingExposure = 1.08;
    const initialDpr = typeof window !== 'undefined' ? Math.min(window.devicePixelRatio || 1, 2) : 1;
    this.renderer.setPixelRatio(initialDpr);
    this.renderer.setSize(width, height, false);

    // Mount once without clearing unrelated host nodes
    const canvas = this.renderer.domElement;
    canvas.style.width = '100%';
    canvas.style.height = '100%';
    canvas.style.display = 'block';
    canvas.style.touchAction = this.orbitEnabled ? 'pan-y' : 'auto';
    if (this.orbitEnabled) {
      canvas.style.cursor = 'grab';
    }
    canvas.addEventListener('webglcontextlost', this.handleContextLost);
    canvas.addEventListener('webglcontextrestored', this.handleContextRestored);
    canvas.addEventListener('pointerdown', this.handlePointerDown);
    canvas.addEventListener('pointermove', this.handlePointerMove);
    canvas.addEventListener('pointerup', this.handlePointerUp);
    canvas.addEventListener('pointercancel', this.handlePointerUp);
    canvas.addEventListener('dblclick', this.handleDoubleClick);
    container.appendChild(canvas);

    // Warm neutral studio lighting (zero blue/indigo/violet/purple/cyan)
    const hemiLight = new THREE.HemisphereLight(STUDIO_COLORS.hemiSky, STUDIO_COLORS.hemiGround, 1.15);
    this.scene.add(hemiLight);

    const keyLight = new THREE.DirectionalLight(STUDIO_COLORS.key, 2.2);
    keyLight.position.set(1.6, 2.4, 2.2);
    this.scene.add(keyLight);

    const fillLight = new THREE.DirectionalLight(STUDIO_COLORS.fill, 0.95);
    fillLight.position.set(-1.6, 1.1, 1.2);
    this.scene.add(fillLight);

    const rimLight = new THREE.DirectionalLight(STUDIO_COLORS.rim, 1.5);
    rimLight.position.set(0, 2.0, -2.2);
    this.scene.add(rimLight);

    if (options.enablePmrem !== false && this.renderer instanceof THREE.WebGLRenderer) {
      const env = buildSoftboxEnvironment(this.renderer);
      this.pmremGenerator = env.pmrem;
      this.envRenderTarget = env.renderTarget;
      this.scene.environment = env.renderTarget.texture;
    }
  }

  async load(asset: AvatarAsset, signal: AbortSignal): Promise<void> {
    if (this.disposed) {
      throw createAbortError('MeshFaceRenderer is disposed.');
    }
    if (signal.aborted) {
      throw createAbortError();
    }

    this.activeLoadController?.abort();
    const generation = ++this.loadGeneration;
    const internalAbort = new AbortController();
    this.activeLoadController = internalAbort;
    const forwardAbort = () => internalAbort.abort();
    signal.addEventListener('abort', forwardAbort, { once: true });

    const isStale = () =>
      internalAbort.signal.aborted || this.disposed || generation !== this.loadGeneration;

    try {
      const fetchImpl = this.fetchFn ?? globalThis.fetch.bind(globalThis);
      const response = await fetchImpl(asset.url, { signal: internalAbort.signal });
      if (isStale()) {
        throw createAbortError();
      }
      if (!response.ok) {
        throw new Error(`Failed to fetch GLB avatar (${response.status}): ${asset.url}`);
      }

      const buffer = await response.arrayBuffer();
      if (isStale()) {
        throw createAbortError();
      }

      const gltf = await this.parseBuffer(buffer, asset.url);
      if (isStale()) {
        disposeObjectTree(gltf.scene);
        throw createAbortError();
      }

      this.swapActiveModel(gltf.scene);
    } finally {
      signal.removeEventListener('abort', forwardAbort);
      if (this.activeLoadController === internalAbort) {
        this.activeLoadController = null;
      }
    }
  }

  private async parseBuffer(buffer: ArrayBuffer, url: string): Promise<ParsedGltfLike> {
    if (this.parseGltfFn) {
      return this.parseGltfFn(buffer, url);
    }
    if (!this.gltfLoader) {
      const [{ GLTFLoader }, { DRACOLoader }] = await Promise.all([
        import('three/examples/jsm/loaders/GLTFLoader.js'),
        import('three/examples/jsm/loaders/DRACOLoader.js'),
      ]);
      this.dracoLoader = new DRACOLoader();
      this.dracoLoader.setDecoderPath(this.dracoDecoderPath);
      this.gltfLoader = new GLTFLoader();
      this.gltfLoader.setDRACOLoader(this.dracoLoader);
    }
    return new Promise<ParsedGltfLike>((resolve, reject) => {
      this.gltfLoader!.parse(
        buffer,
        '',
        (gltf) => resolve(gltf),
        (err) => reject(err instanceof Error ? err : new Error(String(err)))
      );
    });
  }

  private readonly handleContextLost = (event: Event): void => {
    event.preventDefault();
    this.contextLost = true;
    this.onContextLostCb?.();
  };

  private readonly handleContextRestored = (): void => {
    this.contextLost = false;
    this.onContextRestoredCb?.();
  };

  private readonly handlePointerDown = (event: PointerEvent): void => {
    if (!this.orbitEnabled || event.button !== 0) {
      return;
    }
    this.draggingPointerId = event.pointerId;
    this.lastPointerX = event.clientX;
    this.lastPointerY = event.clientY;
    this.renderer.domElement.style.cursor = 'grabbing';
    try {
      this.renderer.domElement.setPointerCapture(event.pointerId);
    } catch {
      // Ignore synthetic events without active pointer capture support.
    }
  };

  private readonly handlePointerMove = (event: PointerEvent): void => {
    if (!this.orbitEnabled || this.draggingPointerId !== event.pointerId) {
      return;
    }
    const dx = event.clientX - this.lastPointerX;
    const dy = event.clientY - this.lastPointerY;
    this.lastPointerX = event.clientX;
    this.lastPointerY = event.clientY;
    this.orbitYaw = clampRange(
      this.orbitYaw - dx * ORBIT_SENSITIVITY,
      -MAX_ORBIT_YAW_RAD,
      MAX_ORBIT_YAW_RAD
    );
    this.orbitPitch = clampRange(
      this.orbitPitch - dy * ORBIT_SENSITIVITY,
      -MAX_ORBIT_PITCH_RAD,
      MAX_ORBIT_PITCH_RAD
    );
    this.applyCameraTransform();
  };

  private readonly handlePointerUp = (event: PointerEvent): void => {
    if (this.draggingPointerId !== event.pointerId) {
      return;
    }
    this.draggingPointerId = null;
    if (this.orbitEnabled) {
      this.renderer.domElement.style.cursor = 'grab';
    }
    try {
      this.renderer.domElement.releasePointerCapture(event.pointerId);
    } catch {
      // Ignore if capture was already released.
    }
  };

  private readonly handleDoubleClick = (): void => {
    if (this.orbitEnabled) {
      this.resetView();
    }
  };

  private updateFramingFromBounds(): void {
    if (!this.modelBounds || this.modelBounds.isEmpty()) {
      return;
    }
    const framed = computeAvatarFraming(
      this.modelBounds,
      this.framing,
      this.camera.fov,
      this.camera.aspect
    );
    this.baseTarget.copy(framed.target);
    this.baseDistance = framed.position.distanceTo(framed.target);
    this.camera.near = framed.near;
    this.camera.far = framed.far;
    this.camera.updateProjectionMatrix();
    this.applyCameraTransform();
  }

  private applyCameraTransform(): void {
    this.tmpOrbitEuler.set(this.orbitPitch, this.orbitYaw, 0, 'YXZ');
    this.tmpOrbitOffset.set(0, 0, this.baseDistance).applyEuler(this.tmpOrbitEuler);
    this.camera.position.copy(this.baseTarget).add(this.tmpOrbitOffset);
    this.camera.lookAt(this.baseTarget);
  }

  setFraming(mode: FramingMode): void {
    if (this.disposed || this.framing === mode) {
      return;
    }
    this.framing = mode;
    this.updateFramingFromBounds();
  }

  setOrbitEnabled(enabled: boolean): void {
    if (this.disposed) {
      return;
    }
    this.orbitEnabled = enabled;
    const canvas = this.renderer.domElement;
    canvas.style.touchAction = enabled ? 'pan-y' : 'auto';
    canvas.style.cursor = enabled ? 'grab' : 'default';
    if (!enabled) {
      this.draggingPointerId = null;
    }
  }

  resetView(): void {
    if (this.disposed) {
      return;
    }
    this.orbitYaw = 0;
    this.orbitPitch = 0;
    this.applyCameraTransform();
  }

  private swapActiveModel(nextScene: ParsedGltfLike['scene']): void {
    if (this.activeModel) {
      this.scene.remove(this.activeModel as THREE.Object3D);
      disposeObjectTree(this.activeModel);
      this.activeModel = null;
      this.morphSlots = [];
      this.rig = { head: null, neck: null, eyeL: null, eyeR: null };
      this.modelBounds = null;
    }

    nextScene.position?.set(0, 0, 0);
    if (nextScene instanceof THREE.Object3D) {
      this.scene.add(nextScene);
      nextScene.updateMatrixWorld?.(true);
      const box = new THREE.Box3().setFromObject(nextScene);
      if (!box.isEmpty()) {
        this.modelBounds = box;
        this.updateFramingFromBounds();
      }
    }
    this.activeModel = nextScene;
    this.morphSlots = bindMorphTargets(nextScene);
    this.rig = bindRigBones(nextScene);
  }

  apply(frame: FaceFrame): void {
    if (this.disposed) {
      return;
    }

    const weights = frame.blendshapes;
    if (weights.length >= ARKIT_COUNT) {
      for (let i = 0; i < this.morphSlots.length; i += 1) {
        const slot = this.morphSlots[i];
        let value = applyTalkingHeadCurve(slot.arkitName, weights[slot.arkitIndex]);
        if (slot.pairedArkitIndex >= 0 && slot.pairedArkitName) {
          const pairedValue = applyTalkingHeadCurve(
            slot.pairedArkitName,
            weights[slot.pairedArkitIndex]
          );
          value = (value + pairedValue) * 0.5;
        }
        slot.influences[slot.morphIndex] = value;
      }
    }

    if (frame.head.length >= 4) {
      const hx = frame.head[0];
      const hy = frame.head[1];
      const hz = frame.head[2];
      const hw = frame.head[3];
      const len = Math.hypot(hx, hy, hz, hw);
      if (len > 1e-5) {
        this.tmpHeadDelta.set(hx / len, hy / len, hz / len, hw / len);
      } else {
        this.tmpHeadDelta.set(0, 0, 0, 1);
      }

      if (this.rig.neck && this.rig.head) {
        this.tmpNeckDelta.copy(this.tmpIdentity).slerp(this.tmpHeadDelta, NECK_QUAT_SHARE);
        this.rig.neck.bone.quaternion
          .copy(this.rig.neck.rest)
          .multiply(this.tmpNeckDelta as unknown as QuatLike)
          .normalize();
        const headShare = this.tmpIdentity.clone().slerp(this.tmpHeadDelta, 1 - NECK_QUAT_SHARE);
        this.rig.head.bone.quaternion
          .copy(this.rig.head.rest)
          .multiply(headShare as unknown as QuatLike)
          .normalize();
      } else if (this.rig.head) {
        this.rig.head.bone.quaternion
          .copy(this.rig.head.rest)
          .multiply(this.tmpHeadDelta as unknown as QuatLike)
          .normalize();
      }
    }

    if (this.rig.eyeL && frame.eyeL.length >= 2) {
      this.tmpEuler.set(
        clampRange(frame.eyeL[1], -MAX_EYE_PITCH_RAD, MAX_EYE_PITCH_RAD),
        clampRange(frame.eyeL[0], -MAX_EYE_YAW_RAD, MAX_EYE_YAW_RAD),
        0,
        'YXZ'
      );
      this.tmpEyeDelta.setFromEuler(this.tmpEuler);
      this.rig.eyeL.bone.quaternion
        .copy(this.rig.eyeL.rest)
        .multiply(this.tmpEyeDelta as unknown as QuatLike)
        .normalize();
    }

    if (this.rig.eyeR && frame.eyeR.length >= 2) {
      this.tmpEuler.set(
        clampRange(frame.eyeR[1], -MAX_EYE_PITCH_RAD, MAX_EYE_PITCH_RAD),
        clampRange(frame.eyeR[0], -MAX_EYE_YAW_RAD, MAX_EYE_YAW_RAD),
        0,
        'YXZ'
      );
      this.tmpEyeDelta.setFromEuler(this.tmpEuler);
      this.rig.eyeR.bone.quaternion
        .copy(this.rig.eyeR.rest)
        .multiply(this.tmpEyeDelta as unknown as QuatLike)
        .normalize();
    }
  }

  resize(w: number, h: number, dpr: number): void {
    if (this.disposed || w <= 0 || h <= 0) {
      return;
    }
    this.camera.aspect = w / h;
    this.camera.updateProjectionMatrix();
    if (this.modelBounds && !this.modelBounds.isEmpty()) {
      this.updateFramingFromBounds();
    }
    this.renderer.setPixelRatio(Math.max(0.5, Math.min(dpr, 2)));
    this.renderer.setSize(w, h, false);
  }

  render(): void {
    if (this.disposed || this.contextLost) {
      return;
    }
    const startMs = this.nowMs();
    this.renderer.render(this.scene, this.camera);
    const endMs = this.nowMs();
    this.statsTracker.recordFrame(endMs - startMs, endMs);
  }

  stats(): FaceRendererStats {
    return this.statsTracker.snapshot();
  }

  dispose(): void {
    if (this.disposed) {
      return;
    }
    this.disposed = true;
    this.activeLoadController?.abort();
    this.activeLoadController = null;
    this.loadGeneration += 1;

    const canvas = this.renderer.domElement;
    canvas.removeEventListener('webglcontextlost', this.handleContextLost);
    canvas.removeEventListener('webglcontextrestored', this.handleContextRestored);
    canvas.removeEventListener('pointerdown', this.handlePointerDown);
    canvas.removeEventListener('pointermove', this.handlePointerMove);
    canvas.removeEventListener('pointerup', this.handlePointerUp);
    canvas.removeEventListener('pointercancel', this.handlePointerUp);
    canvas.removeEventListener('dblclick', this.handleDoubleClick);

    if (this.activeModel) {
      this.scene.remove(this.activeModel as THREE.Object3D);
      disposeObjectTree(this.activeModel);
      this.activeModel = null;
    }
    this.modelBounds = null;
    this.morphSlots = [];
    this.rig = { head: null, neck: null, eyeL: null, eyeR: null };

    this.scene.environment = null;
    this.envRenderTarget?.dispose();
    this.envRenderTarget = null;
    this.pmremGenerator?.dispose();
    this.pmremGenerator = null;

    this.dracoLoader?.dispose();
    this.dracoLoader = null;
    this.gltfLoader = null;

    this.renderer.dispose();
    if (canvas.parentNode === this.container) {
      this.container.removeChild(canvas);
    }
    this.statsTracker.reset();
  }
}
