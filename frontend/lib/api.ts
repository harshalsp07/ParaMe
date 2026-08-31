import type { PhonemeEvent } from '@/lib/twin/voice-bus';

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
}

export interface AvatarMetadataResponse {
  active: AvatarActiveMetadata | null;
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

export interface MemoryItem {
  id: string;
  image_url: string | null;
  media_url: string | null;
  caption: string;
  narrative_text: string;
  source_type: string;
  metadata: Record<string, unknown>;
  date: string | null;
  score?: number;
}

export interface LyricWordTiming {
  word?: string;
  text?: string;
  start_ms?: number;
  end_ms?: number;
  start?: number;
  end?: number;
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

function toStreamEvent(eventName: string, rawJson: string): StreamEvent | null {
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
              : 'Song generation failed.',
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

export interface VoiceScriptResponse {
  consent_template: string;
  speech_prompts: VoicePromptItem[];
  singing_prompts: VoicePromptItem[];
  counts: {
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
  created_at: string | null;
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

  listMemories: (handle: string, q?: string, limit = 50) => {
    const params = new URLSearchParams({ handle, limit: String(limit) });
    if (q && q.trim()) {
      params.set('q', q.trim());
    }
    return request<{ memories: MemoryItem[]; count: number }>(
      `/api/memories?${params.toString()}`
    );
  },

  async createMemory(
    payload:
      | FormData
      | {
          handle: string;
          narrative_text: string;
          source_type?: string;
          captured_at?: string;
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

  deleteMemory: (memoryId: string, token: string) =>
    request<{ status: string; id: string }>(
      `/api/memories/${encodeURIComponent(memoryId)}`,
      {
        method: 'DELETE',
        headers: authHeaders(token),
      }
    ),

  async chatStream(
    req: ChatStreamRequest,
    onEvent: (ev: StreamEvent) => void,
    signal: AbortSignal
  ): Promise<void> {
    const res = await fetch(`${API_BASE}/api/twin/chat/stream`, {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        Accept: 'text/event-stream',
      },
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
  },

  songs: {
    async create(req: CreateSongRequest): Promise<CreateSongResult> {
      try {
        const res = await fetch(`${API_BASE}/api/songs`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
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

  getLivekitToken: (handle: string, roomName?: string) =>
    request<LivekitTokenResponse>(`/api/livekit/token`, {
      method: 'POST',
      body: JSON.stringify({ handle, room_name: roomName }),
    }),

  getSpotifyNowPlaying: () =>
    request<{ track: string; artist: string; isPlaying: boolean }>(
      `/api/spotify/now-playing`
    ),

  getVoiceStatus: (handle: string) =>
    request<{ downloaded: boolean; duration: number }>(
      `/api/voice/status?handle=${encodeURIComponent(handle)}`
    ),
};
