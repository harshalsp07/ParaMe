/**
 * Living Memory Cinema coordinator: smoothly cross-fades 3D room splats or <1s SHARP
 * photo dioramas, interpolates SH2 relighting probes, and ducks CC0 ambient audio (-14 dB).
 */

export interface CinemaSceneCue {
  sceneId: string;
  spzUrl?: string | null;
  ambientLoopUrl?: string | null;
  crossfadeMs?: number;
  relightMs?: number;
}

export const DEFAULT_CINEMA_CROSSFADE_MS = 800;
export const DEFAULT_CINEMA_RELIGHT_MS = 600;
export const CINEMA_SPEAKING_DUCK_DB = -14;

export function dbToLinearGain(db: number): number {
  return Math.pow(10, db / 20);
}

export function normalizeCinemaCue(raw: CinemaSceneCue) {
  return {
    sceneId: raw.sceneId.trim() || 'warm_atelier',
    spzUrl: raw.spzUrl?.trim() || null,
    ambientLoopUrl: raw.ambientLoopUrl?.trim() || null,
    crossfadeMs: Math.max(150, Math.min(3000, raw.crossfadeMs ?? DEFAULT_CINEMA_CROSSFADE_MS)),
    relightMs: Math.max(150, Math.min(2000, raw.relightMs ?? DEFAULT_CINEMA_RELIGHT_MS)),
    speakingGain: dbToLinearGain(CINEMA_SPEAKING_DUCK_DB),
  };
}
