/**
 * Singleton lazy loader for the single-threaded `twin-core` WebAssembly module.
 * Constants match `twin-core/src/timeline.rs` and `twin-core/src/animator/mod.rs`.
 */

export const ARKIT_COUNT = 52;
export const VISEME_COUNT = 15;
export const OUTPUT_COUNT = 60;

export const TWIN_CORE_JS_URL = '/wasm/twin_core.js';
export const TWIN_CORE_WASM_URL = '/wasm/twin_core_bg.wasm';

/** Canonical Oculus viseme order matching `@met4citizen/headaudio` / `TalkingHead`. */
export const VISEME_NAMES = [
  'sil',
  'PP',
  'FF',
  'TH',
  'DD',
  'kk',
  'CH',
  'SS',
  'nn',
  'RR',
  'aa',
  'E',
  'ih',
  'oh',
  'ou',
] as const;

export type VisemeName = (typeof VISEME_NAMES)[number];

/** Canonical Apple ARKit-52 blendshape names in alphabetical order. */
export const ARKIT_NAMES = [
  'browDownLeft',
  'browDownRight',
  'browInnerUp',
  'browOuterUpLeft',
  'browOuterUpRight',
  'cheekPuff',
  'cheekSquintLeft',
  'cheekSquintRight',
  'eyeBlinkLeft',
  'eyeBlinkRight',
  'eyeLookDownLeft',
  'eyeLookDownRight',
  'eyeLookInLeft',
  'eyeLookInRight',
  'eyeLookOutLeft',
  'eyeLookOutRight',
  'eyeLookUpLeft',
  'eyeLookUpRight',
  'eyeSquintLeft',
  'eyeSquintRight',
  'eyeWideLeft',
  'eyeWideRight',
  'jawForward',
  'jawLeft',
  'jawOpen',
  'jawRight',
  'mouthClose',
  'mouthDimpleLeft',
  'mouthDimpleRight',
  'mouthFrownLeft',
  'mouthFrownRight',
  'mouthFunnel',
  'mouthLeft',
  'mouthLowerDownLeft',
  'mouthLowerDownRight',
  'mouthPressLeft',
  'mouthPressRight',
  'mouthPucker',
  'mouthRight',
  'mouthRollLower',
  'mouthRollUpper',
  'mouthShrugLower',
  'mouthShrugUpper',
  'mouthSmileLeft',
  'mouthSmileRight',
  'mouthStretchLeft',
  'mouthStretchRight',
  'mouthUpperUpLeft',
  'mouthUpperUpRight',
  'noseSneerLeft',
  'noseSneerRight',
  'tongueOut',
] as const;

export type ArkitName = (typeof ARKIT_NAMES)[number];

/**
 * Maps `@met4citizen/headaudio` `onvalue` viseme keys to canonical `twin-core`
 * Oculus viseme indices (`VISEME_NAMES`).
 */
export const HEADAUDIO_VISEME_TO_OCULUS_INDEX: Readonly<Record<string, number>> = {
  viseme_sil: 0,
  viseme_PP: 1,
  viseme_FF: 2,
  viseme_TH: 3,
  viseme_DD: 4,
  viseme_kk: 5,
  viseme_CH: 6,
  viseme_SS: 7,
  viseme_nn: 8,
  viseme_RR: 9,
  viseme_aa: 10,
  viseme_E: 11,
  viseme_I: 12,
  viseme_O: 13,
  viseme_U: 14,
};

export interface TwinCoreModeMap {
  readonly Idle: 0;
  readonly Listening: 1;
  readonly Thinking: 2;
  readonly Speaking: 3;
  readonly Singing: 4;
}

export interface TwinAnimator {
  free(): void;
  push_arkit_override(tMs: number, weights52: Float32Array | number[], blend: number): void;
  push_dyadic_frame?(
    tMs: number,
    bs52: Float32Array | number[],
    neckYxz3: Float32Array | number[],
    gazeRad2: Float32Array | number[],
    blink2: Float32Array | number[],
    blend: number
  ): void;
  push_prosody(tMs: number, energy: number): void;
  push_visemes(tMs: number, weights15: Float32Array | number[]): void;
  push_visitor_audio_features?(rms: number, pitchSlope: number): void;
  set_gaze_target(x: number, y: number): void;
  set_glance_override_deg?(deg: number): void;
  set_mode(mode: number): void;
  set_mood(mood: string, intensity: number): void;
  set_reduced_motion(enabled: boolean): void;
  tick(nowMs: number, out60: Float32Array): void;
}

export interface TwinExpressionTimeline {
  free(): void;
  clear(): void;
  load_arkit_frames_json(json: string): void;
  load_phonemes_json(json: string): void;
  sample_arkit(tMs: number, out52: Float32Array): boolean;
  sample_visemes(tMs: number, out15: Float32Array): boolean;
}

export interface TwinCoreExports {
  Animator: new (seed: number) => TwinAnimator;
  ExpressionTimeline: new () => TwinExpressionTimeline;
  Mode: TwinCoreModeMap;
  ARKIT_COUNT: number;
  VISEME_COUNT: number;
  OUTPUT_COUNT: number;
}

export interface RawTwinCoreModule {
  default: (input?: { module_or_path: string | URL | Request | Response | BufferSource | WebAssembly.Module }) => Promise<unknown>;
  Animator: new (seed: number) => TwinAnimator;
  ExpressionTimeline: new () => TwinExpressionTimeline;
  Mode: TwinCoreModeMap;
}

export type TwinCoreModuleLoader = () => Promise<RawTwinCoreModule>;

async function defaultModuleLoader(): Promise<RawTwinCoreModule> {
  if (typeof window === 'undefined') {
    throw new Error('twin-core WASM can only be loaded in a browser environment.');
  }
  const dynamicImport = new Function('url', 'return import(url)') as (
    url: string,
  ) => Promise<RawTwinCoreModule>;
  return dynamicImport(TWIN_CORE_JS_URL);
}

let cachedPromise: Promise<TwinCoreExports> | null = null;
let moduleLoaderOverride: TwinCoreModuleLoader | null = null;

/**
 * Lazily loads and initializes `/wasm/twin_core_bg.wasm` once.
 * Clears the cached promise on failure so subsequent calls can retry.
 */
export function loadTwinCore(): Promise<TwinCoreExports> {
  if (cachedPromise) {
    return cachedPromise;
  }

  const loader = moduleLoaderOverride ?? defaultModuleLoader;
  const pending = (async (): Promise<TwinCoreExports> => {
    const mod = await loader();
    await mod.default({ module_or_path: TWIN_CORE_WASM_URL });
    return {
      Animator: mod.Animator,
      ExpressionTimeline: mod.ExpressionTimeline,
      Mode: mod.Mode,
      ARKIT_COUNT,
      VISEME_COUNT,
      OUTPUT_COUNT,
    };
  })();

  cachedPromise = pending;
  pending.catch(() => {
    if (cachedPromise === pending) {
      cachedPromise = null;
    }
  });

  return pending;
}

export function resetTwinCoreCacheForTests(): void {
  cachedPromise = null;
}

export function setTwinCoreModuleLoaderForTests(loader: TwinCoreModuleLoader | null): void {
  moduleLoaderOverride = loader;
}
