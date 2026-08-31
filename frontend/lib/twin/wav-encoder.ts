/**
 * Pure PCM16 mono WAV encoder and take quality analyzer.
 * Fixes F14 (previously VoiceRecorder labeled MediaRecorder WebM blobs as audio/wav).
 */

export interface TakeAnalysis {
  durationS: number;
  rmsDb: number;
  peakDb: number;
  noiseFloorDb: number;
  clipped: boolean;
  tooQuiet: boolean;
  noisyRoom: boolean;
}

/** Matches backend/routers/voice_studio.py MAX_PEAK_DB = -0.5. */
export const MAX_PEAK_DB = -0.5;
export const MIN_DURATION_S = 1.5;
export const TOO_QUIET_RMS_DB = -36;
export const NOISY_ROOM_FLOOR_DB = -45;
const MIN_DB = -120;

function writeAscii(view: DataView, offset: number, text: string): void {
  for (let i = 0; i < text.length; i++) {
    view.setUint8(offset + i, text.charCodeAt(i) & 0xff);
  }
}

function clampSample(sample: number): number {
  if (!Number.isFinite(sample)) {
    return 0;
  }
  if (sample > 1) {
    return 1;
  }
  if (sample < -1) {
    return -1;
  }
  return sample;
}

function amplitudeToDb(amplitude: number): number {
  if (!Number.isFinite(amplitude) || amplitude <= 1e-6) {
    return MIN_DB;
  }
  const db = 20 * Math.log10(amplitude);
  return db < MIN_DB ? MIN_DB : db;
}

/**
 * Downsamples a mono Float32Array from `inputRate` to `outputRate` using linear interpolation
 * with simple box-filter averaging when downsampling by more than 1x to curb aliasing.
 */
export function downsampleMono(
  samples: Float32Array,
  inputRate: number,
  outputRate: number
): Float32Array {
  if (samples.length === 0 || !Number.isFinite(inputRate) || !Number.isFinite(outputRate)) {
    return new Float32Array(0);
  }
  if (inputRate <= 0 || outputRate <= 0 || Math.abs(inputRate - outputRate) < 1) {
    return samples;
  }
  const ratio = inputRate / outputRate;
  const outLength = Math.max(1, Math.round(samples.length / ratio));
  const out = new Float32Array(outLength);

  if (ratio > 1) {
    for (let i = 0; i < outLength; i++) {
      const start = Math.floor(i * ratio);
      const end = Math.min(samples.length, Math.max(start + 1, Math.floor((i + 1) * ratio)));
      let sum = 0;
      let count = 0;
      for (let j = start; j < end; j++) {
        sum += clampSample(samples[j]);
        count += 1;
      }
      out[i] = count > 0 ? sum / count : 0;
    }
    return out;
  }

  for (let i = 0; i < outLength; i++) {
    const pos = i * ratio;
    const idx = Math.floor(pos);
    const frac = pos - idx;
    const s0 = clampSample(samples[idx] ?? 0);
    const s1 = clampSample(samples[Math.min(samples.length - 1, idx + 1)] ?? s0);
    out[i] = s0 + (s1 - s0) * frac;
  }
  return out;
}

/**
 * Resamples mono Float32 PCM using the browser's native `OfflineAudioContext`
 * anti-aliased resampler when available, falling back cleanly to `downsampleMono`
 * in non-browser/test environments.
 */
export async function resampleMonoHighQuality(
  samples: Float32Array,
  inputRate: number,
  outputRate: number
): Promise<Float32Array> {
  if (samples.length === 0 || !Number.isFinite(inputRate) || !Number.isFinite(outputRate)) {
    return new Float32Array(0);
  }
  if (inputRate <= 0 || outputRate <= 0 || Math.abs(inputRate - outputRate) < 1) {
    return samples;
  }
  const OfflineCtor =
    typeof window !== 'undefined'
      ? window.OfflineAudioContext ||
        (window as unknown as { webkitOfflineAudioContext?: typeof OfflineAudioContext })
          .webkitOfflineAudioContext
      : undefined;
  if (typeof OfflineCtor !== 'function') {
    return downsampleMono(samples, inputRate, outputRate);
  }
  try {
    const safeOutRate = Math.max(8000, Math.round(outputRate));
    const outLength = Math.max(1, Math.round((samples.length * safeOutRate) / inputRate));
    const offline = new OfflineCtor(1, outLength, safeOutRate);
    const srcBuf = offline.createBuffer(1, samples.length, Math.round(inputRate));
    srcBuf.getChannelData(0).set(samples);
    const srcNode = offline.createBufferSource();
    srcNode.buffer = srcBuf;
    srcNode.connect(offline.destination);
    srcNode.start(0);
    const rendered = await offline.startRendering();
    return new Float32Array(rendered.getChannelData(0));
  } catch {
    return downsampleMono(samples, inputRate, outputRate);
  }
}

