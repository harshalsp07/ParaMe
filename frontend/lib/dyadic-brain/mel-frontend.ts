/**
 * Exact TypeScript implementation of ParaMe's causal 80-bin log-Mel frontend.
 * Matches `ml/models/frontend.py` and `ml/configs/mel_frontend.json` to < 1e-4 max abs error.
 */

import { MEL_FRONTEND_CONFIG } from './config';

function hzToMelHtk(hz: number): number {
  return 2595.0 * Math.log10(1.0 + hz / 700.0);
}

function melToHzHtk(mel: number): number {
  return 700.0 * (Math.pow(10.0, mel / 2595.0) - 1.0);
}

export function buildPeriodicHannWindow(winLength: number): Float32Array {
  const w = new Float32Array(winLength);
  for (let n = 0; n < winLength; n += 1) {
    w[n] = 0.5 - 0.5 * Math.cos((2.0 * Math.PI * n) / winLength);
  }
  return w;
}

export function buildHtkSlaneyMelFilterbank(
  sampleRate = MEL_FRONTEND_CONFIG.sampleRate,
  nFft = MEL_FRONTEND_CONFIG.nFft,
  nMels = MEL_FRONTEND_CONFIG.nMels,
  fMin = MEL_FRONTEND_CONFIG.fMin,
  fMax = MEL_FRONTEND_CONFIG.fMax
): Float32Array[] {
  const nFreqs = Math.floor(nFft / 2) + 1;
  const fftFreqs = new Float64Array(nFreqs);
  for (let k = 0; k < nFreqs; k += 1) {
    fftFreqs[k] = (k * sampleRate) / nFft;
  }

  const melMin = hzToMelHtk(fMin);
  const melMax = hzToMelHtk(fMax);
  const hzPoints = new Float64Array(nMels + 2);
  for (let i = 0; i < nMels + 2; i += 1) {
    const mel = melMin + ((melMax - melMin) * i) / (nMels + 1);
    hzPoints[i] = melToHzHtk(mel);
  }

  const fb: Float32Array[] = new Array(nMels);
  for (let m = 0; m < nMels; m += 1) {
    const fLeft = hzPoints[m];
    const fCenter = hzPoints[m + 1];
    const fRight = hzPoints[m + 2];
    const denomL = Math.max(fCenter - fLeft, 1e-12);
    const denomR = Math.max(fRight - fCenter, 1e-12);
    const enorm = 2.0 / Math.max(fRight - fLeft, 1e-12);
    const row = new Float32Array(nFreqs);
    for (let k = 0; k < nFreqs; k += 1) {
      const freq = fftFreqs[k];
      const lower = (freq - fLeft) / denomL;
      const upper = (fRight - freq) / denomR;
      const tri = Math.max(0.0, Math.min(lower, upper));
      row[k] = tri * enorm;
    }
    fb[m] = row;
  }
  return fb;
}

/** In-place iterative radix-2 Cooley-Tukey FFT (power-of-two N, zero allocations per frame). */
class Radix2FFT {
  readonly n: number;
  private readonly bitRev: Uint16Array;
  private readonly cosTable: Float64Array;
  private readonly sinTable: Float64Array;

  constructor(n: number) {
    this.n = n;
    const levels = Math.log2(n) | 0;
    this.bitRev = new Uint16Array(n);
    for (let i = 0; i < n; i += 1) {
      let x = i;
      let rev = 0;
      for (let b = 0; b < levels; b += 1) {
        rev = (rev << 1) | (x & 1);
        x >>= 1;
      }
      this.bitRev[i] = rev;
    }
    this.cosTable = new Float64Array(n / 2);
    this.sinTable = new Float64Array(n / 2);
    for (let i = 0; i < n / 2; i += 1) {
      const angle = (-2.0 * Math.PI * i) / n;
      this.cosTable[i] = Math.cos(angle);
      this.sinTable[i] = Math.sin(angle);
    }
  }

