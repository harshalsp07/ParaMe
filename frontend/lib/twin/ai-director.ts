/**
 * AI Director auto-cinematography camera cut planner driven by emotion cues & vocal energy peaks.
 */

export type ShotType = 'establishing' | 'medium_close' | 'hero_close' | 'orbit_reveal';

export interface CameraCue {
  tMs: number;
  shot: ShotType;
  fovDeg: number;
  dollyZ: number;
}

export interface DirectorInputPeak {
  tMs: number;
  energy: number;
  emotion?: string;
}

export function buildDirectorCameraScript(
  peaks: DirectorInputPeak[],
  durationMs: number
): CameraCue[] {
  const cues: CameraCue[] = [{ tMs: 0, shot: 'establishing', fovDeg: 42, dollyZ: 2.35 }];
  let lastCutMs = 0;
  for (const p of peaks) {
    if (p.tMs <= 0 || p.tMs >= durationMs || p.tMs - lastCutMs < 1400) {
      continue;
    }
    const excited = p.emotion === 'happy' || p.emotion === 'enthusiastic' || p.emotion === 'laugh';
    if (excited || p.energy >= 0.78) {
      cues.push({ tMs: p.tMs, shot: 'hero_close', fovDeg: 32, dollyZ: 1.55 });
      lastCutMs = p.tMs;
    } else if (p.energy >= 0.52) {
      cues.push({ tMs: p.tMs, shot: 'medium_close', fovDeg: 36, dollyZ: 1.85 });
      lastCutMs = p.tMs;
    }
  }
  if (durationMs >= 2800 && durationMs - lastCutMs >= 900) {
    cues.push({ tMs: Math.max(0, durationMs - 800), shot: 'orbit_reveal', fovDeg: 40, dollyZ: 2.15 });
  }
  return cues;
}
