/**
 * Self-contained AudioWorkletProcessor computing ParaMe's exact causal 80-bin log-Mel
 * spectrogram at drift-free 60.000 FPS (hop cycle [267, 267, 266] @ 16 kHz).
 * Matches `ml/configs/mel_frontend.json` and `frontend/lib/dyadic-brain/mel-frontend.ts`.
 */

const SR = 16000;
const HOP_CYCLE = [267, 267, 266];
const N_FFT = 512;
const WIN_LEN = 400;
const N_MELS = 80;
const F_MIN = 20.0;
const F_MAX = 7600.0;
const LOG_EPS = 1e-6;
const LOG_CLIP_MIN = -13.815510557964274;
const CMVN_MEAN = -6.0;
const CMVN_STD = 3.0;
const N_FREQS = N_FFT / 2 + 1;

function hzToMel(hz) {
  return 2595.0 * Math.log10(1.0 + hz / 700.0);
}

function melToHz(mel) {
  return 700.0 * (Math.pow(10.0, mel / 2595.0) - 1.0);
}

function createWindow() {
  const w = new Float32Array(WIN_LEN);
  for (let n = 0; n < WIN_LEN; n += 1) {
    w[n] = 0.5 - 0.5 * Math.cos((2.0 * Math.PI * n) / WIN_LEN);
  }
  return w;
}

function createMelFilterbank() {
  const freqs = new Float64Array(N_FREQS);
  for (let k = 0; k < N_FREQS; k += 1) {
    freqs[k] = (k * SR) / N_FFT;
  }
  const mMin = hzToMel(F_MIN);
  const mMax = hzToMel(F_MAX);
  const hzPts = new Float64Array(N_MELS + 2);
  for (let i = 0; i < N_MELS + 2; i += 1) {
    hzPts[i] = melToHz(mMin + ((mMax - mMin) * i) / (N_MELS + 1));
  }
  const fb = new Array(N_MELS);
  for (let m = 0; m < N_MELS; m += 1) {
    const fL = hzPts[m];
    const fC = hzPts[m + 1];
    const fR = hzPts[m + 2];
    const dL = Math.max(fC - fL, 1e-12);
    const dR = Math.max(fR - fC, 1e-12);
    const enorm = 2.0 / Math.max(fR - fL, 1e-12);
    const row = new Float32Array(N_FREQS);
    for (let k = 0; k < N_FREQS; k += 1) {
      const f = freqs[k];
      row[k] = Math.max(0.0, Math.min((f - fL) / dL, (fR - f) / dR)) * enorm;
    }
    fb[m] = row;
  }
  return fb;
}

class DyadicMelProcessor extends AudioWorkletProcessor {
  constructor() {
    super();
    this._active = true;
    this._window = createWindow();
    this._melFb = createMelFilterbank();
    this._history = new Float32Array(WIN_LEN);
    this._fftRe = new Float64Array(N_FFT);
    this._fftIm = new Float64Array(N_FFT);
    this._power = new Float32Array(N_FREQS);
    this._hopIdx = 0;
    this._count = 0;

    // Precompute FFT tables
    const levels = Math.log2(N_FFT) | 0;
    this._bitRev = new Uint16Array(N_FFT);
    for (let i = 0; i < N_FFT; i += 1) {
      let x = i;
      let rev = 0;
      for (let b = 0; b < levels; b += 1) {
        rev = (rev << 1) | (x & 1);
        x >>= 1;
      }
      this._bitRev[i] = rev;
    }
    this._cos = new Float64Array(N_FFT / 2);
    this._sin = new Float64Array(N_FFT / 2);
    for (let i = 0; i < N_FFT / 2; i += 1) {
      const a = (-2.0 * Math.PI * i) / N_FFT;
      this._cos[i] = Math.cos(a);
      this._sin[i] = Math.sin(a);
    }

    // Simple linear resampler phase state from AudioContext.sampleRate -> 16 kHz
    this._resampleStep = sampleRate / SR;
    this._resamplePhase = 0.0;
    this._prevSample = 0.0;

    this.port.onmessage = (ev) => {
      if (ev.data && ev.data.type === 'stop') {
        this._active = false;
      } else if (ev.data && ev.data.type === 'reset') {
        this._history.fill(0);
        this._hopIdx = 0;
        this._count = 0;
        this._resamplePhase = 0.0;
        this._prevSample = 0.0;
      }
    };
  }

