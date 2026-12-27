/**
 * Active Listening Engine consuming TinyUserEmotionEoT predictions (6-D emotion + VAD + EoT
 * + backchannel probability) while the visitor is speaking, eliminating the frozen-statue valley.
 */

export interface CompanionEotSnapshot {
  /** Probability visitor is speaking [0..1]. */
  vad: number;
  /** End-of-turn probability [0..1]. */
  eot: number;
  /** Backchannel cue probability [0..1]. */
  backchannel: number;
  /** 6-D emotion vector: [neutral, happy, sad, angry, surprised, thoughtful]. */
  emotion6d: readonly number[];
  timestampMs: number;
}

export interface ActiveListeningReaction {
  nodIntensity: number;
  browLift: number;
  smileMirror: number;
  triggerBackchannel: boolean;
  backchannelClipKey: string | null;
  eotHint: number;
  dominantEmotion: string;
}

const EMOTION_LABELS = ['neutral', 'happy', 'sad', 'angry', 'surprised', 'thoughtful'] as const;
const BACKCHANNEL_CLIPS = ['mm_hmm', 'yeah_got_it', 'right_right'] as const;

export class ActiveListeningEngine {
  private lastBackchannelMs = -10_000;
  private clipCursor = 0;
  private readonly cooldownMs: number;

  constructor(cooldownMs: number = 4200) {
    this.cooldownMs = Math.max(1500, cooldownMs);
  }

  evaluate(snap: CompanionEotSnapshot): ActiveListeningReaction {
    const vec = snap.emotion6d;
    let bestIdx = 0;
    let bestVal = -Infinity;
    for (let i = 0; i < Math.min(vec.length, EMOTION_LABELS.length); i += 1) {
      if (Number.isFinite(vec[i]) && vec[i] > bestVal) {
        bestVal = vec[i];
        bestIdx = i;
      }
    }
    const dominantEmotion = EMOTION_LABELS[bestIdx] ?? 'neutral';
    const happy = Math.max(0, Math.min(1, vec[1] ?? 0));
    const surprised = Math.max(0, Math.min(1, vec[4] ?? 0));
    const thoughtful = Math.max(0, Math.min(1, vec[5] ?? 0));
    const vad = Math.max(0, Math.min(1, snap.vad));
    const eot = Math.max(0, Math.min(1, snap.eot));
    const bc = Math.max(0, Math.min(1, snap.backchannel));

    const canBackchannel =
      vad >= 0.4 &&
      bc >= 0.72 &&
      eot < 0.75 &&
      snap.timestampMs - this.lastBackchannelMs >= this.cooldownMs;

    let backchannelClipKey: string | null = null;
    if (canBackchannel) {
      this.lastBackchannelMs = snap.timestampMs;
      backchannelClipKey = BACKCHANNEL_CLIPS[this.clipCursor % BACKCHANNEL_CLIPS.length];
      this.clipCursor += 1;
    }

    return {
      nodIntensity: canBackchannel ? 0.65 : Math.min(0.45, vad * 0.25 + bc * 0.3),
      browLift: Math.min(0.5, surprised * 0.45 + thoughtful * 0.22),
      // Mirror at 0.45x so warmth stays subtle and empathetic, never caricatured.
      smileMirror: Math.min(0.45, happy * 0.45),
      triggerBackchannel: canBackchannel,
      backchannelClipKey,
      eotHint: eot,
      dominantEmotion,
    };
  }
}
