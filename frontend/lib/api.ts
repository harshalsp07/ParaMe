import type { PhonemeEvent } from '@/lib/twin/voice-bus';
import {
  getTurnstileSiteKey,
  getTurnstileToken,
  TURNSTILE_CLIENT_ERROR_MESSAGE,
} from '@/lib/turnstile';

export const API_BASE =
  typeof window !== 'undefined'
    ? process.env.NEXT_PUBLIC_API_URL || 'https://api.harshalsp.com'
    : process.env.API_BASE_URL || 'https://api.harshalsp.com';

const VOICE_WARM_CLIENT_DEBOUNCE_MS = 5 * 60 * 1000;
const lastWarmByHandle = new Map<string, number>();

export function resetVoiceWarmDebounceForTests(): void {
  lastWarmByHandle.clear();
}

async function request<T>(
  path: string,
  options: RequestInit = {}
): Promise<{ data: T | null; error: string | null }> {
  try {
    const res = await fetch(`${API_BASE}${path}`, {
      ...options,
      headers: {
        'Content-Type': 'application/json',
        ...options.headers,
      },
    });

    if (!res.ok) {
      const text = await res.text();
      return { data: null, error: text || `HTTP ${res.status}` };
    }

    const data = (await res.json()) as T;
    return { data, error: null };
  } catch (err) {
    return {
      data: null,
      error: err instanceof Error ? err.message : 'Network error',
    };
  }
}

export interface Persona {
  id: string;
  handle: string;
  display_name: string;
  bio: string;
  system_prompt: string;
  avatar_glb_url: string;
  avatar_provider?: string | null;
  voice_provider?: string | null;
  voice_config: Record<string, unknown>;
  traits: Record<string, unknown>;
  social_links?: Record<string, unknown> | null;
  is_public: boolean;
}

export interface AvatarActiveMetadata {
  id: string;
  kind: 'splat' | 'glb';
  url: string | null;
  iris_url: string | null;
  preview_url: string | null;
  version: number;
  look_name?: string | null;
  c2pa_sha256?: string | null;
}

export interface RoomBackdropMetadata {
  id: string;
  name: string;
  format: 'sog' | 'spz';
  splat_url: string;
}

export interface AvatarMetadataResponse {
  active: AvatarActiveMetadata | null;
  active_room_backdrop?: RoomBackdropMetadata | null;
  fallback_glb_url: string | null;
  versions_count: number;
}

export interface ChatMemory {
  id?: string;
  image_url?: string | null;
  media_url?: string | null;
  caption?: string;
  narrative_text?: string;
  date?: string | null;
}

export interface MemoryRecord {
  id: string;
  image_url: string | null;
  caption: string;
  date: string | null;
}

export interface ChatResponse {
  reply: string;
  memories: ChatMemory[];
  mood: string;
  session_id?: string;
}

export interface ChatStreamRequest {
  persona_handle: string;
  message: string;
  channel?: string;
  session_id?: string | null;
  history?: Array<{ role: string; content: string }>;
  speak?: boolean;
}

export type StreamEvent =
  | {
      type: 'meta';
      trace_id: string;
      resolved_mode: string;
      rag_ms?: number;
      provider?: string;
    }
  | { type: 'token'; t: string }
  | { type: 'mood'; mood: string; intensity: number }
  | { type: 'memory'; id: string; image_url: string | null; caption: string; date: string | null }
  | {
      type: 'sentence';
      i: number;
      text: string;
      audio_b64?: string;
      media_type?: string;
      tier?: string;
      phonemes?: PhonemeEvent[];
      cached?: boolean;
      tts_error?: string;
    }
  | {
      type: 'flywheel_offer';
      question_draft: string;
      prompt: string;
    }
  | {
      type: 'done';
      session_id: string;
      provider?: string;
      timings_ms?: Record<string, number>;
    }
  | { type: 'error'; detail: string };

export interface LivekitTokenResponse {
  token: string;
  room_name: string;
  session_id?: string;
  livekit_url: string;
  livekit_mode?: string;
  avatar_glb_url: string;
  display_name: string;
  bio: string | null;
}

export interface VoiceWarmResponse {
  tier: string;
  warming: boolean;
}

export interface PublicMetricsResponse {
  sample_count: number;
  p50_ms: number | null;
  p95_ms: number | null;
}

export interface BudgetMetricsResponse {
  provider: string;
  scope?: 'deployment_shared' | 'restricted' | 'none' | string;
  spent_cents: number | null;
  cap_cents: number | null;
  pct: number | null;
  persona_handle: string | null;
  counts: {
    conversations: number;
    songs: number;
    memories: number;
  };
}

export interface CreatePersonaRequest {
  handle: string;
  display_name?: string;
  bio?: string;
  system_prompt?: string;
  avatar_glb_url?: string;
  is_public?: boolean;
  voice_config?: Record<string, unknown>;
  traits?: Record<string, unknown>;
  social_links?: Record<string, unknown>;
}

export interface CreatePersonaResponse {
  status: string;
  id: string;
  handle: string;
}

export type MemoryType =
  | 'world_fact'
  | 'experience'
  | 'belief'
  | 'boundary'
  | 'value'
  | 'preference'
  | 'qa_pair'
  | 'summary';

export interface MemoryExplain {
  vector_rank: number | null;
  fts_rank: number | null;
  rrf_score: number | null;
  retention_score: number;
  rerank_score: number | null;
  via_edge: string | null;
}

export interface MemoryItem {
  id: string;
  image_url: string | null;
  media_url: string | null;
  caption: string;
  narrative_text: string;
  source_type: string;
  memory_type?: MemoryType | string;
  episode_summary?: string | null;
  foresight_note?: string | null;
  entity_tags?: string[];
  visibility?: 'public' | 'owner_only' | string;
  is_pinned?: boolean;
  salience?: number;
  confidence?: number;
  stability_days?: number;
  recall_count?: number;
  retention_score?: number;
  scene_id?: string | null;
  superseded_by?: string | null;
  valid_from?: string | null;
  valid_until?: string | null;
  metadata: Record<string, unknown>;
  date: string | null;
  score?: number;
  explain?: MemoryExplain;
}

export interface MemoryListResponse {
  memories: MemoryItem[];
  count: number;
  explain_summary?: {
    rewritten_query: string;
    is_low_confidence: boolean;
    max_score: number;
    graph_expanded_count: number;
  };
}

export interface MemoryListOptions {
  q?: string;
  memory_type?: string;
  tag?: string;
  scene_id?: string;
  as_of?: string;
  include_owner_only?: boolean;
  include_expired?: boolean;
  explain?: boolean;
  limit?: number;
  token?: string | null;
}

export interface MemoryScene {
  id: string;
  title: string;
  summary: string;
  entity_tags: string[];
  member_count: number;
  updated_at: string | null;
}

export interface MemoryGraphNode {
  id: string;
  label: string;
  memory_type: string;
  is_pinned: boolean;
  salience: number;
  entity_tags: string[];
  visibility: string;
  expired: boolean;
}

export interface MemoryGraphEdge {
  id: string;
  source: string;
  target: string;
  relation: string;
  expired: boolean;
}

export interface MemoryGraphResponse {
  nodes: MemoryGraphNode[];
  edges: MemoryGraphEdge[];
}

export interface MemCellDraftPayload {
  narrative_text: string;
  memory_type?: string;
  episode_summary?: string | null;
  foresight_note?: string | null;
  entity_tags?: string[];
  visibility?: 'public' | 'owner_only';
  is_pinned?: boolean;
  salience?: number;
  supersedes_tag?: string | null;
  review_days?: number | null;
}

export interface ReflectResponse {
  question: string;
  synthesis: string;
  evidence_count: number;
  citations: Array<{
    id: string;
    snippet: string;
    memory_type?: string;
    score?: number;
  }>;
  uncertain?: boolean;
}

export interface ConsolidatePreviewResponse {
  dry_run: boolean;
  proposed_scenes: Array<{
    title: string;
    summary: string;
    entity_tags: string[];
    member_count: number;
    member_ids: string[];
  }>;
  duplicate_candidates: Array<{
    keep_id: string;
    duplicate_id: string;
    similarity: number;
    keep_excerpt: string;
    duplicate_excerpt: string;
  }>;
  decay_candidates: Array<{
    id: string;
    memory_type: string;
    retention_score: number;
    salience: number;
    excerpt: string;
  }>;
  applied: {
    scenes_created: number;
    merged: number;
    expired: number;
  };
}

export interface InterviewChapterMeta {
  id: string;
  label: string;
  goal?: string;
  description?: string;
}

export interface InterviewPrompt {
  id: string;
  chapter: string;
  kind: 'open' | 'dilemma' | 'cadence' | 'boundary';
  question: string;
  default_type?: string;
  default_pinned?: boolean;
  default_visibility?: 'public' | 'owner_only';
  suggest_review_days?: number | null;
  option_a?: string | null;
  option_b?: string | null;
}

