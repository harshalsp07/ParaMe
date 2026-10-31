'use client';

import * as React from 'react';
import {
  ArrowDown,
  Check,
  Copy,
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
import type { MemoryRecord } from '@/lib/api';
import { cn } from '@/lib/utils';

export type ChatPhase = 'idle' | 'recalling' | 'thinking' | 'speaking';

export interface ChatMessageItem {
  id: string;
  sender: 'user' | 'twin';
  text: string;
  streaming?: boolean;
  memories?: MemoryRecord[];
  source?: 'text' | 'voice';
  feedback?: 'like_me' | 'ai_slop';
}

export interface ChatPanelProps {
  displayName: string;
  messages: ChatMessageItem[];
  inputValue: string;
  onInputChange: (value: string) => void;
  onSend: (text: string) => void;
  onStop?: () => void;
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

function renderInlineFormatted(text: string): React.ReactNode {
  const parts = text.split(/(`[^`\n]+`|\*\*[^*\n]+\*\*)/g);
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
    return part;
  });
}

function phaseLabel(phase: ChatPhase, isStreaming: boolean): string {
  if (phase === 'recalling') return 'RECALLING';
  if (phase === 'speaking') return 'SPEAKING';
  if (phase === 'thinking' || isStreaming) return 'THINKING';
  return 'READY';
}

export function ChatPanel({
  displayName,
  messages,
  inputValue,
  onInputChange,
  onSend,
  onStop,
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
  const pinnedToBottomRef = React.useRef(true);
  const [showJumpToLatest, setShowJumpToLatest] = React.useState(false);
  const [copiedId, setCopiedId] = React.useState<string | null>(null);

  const resolvedStarters =
    starterPrompts && starterPrompts.length > 0
      ? starterPrompts
      : DEFAULT_STARTER_PROMPTS;
  const hasUserTurn = messages.some((m) => m.sender === 'user');
  const shouldShowStarters = (!hasUserTurn || showIdleNudge) && !isStreaming;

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

  const submitCurrent = React.useCallback(() => {
    const clean = inputValue.trim();
    if (!clean || isStreaming) {
      return;
    }
    pinnedToBottomRef.current = true;
    onTypingChange?.(false);
    onSend(clean);
  }, [inputValue, isStreaming, onSend, onTypingChange]);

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

  const handleCopy = async (id: string, text: string) => {
    try {
      await navigator.clipboard.writeText(text);
      setCopiedId(id);
      window.setTimeout(() => setCopiedId((prev) => (prev === id ? null : prev)), 1500);
    } catch {
      // Clipboard unavailable.
    }
  };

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
            className="font-mono text-[10px] uppercase tracking-[0.08em] text-ink-muted"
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
                'max-w-[85%] rounded-[var(--radius-control)] border px-3.5 py-2.5 text-[13px] leading-relaxed',
                m.sender === 'user'
                  ? 'border-[color-mix(in_srgb,var(--accent-signal)_40%,transparent)] bg-signal-wash text-ink-primary'
                  : 'border-hairline bg-well text-ink-primary'
              )}
            >
              <div className="mb-1 flex items-center justify-between gap-3">
                <span className="font-mono text-[9px] uppercase tracking-[0.08em] text-ink-muted">
                  {m.sender === 'user' ? 'YOU' : displayName}
                  {m.source === 'voice' ? ' · VOICE' : ''}
                </span>

                {m.sender === 'twin' && m.id !== 'welcome' && !m.streaming && m.text && (
                  <div className="flex items-center gap-1">
                    <button
                      type="button"
                      onClick={() => void handleCopy(m.id, m.text)}
                      aria-label="Copy message"
                      className="inline-flex h-5 w-5 items-center justify-center rounded-[4px] text-ink-muted transition-colors hover:bg-raised hover:text-ink-primary"
                    >
                      {copiedId === m.id ? (
                        <Check className="h-3 w-3 text-state-live" aria-hidden="true" />
                      ) : (
                        <Copy className="h-3 w-3" aria-hidden="true" />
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
                            'inline-flex h-5 w-5 items-center justify-center rounded-[4px] transition-colors',
                            m.feedback === 'like_me'
                              ? 'bg-signal-wash text-signal'
                              : 'text-ink-muted hover:bg-raised hover:text-ink-primary'
                          )}
                        >
                          <ThumbsUp className="h-3 w-3" aria-hidden="true" />
                        </button>
                        <button
                          type="button"
                          onClick={() => onFeedback(m, 'ai_slop')}
                          aria-label="Feels robotic"
                          aria-pressed={m.feedback === 'ai_slop'}
                          className={cn(
                            'inline-flex h-5 w-5 items-center justify-center rounded-[4px] transition-colors',
                            m.feedback === 'ai_slop'
                              ? 'bg-[color-mix(in_srgb,var(--state-warn)_18%,transparent)] text-state-warn'
                              : 'text-ink-muted hover:bg-raised hover:text-ink-primary'
                          )}
                        >
                          <ThumbsDown className="h-3 w-3" aria-hidden="true" />
                        </button>
                      </>
                    )}
                  </div>
                )}
              </div>

              <p className="whitespace-pre-wrap">
                {m.text
                  ? renderInlineFormatted(m.text)
                  : m.streaming
                    ? phase === 'recalling'
                      ? 'Checking memories…'
                      : 'Thinking…'
                    : ''}
              </p>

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
            </div>
          </div>
        ))}

        {shouldShowStarters && (
          <div className="space-y-2 rounded-[var(--radius-control)] border border-hairline bg-[color-mix(in_srgb,var(--bg-void)_60%,transparent)] p-3">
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
                  className="rounded-[var(--radius-badge)] border border-hairline bg-well px-2.5 py-1 text-left text-[11px] text-ink-secondary transition-colors duration-150 ease-detent hover:border-[color-mix(in_srgb,var(--accent-signal)_60%,transparent)] hover:text-ink-primary"
                >
                  {prompt}
                </button>
              ))}
            </div>
          </div>
        )}

        {error && (
          <div
            role="alert"
            className="rounded-[var(--radius-control)] border border-[color-mix(in_srgb,var(--state-error)_40%,transparent)] bg-[color-mix(in_srgb,var(--state-error)_10%,transparent)] px-3 py-2 text-[12px] text-state-error"
          >
            {error}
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

      <form
        onSubmit={handleSubmit}
        className="flex items-end gap-2 border-t border-hairline bg-[color-mix(in_srgb,var(--bg-void)_40%,transparent)] p-3"
      >
        <textarea
          ref={textareaRef}
          rows={1}
          value={inputValue}
          onChange={(e) => {
            onInputChange(e.target.value);
            onTypingChange?.(e.target.value.trim().length > 0);
          }}
          onKeyDown={handleKeyDown}
          onFocus={() => onTypingChange?.(true)}
          onBlur={() => onTypingChange?.(false)}
          placeholder={`Ask ${displayName} anything...`}
          className="max-h-[140px] min-h-[40px] flex-1 resize-none rounded-[var(--radius-control)] border border-hairline bg-well px-3 py-2.5 text-[13px] leading-snug text-ink-primary placeholder:text-ink-muted focus:border-signal focus:outline-none"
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
            className="inline-flex h-10 w-10 shrink-0 items-center justify-center rounded-[var(--radius-control)] bg-signal text-signal-ink transition-colors duration-150 ease-detent hover:bg-signal-hover disabled:opacity-40 disabled:cursor-not-allowed"
          >
            <Send className="h-4 w-4" aria-hidden="true" />
          </button>
        )}
      </form>
    </section>
  );
}
