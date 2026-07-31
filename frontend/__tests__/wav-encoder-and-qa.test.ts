import { encodeMonoWav16, analyzeTake, downsampleMono } from '@/lib/twin/wav-encoder';
import {
  computeLaplacianVariance,
  computeMeanLuma,
  evaluateFaceQa,
  extractHeadPoseDeg,
  FACE_QA_THRESHOLDS,
  analyzeFaceImage,
  __resetFaceLandmarkerForTests,
} from '@/lib/twin/face-qa';

function readAscii(view: DataView, offset: number, length: number): string {
  let out = '';
  for (let i = 0; i < length; i++) {
    out += String.fromCharCode(view.getUint8(offset + i));
  }
  return out;
}

function makeSine(
  sampleRate: number,
  durationS: number,
  freqHz: number,
  amplitude: number
): Float32Array {
  const n = Math.floor(sampleRate * durationS);
  const out = new Float32Array(n);
  for (let i = 0; i < n; i++) {
    out[i] = amplitude * Math.sin((2 * Math.PI * freqHz * i) / sampleRate);
  }
  return out;
}

function makeImageData(width: number, height: number, pixelFn: (x: number, y: number) => [number, number, number]): ImageData {
  const data = new Uint8ClampedArray(width * height * 4);
  for (let y = 0; y < height; y++) {
    for (let x = 0; x < width; x++) {
      const [r, g, b] = pixelFn(x, y);
      const idx = (y * width + x) * 4;
      data[idx] = r;
      data[idx + 1] = g;
      data[idx + 2] = b;
      data[idx + 3] = 255;
    }
  }
  return { data, width, height, colorSpace: 'srgb' } as ImageData;
}

function makeEulerRotationMatrix(yawDeg: number, pitchDeg: number, rollDeg: number): number[] {
  // Build column-major 4x4 rotation matrix matching R = Rz(roll) * Ry(yaw) * Rx(pitch)
  const rx = (pitchDeg * Math.PI) / 180;
  const ry = (yawDeg * Math.PI) / 180;
  const rz = (rollDeg * Math.PI) / 180;
  const cx = Math.cos(rx);
  const sx = Math.sin(rx);
  const cy = Math.cos(ry);
  const sy = Math.sin(ry);
  const cz = Math.cos(rz);
  const sz = Math.sin(rz);

  // R = Rz * Ry * Rx (row-major entries r[row][col])
  const r00 = cz * cy;
  const r01 = cz * sy * sx - sz * cx;
  const r02 = cz * sy * cx + sz * sx;
  const r10 = sz * cy;
  const r11 = sz * sy * sx + cz * cx;
  const r12 = sz * sy * cx - cz * sx;
  const r20 = -sy;
  const r21 = cy * sx;
  const r22 = cy * cx;

  // Store column-major as MediaPipe Matrix.data does
  return [
    r00, r10, r20, 0,
    r01, r11, r21, 0,
    r02, r12, r22, 0,
    0, 0, 0, 1,
  ];
}