export interface InterviewCoverage {
  chapters: Record<
    string,
    { label: string; answered: number; total: number; percent: number }
  >;
  answered_total: number;
  prompts_total: number;
  percent_total: number;
}

export interface InterviewAnswerRecord {
  id: string;
  chapter: string;
  question_id: string;
  question_kind: string;
  question_text: string;
  answer_text: string;
  visibility: string;
  created_at: string | null;
}

export interface InterviewSession {
  id: string;
  mode: 'quick' | 'deep' | 'drilldown' | 'pulse';
  status: string;
  coverage: InterviewCoverage;
  answers: InterviewAnswerRecord[];
  next_prompt: InterviewPrompt | null;
  synthesized_prompt?: string | null;
  updated_at?: string | null;
}

export interface InterviewSynthesizeResponse {
  current_prompt: string;
  proposed_prompt: string;
  current_traits: Record<string, number>;
  proposed_traits: Record<string, number>;
  pinned_core_values: string[];
  boundaries: string[];
  changes_summary: string[];
  sanity_test?: {
    question: string;
    before: string;
    after: string;
  };
}

export interface FlywheelQuestion {
  id: string;
  question: string;
  max_rag_score: number;
  status: 'open' | 'answered' | 'dismissed';
  answer_text: string | null;
  created_at: string | null;
}

export interface FlywheelListResponse {
  questions: FlywheelQuestion[];
  counts: {
    open: number;
    answered: number;
    dismissed: number;
  };
}

export interface FlywheelAskRequest {
  persona_handle: string;
  question: string;
  turnstile_token?: string;
  visitor_id?: string;
}

export interface FlywheelAskResponse {
  status: 'queued' | 'already_queued';
  question_id: string;
  display_name: string;
}

export interface LyricWordTiming {
  word?: string;
  text?: string;
  line?: string;
  start_ms?: number;
  end_ms?: number;
  start?: number;
  end?: number;
  start_s?: number;
  end_s?: number;
}

export interface SongRecord {
  id: string;
  persona_id?: string | null;
  persona_handle?: string | null;
  title: string | null;
  lyrics: string | null;
  lyric_timings: LyricWordTiming[];
  prompt?: Record<string, unknown>;
  mix_url: string | null;
  vocals_url: string | null;
  expressions_url: string | null;
  cover_url: string | null;
  duration_s: number | null;
  provider?: string | null;
  status: string;
  plays: number;
  created_at?: string | null;
  job_id?: string | null;
  job_stage?: string | null;
  job_progress?: number | null;
  error_code?: string | null;
  error_hint?: string | null;
}

export interface CreateSongRequest {
  persona_handle: string;
  mood: string;
  genre: string;
  topic: string;
  duration_s: number;
}

export interface CreateSongResult {
  status: number;
  code?: string;
  data: { song: SongRecord; job_id?: string; cached: boolean } | null;
  error: string | null;
}

export interface JobStatusRecord {
  id: string;
  persona_id: string | null;
  type: string;
  status: 'queued' | 'running' | 'completed' | 'failed' | string;
  progress: number;
  stage: string | null;
  result: Record<string, unknown> | null;
  error: string | null;
  error_code?: string | null;
  error_hint?: string | null;
  created_at: string | null;
  updated_at: string | null;
}

export interface JobTrackOptions {
  token?: string | null;
  getToken?: () => Promise<string | null>;
  maxSseRetries?: number;
  pollIntervalMs?: number;
  maxPollDurationMs?: number;
}

export type JobStreamEvent =
  | { type: 'stage'; job_id: string; stage: string }
  | {
      type: 'progress';
      job_id: string;
      status: string;
      stage: string;
      progress: number;
      result?: Record<string, unknown> | null;
    }
  | {
      type: 'done';
      job_id: string;
      status: string;
      stage?: string;
      progress?: number;
      result?: Record<string, unknown> | null;
    }
  | {
      type: 'error';
      job_id?: string;
      status?: string;
      stage?: string;
      error: string;
      error_code?: string | null;
      error_hint?: string | null;
    };

function parseSseFrame(
  rawFrame: string
): { event: string; data: string } | null {
  const lines = rawFrame.split(/\r?\n/);
  let eventName = 'message';
  const dataLines: string[] = [];

  for (const line of lines) {
    if (!line || line.startsWith(':')) {
      continue;
    }
    const colonIdx = line.indexOf(':');
    const field = colonIdx === -1 ? line : line.slice(0, colonIdx);
    const rawValue = colonIdx === -1 ? '' : line.slice(colonIdx + 1);
    const value = rawValue.startsWith(' ') ? rawValue.slice(1) : rawValue;

    if (field === 'event') {
      eventName = value.trim();
    } else if (field === 'data') {
      dataLines.push(value);
    }
  }

  if (dataLines.length === 0) {
    return null;
  }
  return { event: eventName, data: dataLines.join('\n') };
}

async function consumeSseStream(
  body: ReadableStream<Uint8Array>,
  onFrame: (event: string, data: string) => void
): Promise<void> {
  const reader = body.getReader();
  const decoder = new TextDecoder();
  let buffer = '';

  const flushFrames = (finalFlush: boolean) => {
    while (true) {
      const match = buffer.match(/\r?\n\r?\n/);
      if (!match || match.index === undefined) {
        break;
      }
      const rawFrame = buffer.slice(0, match.index);
      buffer = buffer.slice(match.index + match[0].length);
      const parsed = parseSseFrame(rawFrame);
      if (parsed) {
        onFrame(parsed.event, parsed.data);
      }
    }
    if (finalFlush && buffer.trim().length > 0) {
      const parsed = parseSseFrame(buffer);
      buffer = '';
      if (parsed) {
        onFrame(parsed.event, parsed.data);
      }
    }
  };

  try {
    while (true) {
      const { value, done } = await reader.read();
      if (done) {
        buffer += decoder.decode();
        flushFrames(true);
        break;
      }
      buffer += decoder.decode(value, { stream: true });
      flushFrames(false);
    }
  } finally {
    try {
      reader.releaseLock();
    } catch {
      // Reader already released.
    }
  }
}

export function toStreamEvent(eventName: string, rawJson: string): StreamEvent | null {
  let payload: Record<string, unknown>;
  try {
    const parsed = JSON.parse(rawJson);
    if (!parsed || typeof parsed !== 'object') {
      return null;
    }
    payload = parsed as Record<string, unknown>;
  } catch {
    return null;
  }

  switch (eventName) {
    case 'meta':
      return {
        type: 'meta',
        trace_id: String(payload.trace_id ?? ''),
        resolved_mode: String(payload.resolved_mode ?? 'natural'),
        ...(typeof payload.rag_ms === 'number' ? { rag_ms: payload.rag_ms } : {}),
        ...(typeof payload.provider === 'string' ? { provider: payload.provider } : {}),
      };
    case 'token':
      return { type: 'token', t: typeof payload.t === 'string' ? payload.t : '' };
    case 'mood':
      return {
        type: 'mood',
        mood: typeof payload.mood === 'string' ? payload.mood : 'neutral',
        intensity: typeof payload.intensity === 'number' ? payload.intensity : 0.6,
      };
    case 'memory':
      return {
        type: 'memory',
        id: String(payload.id ?? ''),
        image_url: typeof payload.image_url === 'string' ? payload.image_url : null,
        caption: typeof payload.caption === 'string' ? payload.caption : '',
        date: typeof payload.date === 'string' ? payload.date : null,
      };
    case 'sentence':
      return {
        type: 'sentence',
        i: typeof payload.i === 'number' ? payload.i : 0,
        text: typeof payload.text === 'string' ? payload.text : '',
        ...(typeof payload.audio_b64 === 'string' ? { audio_b64: payload.audio_b64 } : {}),
        ...(typeof payload.media_type === 'string' ? { media_type: payload.media_type } : {}),
        ...(typeof payload.tier === 'string' ? { tier: payload.tier } : {}),
        ...(Array.isArray(payload.phonemes)
          ? { phonemes: payload.phonemes as PhonemeEvent[] }
          : {}),
        ...(typeof payload.cached === 'boolean' ? { cached: payload.cached } : {}),
        ...(typeof payload.tts_error === 'string' ? { tts_error: payload.tts_error } : {}),
      };
    case 'flywheel_offer': {
      const questionDraft =
        typeof payload.question_draft === 'string'
          ? payload.question_draft.trim()
          : '';
      if (!questionDraft) {
        return null;
      }
      const prompt =
        typeof payload.prompt === 'string' ? payload.prompt.trim() : '';
      return {
        type: 'flywheel_offer',
        question_draft: questionDraft,
        prompt,
      };
    }
    case 'done':
      return {
        type: 'done',
        session_id: typeof payload.session_id === 'string' ? payload.session_id : '',
        ...(typeof payload.provider === 'string' ? { provider: payload.provider } : {}),
        ...(payload.timings_ms && typeof payload.timings_ms === 'object'
          ? { timings_ms: payload.timings_ms as Record<string, number> }
          : {}),
      };
    case 'error':
      return {
        type: 'error',
        detail:
          typeof payload.detail === 'string'
            ? payload.detail
            : 'Unable to generate a response right now.',
      };
    default:
      return null;
  }
}

