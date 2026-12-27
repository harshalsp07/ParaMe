/** @jest-environment node */
import fs from 'fs';
import path from 'path';
import { CausalLogMelFrontend } from '@/lib/dyadic-brain/mel-frontend';
import { MEL_FRONTEND_CONFIG } from '@/lib/dyadic-brain/config';

const FIXTURE_PATH = path.resolve(__dirname, 'fixtures/dyadic_mel_parity.json');
const MEL_JSON_PATH = path.resolve(__dirname, '../../ml/configs/mel_frontend.json');
const WORKLET_PATH = path.resolve(__dirname, '../public/worklets/dyadic-mel-worklet.js');

describe('Dyadic Brain Python <-> TypeScript causal log-Mel parity', () => {
  it('matches Python CausalLogMelExtractor with max abs error < 1e-4', () => {
    const fixture = JSON.parse(fs.readFileSync(FIXTURE_PATH, 'utf8')) as {
      audio_16k: number[];
      expected_mel: number[][];
      shape: [number, number];
    };
    const audio = new Float32Array(fixture.audio_16k);
    const frontend = new CausalLogMelFrontend();
    const actual = frontend.extractAll(audio);

    expect(actual.length).toBe(fixture.shape[0]);
    expect(actual[0].length).toBe(fixture.shape[1]);

    let maxErr = 0;
    for (let t = 0; t < actual.length; t += 1) {
      for (let m = 0; m < actual[t].length; m += 1) {
        const diff = Math.abs(actual[t][m] - fixture.expected_mel[t][m]);
        if (diff > maxErr) {
          maxErr = diff;
        }
      }
    }
    expect(maxErr).toBeLessThan(1e-4);
  });

  it('keeps chunked streaming identical to single-shot batch extraction', () => {
    const fixture = JSON.parse(fs.readFileSync(FIXTURE_PATH, 'utf8')) as {
      audio_16k: number[];
    };
    const audio = new Float32Array(fixture.audio_16k);
    const batch = new CausalLogMelFrontend().extractAll(audio);

    const streamFrontend = new CausalLogMelFrontend();
    const streamed: Float32Array[] = [];
    for (let i = 0; i < audio.length; i += 128) {
      streamed.push(...streamFrontend.pushSamples(audio.subarray(i, i + 128)));
    }

    expect(streamed.length).toBe(batch.length);
    for (let t = 0; t < batch.length; t += 1) {
      for (let m = 0; m < 80; m += 1) {
        expect(Math.abs(streamed[t][m] - batch[t][m])).toBeLessThan(1e-6);
      }
    }
  });

  it('matches ml/configs/mel_frontend.json constants and worklet script constants', () => {
    const pyCfg = JSON.parse(fs.readFileSync(MEL_JSON_PATH, 'utf8'));
    expect(MEL_FRONTEND_CONFIG.sampleRate).toBe(pyCfg.sample_rate);
    expect(MEL_FRONTEND_CONFIG.nFft).toBe(pyCfg.n_fft);
    expect(MEL_FRONTEND_CONFIG.winLength).toBe(pyCfg.win_length);
    expect(MEL_FRONTEND_CONFIG.nMels).toBe(pyCfg.n_mels);
    expect(Array.from(MEL_FRONTEND_CONFIG.hopCycle)).toEqual(pyCfg.hop_cycle);

    const workletSrc = fs.readFileSync(WORKLET_PATH, 'utf8');
    expect(workletSrc).toContain("registerProcessor('dyadic-mel-processor'");
    expect(workletSrc).toContain('const HOP_CYCLE = [267, 267, 266]');
    expect(workletSrc).toContain('const N_FFT = 512');
    expect(workletSrc).toContain('const WIN_LEN = 400');
  });
});
