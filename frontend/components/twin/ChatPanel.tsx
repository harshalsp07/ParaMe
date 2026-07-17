'use client';

import * as React from 'react';
import { Send, Volume2, VolumeX, X, Square } from 'lucide-react';
import { cn } from '@/lib/utils';

export interface ChatMessageItem {
  id: string;
  sender: 'user' | 'twin';
  text: string;
  streaming?: boolean;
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
  speakReplies: boolean;
  onToggleSpeakReplies: () => void;
  showIdleNudge?: boolean;
  error?: string | null;
  onClose: () => void;
  className?: string;
}

const STARTER_PROMPTS = [
  'What are you building lately?',
  'Share a favorite recent memory',
  'Tell me how you think about design',
];

export function ChatPanel({
  displayName,
  messages,
  inputValue,
  onInputChange,
  onSend,
  onStop,
  onTypingChange,
  isStreaming,
  speakReplies,
  onToggleSpeakReplies,
  showIdleNudge = false,
  error,
  onClose,
  className,
}: ChatPanelProps) {
  const scrollRef = React.useRef<HTMLDivElement | null>(null);
  const inputRef = React.useRef<HTMLInputElement | null>(null);

  React.useEffect(() => {
    const el = scrollRef.current;
    if (el) {
      el.scrollTop = el.scrollHeight;
    }
  }, [messages]);

  React.useEffect(() => {
    inputRef.current?.focus();
  }, []);

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    const clean = inputValue.trim();
    if (!clean || isStreaming) {
      return;
    }
    onTypingChange?.(false);
    onSend(clean);
  };

  return (
    <section
      aria-label="Chat with twin"
      className={cn(
        'flex h-full min-h-[420px] max-h-[600px] flex-col overflow-hidden rounded-[var(--radius-card)] border border-hairline bg-chassis',
        className
      )}
    >
      <header className="flex items-center justify-between border-b border-hairline px-4 py-3">
        <div className="flex items-center gap-2.5">
          <span className="caliper-label text-ink-primary">CHAT</span>
          <span className="font-mono text-[10px] uppercase tracking-[0.08em] text-ink-muted">
            {isStreaming ? 'STREAMING' : 'READY'}
          </span>
        </div>

        <div className="flex items-center gap-2">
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

      <div ref={scrollRef} className="flex-1 space-y-3 overflow-y-auto p-4">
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
              <span className="mb-1 block font-mono text-[9px] uppercase tracking-[0.08em] text-ink-muted">
                {m.sender === 'user' ? 'YOU' : displayName}
              </span>
              <p className="whitespace-pre-wrap">
                {m.text || (m.streaming ? '...' : '')}
              </p>
            </div>
          </div>
        ))}

        {showIdleNudge && !isStreaming && (
          <div className="space-y-2 rounded-[var(--radius-control)] border border-hairline bg-[color-mix(in_srgb,var(--bg-void)_60%,transparent)] p-3">
            <span className="caliper-label block">TRY ASKING</span>
            <div className="flex flex-wrap gap-1.5">
              {STARTER_PROMPTS.map((prompt) => (
                <button
                  key={prompt}
                  type="button"
                  onClick={() => onSend(prompt)}
                  className="rounded-[var(--radius-badge)] border border-hairline bg-well px-2.5 py-1 text-[11px] text-ink-secondary transition-colors duration-150 ease-detent hover:border-[color-mix(in_srgb,var(--accent-signal)_60%,transparent)] hover:text-ink-primary"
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

      <form
        onSubmit={handleSubmit}
        className="flex items-center gap-2 border-t border-hairline bg-[color-mix(in_srgb,var(--bg-void)_40%,transparent)] p-3"
      >
        <input
          ref={inputRef}
          type="text"
          value={inputValue}
          onChange={(e) => {
            onInputChange(e.target.value);
            onTypingChange?.(e.target.value.trim().length > 0);
          }}
          onFocus={() => onTypingChange?.(true)}
          onBlur={() => onTypingChange?.(false)}
          placeholder={`Ask ${displayName} anything...`}
          className="h-10 flex-1 rounded-[var(--radius-control)] border border-hairline bg-well px-3 text-[13px] text-ink-primary placeholder:text-ink-muted focus:border-signal focus:outline-none"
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