describe('wav-encoder', () => {
  test('test_encode_mono_wav16_writes_valid_riff_header', async () => {
    const sampleRate = 22050;
    const samples = new Float32Array([0, 0.5, -0.5, 1.5, -1.5, Number.NaN, 0.25, -0.25]);
    const blob = encodeMonoWav16(samples, sampleRate);

    expect(blob.type).toBe('audio/wav');
    expect(blob.size).toBe(44 + samples.length * 2);

    const buf = await blob.arrayBuffer();
    const view = new DataView(buf);

    // RIFF header
    expect(readAscii(view, 0, 4)).toBe('RIFF');
    expect(view.getUint32(4, true)).toBe(36 + samples.length * 2);
    expect(readAscii(view, 8, 4)).toBe('WAVE');

    // fmt chunk
    expect(readAscii(view, 12, 4)).toBe('fmt ');
    expect(view.getUint32(16, true)).toBe(16);
    expect(view.getUint16(20, true)).toBe(1); // PCM
    expect(view.getUint16(22, true)).toBe(1); // mono
    expect(view.getUint32(24, true)).toBe(sampleRate);
    expect(view.getUint32(28, true)).toBe(sampleRate * 2); // byteRate
    expect(view.getUint16(32, true)).toBe(2); // blockAlign
    expect(view.getUint16(34, true)).toBe(16); // bitsPerSample

    // data chunk
    expect(readAscii(view, 36, 4)).toBe('data');
    expect(view.getUint32(40, true)).toBe(samples.length * 2);

    // PCM16 LE sample values with clamping and NaN sanitization
    expect(view.getInt16(44, true)).toBe(0);
    expect(view.getInt16(46, true)).toBeCloseTo(16384, -1);
    expect(view.getInt16(48, true)).toBeCloseTo(-16384, -1);
    expect(view.getInt16(50, true)).toBe(32767);
    expect(view.getInt16(52, true)).toBe(-32768);
    expect(view.getInt16(54, true)).toBe(0);
    expect(view.getInt16(56, true)).toBeGreaterThan(8000);
    expect(view.getInt16(58, true)).toBeLessThan(-8000);
  });

  test('test_analyze_take_flags_clipping_and_quiet_audio', () => {
    const sampleRate = 22050;

    // Clean take: 2s sine at -12 dBFS with quiet lead-in silence
    const clean = new Float32Array(sampleRate * 2);
    const speechPart = makeSine(sampleRate, 1.5, 220, 0.25);
    clean.set(speechPart, Math.floor(sampleRate * 0.25));
    const cleanStats = analyzeTake(clean, sampleRate);
    expect(cleanStats.durationS).toBeCloseTo(2.0, 2);
    expect(cleanStats.clipped).toBe(false);
    expect(cleanStats.tooQuiet).toBe(false);
    expect(cleanStats.noisyRoom).toBe(false);
    expect(cleanStats.peakDb).toBeCloseTo(20 * Math.log10(0.25), 0);
    expect(cleanStats.rmsDb).toBeGreaterThan(-30);
    expect(cleanStats.noiseFloorDb).toBeLessThan(-50);

    // Clipped take: peak exceeds -0.5 dB (~0.944)
    const clipped = makeSine(sampleRate, 2.0, 220, 0.99);
    const clippedStats = analyzeTake(clipped, sampleRate);
    expect(clippedStats.clipped).toBe(true);
    expect(clippedStats.peakDb).toBeGreaterThan(-0.5);

    // Quiet take: amplitude 0.005 (~-46 dBFS peak, ~-49 dBFS RMS)
    const quiet = makeSine(sampleRate, 2.0, 220, 0.005);
    const quietStats = analyzeTake(quiet, sampleRate);
    expect(quietStats.tooQuiet).toBe(true);
    expect(quietStats.clipped).toBe(false);

    // Noisy room take: constant background floor around -28 dBFS (rms ~ 0.04)
    const noisy = new Float32Array(sampleRate * 2);
    for (let i = 0; i < noisy.length; i++) {
      noisy[i] = 0.04 * Math.sin(i * 0.37) * Math.cos(i * 0.13);
    }
    const noisyStats = analyzeTake(noisy, sampleRate);
    expect(noisyStats.noisyRoom).toBe(true);
    expect(noisyStats.noiseFloorDb).toBeGreaterThan(-45);

    // Empty take safety
    const emptyStats = analyzeTake(new Float32Array(0), sampleRate);
    expect(emptyStats.durationS).toBe(0);
    expect(emptyStats.tooQuiet).toBe(true);
    expect(emptyStats.clipped).toBe(false);
  });

  test('downsampleMono reduces 48kHz audio to 22.05kHz preserving duration', () => {
    const inputRate = 48000;
    const outputRate = 22050;
    const input = makeSine(inputRate, 1.0, 440, 0.3);
    const out = downsampleMono(input, inputRate, outputRate);
    expect(out.length).toBeCloseTo(outputRate, -1);
    const stats = analyzeTake(out, outputRate);
    expect(stats.durationS).toBeCloseTo(1.0, 2);
    expect(stats.peakDb).toBeCloseTo(20 * Math.log10(0.3), 0);
  });
});

