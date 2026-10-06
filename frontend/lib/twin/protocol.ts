export type TwinStateEvent =
  | { type: 'mood'; mood: string; intensity: number }
  | { type: 'memory'; id: string; image_url: string | null; caption: string; date: string | null }
  | { type: 'photo'; id: string; image_url: string | null; caption: string; date: string | null }
  | { type: 'human_takeover_requested'; reason: string; session_id: string }
  | { type: 'avatar_state'; mode: 'idle' | 'listening' | 'thinking' | 'speaking' | 'singing' }
  | { type: 'audio_epoch_flush'; epoch: number }
  | { type: 'scene_switch'; scene_id: string; transition_ms?: number }
  | {
      type: 'show_card';
      card_id: string;
      card_type: 'photo' | 'repo' | 'code' | 'booking' | 'spotify' | 'link';
      payload: Record<string, unknown>;
      glance_deg?: number;
    }
  | { type: 'noise_mode_set'; mode: 'auto' | 'noisy_room' | 'push_to_talk' }
  | { type: 'ptt_gate'; active: boolean }
  | { type: 'echo_warning'; active: boolean }
  | { type: 'idle_prompt'; text: string }
  | { type: 'provenance_badge'; ai_generated: boolean; watermark_tier: string };

const VALID_CARD_TYPES = new Set(['photo', 'repo', 'code', 'booking', 'spotify', 'link']);
const VALID_MODES = new Set(['idle', 'listening', 'thinking', 'speaking', 'singing']);
const VALID_NOISE_MODES = new Set(['auto', 'noisy_room', 'push_to_talk']);

export function parseTwinStateMessage(raw: unknown): TwinStateEvent | null {
  if (!raw || typeof raw !== 'object') {
    return null;
  }
  const rec = raw as Record<string, unknown>;
  const type = typeof rec.type === 'string' ? rec.type : '';

  switch (type) {
    case 'mood':
      return {
        type: 'mood',
        mood: typeof rec.mood === 'string' ? rec.mood : 'neutral',
        intensity: typeof rec.intensity === 'number' && Number.isFinite(rec.intensity) ? rec.intensity : 0.6,
      };
    case 'memory':
    case 'photo':
      return {
        type,
        id: String(rec.id ?? ''),
        image_url: typeof rec.image_url === 'string' ? rec.image_url : null,
        caption: typeof rec.caption === 'string' ? rec.caption : '',
        date: typeof rec.date === 'string' ? rec.date : null,
      };
    case 'human_takeover_requested':
      return {
        type: 'human_takeover_requested',
        reason: typeof rec.reason === 'string' ? rec.reason : '',
        session_id: typeof rec.session_id === 'string' ? rec.session_id : '',
      };
    case 'avatar_state':
      if (typeof rec.mode === 'string' && VALID_MODES.has(rec.mode)) {
        return {
          type: 'avatar_state',
          mode: rec.mode as 'idle' | 'listening' | 'thinking' | 'speaking' | 'singing',
        };
      }
      return null;
    case 'audio_epoch_flush':
      if (typeof rec.epoch === 'number' && Number.isFinite(rec.epoch)) {
        return { type: 'audio_epoch_flush', epoch: Math.max(0, Math.floor(rec.epoch)) };
      }
      return null;
    case 'scene_switch':
      if (typeof rec.scene_id === 'string' && rec.scene_id.trim()) {
        return {
          type: 'scene_switch',
          scene_id: rec.scene_id.trim(),
          ...(typeof rec.transition_ms === 'number' ? { transition_ms: rec.transition_ms } : {}),
        };
      }
      return null;
    case 'show_card':
      if (typeof rec.card_type === 'string' && VALID_CARD_TYPES.has(rec.card_type)) {
        return {
          type: 'show_card',
          card_id: String(rec.card_id ?? ''),
          card_type: rec.card_type as 'photo' | 'repo' | 'code' | 'booking' | 'spotify' | 'link',
          payload:
            rec.payload && typeof rec.payload === 'object'
              ? (rec.payload as Record<string, unknown>)
              : {},
          ...(typeof rec.glance_deg === 'number' ? { glance_deg: rec.glance_deg } : {}),
        };
      }
      return null;
    case 'noise_mode_set':
      if (typeof rec.mode === 'string' && VALID_NOISE_MODES.has(rec.mode)) {
        return {
          type: 'noise_mode_set',
          mode: rec.mode as 'auto' | 'noisy_room' | 'push_to_talk',
        };
      }
      return null;
    case 'ptt_gate':
      return { type: 'ptt_gate', active: Boolean(rec.active) };
    case 'echo_warning':
      return { type: 'echo_warning', active: Boolean(rec.active ?? true) };
    case 'idle_prompt':
      return { type: 'idle_prompt', text: typeof rec.text === 'string' ? rec.text : '' };
    case 'provenance_badge':
      return {
        type: 'provenance_badge',
        ai_generated: Boolean(rec.ai_generated ?? true),
        watermark_tier: typeof rec.watermark_tier === 'string' ? rec.watermark_tier : 'disclosure_only',
      };
    default:
      return null;
  }
}
