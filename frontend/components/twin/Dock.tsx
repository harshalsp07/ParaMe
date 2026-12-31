'use client';

import * as React from 'react';
import {
  Mic,
  MicOff,
  Phone,
  PhoneOff,
  Square,
  MessageSquare,
  Music2,
  Image as ImageIcon,
} from 'lucide-react';
import { cn } from '@/lib/utils';

export type ActivePanel = 'none' | 'chat' | 'sing' | 'memories';

export interface DockProps {
  callState: 'idle' | 'connecting' | 'connected';
  callDurationS?: number;
  muted: boolean;
  canStop: boolean;
  activePanel: ActivePanel;
  memoryCount: number;
  onToggleTalk: () => void;
  onTalkHover?: () => void;
  onToggleMute: () => void;
  onStop: () => void;
  onSelectPanel: (panel: ActivePanel) => void;
  talkButtonRef?: React.RefObject<HTMLButtonElement | null>;
  className?: string;
}

function formatCallDuration(seconds: number): string {
  const s = Math.max(0, Math.floor(seconds));
  const m = Math.floor(s / 60);
  const rem = s % 60;
  return `${String(m).padStart(2, '0')}:${String(rem).padStart(2, '0')}`;
}

function KeyCap({ label }: { label: string }) {
  return (
    <kbd className="hidden sm:inline-flex items-center justify-center rounded-[4px] border border-hairline bg-void px-1 py-px font-mono text-[9px] uppercase tracking-[0.06em] text-ink-muted">
      {label}
    </kbd>
  );
}

