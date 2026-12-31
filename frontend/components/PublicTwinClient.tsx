'use client';

import * as React from 'react';
import {
  api,
  type AvatarMetadataResponse,
  type MemoryRecord,
  type Persona,
} from '@/lib/api';
import type { AvatarAsset } from '@/lib/twin/renderer';
import { ErrorBoundary } from '@/components/error-boundary';
import { TwinStage, type ModeName } from '@/components/twin/TwinStage';
import { TwinStageHeader } from '@/components/twin/TwinStageHeader';
import { TwinCallOverlay } from '@/components/twin/TwinCallOverlay';
import { TwinNotFoundShell, TwinWorkspaceDrawer } from '@/components/twin/TwinWorkspaceShell';
import type { ActivePanel } from '@/components/twin/Dock';
import { getSceneById } from '@/lib/twin/scenes';
import { applyCaliperTheme } from '@/components/ThemeToggle';
import { cn } from '@/lib/utils';
import { useTwinSessionBootstrap } from '@/hooks/twin/useTwinSessionBootstrap';
import { useDyadicStageBridge } from '@/hooks/twin/useDyadicStageBridge';
import { useTwinVoiceCall } from '@/hooks/twin/useTwinVoiceCall';
import { useTwinChatStream } from '@/hooks/twin/useTwinChatStream';

const DEFAULT_FALLBACK_GLB_URL = '/models/default-avatar.glb';

const MODE_BADGE_TEXT: Record<ModeName, string> = {
  idle: 'READY',
  listening: 'LISTENING',
  thinking: 'THINKING',
  speaking: 'SPEAKING',
  singing: 'SINGING',
};

export interface PublicTwinClientProps {
  username: string;
  initialPersona?: Partial<Persona> | null;
  initialAvatar?: AvatarMetadataResponse | null;
  initialSongId?: string | null;
  initialAction?: string | null;
  initialScene?: string | null;
  initialTheme?: string | null;
  initialGreeting?: string | null;
  initialPrompt?: string | null;
  compact?: boolean;
  isEmbed?: boolean;
}

function isEditableTarget(target: EventTarget | null): boolean {
  if (!(target instanceof HTMLElement)) {
    return false;
  }
  const tag = target.tagName.toLowerCase();
  if (tag === 'input' || tag === 'textarea' || tag === 'select') {
    return true;
  }
  return target.isContentEditable;
}

function resolveAvatarAsset(
  avatar: AvatarMetadataResponse | null,
  fallbackGlbUrl: string
): AvatarAsset {
  if (avatar?.active?.url) {
    return {
      kind: avatar.active.kind === 'splat' ? 'splat' : 'glb',
      url: avatar.active.url,
      ...(avatar.active.iris_url ? { irisUrl: avatar.active.iris_url } : {}),
      ...(avatar.active.preview_url ? { previewUrl: avatar.active.preview_url } : {}),
    };
  }
  return { kind: 'glb', url: fallbackGlbUrl };
}

