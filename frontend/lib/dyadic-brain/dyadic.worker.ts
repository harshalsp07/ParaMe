/**
 * Dedicated Web Worker running `onnxruntime-web` (WebGPU preferred, automatic single-threaded
 * WASM SIMD fallback when WebGPU is unavailable or `!crossOriginIsolated`).
 * Maintains stateful `hidden_in` / `hidden_out` tensors across 60 FPS chunks off the main thread.
 */

export type DyadicBackend = 'webgpu' | 'wasm' | 'fallback';

export type WorkerRequest =
  | {
      type: 'init';
      brainUrl: string;
      companionUrl?: string;
      brainHiddenShape?: [number, number, number];
      companionHiddenShape?: [number, number, number];
    }
  | {
      type: 'step';
      mel: Float32Array;
      emotion: Float32Array;
      mode: number;
      runCompanion?: boolean;
    }
  | { type: 'reset' }
  | { type: 'dispose' };

export type WorkerResponse =
  | { type: 'ready'; backend: DyadicBackend; hasCompanion: boolean }
  | {
      type: 'prediction';
      blendshapes: Float32Array;
      neckPose: Float32Array;
      gazeOffset: Float32Array;
      blinkMicro: Float32Array;
      inferenceMs: number;
      backend: DyadicBackend;
      emotionProbs?: Float32Array;
      vadProb?: number;
      eotProb?: number;
      backchannelProb?: number;
    }
  | { type: 'error'; message: string };

interface OrtTensorLike {
  data: Float32Array;
  dims: readonly number[];
}

interface OrtSessionLike {
  run(feeds: Record<string, OrtTensorLike>): Promise<Record<string, OrtTensorLike>>;
  release?: () => Promise<void>;
}

interface OrtModuleLike {
  env: { wasm: { numThreads: number; simd: boolean; wasmPaths?: string } };
  Tensor: new (type: 'float32', data: Float32Array, dims: readonly number[]) => OrtTensorLike;
  InferenceSession: {
    create(url: string, options: { executionProviders: string[]; graphOptimizationLevel?: string }): Promise<OrtSessionLike>;
  };
}

let ortMod: OrtModuleLike | null = null;
let brainSession: OrtSessionLike | null = null;
let companionSession: OrtSessionLike | null = null;
let activeBackend: DyadicBackend = 'fallback';
let brainHiddenShape: [number, number, number] = [9, 1, 416];
let companionHiddenShape: [number, number, number] = [5, 1, 128];
let brainHidden: Float32Array = new Float32Array(9 * 416);
let companionHidden: Float32Array = new Float32Array(5 * 128);

function allocHidden(shape: [number, number, number]): Float32Array {
  return new Float32Array(shape[0] * shape[1] * shape[2]);
}

async function loadOrt(): Promise<OrtModuleLike> {
  if (ortMod) {
    return ortMod;
  }
  const mod = (await import('onnxruntime-web')) as unknown as OrtModuleLike;
  mod.env.wasm.simd = true;
  mod.env.wasm.numThreads = globalThis.crossOriginIsolated ? 2 : 1;
  // Load large ORT JSEP WASM (>25 MiB CF Workers asset limit) from pinned CDN at runtime.
  mod.env.wasm.wasmPaths = 'https://cdn.jsdelivr.net/npm/onnxruntime-web@1.31.1/dist/';
  ortMod = mod;
  return mod;
}

async function canUseWebGpu(): Promise<boolean> {
  const nav = globalThis.navigator as (Navigator & { gpu?: { requestAdapter(): Promise<unknown> } }) | undefined;
  if (!nav?.gpu) {
    return false;
  }
  try {
    const adapter = await nav.gpu.requestAdapter();
    return Boolean(adapter);
  } catch {
    return false;
  }
}

async function createSessionWithFallback(
  ort: OrtModuleLike,
  url: string
): Promise<{ session: OrtSessionLike; backend: DyadicBackend }> {
  if (await canUseWebGpu()) {
    try {
      const session = await ort.InferenceSession.create(url, {
        executionProviders: ['webgpu'],
        graphOptimizationLevel: 'all',
      });
      return { session, backend: 'webgpu' };
    } catch {
      // Fall through to WASM SIMD
    }
  }
  const session = await ort.InferenceSession.create(url, {
    executionProviders: ['wasm'],
    graphOptimizationLevel: 'all',
  });
  return { session, backend: 'wasm' };
}

