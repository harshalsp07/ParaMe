'use client';

import * as React from 'react';
import {
  ArrowDown,
  Check,
  Copy,
  Loader2,
  Mic,
  MicOff,
  Pencil,
  RotateCcw,
  Send,
  Square,
  ThumbsDown,
  ThumbsUp,
  Trash2,
  Volume2,
  VolumeX,
  X,
} from 'lucide-react';
import { api, type MemoryRecord } from '@/lib/api';
import {
  getTurnstileSiteKey,
  getTurnstileToken,
  TURNSTILE_CLIENT_ERROR_MESSAGE,
} from '@/lib/turnstile';
import { cn } from '@/lib/utils';
import {
  claimOfflineFlushLock,
  clearOfflineQueue,
  enqueueOfflineMessage,
  readOfflineQueue,
  releaseOfflineFlushLock,
  removeOfflineMessage,
  subscribeOfflineQueue,
  type QueuedChatMessage,
} from '@/lib/twin/offline-queue';

export type ChatPhase = 'idle' | 'recalling' | 'thinking' | 'speaking';

export interface FlywheelOffer {
  question_draft: string;
  prompt: string;
}

export interface ChatMessageItem {
  id: string;
  sender: 'user' | 'twin';
  text: string;
  streaming?: boolean;
  memories?: MemoryRecord[];
  flywheelOffer?: FlywheelOffer;
  source?: 'text' | 'voice';
  feedback?: 'like_me' | 'ai_slop';
  provider?: string;
  latencyMs?: number;
}

export interface ChatPanelProps {
  displayName: string;
  personaHandle?: string;
  messages: ChatMessageItem[];
  inputValue: string;
  onInputChange: (value: string) => void;
  onSend: (text: string) => void;
  onStop?: () => void;
  onRetry?: () => void;
  onEditResend?: (message: ChatMessageItem) => void;
  onTypingChange?: (typing: boolean) => void;
  isStreaming: boolean;
  phase?: ChatPhase;
  speakReplies: boolean;
  onToggleSpeakReplies: () => void;
  starterPrompts?: string[];
  showIdleNudge?: boolean;
  onSelectMemory?: (memory: MemoryRecord) => void;
  onFeedback?: (message: ChatMessageItem, verdict: 'like_me' | 'ai_slop') => void;
  onResetSession?: () => void;
  onForgetVisitor?: () => void;
  error?: string | null;
  onClose: () => void;
  className?: string;
}

const DEFAULT_STARTER_PROMPTS = [
  'What are you building lately?',
  'Share a favorite recent memory',
  'Tell me how you think about design',
];

const SCROLL_PIN_THRESHOLD_PX = 48;

type SpeechRecLike = {
  continuous: boolean;
  interimResults: boolean;
  lang: string;
  onresult: ((ev: { results: ArrayLike<{ 0: { transcript: string } }> }) => void) | null;
  onerror: (() => void) | null;
  onend: (() => void) | null;
  start: () => void;
  stop: () => void;
};

function safeHref(raw: string): string | null {
  try {
    const parsed = new URL(raw);
    if (parsed.protocol === 'https:' || parsed.protocol === 'http:') {
      return parsed.toString();
    }
    return null;
  } catch {
    return null;
  }
}

