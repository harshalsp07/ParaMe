import type { ChatMessageItem } from '@/components/twin/ChatPanel';

export type VoiceSpeaker = 'twin' | 'visitor';

export interface VoiceCaptionSegment {
  text: string;
  start: number;
  final: boolean;
}

export interface VoiceTurnState {
  speaker: VoiceSpeaker | null;
  messageId: string | null;
  nextOrder: number;
  segmentOrders: Map<string, number>;
  lastUpdateMs: number;
  recentFinals: string[];
}

export function createVoiceTurnState(): VoiceTurnState {
  return {
    speaker: null,
    messageId: null,
    nextOrder: 0,
    segmentOrders: new Map(),
    lastUpdateMs: 0,
    recentFinals: [],
  };
}

export function resetVoiceTurnState(state: VoiceTurnState): void {
  state.speaker = null;
  state.messageId = null;
  state.nextOrder = 0;
  state.segmentOrders.clear();
  state.lastUpdateMs = 0;
}

export function normalizeVoiceText(raw: string): string {
  return raw.replace(/\s+/g, ' ').trim();
}

function tokenizeNormalized(text: string): string[] {
  return text
    .toLowerCase()
    .replace(/[^\p{L}\p{N}'\s]+/gu, ' ')
    .split(/\s+/)
    .filter(Boolean);
}

function containsTokenSequence(haystack: string[], needle: string[]): boolean {
  if (needle.length === 0 || needle.length > haystack.length) {
    return false;
  }
  outer: for (let i = 0; i <= haystack.length - needle.length; i += 1) {
    for (let j = 0; j < needle.length; j += 1) {
      if (haystack[i + j] !== needle[j]) {
        continue outer;
      }
    }
    return true;
  }
  return false;
}

function findSuffixPrefixWordOverlap(leftWords: string[], rightWords: string[], leftEndsSentence: boolean): number {
  const maxOverlap = Math.min(leftWords.length, rightWords.length, 24);
  const norm = (w: string) => w.toLowerCase().replace(/[^\p{L}\p{N}']+/gu, '');
  for (let len = maxOverlap; len >= 1; len -= 1) {
    if (len === 1) {
      if (leftEndsSentence) {
        continue;
      }
      const single = norm(leftWords[leftWords.length - 1]);
      if (single.length < 3) {
        continue;
      }
    }
    let matches = true;
    for (let i = 0; i < len; i += 1) {
      const lw = norm(leftWords[leftWords.length - len + i]);
      const rw = norm(rightWords[i]);
      if (!lw || lw !== rw) {
        matches = false;
        break;
      }
    }
    if (matches) {
      return len;
    }
  }
  return 0;
}

/**
 * Merges two speech segments from the same continuous turn, removing interim/chunk
 * duplication, wrapped supersets, and word-boundary suffix-prefix overlaps.
 */
export function mergeUtteranceTexts(existingRaw: string, nextRaw: string): string {
  const existing = normalizeVoiceText(existingRaw);
  const next = normalizeVoiceText(nextRaw);
  if (!existing) return next;
  if (!next) return existing;

  const existingTokens = tokenizeNormalized(existing);
  const nextTokens = tokenizeNormalized(next);

  if (existingTokens.length === 0) return next;
  if (nextTokens.length === 0) return existing;

  // Identical words ignoring punctuation/casing: prefer the newer (typically punctuated) form.
  if (
    existingTokens.length === nextTokens.length &&
    existingTokens.every((tok, idx) => tok === nextTokens[idx])
  ) {
    return next.length >= existing.length ? next : existing;
  }

  // Next is a duplicate chunk already fully contained in the accumulated turn.
  if (containsTokenSequence(existingTokens, nextTokens)) {
    return existing;
  }

  // Next is a full-turn combined transcript wrapping everything we already have.
  if (containsTokenSequence(nextTokens, existingTokens)) {
    return next;
  }

  const leftWords = existing.split(' ');
  const rightWords = next.split(' ');
  const leftEndsSentence = /[.?!…]$/.test(existing);
  const overlap = findSuffixPrefixWordOverlap(leftWords, rightWords, leftEndsSentence);
  if (overlap > 0) {
    const suffix = rightWords.slice(overlap).join(' ');
    return suffix ? `${existing} ${suffix}` : existing;
  }

  return `${existing} ${next}`;
}

export function combineOrderedVoiceSegments(
  segments: Iterable<VoiceCaptionSegment>
): string {
  const ordered = Array.from(segments).sort((a, b) => a.start - b.start);
  let combined = '';
  for (const seg of ordered) {
    const text = normalizeVoiceText(seg.text);
    if (!text) continue;
    combined = combined ? mergeUtteranceTexts(combined, text) : text;
  }
  return combined;
}

export function parseTranscriptionFinalAttr(
  attrs: Record<string, string | boolean | undefined> | undefined,
  speaker: VoiceSpeaker
): boolean {
  const raw = attrs?.['lk.transcription_final'];
  if (raw === true || raw === 'true') {
    return true;
  }
  if (raw === false || raw === 'false') {
    return false;
  }
  // LiveKit Agents emits interim user STT streams with "false" (or omitted); never
  // prematurely commit an unflagged visitor stream as a final turn.
  return speaker === 'twin' && raw !== undefined;
}

export function getSegmentOrder(
  state: VoiceTurnState,
  segmentId: string,
  explicitStart?: number
): number {
  const existing = state.segmentOrders.get(segmentId);
  if (existing !== undefined) {
    return existing;
  }
  if (typeof explicitStart === 'number' && Number.isFinite(explicitStart) && explicitStart > 0) {
    state.segmentOrders.set(segmentId, explicitStart);
    if (explicitStart >= state.nextOrder) {
      state.nextOrder = explicitStart + 1;
    }
    return explicitStart;
  }
  const order = state.nextOrder;
  state.nextOrder += 1;
  state.segmentOrders.set(segmentId, order);
  return order;
}

export function upsertVoiceTurnMessage(
  messages: ChatMessageItem[],
  params: {
    messageId: string;
    speaker: VoiceSpeaker;
    text: string;
    interim: boolean;
  }
): ChatMessageItem[] {
  const cleanText = normalizeVoiceText(params.text);
  if (!cleanText) {
    return messages;
  }
  const mappedSender: 'user' | 'twin' = params.speaker === 'visitor' ? 'user' : 'twin';
  const existingIdx = messages.findIndex((m) => m.id === params.messageId);
  if (existingIdx !== -1) {
    const current = messages[existingIdx];
    const nextStreaming = params.interim;
    if (current.text === cleanText && Boolean(current.streaming) === nextStreaming) {
      return messages;
    }
    const next = messages.slice();
    next[existingIdx] = {
      ...current,
      text: cleanText,
      source: 'voice',
      streaming: nextStreaming,
    };
    return next;
  }

  return [
    ...messages,
    {
      id: params.messageId,
      sender: mappedSender,
      text: cleanText,
      source: 'voice',
      streaming: params.interim,
    },
  ];
}

export function finalizeActiveVoiceMessages(messages: ChatMessageItem[]): ChatMessageItem[] {
  let changed = false;
  const next = messages.map((m) => {
    if (m.source === 'voice' && m.streaming) {
      changed = true;
      return { ...m, streaming: false };
    }
    return m;
  });
  return changed ? next : messages;
}

export function isDuplicateRecentFinal(
  state: VoiceTurnState,
  speaker: VoiceSpeaker,
  text: string
): boolean {
  const tokens = tokenizeNormalized(text);
  if (tokens.length === 0) return true;
  const prefix = `${speaker}:`;
  return state.recentFinals.some((entry) => {
    if (!entry.startsWith(prefix)) return false;
    const prevTokens = tokenizeNormalized(entry.slice(prefix.length));
    return containsTokenSequence(prevTokens, tokens);
  });
}

export function recordRecentFinal(
  state: VoiceTurnState,
  speaker: VoiceSpeaker,
  text: string,
  maxEntries = 12
): void {
  const clean = normalizeVoiceText(text);
  if (!clean) return;
  const entry = `${speaker}:${clean}`;
  state.recentFinals = [...state.recentFinals.filter((item) => item !== entry), entry].slice(
    -maxEntries
  );
}
