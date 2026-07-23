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

function KeyCap({ label }: { label: string }) {
  return (
    <kbd className="hidden sm:inline-flex items-center justify-center rounded-[4px] border border-hairline bg-void px-1 py-px font-mono text-[9px] uppercase tracking-[0.06em] text-ink-muted">
      {label}
    </kbd>
  );
}

export function Dock({
  callState,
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
        'flex flex-wrap items-center justify-center gap-2 rounded-[var(--radius-card)] border border-hairline bg-chassis p-2',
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
          'inline-flex h-10 items-center gap-2 rounded-[var(--radius-control)] px-4 text-[13px] font-semibold transition-colors duration-150 ease-detent',
          isLive
            ? 'border border-[color-mix(in_srgb,var(--state-error)_50%,transparent)] bg-[color-mix(in_srgb,var(--state-error)_15%,transparent)] text-state-error hover:bg-[color-mix(in_srgb,var(--state-error)_25%,transparent)]'
            : 'bg-signal text-signal-ink hover:bg-signal-hover',
          isConnecting && 'opacity-70 cursor-wait'
        )}
      >
        {isLive ? (
          <>
            <PhoneOff className="h-4 w-4" aria-hidden="true" />
            <span>End</span>
          </>
        ) : (
          <>
            <Phone className="h-4 w-4" aria-hidden="true" />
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
            'inline-flex h-10 items-center gap-2 rounded-[var(--radius-control)] border px-3 text-[13px] font-medium transition-colors duration-150 ease-detent',
            muted
              ? 'border-[color-mix(in_srgb,var(--state-warn)_50%,transparent)] bg-[color-mix(in_srgb,var(--state-warn)_10%,transparent)] text-state-warn'
              : 'border-strong bg-well text-ink-primary hover:bg-raised'
          )}
        >
          {muted ? (
            <MicOff className="h-4 w-4" aria-hidden="true" />
          ) : (
            <Mic className="h-4 w-4" aria-hidden="true" />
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
          className="inline-flex h-10 items-center gap-2 rounded-[var(--radius-control)] border border-[color-mix(in_srgb,var(--accent-signal)_50%,transparent)] bg-signal-wash px-3 text-[13px] font-medium text-signal transition-colors duration-150 ease-detent hover:bg-[color-mix(in_srgb,var(--accent-signal)_20%,transparent)]"
        >
          <Square className="h-3.5 w-3.5 fill-current" aria-hidden="true" />
          <span>Stop</span>
          <KeyCap label="Space" />
        </button>
      )}

      <span aria-hidden="true" className="mx-0.5 hidden h-5 w-px bg-border-hairline sm:inline-block" />

      <button
        type="button"
        onClick={() => togglePanel('chat')}
        aria-pressed={activePanel === 'chat'}
        aria-label="Type"
        className={cn(
          'inline-flex h-10 items-center gap-2 rounded-[var(--radius-control)] border px-3 text-[13px] font-medium transition-colors duration-150 ease-detent',
          activePanel === 'chat'
            ? 'border-signal bg-signal-wash text-ink-primary'
            : 'border-hairline bg-well text-ink-secondary hover:border-strong hover:text-ink-primary'
        )}
      >
        <MessageSquare className="h-4 w-4" aria-hidden="true" />
        <span>Type</span>
      </button>

      <button
        type="button"
        onClick={() => togglePanel('sing')}
        aria-pressed={activePanel === 'sing'}
        aria-label="Sing"
        className={cn(
          'inline-flex h-10 items-center gap-2 rounded-[var(--radius-control)] border px-3 text-[13px] font-medium transition-colors duration-150 ease-detent',
          activePanel === 'sing'
            ? 'border-signal bg-signal-wash text-ink-primary'
            : 'border-hairline bg-well text-ink-secondary hover:border-strong hover:text-ink-primary'
        )}
      >
        <Music2 className="h-4 w-4" aria-hidden="true" />
        <span>Sing</span>
      </button>

      <button
        type="button"
        onClick={() => togglePanel('memories')}
        aria-pressed={activePanel === 'memories'}
        aria-label="Memories"
        className={cn(
          'inline-flex h-10 items-center gap-2 rounded-[var(--radius-control)] border px-3 text-[13px] font-medium transition-colors duration-150 ease-detent',
          activePanel === 'memories'
            ? 'border-signal bg-signal-wash text-ink-primary'
            : 'border-hairline bg-well text-ink-secondary hover:border-strong hover:text-ink-primary'
        )}
      >
        <ImageIcon className="h-4 w-4" aria-hidden="true" />
        <span>Memories</span>
        {memoryCount > 0 && (
          <span className="rounded-[var(--radius-badge)] bg-raised px-1.5 py-0.5 font-mono text-[10px] tabular-nums text-oxide">
            {memoryCount}
          </span>
        )}
      </button>
    </nav>
  );
}
