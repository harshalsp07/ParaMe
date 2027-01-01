import type { AnimatorHandle } from '@/components/twin/TwinStage';
import type { RoomBackdropMetadata } from '@/lib/api';
import type { AvatarAsset } from '@/lib/twin/renderer';
import { ARKIT_COUNT, ARKIT_NAMES } from '@/lib/twin/wasm-loader';

export const DEFAULT_STAGE_GLB_URL = '/models/default-avatar.glb';

export interface ParsedArkitTrack {
  fps: number;
  frames: Float32Array[];
  durationMs: number;
}

export interface ResolvedStageAvatar {
  asset: AvatarAsset;
  fallbackGlbUrl: string;
  roomBackdrop: RoomBackdropMetadata | null;
}

function sanitizeGlbUrl(url: string | null | undefined): string {
  if (!url || !url.trim() || url.includes('models.readyplayer.me')) {
    return DEFAULT_STAGE_GLB_URL;
  }
  return url.trim();
}

export function defaultStageAvatar(): ResolvedStageAvatar {
  return {
    asset: { kind: 'glb', url: DEFAULT_STAGE_GLB_URL },
    fallbackGlbUrl: DEFAULT_STAGE_GLB_URL,
    roomBackdrop: null,
  };
}

export async function fetchPublicStageAvatar(
  apiBase: string,
  handle: string
): Promise<ResolvedStageAvatar> {
  const cleanBase = apiBase.replace(/\/$/, '');
  const cleanHandle = handle.trim().toLowerCase();
  if (!cleanBase || !cleanHandle) {
    return defaultStageAvatar();
  }
  try {
    const res = await fetch(`${cleanBase}/api/avatars/${encodeURIComponent(cleanHandle)}`, {
      cache: 'no-store',
    });
    if (!res.ok) {
      return defaultStageAvatar();
    }
    const data = (await res.json()) as {
      active?: {
        kind?: string;
        url?: string | null;
        iris_url?: string | null;
        preview_url?: string | null;
      } | null;
      active_room_backdrop?: RoomBackdropMetadata | null;
      fallback_glb_url?: string | null;
    };
    const fallbackGlbUrl = sanitizeGlbUrl(data.fallback_glb_url);
    const active = data.active;
    if (active?.url && (active.kind === 'splat' || active.kind === 'glb')) {
      return {
        asset: {
          kind: active.kind,
          url: active.kind === 'glb' ? sanitizeGlbUrl(active.url) : active.url,
          ...(active.iris_url ? { irisUrl: active.iris_url } : {}),
          ...(active.preview_url ? { previewUrl: active.preview_url } : {}),
        },
        fallbackGlbUrl,
        roomBackdrop: data.active_room_backdrop ?? null,
      };
    }
    return {
      asset: { kind: 'glb', url: fallbackGlbUrl },
      fallbackGlbUrl,
      roomBackdrop: data.active_room_backdrop ?? null,
    };
  } catch {
    return defaultStageAvatar();
  }
}

function toFrameFloatArray(rawFrame: unknown): Float32Array | null {
  const out = new Float32Array(ARKIT_COUNT);
  if (Array.isArray(rawFrame)) {
    const len = Math.min(ARKIT_COUNT, rawFrame.length);
    for (let i = 0; i < len; i += 1) {
      const val = Number(rawFrame[i]);
      out[i] = Number.isFinite(val) ? Math.max(0, Math.min(1, val)) : 0;
    }
    return out;
  }
  if (rawFrame && typeof rawFrame === 'object') {
    const obj = rawFrame as Record<string, unknown>;
    for (let i = 0; i < ARKIT_COUNT; i += 1) {
      const val = Number(obj[ARKIT_NAMES[i]]);
      out[i] = Number.isFinite(val) ? Math.max(0, Math.min(1, val)) : 0;
    }
    return out;
  }
  return null;
}