export function Dock({
  callState,
  callDurationS = 0,
  muted,
  canStop,
  activePanel,
  memoryCount,
  onToggleTalk,
  onTalkHover,
  onToggleMute,
  onStop,
  onSelectPanel,
  talkButtonRef,
  className,
}: DockProps) {
  const isLive = callState === 'connected';
  const isConnecting = callState === 'connecting';

  const togglePanel = (panel: Exclude<ActivePanel, 'none'>) => {
    onSelectPanel(activePanel === panel ? 'none' : panel);
  };

  return (
    <nav
      aria-label="Twin controls"
      className={cn(
        'flex max-w-full flex-nowrap items-center justify-center gap-1.5 overflow-x-auto rounded-full border border-strong bg-[color-mix(in_srgb,var(--bg-chassis)_92%,transparent)] p-1.5 backdrop-blur-md shadow-[var(--shadow-floating)] sm:gap-2 sm:p-2',
        className
      )}
    >
      <button
        ref={talkButtonRef}
        type="button"
        onClick={onToggleTalk}
        onMouseEnter={onTalkHover}
        onFocus={onTalkHover}
        disabled={isConnecting}
        aria-pressed={isLive}
        aria-label={isLive ? 'End call' : isConnecting ? 'Connecting call' : 'Talk'}
        className={cn(
          'inline-flex h-10 shrink-0 whitespace-nowrap items-center gap-2 rounded-full px-4 text-[13px] font-semibold transition-[background-color,border-color,color,transform,opacity] duration-150 ease-detent active:scale-[0.97] sm:px-5',
          isLive
            ? 'border border-[color-mix(in_srgb,var(--state-error)_55%,transparent)] bg-[color-mix(in_srgb,var(--state-error)_18%,transparent)] text-state-error hover:bg-[color-mix(in_srgb,var(--state-error)_28%,transparent)]'
            : 'bg-signal text-signal-ink hover:bg-signal-hover',
          isConnecting && 'opacity-70 cursor-wait'
        )}
      >
        {isLive ? (
          <>
            <PhoneOff className="h-4 w-4 shrink-0" aria-hidden="true" />
            <span className="tabular-nums">
              {callDurationS > 0 ? `End ${formatCallDuration(callDurationS)}` : 'End'}
            </span>
          </>
        ) : (
          <>
            <Phone className="h-4 w-4 shrink-0" aria-hidden="true" />
            <span>{isConnecting ? 'Connecting' : 'Talk'}</span>
          </>
        )}
        <KeyCap label="T" />
      </button>

      {isLive && (
        <button
          type="button"
          onClick={onToggleMute}
          aria-pressed={muted}
          aria-label={muted ? 'Unmute microphone' : 'Mute microphone'}
          className={cn(
            'inline-flex h-10 shrink-0 whitespace-nowrap items-center gap-1.5 rounded-full border px-3 text-[13px] font-medium transition-colors duration-150 ease-detent',
            muted
              ? 'border-[color-mix(in_srgb,var(--state-warn)_50%,transparent)] bg-[color-mix(in_srgb,var(--state-warn)_12%,transparent)] text-state-warn'
              : 'border-strong bg-well text-ink-primary hover:bg-raised'
          )}
        >
          {muted ? (
            <MicOff className="h-4 w-4 shrink-0" aria-hidden="true" />
          ) : (
            <Mic className="h-4 w-4 shrink-0" aria-hidden="true" />
          )}
          <span className="hidden sm:inline">{muted ? 'Muted' : 'Mute'}</span>
          <KeyCap label="M" />
        </button>
      )}

      {canStop && (
        <button
          type="button"
          onClick={onStop}
          aria-label="Stop"
          className="inline-flex h-10 shrink-0 whitespace-nowrap items-center gap-1.5 rounded-full border border-[color-mix(in_srgb,var(--accent-signal)_50%,transparent)] bg-signal-wash px-3 text-[13px] font-medium text-signal transition-colors duration-150 ease-detent hover:bg-[color-mix(in_srgb,var(--accent-signal)_20%,transparent)]"
        >
          <Square className="h-3.5 w-3.5 shrink-0 fill-current" aria-hidden="true" />
          <span>Stop</span>
        </button>
      )}

      <span aria-hidden="true" className="mx-0.5 hidden h-5 w-px shrink-0 bg-border-hairline sm:inline-block" />

      <button
        type="button"
        onClick={() => togglePanel('chat')}
        aria-pressed={activePanel === 'chat'}
        aria-label="Type"
        className={cn(
          'inline-flex h-10 shrink-0 whitespace-nowrap items-center gap-1.5 rounded-full border px-3 text-[13px] font-medium transition-colors duration-150 ease-detent',
          activePanel === 'chat'
            ? 'border-signal bg-signal-wash text-ink-primary'
            : 'border-hairline bg-well text-ink-secondary hover:border-strong hover:text-ink-primary'
        )}
      >
        <MessageSquare className="h-4 w-4 shrink-0" aria-hidden="true" />
        <span className="hidden sm:inline">Type</span>
      </button>

      <button
        type="button"
        onClick={() => togglePanel('sing')}
        aria-pressed={activePanel === 'sing'}
        aria-label="Sing"
        className={cn(
          'inline-flex h-10 shrink-0 whitespace-nowrap items-center gap-1.5 rounded-full border px-3 text-[13px] font-medium transition-colors duration-150 ease-detent',
          activePanel === 'sing'
            ? 'border-signal bg-signal-wash text-ink-primary'
            : 'border-hairline bg-well text-ink-secondary hover:border-strong hover:text-ink-primary'
        )}
      >
        <Music2 className="h-4 w-4 shrink-0" aria-hidden="true" />
        <span className="hidden sm:inline">Sing</span>
      </button>

      <button
        type="button"
        onClick={() => togglePanel('memories')}
        aria-pressed={activePanel === 'memories'}
        aria-label="Memories"
        className={cn(
          'inline-flex h-10 shrink-0 whitespace-nowrap items-center gap-1.5 rounded-full border px-3 text-[13px] font-medium transition-colors duration-150 ease-detent',
          activePanel === 'memories'
            ? 'border-signal bg-signal-wash text-ink-primary'
            : 'border-hairline bg-well text-ink-secondary hover:border-strong hover:text-ink-primary'
        )}
      >
        <ImageIcon className="h-4 w-4 shrink-0" aria-hidden="true" />
        <span className="hidden sm:inline">Memories</span>
        {memoryCount > 0 && (
          <span className="rounded-full bg-raised px-1.5 py-0.5 font-mono text-[10px] leading-none tabular-nums text-oxide">
            {memoryCount}
          </span>
        )}
      </button>
    </nav>
  );
}