function toJobStreamEvent(eventName: string, rawJson: string): JobStreamEvent | null {
  let payload: Record<string, unknown>;
  try {
    const parsed = JSON.parse(rawJson);
    if (!parsed || typeof parsed !== 'object') {
      return null;
    }
    payload = parsed as Record<string, unknown>;
  } catch {
    return null;
  }

  switch (eventName) {
    case 'stage':
      return {
        type: 'stage',
        job_id: String(payload.job_id ?? ''),
        stage: typeof payload.stage === 'string' ? payload.stage : 'running',
      };
    case 'progress':
      return {
        type: 'progress',
        job_id: String(payload.job_id ?? ''),
        status: typeof payload.status === 'string' ? payload.status : 'running',
        stage: typeof payload.stage === 'string' ? payload.stage : 'running',
        progress: typeof payload.progress === 'number' ? payload.progress : 0,
        result:
          payload.result && typeof payload.result === 'object'
            ? (payload.result as Record<string, unknown>)
            : null,
      };
    case 'done':
      return {
        type: 'done',
        job_id: String(payload.job_id ?? ''),
        status: typeof payload.status === 'string' ? payload.status : 'completed',
        ...(typeof payload.stage === 'string' ? { stage: payload.stage } : {}),
        ...(typeof payload.progress === 'number' ? { progress: payload.progress } : {}),
        result:
          payload.result && typeof payload.result === 'object'
            ? (payload.result as Record<string, unknown>)
            : null,
      };
    case 'error':
      return {
        type: 'error',
        ...(payload.job_id ? { job_id: String(payload.job_id) } : {}),
        ...(typeof payload.status === 'string' ? { status: payload.status } : {}),
        ...(typeof payload.stage === 'string' ? { stage: payload.stage } : {}),
        error:
          typeof payload.error === 'string'
            ? payload.error
            : typeof payload.detail === 'string'
              ? payload.detail
              : 'Job failed.',
        error_code:
          typeof payload.error_code === 'string' ? payload.error_code : null,
        error_hint:
          typeof payload.error_hint === 'string' ? payload.error_hint : null,
      };
    default:
      return null;
  }
}

export type TakeKind = 'consent' | 'speech' | 'singing';

export interface VoicePromptItem {
  id: string;
  text: string;
}

export interface VoiceInterviewPromptItem extends VoicePromptItem {
  topic: string;
  target_seconds: number;
  coach_tip: string;
}

export interface VoiceScriptResponse {
  consent_template: string;
  interview_prompts?: VoiceInterviewPromptItem[];
  speech_prompts: VoicePromptItem[];
  singing_prompts: VoicePromptItem[];
  counts: {
    interview?: number;
    speech: number;
    singing: number;
    consent: number;
  };
  recommendations: {
    min_speech_seconds: number;
    recommended_speech_seconds: number;
    recommended_max_speech_seconds: number;
    min_singing_seconds_for_rvc: number;
  };
}

export interface VoiceTakePresignRequest {
  handle: string;
  prompt_id: string;
  kind: TakeKind;
}

export interface VoiceTakePresignResponse {
  upload_url: string;
  r2_key: string;
  bucket: string;
  content_type: string;
  expires_s: number;
}

export interface VoiceTakeConfirmRequest {
  handle: string;
  prompt_id: string;
  kind: TakeKind;
  r2_key: string;
  duration_s: number;
  rms_db: number;
  peak_db: number;
  noise_floor_db: number;
}

export interface VoiceTakeConfirmResponse {
  id: string;
  prompt_id: string;
  kind: TakeKind;
  r2_key: string;
  duration_s: number;
  rms_db: number;
  peak_db: number;
  noise_floor_db: number;
  accepted: boolean;
  created_at: string | null;
}

export interface VoiceTrainResponse {
  job_id: string;
  version: number;
  speech_duration_s: number;
  singing_duration_s: number;
  rvc_eligible: boolean;
  recommended_speech_seconds: number;
  recommendation: string | null;
}

export interface VoiceModelRecord {
  id: string;
  tier: 't1_ref' | 't2_piper' | 'rvc' | 'seed_vc_ref' | string;
  provider: string;
  version: number;
  r2_key: string;
  ref_id: string | null;
  status: string | null;
  metrics: Record<string, unknown>;
  preview_url: string | null;
  preview_urls: { a?: string; b?: string };
  active: boolean;
  created_at: string | null;
}

export interface VoiceModelsResponse {
  handle: string;
  active_voice_version: number;
  models: VoiceModelRecord[];
}

export interface VoiceActivateResponse {
  status: string;
  model_id: string;
  handle: string;
  active_voice_version: number;
}

export interface AvatarUploadRequest {
  handle: string;
  content_type: 'image/jpeg' | 'image/png' | 'image/webp';
  content_length?: number;
}

export interface AvatarUploadResponse {
  photo_key: string;
  upload_url: string;
  expires_s: number;
  max_bytes: number;
}

export interface AvatarBuildRequest {
  handle: string;
  photo_key: string;
  mode?: string;
  bundle_key?: string;
  look_name?: string;
  c2pa_sha256?: string;
}

export interface AvatarBuildResponse {
  job_id: string;
  avatar_id: string;
  version: number;
}

export interface AvatarPublishResponse {
  avatar_id: string;
  handle: string;
  version: number;
  kind: 'splat' | 'glb' | string;
  status: string;
}

export interface AvatarVersionItem {
  id: string;
  version: number;
  kind: 'splat' | 'glb';
  status: 'queued' | 'building' | 'ready' | 'failed' | string;
  is_active: boolean;
  url: string | null;
  iris_url: string | null;
  preview_url: string | null;
  metrics: Record<string, unknown>;
  job_id?: string | null;
  job_stage?: string | null;
  job_progress?: number | null;
  error_code?: string | null;
  error_hint?: string | null;
  created_at: string | null;
}

export interface AvatarDirectUploadResponse {
  photo_key: string;
  bytes: number;
  content_type: string;
}

export interface AvatarVersionsResponse {
  handle: string;
  active_avatar_id: string | null;
  fallback_glb_url: string | null;
  versions: AvatarVersionItem[];
}

export function selectVoiceAbModels(models: VoiceModelRecord[]): {
  t1Model: VoiceModelRecord | null;
  t1Url: string | null;
  t2Model: VoiceModelRecord | null;
  t2Url: string | null;
} {
  // Backend sorts ORDER BY version DESC, tier ASC, where 'seed_vc_ref' < 't1_ref'.
  // Always prefer spoken t1_ref over singing seed_vc_ref for A/B speech comparison.
  const t1Model =
    models.find((m) => m.tier === 't1_ref') ??
    models.find((m) => m.tier === 'seed_vc_ref') ??
    null;
  const t1Url = t1Model?.preview_urls?.a || t1Model?.preview_url || null;

  // Never fall back to t2Model.preview_url because it presigns model.onnx (non-playable binary).
  const t2Model = models.find((m) => m.tier === 't2_piper') ?? null;
  const t2Url = t2Model?.preview_urls?.b || t2Model?.preview_urls?.a || null;

  return { t1Model, t1Url, t2Model, t2Url };
}

function authHeaders(token?: string | null): HeadersInit {
  return token ? { Authorization: `Bearer ${token}` } : {};
}

export function uploadBlobWithProgress(
  uploadUrl: string,
  blob: Blob,
  contentType: string,
  onProgress?: (pct: number) => void,
  signal?: AbortSignal
): Promise<void> {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open('PUT', uploadUrl, true);
    xhr.setRequestHeader('Content-Type', contentType);

    const onAbort = () => {
      xhr.abort();
      reject(new DOMException('Upload aborted', 'AbortError'));
    };

    if (signal) {
      if (signal.aborted) {
        onAbort();
        return;
      }
      signal.addEventListener('abort', onAbort, { once: true });
    }

    const cleanup = () => {
      if (signal) {
        signal.removeEventListener('abort', onAbort);
      }
    };

    xhr.upload.onprogress = (ev) => {
      if (ev.lengthComputable && onProgress) {
        onProgress(Math.round((ev.loaded / ev.total) * 100));
      }
    };

    xhr.onload = () => {
      cleanup();
      if (xhr.status >= 200 && xhr.status < 300) {
        onProgress?.(100);
        resolve();
      } else {
        reject(new Error(`Storage upload failed (HTTP ${xhr.status})`));
      }
    };

    xhr.onerror = () => {
      cleanup();
      reject(new Error('Network error while uploading to storage'));
    };

    xhr.send(blob);
  });
}

