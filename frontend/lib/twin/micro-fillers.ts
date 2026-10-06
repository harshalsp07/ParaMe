export const THINKING_FILLER_DELAY_MS = 700;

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
}

/**
 * Plays a short R2-cached creator-voice filler if THINKING exceeds 700 ms,
 * strictly gated on the active generation epoch so barge-ins cancel cleanly.
 */
export class MicroFillerScheduler {
  private readonly fillers: readonly string[];
  private readonly delayMs: number;
  private readonly onPlay: (fillerUrl: string, epoch: number) => void;
  private timerId: ReturnType<typeof setTimeout> | null = null;
  private scheduledEpoch: number | null = null;
  private cursor = 0;

  constructor(options: MicroFillerSchedulerOptions) {
    this.fillers = options.fillers?.length ? options.fillers : DEFAULT_MICRO_FILLERS;
    this.delayMs = options.delayMs ?? THINKING_FILLER_DELAY_MS;
    this.onPlay = options.onPlay;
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
    this.scheduledEpoch = null;
  }
}