describe('face-qa', () => {
  afterEach(() => {
    __resetFaceLandmarkerForTests();
  });

  test('test_face_qa_rejects_turned_head_and_blur', async () => {
    // Sharp checkerboard-like face patch at balanced exposure (~128 luma)
    const sharpImage = makeImageData(64, 64, (x, y) => {
      const v = (x + y) % 2 === 0 ? 90 : 170;
      return [v, v, v];
    });
    const sharpScore = computeLaplacianVariance(sharpImage);
    const sharpLuma = computeMeanLuma(sharpImage);
    expect(sharpScore).toBeGreaterThanOrEqual(FACE_QA_THRESHOLDS.minSharpness);
    expect(sharpLuma).toBeGreaterThanOrEqual(FACE_QA_THRESHOLDS.minExposure);
    expect(sharpLuma).toBeLessThanOrEqual(FACE_QA_THRESHOLDS.maxExposure);

    // Uniform blurry image at balanced exposure
    const blurryImage = makeImageData(64, 64, () => [128, 128, 128]);
    const blurScore = computeLaplacianVariance(blurryImage);
    expect(blurScore).toBeLessThan(FACE_QA_THRESHOLDS.minSharpness);

    // Passing frontal face
    const frontal = evaluateFaceQa({
      faceCount: 1,
      yawDeg: 2.5,
      pitchDeg: -1.8,
      rollDeg: 0.9,
      sharpness: sharpScore,
      exposure: sharpLuma,
      eyeOpenness: 0.92,
    });
    expect(frontal.ok).toBe(true);
    expect(frontal.checks.singleFace).toBe(true);
    expect(frontal.warnings).toHaveLength(0);

    // Turned head rejected (yaw >= 10°)
    const turnedYaw = evaluateFaceQa({
      faceCount: 1,
      yawDeg: 18.4,
      pitchDeg: 1.0,
      rollDeg: 0.5,
      sharpness: sharpScore,
      exposure: sharpLuma,
      eyeOpenness: 0.9,
    });
    expect(turnedYaw.ok).toBe(false);
    expect(turnedYaw.warnings.some((w) => /yaw|turn|straight/i.test(w))).toBe(true);

    // Turned pitch / roll rejected
    const turnedPitch = evaluateFaceQa({
      faceCount: 1,
      yawDeg: 1,
      pitchDeg: -14.2,
      rollDeg: 0,
      sharpness: sharpScore,
      exposure: sharpLuma,
      eyeOpenness: 0.9,
    });
    expect(turnedPitch.ok).toBe(false);
    expect(turnedPitch.warnings.some((w) => /pitch|tilt|level/i.test(w))).toBe(true);

    // Blurry face rejected
    const blurry = evaluateFaceQa({
      faceCount: 1,
      yawDeg: 0,
      pitchDeg: 0,
      rollDeg: 0,
      sharpness: blurScore,
      exposure: 128,
      eyeOpenness: 0.9,
    });
    expect(blurry.ok).toBe(false);
    expect(blurry.warnings.some((w) => /blur|sharp/i.test(w))).toBe(true);

    // Exposure extremes rejected
    const dark = evaluateFaceQa({
      faceCount: 1,
      yawDeg: 0,
      pitchDeg: 0,
      rollDeg: 0,
      sharpness: 150,
      exposure: 35,
      eyeOpenness: 0.9,
    });
    expect(dark.ok).toBe(false);
    expect(dark.warnings.some((w) => /dark|exposure|light/i.test(w))).toBe(true);

    const blownOut = evaluateFaceQa({
      faceCount: 1,
      yawDeg: 0,
      pitchDeg: 0,
      rollDeg: 0,
      sharpness: 150,
      exposure: 235,
      eyeOpenness: 0.9,
    });
    expect(blownOut.ok).toBe(false);
    expect(blownOut.warnings.some((w) => /bright|overexpos|exposure|light/i.test(w))).toBe(true);

    // Zero or multiple faces rejected
    expect(
      evaluateFaceQa({
        faceCount: 0,
        yawDeg: 0,
        pitchDeg: 0,
        rollDeg: 0,
        sharpness: 200,
        exposure: 128,
        eyeOpenness: 1,
      }).checks.singleFace
    ).toBe(false);
    expect(
      evaluateFaceQa({
        faceCount: 2,
        yawDeg: 0,
        pitchDeg: 0,
        rollDeg: 0,
        sharpness: 200,
        exposure: 128,
        eyeOpenness: 1,
      }).ok
    ).toBe(false);

    // Head pose extraction from column-major 4x4 matrix
    const pose = extractHeadPoseDeg(makeEulerRotationMatrix(15, -6, 4));
    expect(pose.yawDeg).toBeCloseTo(15, 1);
    expect(pose.pitchDeg).toBeCloseTo(-6, 1);
    expect(pose.rollDeg).toBeCloseTo(4, 1);

    // Full analyzeFaceImage path using injected mock FaceLandmarker (verifying lazy load contract)
    const mockLandmarker = {
      detect: () => ({
        faceLandmarks: [
          [
            { x: 0.25, y: 0.2, z: 0, visibility: 1 },
            { x: 0.75, y: 0.8, z: 0, visibility: 1 },
          ],
        ],
        facialTransformationMatrixes: [
          { rows: 4, columns: 4, data: makeEulerRotationMatrix(22, 0, 0) },
        ],
        faceBlendshapes: [
          {
            headIndex: 0,
            headName: 'face',
            categories: [
              { categoryName: 'eyeBlinkLeft', score: 0.05, index: 0, displayName: '' },
              { categoryName: 'eyeBlinkRight', score: 0.05, index: 1, displayName: '' },
            ],
          },
        ],
      }),
      close: () => {},
    };

    const result = await analyzeFaceImage(sharpImage, {
      imageData: sharpImage,
      landmarker: mockLandmarker,
    });
    expect(result.ok).toBe(false);
    expect(result.checks.singleFace).toBe(true);
    expect(result.checks.yawDeg).toBeCloseTo(22, 1);
    expect(result.checks.sharpness).toBeGreaterThanOrEqual(80);
    expect(result.checks.eyeOpenness).toBeCloseTo(0.95, 2);
  });
});