interface WorkerPostTarget {
  postMessage(message: WorkerResponse, transfer: Transferable[]): void;
}

function post(msg: WorkerResponse, transfer: Transferable[] = []): void {
  (self as unknown as WorkerPostTarget).postMessage(msg, transfer);
}

self.onmessage = async (event: MessageEvent<WorkerRequest>) => {
  const msg = event.data;
  try {
    if (msg.type === 'init') {
      const ort = await loadOrt();
      if (msg.brainHiddenShape) {
        brainHiddenShape = msg.brainHiddenShape;
      }
      if (msg.companionHiddenShape) {
        companionHiddenShape = msg.companionHiddenShape;
      }
      brainHidden = allocHidden(brainHiddenShape);
      companionHidden = allocHidden(companionHiddenShape);

      const loaded = await createSessionWithFallback(ort, msg.brainUrl);
      brainSession = loaded.session;
      activeBackend = loaded.backend;

      if (msg.companionUrl) {
        try {
          const comp = await createSessionWithFallback(ort, msg.companionUrl);
          companionSession = comp.session;
        } catch {
          companionSession = null;
        }
      }
      post({ type: 'ready', backend: activeBackend, hasCompanion: companionSession !== null });
      return;
    }

    if (msg.type === 'reset') {
      brainHidden.fill(0);
      companionHidden.fill(0);
      return;
    }

    if (msg.type === 'dispose') {
      await brainSession?.release?.();
      await companionSession?.release?.();
      brainSession = null;
      companionSession = null;
      activeBackend = 'fallback';
      return;
    }

    if (msg.type === 'step') {
      if (!ortMod || !brainSession) {
        return;
      }
      const t0 = performance.now();
      const feeds = {
        mel_chunk: new ortMod.Tensor('float32', msg.mel, [1, 1, 80]),
        emotion: new ortMod.Tensor('float32', msg.emotion, [1, 6]),
        mode: new ortMod.Tensor('float32', new Float32Array([msg.mode > 0.5 ? 1.0 : 0.0]), [1, 1]),
        hidden_in: new ortMod.Tensor('float32', brainHidden, brainHiddenShape),
      };
      const out = await brainSession.run(feeds);
      const bs = new Float32Array(out.blendshapes.data);
      const neck = new Float32Array(out.neck_pose.data);
      const gaze = new Float32Array(out.gaze_offset.data);
      const blink = new Float32Array(out.blink_micro.data);
      brainHidden = new Float32Array(out.hidden_out.data);

      let emotionProbs: Float32Array | undefined;
      let vadProb: number | undefined;
      let eotProb: number | undefined;
      let backchannelProb: number | undefined;

      if (msg.runCompanion && companionSession) {
        const compOut = await companionSession.run({
          mel_chunk: new ortMod.Tensor('float32', msg.mel, [1, 1, 80]),
          hidden_in: new ortMod.Tensor('float32', companionHidden, companionHiddenShape),
        });
        emotionProbs = new Float32Array(compOut.emotion_probs.data);
        vadProb = compOut.vad_prob.data[0];
        eotProb = compOut.eot_prob.data[0];
        backchannelProb = compOut.backchannel_prob.data[0];
        companionHidden = new Float32Array(compOut.hidden_out.data);
      }

      const inferenceMs = performance.now() - t0;
      const transfer: Transferable[] = [bs.buffer, neck.buffer, gaze.buffer, blink.buffer];
      if (emotionProbs) {
        transfer.push(emotionProbs.buffer);
      }
      post(
        {
          type: 'prediction',
          blendshapes: bs,
          neckPose: neck,
          gazeOffset: gaze,
          blinkMicro: blink,
          inferenceMs,
          backend: activeBackend,
          emotionProbs,
          vadProb,
          eotProb,
          backchannelProb,
        },
        transfer
      );
    }
  } catch (err) {
    post({ type: 'error', message: err instanceof Error ? err.message : String(err) });
  }
};
