export type NoiseMode = 'auto' | 'noisy_room' | 'push_to_talk';

export const NOISY_ROOM_THRESHOLD_DBFS = -34;
const SILENCE_DBFS = -100;

export function computeRmsDbfs(samples: Float32Array): number {
  if (!samples || samples.length === 0) {
    return SILENCE_DBFS;
  }
  let sumSq = 0;
  for (let i = 0; i < samples.length; i += 1) {
    const s = samples[i];
    sumSq += s * s;
  }
  const rms = Math.sqrt(sumSq / samples.length);
  if (!Number.isFinite(rms) || rms <= 1e-5) {
    return SILENCE_DBFS;
  }
  return Math.max(SILENCE_DBFS, 20 * Math.log10(rms));
}

export function recommendNoiseMode(ambientDbfs: number): NoiseMode {
  return ambientDbfs > NOISY_ROOM_THRESHOLD_DBFS ? 'noisy_room' : 'auto';
}

export function shouldDisableAutoGainControl(userAgent?: string): boolean {
  const ua = userAgent ?? (typeof navigator !== 'undefined' ? navigator.userAgent : '');
  return /iphone|ipad|ipod|android|mobile/i.test(ua);
}

export interface MicConstraintOptions {
  cloudBvcActive?: boolean;
  userAgent?: string;
}

export function buildMicConstraints(
  options: MicConstraintOptions = {}
): MediaTrackConstraints {
  const cloudBvcActive = Boolean(options.cloudBvcActive);
  const disableAgc = shouldDisableAutoGainControl(options.userAgent);
  return {
    echoCancellation: true,
    // Avoid client-side double denoising when LiveKit Cloud BVC is enabled.
    noiseSuppression: !cloudBvcActive,
    autoGainControl: !disableAgc,
  };
}

export async function probeAmbientNoiseFloor(
  stream: MediaStream,
  durationMs = 1500
): Promise<{ dbfs: number; recommendedMode: NoiseMode }> {
  if (typeof window === 'undefined' || typeof AudioContext === 'undefined') {
    return { dbfs: SILENCE_DBFS, recommendedMode: 'auto' };
  }
  const ctx = new AudioContext();
  try {
    const source = ctx.createMediaStreamSource(stream);
    const analyser = ctx.createAnalyser();
    analyser.fftSize = 512;
    source.connect(analyser);

    const buf = new Float32Array(analyser.fftSize);
    const readings: number[] = [];
    const started = performance.now();

    while (performance.now() - started < durationMs) {
      analyser.getFloatTimeDomainData(buf);
      readings.push(computeRmsDbfs(buf));
      await new Promise((resolve) => window.setTimeout(resolve, 100));
    }

    source.disconnect();
    analyser.disconnect();
    if (readings.length === 0) {
      return { dbfs: SILENCE_DBFS, recommendedMode: 'auto' };
    }
    const sorted = readings.slice().sort((a, b) => a - b);
    const p75 = sorted[Math.min(sorted.length - 1, Math.floor(sorted.length * 0.75))];
    return { dbfs: Math.round(p75 * 10) / 10, recommendedMode: recommendNoiseMode(p75) };
  } finally {
    void ctx.close().catch(() => {});
  }
}

export function subscribeAudioDeviceChanges(
  onDeviceChange: () => void
): () => void {
  if (
    typeof navigator === 'undefined' ||
    !navigator.mediaDevices ||
    typeof navigator.mediaDevices.addEventListener !== 'function'
  ) {
    return () => {};
  }
  navigator.mediaDevices.addEventListener('devicechange', onDeviceChange);
  return () => {
    navigator.mediaDevices.removeEventListener('devicechange', onDeviceChange);
  };
}
