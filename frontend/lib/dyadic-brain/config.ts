/**
 * Configuration and feature flag helpers for ParaMe's Unified Dyadic Browser Avatar Brain.
 * Gated behind `NEXT_PUBLIC_DYADIC_BRAIN=true` with zero overhead when disabled.
 */

export const DYADIC_MODE = {
  SPEAKING: 0,
  LISTENING: 1,
} as const;

export type DyadicModeValue = (typeof DYADIC_MODE)[keyof typeof DYADIC_MODE];

export const DYADIC_EMOTIONS = [
  'neutral',
  'happy',
  'sad',
  'angry',
  'surprised',
  'empathetic',
] as const;

export type DyadicEmotionName = (typeof DYADIC_EMOTIONS)[number];

/** Exact constants matching `ml/configs/mel_frontend.json`. */
export const MEL_FRONTEND_CONFIG = {
  sampleRate: 16000,
  fps: 60,
  hopCycle: [267, 267, 266] as readonly number[],
  nFft: 512,
  winLength: 400,
  nMels: 80,
  fMin: 20.0,
  fMax: 7600.0,
  logEps: 1e-6,
  logClipMin: -13.815510557964274,
  cmvnMean: -6.0,
  cmvnStd: 3.0,
} as const;

export const DYADIC_DEFAULT_MODELS = {
  brainOnnxUrl:
    (typeof process !== 'undefined' && process.env?.NEXT_PUBLIC_DYADIC_BRAIN_MODEL_URL) ||
    '/models/dyadic_brain_int8.onnx',
  companionOnnxUrl:
    (typeof process !== 'undefined' && process.env?.NEXT_PUBLIC_DYADIC_COMPANION_MODEL_URL) ||
    '/models/companion_eot_int8.onnx',
  melWorkletUrl: '/worklets/dyadic-mel-worklet.js',
} as const;

/** Default hidden state tensor shapes matching `ml/models/{dyadic_student,companion_eot}.py`. */
export const DYADIC_DEFAULT_HIDDEN_SHAPE: readonly [number, number, number] = [9, 1, 416];
export const COMPANION_DEFAULT_HIDDEN_SHAPE: readonly [number, number, number] = [5, 1, 128];

export function isDyadicBrainEnabled(): boolean {
  if (typeof process === 'undefined' || !process.env) {
    return false;
  }
  return process.env.NEXT_PUBLIC_DYADIC_BRAIN === 'true';
}

export function emotionNameToVector(name: string): Float32Array {
  const vec = new Float32Array(DYADIC_EMOTIONS.length);
  const idx = DYADIC_EMOTIONS.indexOf(name.trim().toLowerCase() as DyadicEmotionName);
  vec[idx >= 0 ? idx : 0] = 1.0;
  return vec;
}