/**
 * Writes a canonical 44-byte RIFF/WAVE header followed by mono 16-bit little-endian PCM samples.
 */
export function encodeMonoWav16(samples: Float32Array, sampleRate: number): Blob {
  const safeRate = Number.isFinite(sampleRate) && sampleRate > 0 ? Math.round(sampleRate) : 22050;
  const numSamples = samples.length;
  const dataBytes = numSamples * 2;
  const buffer = new ArrayBuffer(44 + dataBytes);
  const view = new DataView(buffer);

  // RIFF chunk descriptor
  writeAscii(view, 0, 'RIFF');
  view.setUint32(4, 36 + dataBytes, true);
  writeAscii(view, 8, 'WAVE');

  // fmt sub-chunk (PCM = 1, mono = 1, 16-bit = 16)
  writeAscii(view, 12, 'fmt ');
  view.setUint32(16, 16, true);
  view.setUint16(20, 1, true);
  view.setUint16(22, 1, true);
  view.setUint32(24, safeRate, true);
  view.setUint32(28, safeRate * 2, true); // byteRate = sampleRate * numChannels * bitsPerSample/8
  view.setUint16(32, 2, true); // blockAlign = numChannels * bitsPerSample/8
  view.setUint16(34, 16, true); // bitsPerSample

  // data sub-chunk
  writeAscii(view, 36, 'data');
  view.setUint32(40, dataBytes, true);

  let offset = 44;
  for (let i = 0; i < numSamples; i++) {
    const clamped = clampSample(samples[i]);
    const int16 = clamped < 0 ? Math.round(clamped * 0x8000) : Math.round(clamped * 0x7fff);
    view.setInt16(offset, int16, true);
    offset += 2;
  }

  return new Blob([buffer], { type: 'audio/wav' });
}

/**
 * Computes duration, RMS dBFS, peak dBFS, estimated room noise-floor dBFS
 * (10th percentile of 25ms frame RMS energies), and QC flags.
 */
export function analyzeTake(samples: Float32Array, sampleRate: number): TakeAnalysis {
  const safeRate = Number.isFinite(sampleRate) && sampleRate > 0 ? sampleRate : 22050;
  const n = samples.length;

  if (n === 0) {
    return {
      durationS: 0,
      rmsDb: MIN_DB,
      peakDb: MIN_DB,
      noiseFloorDb: MIN_DB,
      clipped: false,
      tooQuiet: true,
      noisyRoom: false,
    };
  }

  let sumSq = 0;
  let peak = 0;
  for (let i = 0; i < n; i++) {
    const s = clampSample(samples[i]);
    const abs = Math.abs(s);
    if (abs > peak) {
      peak = abs;
    }
    sumSq += s * s;
  }

  const rms = Math.sqrt(sumSq / n);
  const rmsDb = amplitudeToDb(rms);
  const peakDb = amplitudeToDb(peak);
  const durationS = n / safeRate;

  // Estimate room noise floor from 10th-percentile 25ms frame RMS.
  const frameLen = Math.max(1, Math.floor(safeRate * 0.025));
  const frameRmsList: number[] = [];
  for (let start = 0; start < n; start += frameLen) {
    const end = Math.min(n, start + frameLen);
    let fSum = 0;
    for (let j = start; j < end; j++) {
      const s = clampSample(samples[j]);
      fSum += s * s;
    }
    const count = end - start;
    frameRmsList.push(count > 0 ? Math.sqrt(fSum / count) : 0);
  }
  frameRmsList.sort((a, b) => a - b);
  const p10Index = Math.min(
    frameRmsList.length - 1,
    Math.max(0, Math.floor(frameRmsList.length * 0.1))
  );
  const noiseFloorDb = amplitudeToDb(frameRmsList[p10Index] ?? 0);

  return {
    durationS: Number(durationS.toFixed(3)),
    rmsDb: Number(rmsDb.toFixed(2)),
    peakDb: Number(peakDb.toFixed(2)),
    noiseFloorDb: Number(noiseFloorDb.toFixed(2)),
    clipped: peakDb > MAX_PEAK_DB,
    tooQuiet: rmsDb < TOO_QUIET_RMS_DB,
    noisyRoom: noiseFloorDb > NOISY_ROOM_FLOOR_DB,
  };
}