  forward(re: Float64Array, im: Float64Array): void {
    const n = this.n;
    for (let i = 0; i < n; i += 1) {
      const j = this.bitRev[i];
      if (j > i) {
        const tr = re[i];
        re[i] = re[j];
        re[j] = tr;
        const ti = im[i];
        im[i] = im[j];
        im[j] = ti;
      }
    }
    for (let size = 2; size <= n; size <<= 1) {
      const half = size >> 1;
      const step = n / size;
      for (let start = 0; start < n; start += size) {
        for (let k = 0; k < half; k += 1) {
          const tableIdx = k * step;
          const wr = this.cosTable[tableIdx];
          const wi = this.sinTable[tableIdx];
          const oddIdx = start + k + half;
          const evenIdx = start + k;
          const tr = wr * re[oddIdx] - wi * im[oddIdx];
          const ti = wr * im[oddIdx] + wi * re[oddIdx];
          re[oddIdx] = re[evenIdx] - tr;
          im[oddIdx] = im[evenIdx] - ti;
          re[evenIdx] += tr;
          im[evenIdx] += ti;
        }
      }
    }
  }
}

export class CausalLogMelFrontend {
  private readonly cfg = MEL_FRONTEND_CONFIG;
  private readonly window: Float32Array;
  private readonly melFb: Float32Array[];
  private readonly fft: Radix2FFT;
  private readonly nFreqs: number;
  private readonly fftRe: Float64Array;
  private readonly fftIm: Float64Array;
  private readonly power: Float32Array;

  // Streaming ring state
  private readonly history: Float32Array;
  private hopIdx = 0;
  private samplesSinceLastFrame = 0;

  constructor() {
    this.window = buildPeriodicHannWindow(this.cfg.winLength);
    this.melFb = buildHtkSlaneyMelFilterbank();
    this.fft = new Radix2FFT(this.cfg.nFft);
    this.nFreqs = Math.floor(this.cfg.nFft / 2) + 1;
    this.fftRe = new Float64Array(this.cfg.nFft);
    this.fftIm = new Float64Array(this.cfg.nFft);
    this.power = new Float32Array(this.nFreqs);
    this.history = new Float32Array(this.cfg.winLength);
  }

  reset(): void {
    this.history.fill(0);
    this.hopIdx = 0;
    this.samplesSinceLastFrame = 0;
  }

  private computeCurrentFrame(): Float32Array {
    const { winLength, nFft, nMels, logEps, logClipMin, cmvnMean, cmvnStd } = this.cfg;
    for (let i = 0; i < winLength; i += 1) {
      this.fftRe[i] = this.history[i] * this.window[i];
      this.fftIm[i] = 0.0;
    }
    for (let i = winLength; i < nFft; i += 1) {
      this.fftRe[i] = 0.0;
      this.fftIm[i] = 0.0;
    }

    this.fft.forward(this.fftRe, this.fftIm);
    for (let k = 0; k < this.nFreqs; k += 1) {
      const r = this.fftRe[k];
      const im = this.fftIm[k];
      this.power[k] = r * r + im * im;
    }

    const out = new Float32Array(nMels);
    for (let m = 0; m < nMels; m += 1) {
      const row = this.melFb[m];
      let sum = 0.0;
      for (let k = 0; k < this.nFreqs; k += 1) {
        sum += this.power[k] * row[k];
      }
      const clamped = sum > logEps ? sum : logEps;
      const logged = Math.max(Math.log(clamped), logClipMin);
      out[m] = (logged - cmvnMean) / cmvnStd;
    }
    return out;
  }

  /** Push 16 kHz mono PCM samples causally; returns zero or more 80-bin log-Mel frames. */
  pushSamples(pcm16k: Float32Array): Float32Array[] {
    const frames: Float32Array[] = [];
    const { hopCycle, winLength } = this.cfg;
    let targetHop = hopCycle[this.hopIdx % hopCycle.length];

    for (let i = 0; i < pcm16k.length; i += 1) {
      this.history.copyWithin(0, 1);
      this.history[winLength - 1] = pcm16k[i];
      this.samplesSinceLastFrame += 1;

      if (this.samplesSinceLastFrame === targetHop) {
        frames.push(this.computeCurrentFrame());
        this.samplesSinceLastFrame = 0;
        this.hopIdx += 1;
        targetHop = hopCycle[this.hopIdx % hopCycle.length];
      }
    }
    return frames;
  }

  /** Batch helper matching `CausalLogMelExtractor.extract` in Python. */
  extractAll(audio16k: Float32Array): Float32Array[] {
    this.reset();
    return this.pushSamples(audio16k);
  }
}