  _fft() {
    const re = this._fftRe;
    const im = this._fftIm;
    for (let i = 0; i < N_FFT; i += 1) {
      const j = this._bitRev[i];
      if (j > i) {
        const tr = re[i]; re[i] = re[j]; re[j] = tr;
        const ti = im[i]; im[i] = im[j]; im[j] = ti;
      }
    }
    for (let size = 2; size <= N_FFT; size <<= 1) {
      const half = size >> 1;
      const step = N_FFT / size;
      for (let start = 0; start < N_FFT; start += size) {
        for (let k = 0; k < half; k += 1) {
          const idx = k * step;
          const wr = this._cos[idx];
          const wi = this._sin[idx];
          const odd = start + k + half;
          const even = start + k;
          const tr = wr * re[odd] - wi * im[odd];
          const ti = wr * im[odd] + wi * re[odd];
          re[odd] = re[even] - tr;
          im[odd] = im[even] - ti;
          re[even] += tr;
          im[even] += ti;
        }
      }
    }
  }

  _emitFrame() {
    for (let i = 0; i < WIN_LEN; i += 1) {
      this._fftRe[i] = this._history[i] * this._window[i];
      this._fftIm[i] = 0.0;
    }
    for (let i = WIN_LEN; i < N_FFT; i += 1) {
      this._fftRe[i] = 0.0;
      this._fftIm[i] = 0.0;
    }
    this._fft();
    for (let k = 0; k < N_FREQS; k += 1) {
      const r = this._fftRe[k];
      const im = this._fftIm[k];
      this._power[k] = r * r + im * im;
    }
    const mel = new Float32Array(N_MELS);
    for (let m = 0; m < N_MELS; m += 1) {
      const row = this._melFb[m];
      let sum = 0.0;
      for (let k = 0; k < N_FREQS; k += 1) {
        sum += this._power[k] * row[k];
      }
      mel[m] = (Math.max(Math.log(sum > LOG_EPS ? sum : LOG_EPS), LOG_CLIP_MIN) - CMVN_MEAN) / CMVN_STD;
    }
    this.port.postMessage({ type: 'mel', frame: mel }, [mel.buffer]);
  }

  _push16k(sample) {
    this._history.copyWithin(0, 1);
    this._history[WIN_LEN - 1] = sample;
    this._count += 1;
    const hop = HOP_CYCLE[this._hopIdx % HOP_CYCLE.length];
    if (this._count >= hop) {
      this._emitFrame();
      this._count = 0;
      this._hopIdx += 1;
    }
  }

  process(inputs) {
    if (!this._active) {
      return false;
    }
    const input = inputs[0];
    if (!input || !input[0] || input[0].length === 0) {
      return true;
    }
    const chan = input[0];
    if (Math.abs(this._resampleStep - 1.0) < 1e-6) {
      for (let i = 0; i < chan.length; i += 1) {
        this._push16k(chan[i]);
      }
      return true;
    }
    // Linear resample arbitrary AudioContext sample rate -> 16 kHz causally
    const n = chan.length;
    while (this._resamplePhase < n) {
      const idx = Math.floor(this._resamplePhase);
      const frac = this._resamplePhase - idx;
      const s0 = idx === 0 ? this._prevSample : chan[idx - 1];
      const s1 = chan[idx];
      this._push16k(s0 + (s1 - s0) * frac);
      this._resamplePhase += this._resampleStep;
    }
    this._resamplePhase -= n;
    this._prevSample = chan[n - 1];
    return true;
  }
}

registerProcessor('dyadic-mel-processor', DyadicMelProcessor);