function waitWithAbort(ms: number, signal: AbortSignal): Promise<void> {
  if (signal.aborted) {
    return Promise.reject(new DOMException('Aborted', 'AbortError'));
  }
  return new Promise((resolve, reject) => {
    const timer = setTimeout(() => {
      signal.removeEventListener('abort', onAbort);
      resolve();
    }, ms);
    const onAbort = () => {
      clearTimeout(timer);
      reject(new DOMException('Aborted', 'AbortError'));
    };
    signal.addEventListener('abort', onAbort, { once: true });
  });
}

function isAbortError(err: unknown): boolean {
  return err instanceof Error && err.name === 'AbortError';
}

export async function uploadAvatarPhotoWithFallback(
  handle: string,
  blob: Blob,
  contentType: 'image/jpeg' | 'image/png' | 'image/webp',
  token: string,
  onProgress?: (pct: number) => void,
  signal?: AbortSignal
): Promise<{ photo_key: string; via: 'presigned' | 'direct' }> {
  const uploadReq = await api.avatars.createUpload(
    {
      handle,
      content_type: contentType,
      content_length: blob.size,
    },
    token
  );

  if (uploadReq.data && !uploadReq.error) {
    try {
      await uploadBlobWithProgress(
        uploadReq.data.upload_url,
        blob,
        contentType,
        onProgress,
        signal
      );
      return { photo_key: uploadReq.data.photo_key, via: 'presigned' };
    } catch (err) {
      if (isAbortError(err) || signal?.aborted) {
        throw err;
      }
      // Fall back to FastAPI-proxied upload when direct R2 PUT hits CORS/network blocks.
    }
  }

  onProgress?.(25);
  const directRes = await api.avatars.uploadDirect(
    handle,
    blob,
    contentType,
    token,
    signal
  );
  if (directRes.error || !directRes.data) {
    throw new Error(directRes.error || uploadReq.error || 'Failed to upload portrait.');
  }
  onProgress?.(100);
  return { photo_key: directRes.data.photo_key, via: 'direct' };
}