export default function PublicTwinClient({
  username,
  initialPersona = null,
  initialAvatar = null,
  initialSongId = null,
  initialAction = null,
  initialScene = null,
  initialTheme = null,
  initialGreeting = null,
  initialPrompt = null,
  compact = false,
  isEmbed = false,
}: PublicTwinClientProps) {
  const handle = username.trim().toLowerCase();
  const initialDisplayName =
    initialPersona?.display_name ||
    (handle ? handle.charAt(0).toUpperCase() + handle.slice(1) : 'Twin');

  const [activePanel, setActivePanel] = React.useState<ActivePanel>(
    initialSongId ? 'sing' : initialPrompt ? 'chat' : 'none'
  );
  const [mood, setMood] = React.useState<string>('neutral');
  const [moodIntensity, setMoodIntensity] = React.useState<number>(0.6);
  const [isSinging, setIsSinging] = React.useState(false);
  const [shareCopied, setShareCopied] = React.useState(false);
  const [showAboutPopover, setShowAboutPopover] = React.useState(false);
  const [showScenePopover, setShowScenePopover] = React.useState(false);

  const [captionText, setCaptionText] = React.useState('');
  const [captionSpeaker, setCaptionSpeaker] = React.useState<'twin' | 'visitor' | null>('twin');
  const [captionInterim, setCaptionInterim] = React.useState(false);
  const captionSegmentsRef = React.useRef<Map<string, { text: string; start: number; final: boolean }>>(
    new Map()
  );
  const captionSpeakerRef = React.useRef<'twin' | 'visitor' | null>('twin');
  const captionStreamSeqRef = React.useRef(0);
  const hasInteractedRef = React.useRef(false);
  const stageCanvasRef = React.useRef<HTMLCanvasElement | null>(null);
  const talkButtonRef = React.useRef<HTMLButtonElement | null>(null);

  // Ref indirection breaks circular dependency between bootstrap, chat, voice, and stage hooks.
  const bridgeRef = React.useRef<{
    resetIdleTimer: () => void;
    recordMemory: (mem: MemoryRecord, showCard?: boolean) => void;
    clearActiveMemoryCard: () => void;
    handleSelectScene: (next: ReturnType<typeof getSceneById>['id']) => void;
    setMessages: React.Dispatch<React.SetStateAction<import('@/components/twin/ChatPanel').ChatMessageItem[]>>;
    setSessionId: React.Dispatch<React.SetStateAction<string | null>>;
    setMode: React.Dispatch<React.SetStateAction<ModeName>>;
    setDyadicMicTrack: React.Dispatch<React.SetStateAction<MediaStreamTrack | null>>;
    setDyadicRemoteTrack: React.Dispatch<React.SetStateAction<MediaStreamTrack | null>>;
  }>({
    resetIdleTimer: () => undefined,
    recordMemory: () => undefined,
    clearActiveMemoryCard: () => undefined,
    handleSelectScene: () => undefined,
    setMessages: () => undefined,
    setSessionId: () => undefined,
    setMode: () => undefined,
    setDyadicMicTrack: () => undefined,
    setDyadicRemoteTrack: () => undefined,
  });

  const [callStateProxy, setCallStateProxy] = React.useState<'idle' | 'connecting' | 'connected'>('idle');
  const [streamingProxy, setStreamingProxy] = React.useState(false);
  const [typingProxy, setTypingProxy] = React.useState(false);

  const stage = useDyadicStageBridge({
    activePanel,
    callState: callStateProxy,
    isStreaming: streamingProxy,
    isTyping: typingProxy,
    isSinging,
    mood,
  });

  const chat = useTwinChatStream({
    handle,
    initialDisplayName,
    initialGreeting,
    initialPrompt,
    voiceBusRef: stage.voiceBusRef,
    animatorProxyRef: stage.animatorProxyRef,
    hasInteractedRef,
    resetIdleTimer: React.useCallback(() => bridgeRef.current.resetIdleTimer(), []),
    setActivePanel,
    setMood,
    setMoodIntensity,
    recordMemory: React.useCallback(
      (mem, showCard) => bridgeRef.current.recordMemory(mem, showCard),
      []
    ),
    clearActiveMemoryCard: React.useCallback(
      () => bridgeRef.current.clearActiveMemoryCard(),
      []
    ),
    setCaptionText,
    setCaptionSpeaker,
    setCaptionInterim,
    captionSegmentsRef,
    captionSpeakerRef,
    captionStreamSeqRef,
  });

  const session = useTwinSessionBootstrap({
    handle,
    initialPersona,
    initialAvatar,
    initialAction,
    initialScene,
    initialTheme,
    activePanel,
    callState: callStateProxy,
    playbackState: stage.playbackState,
    talkButtonRef,
    setMessages: chat.setMessages,
    setSessionId: chat.setSessionId,
  });

  const voice = useTwinVoiceCall({
    handle,
    voiceBusRef: stage.voiceBusRef,
    animatorProxyRef: stage.animatorProxyRef,
    hasInteractedRef,
    resetIdleTimer: session.resetIdleTimer,
    setMode: stage.setMode,
    setMood,
    setMoodIntensity,
    setMessages: chat.setMessages,
    recordMemory: session.recordMemory,
    handleSelectScene: session.handleSelectScene,
    setDyadicMicTrack: stage.setDyadicMicTrack,
    setDyadicRemoteTrack: stage.setDyadicRemoteTrack,
    setCaptionText,
    setCaptionSpeaker,
    setCaptionInterim,
    captionSegmentsRef,
    captionSpeakerRef,
    captionStreamSeqRef,
  });

  // Keep indirection refs synced with latest hook callbacks.
  bridgeRef.current.resetIdleTimer = session.resetIdleTimer;
  bridgeRef.current.recordMemory = session.recordMemory;
  bridgeRef.current.clearActiveMemoryCard = () => session.setActiveMemoryCard(null);
  bridgeRef.current.handleSelectScene = session.handleSelectScene;
  bridgeRef.current.setMessages = chat.setMessages;
  bridgeRef.current.setSessionId = chat.setSessionId;
  bridgeRef.current.setMode = stage.setMode;
  bridgeRef.current.setDyadicMicTrack = stage.setDyadicMicTrack;
  bridgeRef.current.setDyadicRemoteTrack = stage.setDyadicRemoteTrack;

  React.useEffect(() => {
    setCallStateProxy(voice.callState);
  }, [voice.callState]);
  React.useEffect(() => {
    setStreamingProxy(chat.isStreaming);
  }, [chat.isStreaming]);
  React.useEffect(() => {
    setTypingProxy(chat.isTyping);
  }, [chat.isTyping]);

  const getStageCanvas = React.useCallback(() => stageCanvasRef.current, []);
  const getTwinAudioStream = React.useCallback(
    () => stage.voiceBusRef.current?.getActiveAudioStream() ?? null,
    [stage.voiceBusRef]
  );

  const handleShareTwin = React.useCallback(async () => {
    if (typeof window === 'undefined') return;
    try {
      await navigator.clipboard.writeText(window.location.href);
      setShareCopied(true);
      window.setTimeout(() => setShareCopied(false), 1800);
    } catch {
      // Clipboard unavailable in restricted contexts.
    }
  }, []);

  // Origin-checked postMessage bridge for embed widget
  React.useEffect(() => {
    if (typeof window === 'undefined' || (!isEmbed && window.parent === window)) {
      return;
    }
    const allowedOrigin = (() => {
      try {
        return document.referrer ? new URL(document.referrer).origin : window.location.origin;
      } catch {
        return window.location.origin;
      }
    })();

    const onMessage = (event: MessageEvent) => {
      if (event.origin !== allowedOrigin && event.origin !== window.location.origin) {
        return;
      }
      const data = event.data as Record<string, unknown> | null;
      if (!data || typeof data !== 'object' || typeof data.type !== 'string') {
        return;
      }
      if (data.type === 'parame:ask' && typeof data.text === 'string' && data.text.trim()) {
        void chat.handleSendMessage(data.text.trim());
      } else if (data.type === 'parame:setScene' && typeof data.scene === 'string') {
        session.handleSelectScene(getSceneById(data.scene).id);
      } else if (
        data.type === 'parame:setTheme' &&
        (data.theme === 'ceramic' || data.theme === 'obsidian')
      ) {
        applyCaliperTheme(data.theme);
      }
    };

    window.addEventListener('message', onMessage);
    if (window.parent && window.parent !== window) {
      try {
        window.parent.postMessage({ type: 'parame:ready', handle }, allowedOrigin);
      } catch {
        // Cross-origin frame communication unavailable.
      }
    }
    return () => window.removeEventListener('message', onMessage);
  }, [chat, handle, isEmbed, session]);

  const canStop =
    chat.isStreaming ||
    stage.playbackState === 'speaking' ||
    stage.playbackState === 'singing';

  // Global keyboard shortcuts: T talk, M mute, Space PTT/stop, Esc close panel
  React.useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.metaKey || event.ctrlKey || event.altKey) {
        return;
      }
      if (event.key === 'Escape') {
        if (showAboutPopover) setShowAboutPopover(false);
        if (showScenePopover) setShowScenePopover(false);
        if (session.activeMemoryCard) session.setActiveMemoryCard(null);
        if (activePanel !== 'none') setActivePanel('none');
        return;
      }
      if (isEditableTarget(event.target)) {
        return;
      }
      const lower = event.key.toLowerCase();
      if (lower === 't') {
        event.preventDefault();
        void voice.handleToggleTalk();
      } else if (lower === 'm' && voice.callState === 'connected') {
        event.preventDefault();
        void voice.handleToggleMute();
      } else if (
        event.code === 'Space' &&
        voice.callState === 'connected' &&
        voice.noiseMode === 'push_to_talk' &&
        !event.repeat
      ) {
        event.preventDefault();
        voice.setPttActive(true);
        voice.publishTwinState({ type: 'ptt_gate', active: true });
      } else if (event.code === 'Space' && canStop) {
        event.preventDefault();
        chat.handleStop();
      }
    };
    const onKeyUp = (event: KeyboardEvent) => {
      if (event.code === 'Space' && voice.noiseMode === 'push_to_talk' && voice.pttActive) {
        voice.setPttActive(false);
        voice.publishTwinState({ type: 'ptt_gate', active: false });
      }
    };
    window.addEventListener('keydown', onKeyDown);
    window.addEventListener('keyup', onKeyUp);
    return () => {
      window.removeEventListener('keydown', onKeyDown);
      window.removeEventListener('keyup', onKeyUp);
    };
  }, [activePanel, canStop, chat, session, showAboutPopover, showScenePopover, voice]);

  const displayName = session.persona?.display_name || initialDisplayName;
  const bio = session.persona?.bio || '';
  const fallbackGlbUrl =
    session.avatarMeta?.fallback_glb_url ||
    session.persona?.avatar_glb_url ||
    DEFAULT_FALLBACK_GLB_URL;
  const stageAsset = React.useMemo(
    () => resolveAvatarAsset(session.avatarMeta, fallbackGlbUrl),
    [session.avatarMeta, fallbackGlbUrl]
  );

  if (session.notFound) {
    return <TwinNotFoundShell />;
  }

  const panelOpen = activePanel !== 'none';
  const energyPct = Math.min(100, Math.max(0, Math.round(stage.energy * 100)));

  return (
    <div className="flex h-[100dvh] w-full flex-col overflow-hidden bg-void text-ink-primary lg:flex-row">
      <main
        className={cn(
          'relative flex min-h-0 flex-1 flex-col overflow-hidden',
          panelOpen && 'h-[48dvh] shrink-0 lg:h-full'
        )}
      >
        {session.loading ? (
          <div className="flex h-full w-full items-center justify-center bg-void caliper-dot-grid">
            <span className="caliper-label">LOADING TWIN</span>
          </div>
        ) : (
          <ErrorBoundary
            fallback={
              <div className="flex h-full w-full flex-col items-center justify-center gap-2 bg-void p-6 text-center">
                <span className="caliper-label text-state-error">STAGE UNAVAILABLE</span>
                <p className="max-w-sm text-[13px] text-ink-secondary">
                  The 3D avatar could not be initialized. Voice and chat remain available.
                </p>
              </div>
            }
          >
            <TwinStage
              variant="call"
              deferEngineUntilInteraction={Boolean(stageAsset.previewUrl)}
              asset={stageAsset}
              fallbackGlbUrl={fallbackGlbUrl}
              animator={stage.animatorProxyRef.current!}
              energy={stage.energy}
              mode={stage.mode}
              mood={mood}
              moodIntensity={moodIntensity}
              sceneId={session.sceneId}
              customRoom={session.useCustomRoom ? session.activeRoomBackdrop : null}
              onCanvasReady={(canvas) => {
                stageCanvasRef.current = canvas;
              }}
              alt={`${displayName}'s AI twin portrait`}
              className="h-full w-full"
            />
          </ErrorBoundary>
        )}

        <TwinStageHeader
          displayName={displayName}
          handle={handle}
          bio={bio}
          compact={compact}
          isEmbed={isEmbed}
          callState={voice.callState}
          mode={stage.mode}
          modeBadgeText={MODE_BADGE_TEXT[stage.mode]}
          energyPct={energyPct}
          showAboutPopover={showAboutPopover}
          setShowAboutPopover={setShowAboutPopover}
          showScenePopover={showScenePopover}
          setShowScenePopover={setShowScenePopover}
          shareCopied={shareCopied}
          onShareTwin={() => void handleShareTwin()}
          c2paSha256={session.avatarMeta?.active?.c2pa_sha256}
          watermarkTier={voice.watermarkTier}
          sceneId={session.sceneId}
          activeRoomBackdrop={session.activeRoomBackdrop}
          useCustomRoom={session.useCustomRoom}
          onSelectCustomRoom={() => session.setUseCustomRoom(true)}
          ambienceEnabled={session.ambienceEnabled}
          onToggleAmbience={() => session.setAmbienceEnabled((prev) => !prev)}
          onSelectScene={(next) => {
            session.handleSelectScene(next);
            voice.publishTwinState({ type: 'scene_switch', scene_id: next, transition_ms: 1200 });
          }}
          getStageCanvas={getStageCanvas}
          getTwinAudioStream={getTwinAudioStream}
        />

        <TwinCallOverlay
          dyadicEnabled={stage.dyadicEnabled}
          dyadicTelemetry={stage.dyadicTelemetry}
          showReturningGreeting={session.showReturningGreeting}
          onDismissReturningGreeting={() => session.setShowReturningGreeting(false)}
          showTalkReadyPrompt={session.showTalkReadyPrompt}
          onDismissTalkReadyPrompt={() => session.setShowTalkReadyPrompt(false)}
          callState={voice.callState}
          callDurationS={voice.callDurationS}
          callError={voice.callError}
          activeMemoryCard={session.activeMemoryCard}
          onAskMemory={(prompt) => {
            session.setActiveMemoryCard(null);
            void chat.handleSendMessage(prompt);
          }}
          onDismissMemoryCard={() => session.setActiveMemoryCard(null)}
          captionText={captionText}
          captionSpeaker={captionSpeaker}
          captionInterim={captionInterim}
          isStreaming={chat.isStreaming}
          noiseMode={voice.noiseMode}
          onNoiseModeChange={voice.handleNoiseModeChange}
          ambientDb={voice.ambientDb}
          pttActive={voice.pttActive}
          echoWarning={voice.echoWarning}
          muted={voice.muted}
          canStop={canStop}
          activePanel={activePanel}
          memoryCount={session.memories.length}
          onToggleTalk={() => void voice.handleToggleTalk()}
          onTalkHover={() => {
            void api.voiceWarm(handle);
            void import('livekit-client').catch(() => undefined);
          }}
          onToggleMute={() => void voice.handleToggleMute()}
          onStop={chat.handleStop}
          onSelectPanel={(next) => {
            hasInteractedRef.current = true;
            session.resetIdleTimer();
            setActivePanel(next);
          }}
          talkButtonRef={talkButtonRef}
        />
      </main>

      <TwinWorkspaceDrawer
        activePanel={activePanel}
        handle={handle}
        displayName={displayName}
        initialSongId={initialSongId}
        messages={chat.messages}
        chatInput={chat.chatInput}
        onChatInputChange={(v) => {
          session.resetIdleTimer();
          chat.setChatInput(v);
        }}
        onSendMessage={(text) => void chat.handleSendMessage(text)}
        onStop={chat.handleStop}
        onRetry={chat.handleRetry}
        onEditResend={(msg) => {
          chat.setChatInput(msg.text);
          chat.setIsTyping(msg.text.trim().length > 0);
        }}
        onTypingChange={chat.setIsTyping}
        isStreaming={chat.isStreaming}
        chatPhase={chat.chatPhase}
        speakReplies={chat.speakReplies}
        onToggleSpeakReplies={() => chat.setSpeakReplies((prev) => !prev)}
        starterPrompts={session.starterPrompts}
        showIdleNudge={session.showIdleNudge}
        onSelectMemory={(mem) => session.setActiveMemoryCard(mem)}
        onFeedback={chat.handleFeedback}
        onResetSession={() => chat.handleResetSession(displayName)}
        onForgetVisitor={() => chat.handleForgetVisitor(displayName)}
        chatError={chat.chatError}
        voiceBus={stage.voiceBusRef.current}
        onSingingChange={setIsSinging}
        memories={session.memories}
        memoriesLoading={session.memoriesLoading}
        onClose={() => setActivePanel('none')}
      />
    </div>
  );
}
