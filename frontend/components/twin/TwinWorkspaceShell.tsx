'use client';

import * as React from 'react';
import dynamic from 'next/dynamic';
import Link from 'next/link';
import type { MemoryRecord } from '@/lib/api';
import type { VoiceBus } from '@/lib/twin/voice-bus';
import type { ActivePanel } from '@/components/twin/Dock';
import type { ChatMessageItem, ChatPhase } from '@/components/twin/ChatPanel';

const PanelLoadingFallback = () => (
  <div className="flex h-full w-full items-center justify-center bg-chassis p-6">
    <span className="caliper-label">LOADING</span>
  </div>
);

const ChatPanel = dynamic(
  () => import('@/components/twin/ChatPanel').then((mod) => mod.ChatPanel),
  { ssr: false, loading: PanelLoadingFallback }
);
const SingPanel = dynamic(
  () => import('@/components/twin/SingPanel').then((mod) => mod.SingPanel),
  { ssr: false, loading: PanelLoadingFallback }
);
const MemoryDrawer = dynamic(
  () => import('@/components/twin/MemoryDrawer').then((mod) => mod.MemoryDrawer),
  { ssr: false, loading: PanelLoadingFallback }
);

export function TwinNotFoundShell() {
  return (
    <div className="min-h-screen bg-void text-ink-primary flex flex-col">
      <header className="sticky top-0 z-30 border-b border-hairline bg-[color-mix(in_srgb,var(--bg-void)_90%,transparent)] backdrop-blur-md">
        <div className="mx-auto flex h-14 max-w-6xl items-center justify-between gap-4 px-4 sm:px-6">
          <Link
            href="/"
            prefetch={false}
            className="shrink-0 font-mono text-[11px] font-semibold uppercase tracking-[0.12em] text-ink-muted transition-colors duration-150 ease-detent hover:text-ink-primary"
          >
            ParaMe
          </Link>
          <span className="inline-flex items-center rounded-[var(--radius-badge)] border border-strong bg-chassis px-2 py-0.5 font-mono text-[10px] font-medium uppercase tracking-[0.1em] text-ink-secondary">
            AI TWIN
          </span>
        </div>
      </header>
      <main className="mx-auto flex w-full max-w-md flex-1 items-center justify-center px-4 py-12">
        <div className="w-full space-y-4 rounded-[var(--radius-card)] border border-hairline bg-chassis p-8 text-center">
          <div className="caliper-label text-state-error">404 · NOT FOUND</div>
          <h1 className="text-xl font-semibold text-ink-primary">Twin Not Found</h1>
          <p className="text-[13px] leading-relaxed text-ink-secondary">
            This digital twin does not exist or is not public.
          </p>
          <Link href="/" className="caliper-btn-signal inline-flex">
            Go Home
          </Link>
        </div>
      </main>
    </div>
  );
}

export interface TwinWorkspaceDrawerProps {
  activePanel: ActivePanel;
  handle: string;
  displayName: string;
  initialSongId: string | null;
  messages: ChatMessageItem[];
  chatInput: string;
  onChatInputChange: (value: string) => void;
  onSendMessage: (text: string) => void;
  onStop: () => void;
  onRetry: () => void;
  onEditResend: (msg: ChatMessageItem) => void;
  onTypingChange: (typing: boolean) => void;
  isStreaming: boolean;
  chatPhase: ChatPhase;
  speakReplies: boolean;
  onToggleSpeakReplies: () => void;
  starterPrompts: string[];
  showIdleNudge: boolean;
  onSelectMemory: (mem: MemoryRecord) => void;
  onFeedback: (msg: ChatMessageItem, verdict: 'like_me' | 'ai_slop') => void;
  onResetSession: () => void;
  onForgetVisitor: () => void;
  chatError: string | null;
  voiceBus: VoiceBus | null;
  onSingingChange: (singing: boolean) => void;
  memories: MemoryRecord[];
  memoriesLoading: boolean;
  onClose: () => void;
}

export function TwinWorkspaceDrawer({
  activePanel,
  handle,
  displayName,
  initialSongId,
  messages,
  chatInput,
  onChatInputChange,
  onSendMessage,
  onStop,
  onRetry,
  onEditResend,
  onTypingChange,
  isStreaming,
  chatPhase,
  speakReplies,
  onToggleSpeakReplies,
  starterPrompts,
  showIdleNudge,
  onSelectMemory,
  onFeedback,
  onResetSession,
  onForgetVisitor,
  chatError,
  voiceBus,
  onSingingChange,
  memories,
  memoriesLoading,
  onClose,
}: TwinWorkspaceDrawerProps) {
  if (activePanel === 'none') {
    return null;
  }
  return (
    <aside className="flex min-h-0 flex-1 flex-col border-t border-hairline bg-chassis lg:h-full lg:w-[400px] lg:flex-none lg:border-l lg:border-t-0 xl:w-[440px]">
      {activePanel === 'chat' && (
        <ChatPanel
          displayName={displayName}
          personaHandle={handle}
          messages={messages}
          inputValue={chatInput}
          onInputChange={onChatInputChange}
          onSend={onSendMessage}
          onStop={onStop}
          onRetry={onRetry}
          onEditResend={onEditResend}
          onTypingChange={onTypingChange}
          isStreaming={isStreaming}
          phase={chatPhase}
          speakReplies={speakReplies}
          onToggleSpeakReplies={onToggleSpeakReplies}
          starterPrompts={starterPrompts}
          showIdleNudge={showIdleNudge}
          onSelectMemory={onSelectMemory}
          onFeedback={onFeedback}
          onResetSession={onResetSession}
          onForgetVisitor={onForgetVisitor}
          error={chatError}
          onClose={onClose}
        />
      )}

      {activePanel === 'sing' && (
        <SingPanel
          username={handle}
          voiceBus={voiceBus}
          onSingingChange={onSingingChange}
          initialSongId={initialSongId}
          onClose={onClose}
        />
      )}

      {activePanel === 'memories' && (
        <MemoryDrawer
          memories={memories}
          loading={memoriesLoading}
          onAsk={onSendMessage}
          onClose={onClose}
        />
      )}
    </aside>
  );
}
