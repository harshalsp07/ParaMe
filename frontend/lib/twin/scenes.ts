export type SceneId =
  | 'warm_atelier'
  | 'monsoon_studio'
  | 'golden_rooftop'
  | 'live_local_mirror';

export interface TwinSceneConfig {
  id: SceneId;
  label: string;
  description: string;
  backdropImageUrl: string;
  splatUrl: string | null;
  equirectUrl: string;
  videoFallbackUrl: string;
  irUrl: string;
  ambientLoopUrl: string;
  keyColorHex: string;
  rimTintHex: string;
  atmosphereShader: 'dust_motes' | 'rain_glass' | 'cloud_drift' | 'solar_mirror';
  parallaxFactor: number;
}

export const SCENES: readonly TwinSceneConfig[] = [
  {
    id: 'warm_atelier',
    label: 'Warm Atelier',
    description: 'Sunlit matte studio with drifting dust motes and soft small-room reverb.',
    backdropImageUrl: '/images/scenes/warm-atelier.webp',
    splatUrl: null,
    equirectUrl: '/images/scenes/warm-atelier.webp',
    videoFallbackUrl: '',
    irUrl: '/audio/scenes/small-room-ir.wav',
    ambientLoopUrl: '/audio/scenes/room-tone.ogg',
    keyColorHex: '#F5E6C8',
    rimTintHex: '#C8A27A',
    atmosphereShader: 'dust_motes',
    parallaxFactor: 0.35,
  },
  {
    id: 'monsoon_studio',
    label: 'Monsoon Studio',
    description: 'Moody evening room with gentle glass droplets, cozy IR, and soft rain.',
    backdropImageUrl: '/images/scenes/monsoon-studio.webp',
    splatUrl: null,
    equirectUrl: '/images/scenes/monsoon-studio.webp',
    videoFallbackUrl: '',
    irUrl: '/audio/scenes/cozy-ir.wav',
    ambientLoopUrl: '/audio/scenes/rain-soft.ogg',
    keyColorHex: '#E8DAC2',
    rimTintHex: '#C8A27A',
    atmosphereShader: 'rain_glass',
    parallaxFactor: 0.35,
  },
  {
    id: 'golden_rooftop',
    label: 'Horizon Terrace',
    description: 'Late-afternoon terrace with drifting clouds and soft open-air breeze.',
    backdropImageUrl: '/images/scenes/horizon-terrace.webp',
    splatUrl: null,
    equirectUrl: '/images/scenes/horizon-terrace.webp',
    videoFallbackUrl: '',
    irUrl: '/audio/scenes/terrace-ir.wav',
    ambientLoopUrl: '/audio/scenes/breeze-soft.ogg',
    keyColorHex: '#F0B429',
    rimTintHex: '#FF4A1C',
    atmosphereShader: 'cloud_drift',
    parallaxFactor: 0.35,
  },
  {
    id: 'live_local_mirror',
    label: 'Local Daylight',
    description: 'Commercial-safe client-side solar angle lighting matched to your clock.',
    backdropImageUrl: '/images/scenes/local-daylight.webp',
    splatUrl: null,
    equirectUrl: '/images/scenes/local-daylight.webp',
    videoFallbackUrl: '',
    irUrl: '/audio/scenes/small-room-ir.wav',
    ambientLoopUrl: '/audio/scenes/room-tone.ogg',
    keyColorHex: '#F2EFE6',
    rimTintHex: '#C8A27A',
    atmosphereShader: 'solar_mirror',
    parallaxFactor: 0.35,
  },
] as const;

export function getSceneById(id: string | null | undefined): TwinSceneConfig {
  const clean = (id ?? '').trim().toLowerCase();
  return SCENES.find((s) => s.id === clean) ?? SCENES[0];
}

export interface SolarLightingState {
  elevationDeg: number;
  ambientIntensity: number;
  keyColorHex: string;
  externalApiUsed: boolean;
}

/**
 * Pure client-side solar elevation approximation (zero external API calls,
 * fully commercial-safe without Open-Meteo free-tier license conflicts).
 */
export function computeSolarLightingState(
  now: Date = new Date(),
  latitudeDeg = 19.07
): SolarLightingState {
  const utcHours = now.getUTCHours() + now.getUTCMinutes() / 60;
  // Simple smooth solar arc peaking near 12:00 UTC adjusted roughly by lat scaling.
  const hourAngleRad = ((utcHours - 12) / 12) * Math.PI;
  const latFactor = Math.max(0.25, Math.cos((latitudeDeg * Math.PI) / 180));
  const elevationDeg = Math.round(Math.cos(hourAngleRad) * 72 * latFactor * 10) / 10;
  const daylight = Math.max(0, Math.sin(((elevationDeg + 12) / 90) * (Math.PI / 2)));
  const ambientIntensity = Math.round((0.18 + daylight * 0.62) * 100) / 100;
  const keyColorHex =
    elevationDeg < 0 ? '#C8A27A' : elevationDeg < 18 ? '#F0B429' : '#F2EFE6';

  return {
    elevationDeg,
    ambientIntensity,
    keyColorHex,
    externalApiUsed: false,
  };
}