export const api = {
  getPersona: (handle: string) =>
    request<Persona>(`/api/personas/${encodeURIComponent(handle)}`),

  createPersona: (payload: CreatePersonaRequest, token: string) =>
    request<CreatePersonaResponse>(`/api/personas`, {
      method: 'POST',
      headers: authHeaders(token),
      body: JSON.stringify(payload),
    }),

  getPublicMetrics: () =>
    request<PublicMetricsResponse>(`/api/metrics/public`),

  getBudgetMetrics: (token: string) =>
    request<BudgetMetricsResponse>(`/api/metrics/budget`, {
      method: 'GET',
      headers: authHeaders(token),
    }),

  updatePersona: (
    handle: string,
    updates: Record<string, unknown>,
    token?: string | null
  ) =>
    request<Record<string, unknown>>(
      `/api/personas/${encodeURIComponent(handle)}`,
      {
        method: 'PUT',
        headers: authHeaders(token),
        body: JSON.stringify(updates),
      }
    ),

  chat: (
    payload: {
      persona_handle: string;
      message: string;
      channel?: string;
      session_id?: string;
      draft_personality?: Record<string, number>;
      draft_system_prompt?: string;
    },
    token?: string | null
  ) =>
    request<ChatResponse>(`/api/twin/chat`, {
      method: 'POST',
      headers: authHeaders(token),
      body: JSON.stringify(payload),
    }),

  listMemories: (
    handle: string,
    qOrOptions?: string | MemoryListOptions,
    limit = 50
  ) => {
    const opts: MemoryListOptions =
      typeof qOrOptions === 'string'
        ? { q: qOrOptions, limit }
        : { limit, ...(qOrOptions ?? {}) };
    const params = new URLSearchParams({ handle, limit: String(opts.limit ?? 50) });
    if (opts.q && opts.q.trim()) params.set('q', opts.q.trim());
    if (opts.memory_type) params.set('memory_type', opts.memory_type);
    if (opts.tag) params.set('tag', opts.tag);
    if (opts.scene_id) params.set('scene_id', opts.scene_id);
    if (opts.as_of) params.set('as_of', opts.as_of);
    if (opts.include_owner_only) params.set('include_owner_only', 'true');
    if (opts.include_expired) params.set('include_expired', 'true');
    if (opts.explain) params.set('explain', 'true');
    return request<MemoryListResponse>(`/api/memories?${params.toString()}`, {
      headers: authHeaders(opts.token),
    });
  },

  async createMemory(
    payload:
      | FormData
      | {
          handle: string;
          narrative_text: string;
          source_type?: string;
          memory_type?: string;
          episode_summary?: string | null;
          foresight_note?: string | null;
          entity_tags?: string[];
          visibility?: 'public' | 'owner_only';
          is_pinned?: boolean;
          salience?: number;
          supersedes_tag?: string | null;
          captured_at?: string;
          valid_until?: string;
          media_url?: string;
        },
    token: string
  ): Promise<{ data: MemoryItem | null; error: string | null }> {
    try {
      const isFormData = typeof FormData !== 'undefined' && payload instanceof FormData;
      const headers: HeadersInit = isFormData
        ? authHeaders(token)
        : { 'Content-Type': 'application/json', ...authHeaders(token) };
      const res = await fetch(`${API_BASE}/api/memories`, {
        method: 'POST',
        headers,
        body: isFormData ? payload : JSON.stringify(payload),
      });
      if (!res.ok) {
        const text = await res.text();
        return { data: null, error: text || `HTTP ${res.status}` };
      }
      const data = (await res.json()) as MemoryItem;
      return { data, error: null };
    } catch (err) {
      return {
        data: null,
        error: err instanceof Error ? err.message : 'Network error',
      };
    }
  },

  updateMemory: (
    memoryId: string,
    updates: {
      narrative_text?: string;
      memory_type?: string;
      episode_summary?: string | null;
      foresight_note?: string | null;
      entity_tags?: string[];
      visibility?: 'public' | 'owner_only';
      is_pinned?: boolean;
      salience?: number;
      expire?: boolean;
      restore?: boolean;
    },
    token: string
  ) =>
    request<MemoryItem>(`/api/memories/${encodeURIComponent(memoryId)}`, {
      method: 'PATCH',
      headers: authHeaders(token),
      body: JSON.stringify(updates),
    }),

  deleteMemory: (memoryId: string, token: string) =>
    request<{ status: string; id: string; snapshot?: MemoryItem }>(
      `/api/memories/${encodeURIComponent(memoryId)}`,
      {
        method: 'DELETE',
        headers: authHeaders(token),
      }
    ),

  listMemoryScenes: (handle: string) =>
    request<{ scenes: MemoryScene[]; count: number }>(
      `/api/memories/scenes?handle=${encodeURIComponent(handle)}`
    ),

  getMemoryGraph: (handle: string, token: string) =>
    request<MemoryGraphResponse>(
      `/api/memories/graph?handle=${encodeURIComponent(handle)}`,
      { headers: authHeaders(token) }
    ),

  extractMemoryPreview: (text: string, token: string, contextLabel = 'note') =>
    request<{ memcells: MemCellDraftPayload[] }>(`/api/memories/extract-preview`, {
      method: 'POST',
      headers: authHeaders(token),
      body: JSON.stringify({ text, context_label: contextLabel }),
    }),

  explainMemoryRecall: (
    payload: {
      handle: string;
      query: string;
      limit?: number;
      as_of?: string;
      include_owner_only?: boolean;
    },
    token: string
  ) =>
    request<{
      query: string;
      rewritten_query: string;
      is_low_confidence: boolean;
      max_score: number;
      graph_expanded_count: number;
      hits: MemoryItem[];
    }>(`/api/memories/explain-recall`, {
      method: 'POST',
      headers: authHeaders(token),
      body: JSON.stringify(payload),
    }),

  reflectMemories: (
    payload: { handle: string; question: string; include_owner_only?: boolean },
    token: string
  ) =>
    request<ReflectResponse>(`/api/memories/reflect`, {
      method: 'POST',
      headers: authHeaders(token),
      body: JSON.stringify(payload),
    }),

  consolidateMemories: (
    payload: {
      handle: string;
      dry_run: boolean;
      apply_clusters?: boolean;
      merge_pairs?: Array<[string, string]>;
      expire_ids?: string[];
    },
    token: string
  ) =>
    request<ConsolidatePreviewResponse>(`/api/memories/consolidate`, {
      method: 'POST',
      headers: authHeaders(token),
      body: JSON.stringify(payload),
    }),

  async exportMemoryPack(
    handle: string,
    format: 'markdown' | 'json',
    token: string,
    includeOwnerOnly = true
  ): Promise<{ content: string | null; filename: string; error: string | null }> {
    try {
      const params = new URLSearchParams({
        handle,
        format,
        include_owner_only: String(includeOwnerOnly),
      });
      const res = await fetch(`${API_BASE}/api/memories/export?${params.toString()}`, {
        headers: authHeaders(token),
      });
      if (!res.ok) {
        return {
          content: null,
          filename: '',
          error: (await res.text().catch(() => '')) || `HTTP ${res.status}`,
        };
      }
      const content = await res.text();
      return {
        content,
        filename: `${handle}-memory-pack.${format === 'markdown' ? 'md' : 'json'}`,
        error: null,
      };
    } catch (err) {
      return {
        content: null,
        filename: '',
        error: err instanceof Error ? err.message : 'Network error',
      };
    }
  },

  interview: {
    getPulse: (personaHandle: string, token: string) =>
      request<{ prompt: InterviewPrompt; coverage: InterviewCoverage }>(
        `/api/interview/pulse?persona_handle=${encodeURIComponent(personaHandle)}`,
        { headers: authHeaders(token) }
      ),

    getCurrent: (personaHandle: string, token: string) =>
      request<{ session: InterviewSession | null; chapters: InterviewChapterMeta[] }>(
        `/api/interview/sessions/current?persona_handle=${encodeURIComponent(personaHandle)}`,
        { headers: authHeaders(token) }
      ),

    start: (
      payload: {
        persona_handle: string;
        mode: 'quick' | 'deep' | 'drilldown' | 'pulse';
        chapter?: string;
      },
      token: string
    ) =>
      request<{ session: InterviewSession; chapters: InterviewChapterMeta[] }>(
        `/api/interview/sessions`,
        {
          method: 'POST',
          headers: authHeaders(token),
          body: JSON.stringify(payload),
        }
      ),

    submitAnswer: (
      sessionId: string,
      payload: {
        persona_handle: string;
        chapter: string;
        question_id: string;
        question_kind: 'open' | 'dilemma' | 'cadence' | 'boundary';
        question_text: string;
        answer_text: string;
        visibility: 'public' | 'owner_only';
        is_pinned: boolean;
        review_days?: number | null;
      },
      token: string
    ) =>
      request<{
        answer_id: string;
        memcells_preview: MemCellDraftPayload[];
        coverage: InterviewCoverage;
        followup_prompt: InterviewPrompt | null;
        next_prompt: InterviewPrompt | null;
      }>(`/api/interview/sessions/${encodeURIComponent(sessionId)}/answer`, {
        method: 'POST',
        headers: authHeaders(token),
        body: JSON.stringify(payload),
      }),

    nextPrompt: (
      sessionId: string,
      payload: {
        persona_handle: string;
        chapter?: string;
        skip_id?: string;
        prefer_dilemma?: boolean;
      },
      token: string
    ) =>
      request<{ next_prompt: InterviewPrompt | null }>(
        `/api/interview/sessions/${encodeURIComponent(sessionId)}/next`,
        {
          method: 'POST',
          headers: authHeaders(token),
          body: JSON.stringify(payload),
        }
      ),

    synthesize: (
      sessionId: string,
      payload: { persona_handle: string; sample_question?: string },
      token: string
    ) =>
      request<InterviewSynthesizeResponse>(
        `/api/interview/sessions/${encodeURIComponent(sessionId)}/synthesize`,
        {
          method: 'POST',
          headers: authHeaders(token),
          body: JSON.stringify(payload),
        }
      ),

    apply: (
      sessionId: string,
      payload: {
        persona_handle: string;
        proposed_prompt: string;
        proposed_traits: Record<string, number>;
        memcells: MemCellDraftPayload[];
      },
      token: string
    ) =>
      request<{ status: string; saved_memory_ids: string[]; count: number }>(
        `/api/interview/sessions/${encodeURIComponent(sessionId)}/apply`,
        {
          method: 'POST',
          headers: authHeaders(token),
          body: JSON.stringify(payload),
        }
      ),
  },

  flywheel: {
    list: (
      personaHandle: string,
      token: string,
      status: 'open' | 'answered' | 'dismissed' | 'all' = 'all'
    ) =>
      request<FlywheelListResponse>(
        `/api/flywheel/questions?persona_handle=${encodeURIComponent(personaHandle)}&status=${encodeURIComponent(status)}`,
        { headers: authHeaders(token) }
      ),

    answer: (
      questionId: string,
      payload: { persona_handle: string; answer_text: string },
      token: string
    ) =>
      request<{ status: string; question_id: string; memory_id: string }>(
        `/api/flywheel/questions/${encodeURIComponent(questionId)}/answer`,
        {
          method: 'POST',
          headers: authHeaders(token),
          body: JSON.stringify(payload),
        }
      ),

    dismiss: (questionId: string, personaHandle: string, token: string) =>
      request<{ status: string; question_id: string }>(
        `/api/flywheel/questions/${encodeURIComponent(questionId)}/dismiss`,
        {
          method: 'POST',
          headers: authHeaders(token),
          body: JSON.stringify({ persona_handle: personaHandle }),
        }
      ),

    ask: (payload: FlywheelAskRequest) => {
      const body: Record<string, string> = {
        persona_handle: payload.persona_handle,
        question: payload.question,
      };
      if (payload.turnstile_token) {
        body.turnstile_token = payload.turnstile_token;
      }
      if (payload.visitor_id) {
        body.visitor_id = payload.visitor_id;
      }
      return request<FlywheelAskResponse>(`/api/flywheel/ask`, {
        method: 'POST',
        credentials: 'include',
        body: JSON.stringify(body),
      });
    },
  },

  async getStarters(handle: string): Promise<string[]> {
    const res = await request<{ handle: string; starters: string[] }>(
      `/api/personas/${encodeURIComponent(handle)}/starters`
    );
    return Array.isArray(res.data?.starters) ? res.data!.starters : [];
  },

  async getTwinSession(
    handle: string,
    sessionId?: string | null
  ): Promise<{
    session_id: string | null;
    turn_count: number;
    has_summary: boolean;
    messages: Array<{ id: string; sender: 'user' | 'twin'; text: string; channel?: string }>;
  } | null> {
    const params = new URLSearchParams({ persona_handle: handle });
    if (sessionId) {
      params.set('session_id', sessionId);
    }
    try {
      const res = await fetch(`${API_BASE}/api/twin/session?${params.toString()}`, {
        method: 'GET',
        credentials: 'include',
      });
      if (!res.ok) {
        return null;
      }
      return (await res.json()) as {
        session_id: string | null;
        turn_count: number;
        has_summary: boolean;
        messages: Array<{ id: string; sender: 'user' | 'twin'; text: string; channel?: string }>;
      };
    } catch {
      return null;
    }
  },

  async resetTwinSession(
    handle: string,
    options?: { sessionId?: string | null; forgetAll?: boolean }
  ): Promise<boolean> {
    const params = new URLSearchParams({ persona_handle: handle });
    if (options?.sessionId) {
      params.set('session_id', options.sessionId);
    }
    if (options?.forgetAll) {
      params.set('forget', 'true');
    }
    try {
      const res = await fetch(`${API_BASE}/api/twin/session?${params.toString()}`, {
        method: 'DELETE',
        credentials: 'include',
      });
      return res.ok;
    } catch {
      return false;
    }
  },

  async sendMessageFeedback(payload: {
    persona_handle: string;
    session_id?: string | null;
    verdict: 'like_me' | 'ai_slop';
    message_excerpt: string;
    note?: string;
  }): Promise<boolean> {
    try {
      const res = await fetch(`${API_BASE}/api/twin/feedback`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        credentials: 'include',
        body: JSON.stringify(payload),
      });
      return res.ok;
    } catch {
      return false;
    }
  },

  async listFeedback(
    handle: string,
    token: string,
    limit = 20
  ): Promise<{
    data: {
      counts: { like_me: number; ai_slop: number };
      items: Array<{
        id: string;
        session_id: string | null;
        verdict: 'like_me' | 'ai_slop';
        message_excerpt: string;
        note: string | null;
        created_at: string | null;
      }>;
    } | null;
    error: string | null;
  }> {
    return request(
      `/api/twin/feedback?persona_handle=${encodeURIComponent(handle)}&limit=${limit}`,
      {
        headers: { Authorization: `Bearer ${token}` },
      }
    );
  },

  async promoteFeedback(
    feedbackId: string,
    payload: { persona_handle: string; question?: string },
    token: string
  ): Promise<{
    data: { status: string; exemplar_count: number } | null;
    error: string | null;
  }> {
    return request(`/api/twin/feedback/${encodeURIComponent(feedbackId)}/promote`, {
      method: 'POST',
      headers: { Authorization: `Bearer ${token}` },
      body: JSON.stringify(payload),
    });
  },

  async chatStream(
    req: ChatStreamRequest,
    onEvent: (ev: StreamEvent) => void,
    signal: AbortSignal
  ): Promise<void> {
    const turnstileToken = await getTurnstileToken('chat_stream');
    if (getTurnstileSiteKey() && !turnstileToken) {
      throw new Error(TURNSTILE_CLIENT_ERROR_MESSAGE);
    }
    const headers: Record<string, string> = {
      'Content-Type': 'application/json',
      Accept: 'text/event-stream',
    };
    if (turnstileToken) {
      headers['X-Turnstile-Token'] = turnstileToken;
    }
    const res = await fetch(`${API_BASE}/api/twin/chat/stream`, {
      method: 'POST',
      headers,
      credentials: 'include',
      body: JSON.stringify(req),
      signal,
    });

    if (!res.ok) {
      const text = await res.text().catch(() => '');
      throw new Error(text || `Chat stream failed (HTTP ${res.status})`);
    }
    if (!res.body) {
      throw new Error('Chat stream response body is empty');
    }

    await consumeSseStream(res.body, (eventName, rawData) => {
      const parsed = toStreamEvent(eventName, rawData);
      if (parsed) {
        onEvent(parsed);
      }
    });
  },

  avatars: {
    getPublic: (handle: string) =>
      request<AvatarMetadataResponse>(`/api/avatars/${encodeURIComponent(handle)}`),

    versions: (handle: string, token: string) =>
      request<AvatarVersionsResponse>(`/api/avatars/${encodeURIComponent(handle)}/versions`, {
        method: 'GET',
        headers: authHeaders(token),
      }),

    createUpload: (req: AvatarUploadRequest, token: string) =>
      request<AvatarUploadResponse>(`/api/avatars/uploads`, {
        method: 'POST',
        headers: authHeaders(token),
        body: JSON.stringify(req),
      }),

    async uploadDirect(
      handle: string,
      blob: Blob,
      contentType: string,
      token: string,
      signal?: AbortSignal
    ): Promise<{ data: AvatarDirectUploadResponse | null; error: string | null }> {
      try {
        const form = new FormData();
        const ext =
          contentType === 'image/png' ? 'png' : contentType === 'image/webp' ? 'webp' : 'jpg';
        form.append('handle', handle);
        form.append('file', blob, `portrait.${ext}`);
        const res = await fetch(`${API_BASE}/api/avatars/uploads/direct`, {
          method: 'POST',
          headers: authHeaders(token),
          body: form,
          signal,
        });
        if (!res.ok) {
          const text = await res.text().catch(() => '');
          return { data: null, error: text || `HTTP ${res.status}` };
        }
        return { data: (await res.json()) as AvatarDirectUploadResponse, error: null };
      } catch (err) {
        if (isAbortError(err)) {
          throw err;
        }
        return {
          data: null,
          error: err instanceof Error ? err.message : 'Direct upload failed',
        };
      }
    },

    build: (req: AvatarBuildRequest, token: string) =>
      request<AvatarBuildResponse>(`/api/avatars/build`, {
        method: 'POST',
        headers: authHeaders(token),
        body: JSON.stringify(req),
      }),

    publish: (avatarId: string, token: string) =>
      request<AvatarPublishResponse>(
        `/api/avatars/${encodeURIComponent(avatarId)}/publish`,
        {
          method: 'POST',
          headers: authHeaders(token),
        }
      ),

    modes: () =>
      request<{
        modes: Array<{
          id: string;
          label: string;
          license: string;
          enabled: boolean;
          credits: number;
          requires_bundle: boolean;
          status?: string;
        }>;
      }>(`/api/avatars/modes`),

    updateLook: (
      avatarId: string,
      payload: { look_name?: string; c2pa_sha256?: string },
      token: string
    ) =>
      request<{ avatar_id: string; look_name: string | null; c2pa_sha256: string | null }>(
        `/api/avatars/${encodeURIComponent(avatarId)}/look`,
        {
          method: 'PATCH',
          headers: authHeaders(token),
          body: JSON.stringify(payload),
        }
      ),

    async uploadScene(
      handle: string,
      file: File,
      token: string
    ): Promise<{
      data: { scene_key: string; splat_url: string | null; bytes: number; format: 'sog' | 'spz' } | null;
      error: string | null;
    }> {
      try {
        const form = new FormData();
        form.append('handle', handle);
        form.append('file', file, file.name);
        const res = await fetch(`${API_BASE}/api/avatars/scenes/upload`, {
          method: 'POST',
          headers: authHeaders(token),
          body: form,
        });
        if (!res.ok) {
          const text = await res.text().catch(() => '');
          return { data: null, error: text || `HTTP ${res.status}` };
        }
        return {
          data: (await res.json()) as {
            scene_key: string;
            splat_url: string | null;
            bytes: number;
            format: 'sog' | 'spz';
          },
          error: null,
        };
      } catch (err) {
        return { data: null, error: err instanceof Error ? err.message : 'Scene upload failed' };
      }
    },
  },

  voice: {
    getScript: (token: string) =>
      request<VoiceScriptResponse>(`/api/voice/script`, {
        method: 'GET',
        headers: authHeaders(token),
      }),

    presignTake: (req: VoiceTakePresignRequest, token: string) =>
      request<VoiceTakePresignResponse>(`/api/voice/takes/presign`, {
        method: 'POST',
        headers: authHeaders(token),
        body: JSON.stringify(req),
      }),

    confirmTake: (req: VoiceTakeConfirmRequest, token: string) =>
      request<VoiceTakeConfirmResponse>(`/api/voice/takes/confirm`, {
        method: 'POST',
        headers: authHeaders(token),
        body: JSON.stringify(req),
      }),

    train: (handle: string, token: string) =>
      request<VoiceTrainResponse>(`/api/voice/train`, {
        method: 'POST',
        headers: authHeaders(token),
        body: JSON.stringify({ handle }),
      }),

    listModels: (handle: string, token: string) =>
      request<VoiceModelsResponse>(`/api/voice/models/${encodeURIComponent(handle)}`, {
        method: 'GET',
        headers: authHeaders(token),
      }),

    activateModel: (modelId: string, token: string) =>
      request<VoiceActivateResponse>(
        `/api/voice/activate/${encodeURIComponent(modelId)}`,
        {
          method: 'POST',
          headers: authHeaders(token),
        }
      ),
  },

  jobs: {
    get: (jobId: string, token?: string | null) =>
      request<JobStatusRecord>(`/api/jobs/${encodeURIComponent(jobId)}`, {
        method: 'GET',
        headers: authHeaders(token),
      }),

    listActive: (handle: string, token: string) =>
      request<{ jobs: JobStatusRecord[] }>(
        `/api/jobs/active?handle=${encodeURIComponent(handle)}`,
        {
          method: 'GET',
          headers: authHeaders(token),
        }
      ),

    async streamEvents(
      jobId: string,
      onEvent: (ev: JobStreamEvent) => void,
      signal: AbortSignal,
      token?: string | null
    ): Promise<void> {
      const res = await fetch(
        `${API_BASE}/api/jobs/${encodeURIComponent(jobId)}/events`,
        {
          method: 'GET',
          headers: {
            Accept: 'text/event-stream',
            ...authHeaders(token),
          },
          signal,
        }
      );

      if (!res.ok) {
        const text = await res.text().catch(() => '');
        throw new Error(text || `Job stream failed (HTTP ${res.status})`);
      }
      if (!res.body) {
        throw new Error('Job stream response body is empty');
      }

      await consumeSseStream(res.body, (eventName, rawData) => {
        const parsed = toJobStreamEvent(eventName, rawData);
        if (parsed) {
          onEvent(parsed);
        }
      });
    },

    async track(
      jobId: string,
      onEvent: (ev: JobStreamEvent) => void,
      signal: AbortSignal,
      options: JobTrackOptions = {}
    ): Promise<JobStatusRecord | null> {
      const maxSseRetries = options.maxSseRetries ?? 2;
      const pollIntervalMs = options.pollIntervalMs ?? 3000;
      const maxPollDurationMs = options.maxPollDurationMs ?? 15 * 60 * 1000;
      const startedAt = Date.now();
      let terminalReached = false;
      let latestRecord: JobStatusRecord | null = null;

      const resolveToken = async (): Promise<string | null> => {
        if (options.getToken) {
          return await options.getToken();
        }
        return options.token ?? null;
      };

      const checkStatus = async (): Promise<boolean> => {
        const tok = await resolveToken();
        if (signal.aborted) {
          throw new DOMException('Aborted', 'AbortError');
        }
        const statusRes = await api.jobs.get(jobId, tok);
        if (!statusRes.data) {
          return false;
        }
        const job = statusRes.data;
        latestRecord = job;
        if (job.status === 'completed') {
          terminalReached = true;
          onEvent({
            type: 'done',
            job_id: job.id,
            status: 'completed',
            stage: job.stage ?? 'completed',
            progress: 1,
            result: job.result,
          });
          return true;
        }
        if (job.status === 'failed') {
          terminalReached = true;
          onEvent({
            type: 'error',
            job_id: job.id,
            status: 'failed',
            stage: job.stage ?? 'failed',
            error: job.error_hint || job.error || 'Job failed.',
            error_code: job.error_code ?? null,
            error_hint: job.error_hint ?? null,
          });
          return true;
        }
        onEvent({
          type: 'progress',
          job_id: job.id,
          status: job.status,
          stage: job.stage ?? 'running',
          progress: typeof job.progress === 'number' ? job.progress : 0,
          result: job.result,
        });
        return false;
      };

      for (let attempt = 0; attempt <= maxSseRetries; attempt += 1) {
        if (signal.aborted) {
          return latestRecord;
        }
        try {
          const tok = await resolveToken();
          await api.jobs.streamEvents(
            jobId,
            (ev) => {
              if (ev.type === 'done' || ev.type === 'error') {
                terminalReached = true;
              }
              onEvent(ev);
            },
            signal,
            tok
          );
          if (terminalReached) {
            return latestRecord;
          }
          // Stream closed cleanly before a terminal event (e.g. proxy idle EOF): check DB immediately.
          if (await checkStatus()) {
            return latestRecord;
          }
        } catch (err) {
          if (isAbortError(err) || signal.aborted) {
            throw err;
          }
          // Check job status right away after an SSE drop so finished jobs resolve without waiting.
          try {
            if (await checkStatus()) {
              return latestRecord;
            }
          } catch (pollErr) {
            if (isAbortError(pollErr)) throw pollErr;
          }
        }
        if (attempt < maxSseRetries) {
          const backoffMs = Math.min(3000, 1000 * Math.pow(2, attempt));
          await waitWithAbort(backoffMs, signal);
        }
      }

      // Seamless polling fallback when SSE cannot remain open (e.g. Cloudflare / corporate proxy timeout).
      while (!signal.aborted && Date.now() - startedAt < maxPollDurationMs) {
        if (await checkStatus()) {
          return latestRecord;
        }
        await waitWithAbort(pollIntervalMs, signal);
      }

      if (!terminalReached && !signal.aborted) {
        onEvent({
          type: 'error',
          job_id: jobId,
          error: 'Still waiting on the GPU worker. Check back in a moment — your job continues in the background.',
          error_code: null,
          error_hint: null,
        });
      }
      return latestRecord;
    },
  },

  songs: {
    async create(req: CreateSongRequest): Promise<CreateSongResult> {
      try {
        const turnstileToken = await getTurnstileToken('song_create');
        if (getTurnstileSiteKey() && !turnstileToken) {
          return {
            data: null,
            error: TURNSTILE_CLIENT_ERROR_MESSAGE,
            status: 403,
            code: 'TURNSTILE_CLIENT_FAILED',
          };
        }
        const headers: Record<string, string> = { 'Content-Type': 'application/json' };
        if (turnstileToken) {
          headers['X-Turnstile-Token'] = turnstileToken;
        }
        const res = await fetch(`${API_BASE}/api/songs`, {
          method: 'POST',
          headers,
          credentials: 'include',
          body: JSON.stringify(req),
        });

        const rawText = await res.text();
        let parsed: Record<string, unknown> | null = null;
        if (rawText) {
          try {
            parsed = JSON.parse(rawText) as Record<string, unknown>;
          } catch {
            parsed = null;
          }
        }

        if (!res.ok) {
          const code = typeof parsed?.code === 'string' ? parsed.code : undefined;
          const message =
            typeof parsed?.message === 'string'
              ? parsed.message
              : typeof parsed?.detail === 'string'
                ? parsed.detail
                : rawText || `HTTP ${res.status}`;
          return { status: res.status, code, data: null, error: message };
        }

        return {
          status: res.status,
          data: parsed as unknown as {
            song: SongRecord;
            job_id?: string;
            cached: boolean;
          },
          error: null,
        };
      } catch (err) {
        return {
          status: 0,
          data: null,
          error: err instanceof Error ? err.message : 'Network error',
        };
      }
    },

    list: (persona?: string, limit = 12, sort: 'newest' | 'plays' = 'newest') => {
      const params = new URLSearchParams();
      if (persona) {
        params.set('persona', persona);
      }
      params.set('limit', String(limit));
      params.set('sort', sort);
      return request<{ songs: SongRecord[]; count: number }>(
        `/api/songs?${params.toString()}`
      );
    },

    listMine: (handle: string, token: string, limit = 50) =>
      request<{ songs: SongRecord[]; count: number }>(
        `/api/songs/mine?handle=${encodeURIComponent(handle)}&limit=${limit}`,
        {
          method: 'GET',
          headers: authHeaders(token),
        }
      ),

    get: (songId: string) =>
      request<SongRecord>(`/api/songs/${encodeURIComponent(songId)}`),

    recordPlay: (songId: string) =>
      request<{ id: string; plays: number }>(
        `/api/songs/${encodeURIComponent(songId)}/play`,
        { method: 'POST' }
      ),

    async streamJobEvents(
      jobId: string,
      onEvent: (ev: JobStreamEvent) => void,
      signal: AbortSignal
    ): Promise<void> {
      const res = await fetch(
        `${API_BASE}/api/jobs/${encodeURIComponent(jobId)}/events`,
        {
          method: 'GET',
          headers: { Accept: 'text/event-stream' },
          signal,
        }
      );

      if (!res.ok) {
        const text = await res.text().catch(() => '');
        throw new Error(text || `Job stream failed (HTTP ${res.status})`);
      }
      if (!res.body) {
        throw new Error('Job stream response body is empty');
      }

      await consumeSseStream(res.body, (eventName, rawData) => {
        const parsed = toJobStreamEvent(eventName, rawData);
        if (parsed) {
          onEvent(parsed);
        }
      });
    },
  },

  async voiceWarm(
    handle: string
  ): Promise<{ data: VoiceWarmResponse | null; error: string | null }> {
    const key = handle.trim().toLowerCase();
    const now = Date.now();
    const last = lastWarmByHandle.get(key);
    if (last !== undefined && now - last < VOICE_WARM_CLIENT_DEBOUNCE_MS) {
      return { data: null, error: null };
    }
    lastWarmByHandle.set(key, now);
    const result = await request<VoiceWarmResponse>(`/api/voice/warm`, {
      method: 'POST',
      body: JSON.stringify({ persona_handle: key }),
    });
    if (result.error) {
      // Allow retry later if the warm call failed before reaching the backend.
      lastWarmByHandle.delete(key);
    }
    return result;
  },

  async memories(
    handle: string
  ): Promise<{ data: MemoryRecord[]; error: string | null }> {
    try {
      const res = await fetch(
        `${API_BASE}/api/memories?persona=${encodeURIComponent(handle)}`,
        { method: 'GET', headers: { Accept: 'application/json' } }
      );
      if (res.status === 404) {
        return { data: [], error: null };
      }
      if (!res.ok) {
        return { data: [], error: `HTTP ${res.status}` };
      }
      const payload = (await res.json()) as unknown;
      const list = Array.isArray(payload)
        ? payload
        : payload && typeof payload === 'object' && Array.isArray((payload as { memories?: unknown }).memories)
          ? ((payload as { memories: unknown[] }).memories)
          : [];
      const normalized: MemoryRecord[] = list
        .filter((item): item is Record<string, unknown> => Boolean(item && typeof item === 'object'))
        .map((item, idx) => ({
          id: String(item.id ?? `mem-${idx}`),
          image_url:
            typeof item.image_url === 'string'
              ? item.image_url
              : typeof item.media_url === 'string'
                ? item.media_url
                : null,
          caption:
            typeof item.caption === 'string'
              ? item.caption
              : typeof item.narrative_text === 'string'
                ? item.narrative_text
                : '',
          date: typeof item.date === 'string' ? item.date : null,
        }));
      return { data: normalized, error: null };
    } catch {
      return { data: [], error: null };
    }
  },

  getLivekitToken: async (handle: string, roomName?: string) => {
    const turnstileToken = await getTurnstileToken('livekit_token');
    if (getTurnstileSiteKey() && !turnstileToken) {
      return { data: null, error: TURNSTILE_CLIENT_ERROR_MESSAGE };
    }
    return request<LivekitTokenResponse>(`/api/livekit/token`, {
      method: 'POST',
      body: JSON.stringify({
        handle,
        room_name: roomName,
        ...(turnstileToken ? { turnstile_token: turnstileToken } : {}),
      }),
    });
  },

  getSpotifyNowPlaying: () =>
    request<{ track: string; artist: string; isPlaying: boolean }>(
      `/api/spotify/now-playing`
    ),

  getVoiceStatus: (handle: string) =>
    request<{ downloaded: boolean; duration: number }>(
      `/api/voice/status?handle=${encodeURIComponent(handle)}`
    ),

  safety: {
    freeze: (personaId: string, token: string) =>
      request<{ frozen: boolean; persona_id: string; rooms_terminated: number }>(
        `/api/personas/${encodeURIComponent(personaId)}/freeze`,
        {
          method: 'POST',
          headers: authHeaders(token),
        }
      ),
    unfreeze: (personaId: string, token: string) =>
      request<{ frozen: boolean; persona_id: string }>(
        `/api/personas/${encodeURIComponent(personaId)}/unfreeze`,
        {
          method: 'POST',
          headers: authHeaders(token),
        }
      ),
  },

  consent: {
    status: (handle: string, token: string) =>
      request<{
        verified: boolean;
        consent_verified_at: string | null;
        latest_ledger: {
          ledger_hash: string;
          cosine_score: number;
          created_at: string | null;
        } | null;
      }>(`/api/consent/status?handle=${encodeURIComponent(handle)}`, {
        method: 'GET',
        headers: authHeaders(token),
      }),
  },

  billing: {
    plans: () =>
      request<{
        plans: Array<{
          id: 'free' | 'creator_pro' | 'studio';
          name: string;
          tagline: string;
          monthly_usd_cents: number;
          annual_usd_cents: number;
          monthly_inr_paise: number;
          annual_inr_paise: number;
          monthly_credits: number;
          max_looks: number;
          max_custom_rooms: number;
          max_api_keys: number;
          max_memory_items: number;
          voice_fidelity: string;
          priority_gpu_queue: boolean;
          remove_watermark: boolean;
          features: string[];
        }>;
        credit_packs: Array<{
          id: string;
          name: string;
          credits: number;
          usd_cents: number;
          inr_paise: number;
          badge: string | null;
        }>;
        credit_costs: Record<string, number>;
        providers: Array<{
          id: string;
          label: string;
          currency: string;
          configured: boolean;
        }>;
      }>(`/api/billing/plans`),
    summary: (token: string, ledgerLimit = 20) =>
      request<{
        plan_tier: 'free' | 'creator_pro' | 'studio';
        entitlements: Record<string, unknown>;
        credit_balance: number;
        subscription: {
          provider: string;
          status: string;
          billing_cycle: string;
          currency: string;
          amount_cents: number;
          cancel_at_period_end: boolean;
          current_period_end: string | null;
        } | null;
        invoices: Array<{
          provider: string;
          event_id: string;
          event_type: string;
          amount_cents: number;
          currency: string;
          status: string;
          received_at: string | null;
        }>;
        ledger: Array<{
          id: string;
          entry_type: string;
          delta_credits: number;
          balance_after: number;
          idempotency_key: string;
          ref_job_id: string | null;
          description: string;
          created_at: string | null;
        }>;
        graceful_downgrade_guarantee: string;
      }>(`/api/billing/summary?ledger_limit=${ledgerLimit}`, {
        method: 'GET',
        headers: authHeaders(token),
      }),
    startCheckout: (
      token: string,
      returnUrlOrOptions?:
        | string
        | {
            provider?: 'razorpay' | 'stripe' | 'sandbox' | 'dodo';
            kind?: 'subscription' | 'credit_pack';
            plan_id?: 'creator_pro' | 'studio';
            pack_id?: string;
            billing_cycle?: 'monthly' | 'annual';
            return_url?: string;
          }
    ) => {
      const body =
        typeof returnUrlOrOptions === 'string'
          ? { return_url: returnUrlOrOptions }
          : returnUrlOrOptions ?? {};
      return request<{
        provider?: string;
        checkout_url?: string;
        url?: string;
        session_id?: string;
        amount?: number;
        currency?: string;
        mode?: string;
      }>(`/api/billing/checkout`, {
        method: 'POST',
        headers: authHeaders(token),
        body: JSON.stringify(body),
      });
    },
    cancel: (token: string, immediate = false) =>
      request<{ status: string; data_deleted: boolean }>(`/api/billing/cancel`, {
        method: 'POST',
        headers: authHeaders(token),
        body: JSON.stringify({ immediate }),
      }),
    downgradePreview: (token: string) =>
      request<{
        current_plan: string;
        target_plan: string;
        preserved_data: string[];
        changes: string[];
      }>(`/api/billing/downgrade-preview`, {
        method: 'GET',
        headers: authHeaders(token),
      }),
  },

  devices: {
    list: (token: string) =>
      request<{
        devices: Array<{
          device_id: string;
          handle: string;
          device_name: string;
          created_at: number;
          revoked: boolean;
        }>;
      }>(`/api/device`, {
        method: 'GET',
        headers: authHeaders(token),
      }),
    revoke: (deviceId: string, token: string) =>
      request<{ device_id: string; revoked: boolean }>(
        `/api/device/${encodeURIComponent(deviceId)}`,
        {
          method: 'DELETE',
          headers: authHeaders(token),
        }
      ),
  },

  privacy: {
    receipts: (handle: string, token: string) =>
      request<{
        handle: string;
        receipts: Array<{
          id: string;
          job_id: string | null;
          asset_prefix: string;
          deleted_count: number;
          receipt_sha256: string;
          verified_by: string;
          deleted_at: string | null;
        }>;
      }>(`/api/privacy/receipts?handle=${encodeURIComponent(handle)}`, {
        method: 'GET',
        headers: authHeaders(token),
      }),
    listApiKeys: (token: string) =>
      request<{
        api_keys: Array<{
          id: string;
          label: string;
          key_prefix: string;
          scopes: string[];
          last_used_at: string | null;
          created_at: string | null;
        }>;
      }>(`/api/privacy/api-keys`, {
        method: 'GET',
        headers: authHeaders(token),
      }),
    createApiKey: (payload: { label: string; scopes: string[] }, token: string) =>
      request<{
        id: string;
        label: string;
        key_prefix: string;
        scopes: string[];
        api_key: string;
        warning: string;
      }>(`/api/privacy/api-keys`, {
        method: 'POST',
        headers: authHeaders(token),
        body: JSON.stringify(payload),
      }),
    revokeApiKey: (keyId: string, token: string) =>
      request<{ id: string; revoked: boolean }>(
        `/api/privacy/api-keys/${encodeURIComponent(keyId)}`,
        {
          method: 'DELETE',
          headers: authHeaders(token),
        }
      ),
    listRooms: (handle: string, token: string) =>
      request<{
        handle: string;
        rooms: Array<{
          id: string;
          name: string;
          format: 'sog' | 'spz';
          asset_url: string;
          size_bytes: number;
          is_active: boolean;
          created_at: string | null;
        }>;
      }>(`/api/privacy/rooms?handle=${encodeURIComponent(handle)}`, {
        method: 'GET',
        headers: authHeaders(token),
      }),
    createRoom: (
      payload: {
        handle: string;
        name: string;
        format: 'sog' | 'spz';
        asset_url: string;
        storage_key: string;
        size_bytes: number;
        set_active?: boolean;
      },
      token: string
    ) =>
      request<{
        id: string;
        name: string;
        format: 'sog' | 'spz';
        asset_url: string;
        is_active: boolean;
      }>(`/api/privacy/rooms`, {
        method: 'POST',
        headers: authHeaders(token),
        body: JSON.stringify(payload),
      }),
    activateRoom: (roomId: string, handle: string, token: string) =>
      request<{
        id: string;
        name: string;
        format: 'sog' | 'spz';
        asset_url: string;
        is_active: boolean;
      }>(
        `/api/privacy/rooms/${encodeURIComponent(roomId)}/activate?handle=${encodeURIComponent(handle)}`,
        {
          method: 'POST',
          headers: authHeaders(token),
        }
      ),
    deleteRoom: (roomId: string, handle: string, token: string) =>
      request<{ id: string; deleted: boolean }>(
        `/api/privacy/rooms/${encodeURIComponent(roomId)}?handle=${encodeURIComponent(handle)}`,
        {
          method: 'DELETE',
          headers: authHeaders(token),
        }
      ),
    exportData: (handle: string, token: string) =>
      request<Record<string, unknown>>(
        `/api/privacy/export?handle=${encodeURIComponent(handle)}`,
        {
          method: 'GET',
          headers: authHeaders(token),
        }
      ),
    deleteAccount: (handle: string, confirmPhrase: string, token: string) =>
      request<{ deleted: boolean; handle: string; receipt_sha256: string; deleted_at: string }>(
        `/api/privacy/account`,
        {
          method: 'DELETE',
          headers: authHeaders(token),
          body: JSON.stringify({ handle, confirm_phrase: confirmPhrase }),
        }
      ),
  },

  visemes: (payload: { text: string; fps?: number; duration_s?: number; mood?: string }) =>
    request<{
      fps: number;
      duration_s: number;
      source: string;
      frames: Array<{ t_ms: number; shapes: Record<string, number> }>;
    }>(`/api/tts/visemes`, {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  analytics: {
    insights: (handle: string, token: string, days = 30) =>
      request<{
        handle: string;
        window_days: number;
        sessions_total: number;
        messages_total: number;
        channels: Array<{ channel: string; count: number }>;
        song_plays_total: number;
        open_question_gaps: number;
        daily_sessions: Array<{ date: string; count: number }>;
      }>(`/api/metrics/insights?handle=${encodeURIComponent(handle)}&days=${days}`, {
        method: 'GET',
        headers: authHeaders(token),
      }),
  },
};