function renderInlineFormatted(text: string): React.ReactNode {
  const parts = text.split(/(`[^`\n]+`|\*\*[^*\n]+\*\*|\[[^\]\n]+\]\(https?:\/\/[^\s)]+\))/g);
  return parts.map((part, idx) => {
    if (part.startsWith('`') && part.endsWith('`') && part.length > 2) {
      return (
        <code
          key={idx}
          className="rounded-[4px] border border-hairline bg-void px-1 py-0.5 font-mono text-[11.5px] text-ink-primary"
        >
          {part.slice(1, -1)}
        </code>
      );
    }
    if (part.startsWith('**') && part.endsWith('**') && part.length > 4) {
      return (
        <strong key={idx} className="font-semibold text-ink-primary">
          {part.slice(2, -2)}
        </strong>
      );
    }
    const linkMatch = part.match(/^\[([^\]\n]+)\]\((https?:\/\/[^\s)]+)\)$/);
    if (linkMatch) {
      const href = safeHref(linkMatch[2]);
      if (href) {
        return (
          <a
            key={idx}
            href={href}
            target="_blank"
            rel="noreferrer"
            className="text-signal underline underline-offset-2 hover:text-signal-hover"
          >
            {linkMatch[1]}
          </a>
        );
      }
    }
    return part;
  });
}

function renderMessageBody(text: string): React.ReactNode {
  const blocks = text.split(/(```[\s\S]*?```)/g);
  return blocks.map((block, bIdx) => {
    if (block.startsWith('```') && block.endsWith('```') && block.length >= 6) {
      const inner = block.slice(3, -3).replace(/^[a-zA-Z0-9_-]*\n/, '');
      return (
        <pre
          key={bIdx}
          className="my-2 overflow-x-auto rounded-[8px] border border-hairline bg-void p-2.5 font-mono text-[11.5px] leading-relaxed text-ink-primary"
        >
          <code>{inner}</code>
        </pre>
      );
    }
    const lines = block.split('\n');
    const out: React.ReactNode[] = [];
    let listItems: string[] = [];
    const flushList = (keyPrefix: string) => {
      if (listItems.length === 0) return;
      out.push(
        <ul key={`${keyPrefix}-ul`} className="my-1.5 list-disc space-y-1 pl-4">
          {listItems.map((li, i) => (
            <li key={i}>{renderInlineFormatted(li)}</li>
          ))}
        </ul>
      );
      listItems = [];
    };

    lines.forEach((line, lIdx) => {
      const bullet = line.match(/^\s*[-*•]\s+(.*)$/);
      if (bullet) {
        listItems.push(bullet[1]);
        return;
      }
      flushList(`${bIdx}-${lIdx}`);
      if (!line.trim()) {
        if (lIdx > 0 && lIdx < lines.length - 1) {
          out.push(<span key={`${bIdx}-${lIdx}-br`} className="block h-2" />);
        }
        return;
      }
      out.push(
        <span key={`${bIdx}-${lIdx}-ln`} className="block">
          {renderInlineFormatted(line)}
        </span>
      );
    });
    flushList(`${bIdx}-end`);
    return <React.Fragment key={bIdx}>{out}</React.Fragment>;
  });
}

function phaseLabel(phase: ChatPhase, isStreaming: boolean): string {
  if (phase === 'recalling') return 'RECALLING';
  if (phase === 'speaking') return 'SPEAKING';
  if (phase === 'thinking' || isStreaming) return 'THINKING';
  return 'READY';
}

function formatAskError(raw: string): string {
  const trimmed = raw.trim();
  if (!trimmed) {
    return 'Could not send your question right now. Please try again.';
  }
  try {
    const parsed = JSON.parse(trimmed) as { detail?: unknown; message?: unknown };
    if (typeof parsed.detail === 'string' && parsed.detail.trim()) {
      return parsed.detail.trim();
    }
    if (typeof parsed.message === 'string' && parsed.message.trim()) {
      return parsed.message.trim();
    }
  } catch {
    // Plain-text error message.
  }
  return trimmed;
}

type EscalationState =
  | { status: 'idle' }
  | { status: 'sending' }
  | { status: 'sent'; outcome: 'queued' | 'already_queued'; displayName: string }
  | { status: 'error'; message: string };

export function ChatPanel({
  displayName,
  personaHandle,
  messages,
  inputValue,
  onInputChange,
  onSend,
  onStop,
  onRetry,
  onEditResend,
  onTypingChange,
  isStreaming,
  phase = 'idle',
  speakReplies,
  onToggleSpeakReplies,
  starterPrompts,
  showIdleNudge = false,
  onSelectMemory,
  onFeedback,
  onResetSession,
  onForgetVisitor,
  error,
  onClose,
  className,
}: ChatPanelProps) {
  const scrollRef = React.useRef<HTMLDivElement | null>(null);
  const textareaRef = React.useRef<HTMLTextAreaElement | null>(null);
  const recognitionRef = React.useRef<SpeechRecLike | null>(null);
  const pinnedToBottomRef = React.useRef(true);
  const [showJumpToLatest, setShowJumpToLatest] = React.useState(false);
  const [copiedId, setCopiedId] = React.useState<string | null>(null);
  const [dictating, setDictating] = React.useState(false);
  const [dictateHint, setDictateHint] = React.useState<string | null>(null);
  const [escalations, setEscalations] = React.useState<Record<string, EscalationState>>({});

  const resolvedStarters =
    starterPrompts && starterPrompts.length > 0
      ? starterPrompts
      : DEFAULT_STARTER_PROMPTS;
  const hasUserTurn = messages.some((m) => m.sender === 'user');
  const shouldShowStarters = (!hasUserTurn || showIdleNudge) && !isStreaming;
  const lastUserMsgId = React.useMemo(() => {
    for (let i = messages.length - 1; i >= 0; i -= 1) {
      if (messages[i].sender === 'user') return messages[i].id;
    }
    return null;
  }, [messages]);

  const updatePinnedState = React.useCallback(() => {
    const el = scrollRef.current;
    if (!el) return;
    const distance = el.scrollHeight - el.scrollTop - el.clientHeight;
    const isPinned = distance <= SCROLL_PIN_THRESHOLD_PX;
    pinnedToBottomRef.current = isPinned;
    if (isPinned) {
      setShowJumpToLatest(false);
    }
  }, []);

  React.useEffect(() => {
    const el = scrollRef.current;
    if (!el) return;
    if (pinnedToBottomRef.current) {
      el.scrollTop = el.scrollHeight;
      setShowJumpToLatest(false);
    } else if (messages.length > 0) {
      setShowJumpToLatest(true);
    }
  }, [messages]);

  React.useEffect(() => {
    textareaRef.current?.focus();
    return () => {
      recognitionRef.current?.stop();
    };
  }, []);

  // Auto-grow textarea height smoothly up to 140px.
  React.useEffect(() => {
    const el = textareaRef.current;
    if (!el) return;
    el.style.height = 'auto';
    el.style.height = `${Math.min(140, Math.max(40, el.scrollHeight))}px`;
  }, [inputValue]);

  const scrollToBottom = React.useCallback(() => {
    const el = scrollRef.current;
    if (!el) return;
    pinnedToBottomRef.current = true;
    el.scrollTop = el.scrollHeight;
    setShowJumpToLatest(false);
  }, []);

  const draftStorageKey = `parame:chat-draft:${displayName.trim().toLowerCase() || 'twin'}`;
  const draftHandleKey = displayName.trim().toLowerCase() || 'twin';
  const draftRestoredRef = React.useRef(false);
  const tabOwnerIdRef = React.useRef(
    `tab_${Math.random().toString(36).slice(2, 10)}_${Date.now().toString(36)}`
  );
  const [isOffline, setIsOffline] = React.useState(false);
  const [queuedMessages, setQueuedMessages] = React.useState<QueuedChatMessage[]>([]);

  React.useEffect(() => {
    if (typeof window === 'undefined') return;
    setQueuedMessages(readOfflineQueue(draftHandleKey));
    const unsubscribe = subscribeOfflineQueue(draftHandleKey, setQueuedMessages);
    const syncOnline = () => {
      const offline = typeof navigator !== 'undefined' && navigator.onLine === false;
      setIsOffline(offline);
      if (!offline && !isStreaming) {
        const pending = readOfflineQueue(draftHandleKey);
        if (pending.length > 0 && claimOfflineFlushLock(draftHandleKey, tabOwnerIdRef.current)) {
          try {
            const first = pending[0];
            setQueuedMessages(removeOfflineMessage(draftHandleKey, first.id));
            onSend(first.text);
          } finally {
            releaseOfflineFlushLock(draftHandleKey, tabOwnerIdRef.current);
          }
        }
      }
    };
    syncOnline();
    window.addEventListener('online', syncOnline);
    window.addEventListener('offline', syncOnline);
    return () => {
      unsubscribe();
      window.removeEventListener('online', syncOnline);
      window.removeEventListener('offline', syncOnline);
    };
  }, [draftHandleKey, isStreaming, onSend]);

  const readDraft = React.useCallback((key: string): string | null => {
    try {
      const fromLocal = window.localStorage.getItem(key);
      if (fromLocal !== null) return fromLocal;
    } catch {
      // Fallback to sessionStorage when localStorage is unavailable.
    }
    try {
      return window.sessionStorage.getItem(key);
    } catch {
      return null;
    }
  }, []);

  const writeDraft = React.useCallback((key: string, value: string | null) => {
    try {
      if (value) window.localStorage.setItem(key, value);
      else window.localStorage.removeItem(key);
    } catch {
      // Ignore unavailable storage.
    }
    try {
      if (value) window.sessionStorage.setItem(key, value);
      else window.sessionStorage.removeItem(key);
    } catch {
      // Ignore unavailable storage.
    }
  }, []);

  // Restore unsent draft after reload or browser restart when parent input starts empty.
  React.useEffect(() => {
    if (draftRestoredRef.current) return;
    draftRestoredRef.current = true;
    if (inputValue) return;
    const saved = readDraft(draftStorageKey);
    if (saved && saved.trim()) {
      onInputChange(saved);
    }
  }, [draftStorageKey, inputValue, onInputChange, readDraft]);

  // Keep draft synced so unexpected offline/reload/quit never drops visitor messages.
  React.useEffect(() => {
    if (!draftRestoredRef.current) return;
    writeDraft(draftStorageKey, inputValue || null);
  }, [draftStorageKey, inputValue, writeDraft]);

  const submitCurrent = React.useCallback(() => {
    const clean = inputValue.trim();
    if (!clean || isStreaming) {
      return;
    }
    if (dictating) {
      recognitionRef.current?.stop();
      setDictating(false);
    }
    writeDraft(draftStorageKey, null);
    pinnedToBottomRef.current = true;
    onTypingChange?.(false);
    if (typeof navigator !== 'undefined' && navigator.onLine === false) {
      setQueuedMessages(enqueueOfflineMessage(draftHandleKey, clean));
      onInputChange('');
      return;
    }
    onSend(clean);
  }, [draftStorageKey, draftHandleKey, inputValue, isStreaming, dictating, onSend, onInputChange, onTypingChange, writeDraft]);

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    submitCurrent();
  };

  const handleKeyDown = (e: React.KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === 'Enter' && !e.shiftKey) {
      e.preventDefault();
      submitCurrent();
    }
  };

  const handleToggleDictation = () => {
    setDictateHint(null);
    if (dictating) {
      recognitionRef.current?.stop();
      setDictating(false);
      return;
    }
    if (typeof window === 'undefined') return;
    const w = window as unknown as {
      SpeechRecognition?: new () => SpeechRecLike;
      webkitSpeechRecognition?: new () => SpeechRecLike;
    };
    const Ctor = w.SpeechRecognition || w.webkitSpeechRecognition;
    if (!Ctor) {
      setDictateHint('Voice dictation needs Chrome/Edge or use Talk for live voice.');
      return;
    }
    const rec = new Ctor();
    rec.continuous = false;
    rec.interimResults = true;
    rec.lang = 'en-US';
    rec.onresult = (ev) => {
      const parts: string[] = [];
      for (let i = 0; i < ev.results.length; i += 1) {
        const piece = ev.results[i]?.[0]?.transcript?.trim();
        if (piece) parts.push(piece);
      }
      if (parts.length > 0) {
        const joined = parts.join(' ');
        onInputChange(joined);
        onTypingChange?.(joined.trim().length > 0);
      }
    };
    rec.onerror = () => setDictating(false);
    rec.onend = () => setDictating(false);
    recognitionRef.current = rec;
    setDictating(true);
    try {
      rec.start();
    } catch {
      setDictating(false);
    }
  };

  const handleCopy = async (id: string, text: string) => {
    try {
      await navigator.clipboard.writeText(text);
      setCopiedId(id);
      window.setTimeout(() => setCopiedId((prev) => (prev === id ? null : prev)), 1500);
    } catch {
      // Clipboard unavailable.
    }
  };

  const handleEscalateQuestion = React.useCallback(
    async (msg: ChatMessageItem) => {
      const question = msg.flywheelOffer?.question_draft?.trim();
      const targetHandle = (personaHandle ?? '').trim().toLowerCase();
      if (!question || !targetHandle) {
        setEscalations((prev) => ({
          ...prev,
          [msg.id]: {
            status: 'error',
            message: 'Unable to identify this twin right now. Please try again.',
          },
        }));
        return;
      }

      setEscalations((prev) => ({ ...prev, [msg.id]: { status: 'sending' } }));

      const turnstileToken = await getTurnstileToken('flywheel_ask');
      if (getTurnstileSiteKey() && !turnstileToken) {
        setEscalations((prev) => ({
          ...prev,
          [msg.id]: { status: 'error', message: TURNSTILE_CLIENT_ERROR_MESSAGE },
        }));
        return;
      }

      const { data, error: askError } = await api.flywheel.ask({
        persona_handle: targetHandle,
        question,
        turnstile_token: turnstileToken ?? undefined,
      });

      if (askError || !data) {
        setEscalations((prev) => ({
          ...prev,
          [msg.id]: {
            status: 'error',
            message: formatAskError(askError ?? ''),
          },
        }));
        return;
      }

      setEscalations((prev) => ({
        ...prev,
        [msg.id]: {
          status: 'sent',
          outcome: data.status === 'already_queued' ? 'already_queued' : 'queued',
          displayName: data.display_name || displayName,
        },
      }));
    },
    [displayName, personaHandle]
  );

  return (
    <section
      aria-label="Chat with twin"
      className={cn(
        'relative flex h-full min-h-[280px] flex-col overflow-hidden bg-chassis',
        className
      )}
    >
      <header className="flex items-center justify-between border-b border-hairline px-4 py-3">
        <div className="flex items-center gap-2.5">
          <span className="caliper-label text-ink-primary">CHAT</span>
          <span
            data-testid="chat-phase-label"
            className={cn(
              'font-mono text-[10px] uppercase tracking-[0.08em]',
              phase === 'recalling' || phase === 'thinking' || isStreaming
                ? 'text-state-warn'
                : phase === 'speaking'
                  ? 'text-state-live'
                  : 'text-ink-muted'
            )}
          >
            {phaseLabel(phase, isStreaming)}
          </span>
        </div>

        <div className="flex items-center gap-1.5">
          {onResetSession && hasUserTurn && (
            <button
              type="button"
              onClick={onResetSession}
              aria-label="New chat"
              title="Start fresh"
              className="inline-flex h-7 w-7 items-center justify-center rounded-[var(--radius-badge)] border border-hairline text-ink-secondary transition-colors duration-150 ease-detent hover:border-strong hover:text-ink-primary"
            >
              <RotateCcw className="h-3.5 w-3.5" aria-hidden="true" />
            </button>
          )}

          {onForgetVisitor && (
            <button
              type="button"
              onClick={onForgetVisitor}
              aria-label="Forget my chat history"
              title="Forget my session & notes"
              className="inline-flex h-7 w-7 items-center justify-center rounded-[var(--radius-badge)] border border-hairline text-ink-muted transition-colors duration-150 ease-detent hover:border-[color-mix(in_srgb,var(--state-error)_50%,transparent)] hover:text-state-error"
            >
              <Trash2 className="h-3.5 w-3.5" aria-hidden="true" />
            </button>
          )}

          <button
            type="button"
            onClick={onToggleSpeakReplies}
            aria-pressed={speakReplies}
            aria-label={speakReplies ? 'Mute spoken replies' : 'Speak replies'}
            className={cn(
              'inline-flex h-7 items-center gap-1.5 rounded-[var(--radius-badge)] border px-2 font-mono text-[10px] uppercase tracking-[0.06em] transition-colors duration-150 ease-detent',
              speakReplies
                ? 'border-[color-mix(in_srgb,var(--accent-signal)_60%,transparent)] bg-signal-wash text-signal'
                : 'border-hairline bg-well text-ink-muted hover:text-ink-primary'
            )}
          >
            {speakReplies ? (
              <Volume2 className="h-3 w-3" aria-hidden="true" />
            ) : (
              <VolumeX className="h-3 w-3" aria-hidden="true" />
            )}
            <span>Speak</span>
          </button>

          <button
            type="button"
            onClick={onClose}
            aria-label="Close chat"
            className="inline-flex h-7 w-7 items-center justify-center rounded-[var(--radius-badge)] border border-hairline text-ink-secondary transition-colors duration-150 ease-detent hover:border-strong hover:text-ink-primary"
          >
            <X className="h-3.5 w-3.5" aria-hidden="true" />
          </button>
        </div>
      </header>

      <div
        ref={scrollRef}
        onScroll={updatePinnedState}
        className="flex-1 space-y-3 overflow-y-auto p-4"
      >
        {messages.map((m) => (
          <div
            key={m.id}
            className={cn(
              'flex',
              m.sender === 'user' ? 'justify-end' : 'justify-start'
            )}
          >
            <div
              className={cn(
                'max-w-[88%] rounded-[var(--radius-control)] border px-3.5 py-2.5 text-[13px] leading-relaxed',
                m.sender === 'user'
                  ? 'border-[color-mix(in_srgb,var(--accent-signal)_40%,transparent)] bg-signal-wash text-ink-primary'
                  : 'border-hairline bg-well text-ink-primary'
              )}
            >
              <div className="mb-1 flex items-center justify-between gap-3">
                <span className="font-mono text-[9px] uppercase tracking-[0.08em] text-ink-muted">
                  {m.sender === 'user' ? 'YOU' : displayName}
                  {m.source === 'voice' ? ' · VOICE' : ''}
                  {m.source === 'voice' && m.streaming ? (
                    <span className="ml-1.5 text-signal">· LIVE</span>
                  ) : null}
                  {m.sender === 'twin' && typeof m.latencyMs === 'number' && !m.streaming ? (
                    <span className="ml-1.5 tabular-nums opacity-75">
                      · {m.provider ? `${m.provider} ` : ''}
                      {Math.round(m.latencyMs)}ms
                    </span>
                  ) : null}
                </span>

                {m.sender === 'user' && m.id === lastUserMsgId && onEditResend && !isStreaming && !m.streaming && (
                  <button
                    type="button"
                    onClick={() => onEditResend(m)}
                    aria-label="Edit message"
                    title="Edit & resend"
                    className="inline-flex h-7 w-7 items-center justify-center rounded-[4px] text-ink-muted transition-colors hover:bg-raised hover:text-ink-primary"
                  >
                    <Pencil className="h-3 w-3" aria-hidden="true" />
                  </button>
                )}

                {m.sender === 'twin' && m.id !== 'welcome' && !m.streaming && m.text && (
                  <div className="flex items-center gap-1">
                    <button
                      type="button"
                      onClick={() => void handleCopy(m.id, m.text)}
                      aria-label="Copy message"
                      className="inline-flex h-7 w-7 items-center justify-center rounded-[4px] text-ink-muted transition-colors hover:bg-raised hover:text-ink-primary"
                    >
                      {copiedId === m.id ? (
                        <Check className="h-3.5 w-3.5 text-state-live" aria-hidden="true" />
                      ) : (
                        <Copy className="h-3.5 w-3.5" aria-hidden="true" />
                      )}
                    </button>
                    {onFeedback && (
                      <>
                        <button
                          type="button"
                          onClick={() => onFeedback(m, 'like_me')}
                          aria-label="Sounds like them"
                          aria-pressed={m.feedback === 'like_me'}
                          className={cn(
                            'inline-flex h-7 w-7 items-center justify-center rounded-[4px] transition-colors',
                            m.feedback === 'like_me'
                              ? 'bg-signal-wash text-signal'
                              : 'text-ink-muted hover:bg-raised hover:text-ink-primary'
                          )}
                        >
                          <ThumbsUp className="h-3.5 w-3.5" aria-hidden="true" />
                        </button>
                        <button
                          type="button"
                          onClick={() => onFeedback(m, 'ai_slop')}
                          aria-label="Feels robotic"
                          aria-pressed={m.feedback === 'ai_slop'}
                          className={cn(
                            'inline-flex h-7 w-7 items-center justify-center rounded-[4px] transition-colors',
                            m.feedback === 'ai_slop'
                              ? 'bg-[color-mix(in_srgb,var(--state-warn)_18%,transparent)] text-state-warn'
                              : 'text-ink-muted hover:bg-raised hover:text-ink-primary'
                          )}
                        >
                          <ThumbsDown className="h-3.5 w-3.5" aria-hidden="true" />
                        </button>
                      </>
                    )}
                  </div>
                )}
              </div>

              <div
                className={cn(
                  'whitespace-pre-wrap break-words transition-colors duration-150',
                  m.source === 'voice' && m.streaming ? 'text-ink-secondary' : 'text-ink-primary'
                )}
              >
                {m.text ? (
                  <>
                    {renderMessageBody(m.text)}
                    {m.source === 'voice' && m.streaming && (
                      <span
                        aria-hidden="true"
                        className="ml-1 inline-block h-3.5 w-[2px] animate-pulse align-middle bg-signal motion-reduce:animate-none"
                      />
                    )}
                  </>
                ) : m.streaming
                  ? phase === 'recalling'
                    ? 'Checking memories…'
                    : 'Thinking…'
                  : ''}
              </div>

              {m.sender === 'twin' && m.memories && m.memories.length > 0 && (
                <div className="mt-2 flex flex-wrap gap-1.5 border-t border-hairline pt-2">
                  {m.memories.slice(0, 3).map((mem) => (
                    <button
                      key={mem.id}
                      type="button"
                      onClick={() => onSelectMemory?.(mem)}
                      className="max-w-full truncate rounded-[var(--radius-badge)] border border-hairline bg-void px-2 py-0.5 font-mono text-[10px] text-ink-secondary transition-colors hover:border-signal hover:text-ink-primary"
                      title={mem.caption}
                    >
                      ↳ {mem.caption.slice(0, 42)}
                      {mem.caption.length > 42 ? '…' : ''}
                    </button>
                  ))}
                </div>
              )}

              {m.sender === 'twin' && !m.streaming && m.flywheelOffer?.question_draft?.trim() && (() => {
                const esc = escalations[m.id] ?? { status: 'idle' };
                const promptText =
                  m.flywheelOffer.prompt?.trim() ||
                  `Not sure on that one — ask the real ${displayName}?`;
                return (
                  <div
                    data-testid="flywheel-offer-row"
                    className="mt-2 flex flex-wrap items-center justify-between gap-2 border-t border-hairline pt-2 text-[11.5px]"
                  >
                    {esc.status === 'sent' ? (
                      <p role="status" className="inline-flex items-center gap-1.5 text-state-live">
                        <Check className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                        <span>
                          {esc.outcome === 'already_queued'
                            ? `Already in ${esc.displayName}'s queue.`
                            : `Sent to ${esc.displayName} — they can answer in their vault.`}
                        </span>
                      </p>
                    ) : esc.status === 'error' ? (
                      <div className="flex w-full flex-wrap items-center justify-between gap-2">
                        <span role="alert" className="min-w-0 flex-1 text-state-error">
                          {esc.message}
                        </span>
                        <button
                          type="button"
                          onClick={() => void handleEscalateQuestion(m)}
                          className="inline-flex h-7 shrink-0 items-center rounded-[var(--radius-badge)] border border-[color-mix(in_srgb,var(--state-error)_50%,transparent)] px-2.5 font-mono text-[10px] uppercase tracking-[0.06em] text-state-error transition-colors duration-150 ease-detent hover:bg-[color-mix(in_srgb,var(--state-error)_12%,transparent)]"
                        >
                          Retry
                        </button>
                      </div>
                    ) : (
                      <>
                        <span className="min-w-0 flex-1 text-ink-secondary">
                          {promptText}
                        </span>
                        <button
                          type="button"
                          disabled={esc.status === 'sending'}
                          onClick={() => void handleEscalateQuestion(m)}
                          className="inline-flex h-7 shrink-0 items-center gap-1.5 rounded-[var(--radius-badge)] border border-[color-mix(in_srgb,var(--accent-signal)_55%,transparent)] bg-transparent px-2.5 font-mono text-[10px] font-medium text-signal transition-colors duration-150 ease-detent hover:bg-signal-wash disabled:cursor-not-allowed disabled:opacity-60"
                        >
                          {esc.status === 'sending' ? (
                            <>
                              <Loader2 className="h-3 w-3 animate-spin" aria-hidden="true" />
                              <span>Sending…</span>
                            </>
                          ) : (
                            <span>Ask real {displayName}</span>
                          )}
                        </button>
                      </>
                    )}
                  </div>
                );
              })()}
            </div>
          </div>
        ))}

        {shouldShowStarters && (
          <div className="space-y-2 rounded-[var(--radius-control)] border border-hairline bg-[color-mix(in_srgb,var(--bg-void)_56%,transparent)] p-3">
            <span className="caliper-label block">TRY ASKING</span>
            <div className="flex flex-wrap gap-1.5">
              {resolvedStarters.map((prompt) => (
                <button
                  key={prompt}
                  type="button"
                  onClick={() => {
                    pinnedToBottomRef.current = true;
                    onSend(prompt);
                  }}
                  className="rounded-[var(--radius-badge)] border border-hairline bg-well px-2.5 py-1.5 text-left text-[11.5px] text-ink-secondary transition-colors duration-150 ease-detent hover:border-[color-mix(in_srgb,var(--accent-signal)_60%,transparent)] hover:text-ink-primary"
                >
                  {prompt}
                </button>
              ))}
            </div>
          </div>
        )}

        {queuedMessages.length > 0 && (
          <div
            role="status"
            aria-live="polite"
            className="flex items-center justify-between gap-2 rounded-[8px] border border-[color-mix(in_srgb,var(--state-warn)_45%,transparent)] bg-[color-mix(in_srgb,var(--state-warn)_12%,transparent)] px-3 py-1.5 text-[11px] text-state-warn"
          >
            <span className="truncate font-mono">
              {queuedMessages.length} queued message{queuedMessages.length === 1 ? '' : 's'}
            </span>
            <div className="flex shrink-0 items-center gap-2">
              {!isOffline && !isStreaming && (
                <button
                  type="button"
                  onClick={() => {
                    if (!claimOfflineFlushLock(draftHandleKey, tabOwnerIdRef.current)) return;
                    try {
                      const first = readOfflineQueue(draftHandleKey)[0] ?? queuedMessages[0];
                      if (!first) return;
                      setQueuedMessages(removeOfflineMessage(draftHandleKey, first.id));
                      onSend(first.text);
                    } finally {
                      releaseOfflineFlushLock(draftHandleKey, tabOwnerIdRef.current);
                    }
                  }}
                  className="font-mono text-[10px] uppercase tracking-[0.06em] underline hover:text-ink-primary"
                >
                  Send now
                </button>
              )}
              <button
                type="button"
                onClick={() => {
                  clearOfflineQueue(draftHandleKey);
                  setQueuedMessages([]);
                }}
                className="font-mono text-[10px] uppercase tracking-[0.06em] text-ink-muted hover:text-ink-primary"
              >
                Clear
              </button>
            </div>
          </div>
        )}

        {error && (
          <div
            role="alert"
            className="flex items-center justify-between gap-2 rounded-[var(--radius-control)] border border-[color-mix(in_srgb,var(--state-error)_40%,transparent)] bg-[color-mix(in_srgb,var(--state-error)_10%,transparent)] px-3 py-2 text-[12px] text-state-error"
          >
            <span className="min-w-0 flex-1">{error}</span>
            {onRetry && !isStreaming && (
              <button
                type="button"
                onClick={onRetry}
                className="shrink-0 rounded-[var(--radius-badge)] border border-[color-mix(in_srgb,var(--state-error)_45%,transparent)] px-2 py-0.5 font-mono text-[10px] uppercase tracking-[0.06em] hover:bg-[color-mix(in_srgb,var(--state-error)_18%,transparent)]"
              >
                Retry
              </button>
            )}
          </div>
        )}
      </div>

      {showJumpToLatest && (
        <button
          type="button"
          onClick={scrollToBottom}
          aria-label="Jump to latest"
          className="absolute bottom-[74px] right-4 inline-flex items-center gap-1 rounded-full border border-signal bg-chassis px-3 py-1 font-mono text-[10px] uppercase tracking-[0.06em] text-signal shadow-lg backdrop-blur-md transition-colors hover:bg-signal-wash"
        >
          <ArrowDown className="h-3 w-3" aria-hidden="true" />
          <span>Latest</span>
        </button>
      )}

      {isOffline && (
        <div
          role="status"
          aria-live="polite"
          className="border-t border-[color-mix(in_srgb,var(--state-warn)_45%,transparent)] bg-[color-mix(in_srgb,var(--state-warn)_10%,transparent)] px-3.5 py-1.5 text-[11px] text-state-warn"
        >
          Offline — your draft is saved locally until you reconnect.
        </div>
      )}

      {dictateHint && (
        <div className="border-t border-hairline bg-well px-3.5 py-1.5 text-[11px] text-ink-secondary">
          {dictateHint}
        </div>
      )}

      <form
        onSubmit={handleSubmit}
        className="flex items-end gap-1.5 border-t border-hairline bg-[color-mix(in_srgb,var(--bg-void)_40%,transparent)] p-3"
      >
        <button
          type="button"
          onClick={handleToggleDictation}
          disabled={isStreaming}
          aria-pressed={dictating}
          aria-label={dictating ? 'Stop dictation' : 'Dictate message'}
          title={dictating ? 'Stop voice dictation' : 'Dictate with microphone'}
          className={cn(
            'inline-flex h-10 w-10 shrink-0 items-center justify-center rounded-[var(--radius-control)] border transition-colors duration-150 ease-detent disabled:cursor-not-allowed disabled:opacity-40',
            dictating
              ? 'border-signal bg-signal text-signal-ink'
              : 'border-hairline bg-well text-ink-secondary hover:border-strong hover:text-ink-primary'
          )}
        >
          {dictating ? (
            <MicOff className="h-4 w-4" aria-hidden="true" />
          ) : (
            <Mic className="h-4 w-4" aria-hidden="true" />
          )}
        </button>

        <textarea
          ref={textareaRef}
          rows={1}
          value={inputValue}
          onChange={(e) => {
            onInputChange(e.target.value);
            onTypingChange?.(e.target.value.trim().length > 0);
          }}
          onKeyDown={handleKeyDown}
          onBlur={() => onTypingChange?.(false)}
          placeholder={dictating ? 'Listening…' : `Ask ${displayName} anything…`}
          className="max-h-[140px] min-h-[40px] flex-1 resize-none rounded-[var(--radius-control)] border border-hairline bg-well px-3 py-2.5 text-[13px] leading-snug text-ink-primary placeholder:text-ink-muted focus:border-signal focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-signal"
        />

        {isStreaming && onStop ? (
          <button
            type="button"
            onClick={onStop}
            aria-label="Stop response"
            className="inline-flex h-10 w-10 shrink-0 items-center justify-center rounded-[var(--radius-control)] border border-[color-mix(in_srgb,var(--accent-signal)_60%,transparent)] bg-signal-wash text-signal hover:bg-[color-mix(in_srgb,var(--accent-signal)_20%,transparent)]"
          >
            <Square className="h-3.5 w-3.5 fill-current" aria-hidden="true" />
          </button>
        ) : (
          <button
            type="submit"
            disabled={!inputValue.trim()}
            aria-label="Send message"
            className="inline-flex h-10 w-10 shrink-0 items-center justify-center rounded-[var(--radius-control)] bg-signal text-signal-ink transition-colors duration-150 ease-detent hover:bg-signal-hover disabled:border disabled:border-hairline disabled:bg-well disabled:text-ink-muted disabled:cursor-not-allowed"
          >
            <Send className="h-4 w-4" aria-hidden="true" />
          </button>
        )}
      </form>
    </section>
  );
}
