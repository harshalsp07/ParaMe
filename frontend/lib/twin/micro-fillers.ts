export const THINKING_FILLER_DELAY_MS = 700;
export const FAST_FILLER_DELAY_MS = 450;
export const FILLER_DUCK_MS = 35;

/**
 * Smoothly duck a Web Audio GainNode over 35 ms (exponential ramp) when live TTS
 * arrives mid-filler so transitions never clip or pop.
 */
export function duckGainNode(
  gainNode: { gain: { value: number; cancelScheduledValues?: (t: number) => void; setValueAtTime?: (v: number, t: number) => void; exponentialRampToValueAtTime?: (v: number, t: number) => void } },
  currentTimeS: number,
  targetGain: number = 0.0001,
  fadeMs: number = FILLER_DUCK_MS
): void {
  const safeTarget = Math.max(0.0001, targetGain);
  const startVal = Math.max(0.0001, gainNode.gain.value || 1.0);
  const endTime = currentTimeS + Math.max(0.005, fadeMs / 1000);
  gainNode.gain.cancelScheduledValues?.(currentTimeS);
  gainNode.gain.setValueAtTime?.(startVal, currentTimeS);
  if (typeof gainNode.gain.exponentialRampToValueAtTime === 'function') {
    gainNode.gain.exponentialRampToValueAtTime(safeTarget, endTime);
  } else {
    gainNode.gain.value = safeTarget;
  }
}

export const DEFAULT_MICRO_FILLERS: readonly string[] = [
  '/fillers/hmm.ogg',
  '/fillers/let_me_check.ogg',
  '/fillers/good_question.ogg',
  '/fillers/one_second.ogg',
] as const;

export interface MicroFillerSchedulerOptions {
  fillers?: readonly string[];
  delayMs?: number;
  onPlay: (fillerUrl: string, epoch: number) => void;
  getGainTarget?: () => { node: Parameters<typeof duckGainNode>[0]; currentTimeS: number } | null;
}

/**
 * Plays a short R2-cached creator-voice filler if THINKING exceeds 700 ms,
 * strictly gated on the active generation epoch so barge-ins cancel cleanly.
 */
export class MicroFillerScheduler {
  private readonly fillers: readonly string[];
  private readonly delayMs: number;
  private readonly onPlay: (fillerUrl: string, epoch: number) => void;
  private readonly getGainTarget?: MicroFillerSchedulerOptions['getGainTarget'];
  private timerId: ReturnType<typeof setTimeout> | null = null;
  private scheduledEpoch: number | null = null;
  private cursor = 0;

  constructor(options: MicroFillerSchedulerOptions) {
    this.fillers = options.fillers?.length ? options.fillers : DEFAULT_MICRO_FILLERS;
    this.delayMs = options.delayMs ?? THINKING_FILLER_DELAY_MS;
    this.onPlay = options.onPlay;
    this.getGainTarget = options.getGainTarget;
  }

  scheduleThinking(epoch: number): void {
    this.cancel();
    this.scheduledEpoch = epoch;
    this.timerId = setTimeout(() => {
      const targetEpoch = this.scheduledEpoch;
      this.timerId = null;
      if (targetEpoch !== epoch) {
        return;
      }
      const url = this.fillers[this.cursor % this.fillers.length];
      this.cursor += 1;
      this.onPlay(url, epoch);
    }, this.delayMs);
  }

  cancel(epoch?: number): void {
    if (epoch !== undefined && this.scheduledEpoch !== null && epoch !== this.scheduledEpoch) {
      return;
    }
    if (this.timerId !== null) {
      clearTimeout(this.timerId);
      this.timerId = null;
    }
    const target = this.getGainTarget?.();
    if (target) {
      duckGainNode(target.node, target.currentTimeS);
    }
    this.scheduledEpoch = null;
  }
}
