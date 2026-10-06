export interface RimLightingUniforms {
  uRimLeftColor: string;
  uRimRightColor: string;
  uRimLeftIntensity: number;
  uRimRightIntensity: number;
}

export const RIM_MIN_INTENSITY = 0.06;
export const RIM_MAX_INTENSITY = 0.12;
export const RELIGHT_SAMPLE_INTERVAL_MS = 500;

function clampRim(value: number): number {
  if (!Number.isFinite(value)) {
    return RIM_MIN_INTENSITY;
  }
  return (
    Math.round(
      Math.max(RIM_MIN_INTENSITY, Math.min(RIM_MAX_INTENSITY, value)) * 1000
    ) / 1000
  );
}

/**
 * Computes warm-clamped CALIPER edge rim lights from a tiny 16x8 RGBA frame.
 * Never tints toward banned cool neon blues/purples.
 */
export function computeEdgeRimLighting(
  rgba: Uint8ClampedArray,
  width = 16,
  height = 8
): RimLightingUniforms {
  const half = Math.max(1, Math.floor(width / 2));
  let leftSum = 0;
  let rightSum = 0;
  let leftCount = 0;
  let rightCount = 0;

  for (let y = 0; y < height; y += 1) {
    for (let x = 0; x < width; x += 1) {
      const idx = (y * width + x) * 4;
      if (idx + 2 >= rgba.length) {
        continue;
      }
      const lum = (0.2126 * rgba[idx] + 0.7152 * rgba[idx + 1] + 0.0722 * rgba[idx + 2]) / 255;
      if (x < half) {
        leftSum += lum;
        leftCount += 1;
      } else {
        rightSum += lum;
        rightCount += 1;
      }
    }
  }

  const leftLum = leftCount > 0 ? leftSum / leftCount : 0;
  const rightLum = rightCount > 0 ? rightSum / rightCount : 0;
  const span = RIM_MAX_INTENSITY - RIM_MIN_INTENSITY;

  return {
    uRimLeftColor: leftLum > 0.6 ? '#F5E6C8' : '#C8A27A',
    uRimRightColor: rightLum > 0.6 ? '#F5E6C8' : '#C8A27A',
    uRimLeftIntensity: clampRim(RIM_MIN_INTENSITY + leftLum * span),
    uRimRightIntensity: clampRim(RIM_MIN_INTENSITY + rightLum * span),
  };
}
