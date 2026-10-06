export const AMBIENT_BASE_DB = -28;
export const AMBIENT_SPEAKING_DUCK_DB = -10;
export const AMBIENT_DUCK_RAMP_S = 0.25;
export const WET_REVERB_MIX = 0.1;
export const DRY_MIX = 0.9;

function dbToLinear(db: number): number {
  return Math.pow(10, db / 20);
}

export function computeAmbientDuckGain(isSpeaking: boolean): number {
  const db = isSpeaking
    ? AMBIENT_BASE_DB + AMBIENT_SPEAKING_DUCK_DB
    : AMBIENT_BASE_DB;
  return dbToLinear(db);
}

/**
 * Lightweight Web Audio spatial room bus: 90% dry / 10% ConvolverNode IR,
 * subtle head-yaw StereoPannerNode, and -28 dB ambient bed ducked by -10 dB
 * over 250 ms while the twin speaks.
 */
export class SpatialRoomAudio {
  private readonly ctx: AudioContext;
  private readonly dryGain: GainNode;
  private readonly wetGain: GainNode;
  private readonly panner: StereoPannerNode | null;
  private readonly convolver: ConvolverNode | null;
  private readonly ambientGain: GainNode;
  private ambientSource: AudioBufferSourceNode | null = null;

  constructor(ctx: AudioContext) {
    this.ctx = ctx;
    this.dryGain = ctx.createGain();
    this.wetGain = ctx.createGain();
    this.dryGain.gain.value = DRY_MIX;
    this.wetGain.gain.value = WET_REVERB_MIX;

    this.panner =
      typeof ctx.createStereoPanner === 'function'
        ? ctx.createStereoPanner()
        : null;
    this.convolver =
      typeof ctx.createConvolver === 'function' ? ctx.createConvolver() : null;

    const destination = this.panner ?? ctx.destination;
    if (this.panner) {
      this.panner.connect(ctx.destination);
    }
    this.dryGain.connect(destination);
    if (this.convolver) {
      this.convolver.connect(this.wetGain);
      this.wetGain.connect(destination);
    }

    this.ambientGain = ctx.createGain();
    this.ambientGain.gain.value = computeAmbientDuckGain(false);
    this.ambientGain.connect(ctx.destination);
  }

  getInputNodes(): { dry: GainNode; wet: AudioNode } {
    return { dry: this.dryGain, wet: this.convolver ?? this.dryGain };
  }

  setSpeaking(isSpeaking: boolean): void {
    const target = computeAmbientDuckGain(isSpeaking);
    const now = this.ctx.currentTime;
    this.ambientGain.gain.cancelScheduledValues(now);
    this.ambientGain.gain.setValueAtTime(this.ambientGain.gain.value, now);
    this.ambientGain.gain.linearRampToValueAtTime(target, now + AMBIENT_DUCK_RAMP_S);
  }

  setYawDegrees(yawDeg: number): void {
    if (!this.panner) {
      return;
    }
    const pan = Math.max(-0.25, Math.min(0.25, yawDeg / 90));
    this.panner.pan.value = pan;
  }

  async loadImpulseResponse(url: string): Promise<void> {
    if (!this.convolver) {
      return;
    }
    const res = await fetch(url);
    if (!res.ok) {
      return;
    }
    const buf = await res.arrayBuffer();
    this.convolver.buffer = await this.ctx.decodeAudioData(buf);
  }

  async loadAmbientLoop(url: string): Promise<void> {
    const res = await fetch(url);
    if (!res.ok) {
      return;
    }
    const buf = await res.arrayBuffer();
    const decoded = await this.ctx.decodeAudioData(buf);
    this.stopAmbient();
    const src = this.ctx.createBufferSource();
    src.buffer = decoded;
    src.loop = true;
    src.connect(this.ambientGain);
    src.start(0);
    this.ambientSource = src;
  }

  stopAmbient(): void {
    if (this.ambientSource) {
      try {
        this.ambientSource.stop();
      } catch {
        // Already stopped.
      }
      this.ambientSource.disconnect();
      this.ambientSource = null;
    }
  }

  dispose(): void {
    this.stopAmbient();
    this.dryGain.disconnect();
    this.wetGain.disconnect();
    this.ambientGain.disconnect();
    this.convolver?.disconnect();
    this.panner?.disconnect();
  }
}