export function parseArkitTrackPayload(raw: unknown): ParsedArkitTrack | null {
  let fps = 30;
  let rawFrames: unknown[] = [];

  if (Array.isArray(raw)) {
    rawFrames = raw;
  } else if (raw && typeof raw === 'object') {
    const obj = raw as { fps?: unknown; frames?: unknown };
    if (typeof obj.fps === 'number' && Number.isFinite(obj.fps) && obj.fps > 0 && obj.fps <= 120) {
      fps = obj.fps;
    }
    if (Array.isArray(obj.frames)) {
      rawFrames = obj.frames;
    }
  }

  const frames: Float32Array[] = [];
  for (const item of rawFrames) {
    const parsed = toFrameFloatArray(item);
    if (parsed) frames.push(parsed);
  }
  if (frames.length === 0) {
    return null;
  }
  return {
    fps,
    frames,
    durationMs: Math.round((frames.length / fps) * 1000),
  };
}

export function sampleArkitTrack(track: ParsedArkitTrack, timeMs: number, out60: Float32Array): number {
  const maxIdx = track.frames.length - 1;
  if (maxIdx < 0) return 0;
  const idx = Math.max(0, Math.min(maxIdx, Math.floor((timeMs / 1000) * track.fps)));
  const frame = track.frames[idx];
  for (let i = 0; i < ARKIT_COUNT; i += 1) {
    out60[i] = frame[i];
  }
  // Return jawOpen (index 24) as vocal energy proxy for VU / border glow.
  return Math.max(frame[24] ?? 0, (frame[43] ?? 0) * 0.4);
}

/**
 * Lightweight deterministic animator driving either recorded ARKit-52 frames
 * or smooth natural idle/speaking/listening motion without requiring WASM first.
 */
export function createStageAnimator(
  getState: () => {
    modeId: number;
    timeMs: number;
    playing: boolean;
    track: ParsedArkitTrack | null;
    phaseOffset?: number;
  }
): AnimatorHandle {
  let modeId = 0;
  let gazeX = 0;
  let gazeY = 0;
  let reducedMotion = false;

  return {
    set_mode(nextMode: number) {
      modeId = nextMode;
    },
    set_gaze_target(x: number, y: number) {
      gazeX = Math.max(-1, Math.min(1, x));
      gazeY = Math.max(-1, Math.min(1, y));
    },
    set_reduced_motion(enabled: boolean) {
      reducedMotion = enabled;
    },
    tick(nowMs: number, out60: Float32Array) {
      out60.fill(0);
      const state = getState();
      const effectiveMode = state.modeId ?? modeId;
      const offset = state.phaseOffset ?? 0;
      const t = nowMs / 1000 + offset;

      if (state.playing && state.track && state.track.frames.length > 0) {
        sampleArkitTrack(state.track, state.timeMs, out60);
      } else {
        // Periodic blink (~every 4.2s)
        const blinkCycle = t % 4.2;
        const blink =
          !reducedMotion && blinkCycle > 4.02 ? Math.sin(((blinkCycle - 4.02) / 0.18) * Math.PI) : 0;
        out60[8] = blink; // eyeBlinkLeft
        out60[9] = blink; // eyeBlinkRight

        if (effectiveMode === 3) {
          // Speaking: natural rhythmic jaw + warm smile + gentle brows
          const cadence =
            0.5 +
            0.35 * Math.sin(t * 7.2) +
            0.15 * Math.sin(t * 13.5);
          out60[24] = Math.max(0.04, Math.min(0.72, cadence * 0.52)); // jawOpen
          out60[43] = 0.24; // mouthSmileLeft
          out60[44] = 0.24; // mouthSmileRight
          out60[2] = Math.max(0, 0.12 + 0.08 * Math.sin(t * 2.1)); // browInnerUp
        } else if (effectiveMode === 1) {
          // Listening: attentive soft smile and occasional subtle nod
          out60[43] = 0.16;
          out60[44] = 0.16;
          out60[2] = 0.08;
        } else {
          // Idle presence
          out60[43] = 0.1;
          out60[44] = 0.1;
        }
      }

      if (!reducedMotion) {
        // Head pose channels [52..54] (yaw, pitch, roll in radians)
        const speakNod = effectiveMode === 3 ? Math.sin(t * 3.1) * 0.045 : effectiveMode === 1 ? Math.sin(t * 1.4) * 0.025 : 0;
        out60[52] = Math.sin(t * 0.55) * 0.03 + speakNod;
        out60[53] = gazeX * 0.22 + Math.sin(t * 0.37) * 0.04;
        out60[54] = Math.sin(t * 0.43) * 0.018;
        // Eye gaze [55..56]
        out60[55] = gazeX * 0.35;
        out60[56] = -gazeY * 0.25;
      }
    },
  };
}
