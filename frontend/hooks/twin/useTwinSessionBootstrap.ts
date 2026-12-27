'use client';

import * as React from 'react';
import {
  api,
  type AvatarMetadataResponse,
  type MemoryRecord,
  type Persona,
} from '@/lib/api';
import {
  markReturningGreetingShown,
  markVisitorSeen,
  shouldShowReturningGreeting,
} from '@/lib/twin/visitor';
import type { PlaybackState } from '@/lib/twin/voice-bus';
import type { ActivePanel } from '@/components/twin/Dock';
import type { ChatMessageItem } from '@/components/twin/ChatPanel';
import { getSceneById, type SceneId } from '@/lib/twin/scenes';
import type { SpatialRoomAudio } from '@/lib/audio/spatial-room-audio';
import { applyCaliperTheme } from '@/components/ThemeToggle';

const IDLE_NUDGE_MS = 20_000;

export function upsertMemory(prev: MemoryRecord[], next: MemoryRecord): MemoryRecord[] {
  if (!next.id) {
    return prev;
  }
  const existingIdx = prev.findIndex((item) => item.id === next.id);
  if (existingIdx === -1) {
    return [next, ...prev];
  }
  const copy = prev.slice();
  copy[existingIdx] = { ...copy[existingIdx], ...next };
  return copy;
}

export interface UseTwinSessionBootstrapOptions {
  handle: string;
  initialPersona: Partial<Persona> | null;
  initialAvatar: AvatarMetadataResponse | null;
  initialAction: string | null;
  initialScene: string | null;
  initialTheme: string | null;
  activePanel: ActivePanel;
  callState: 'idle' | 'connecting' | 'connected';
  playbackState: PlaybackState;
  talkButtonRef: React.RefObject<HTMLButtonElement | null>;
  setMessages: React.Dispatch<React.SetStateAction<ChatMessageItem[]>>;
  setSessionId: React.Dispatch<React.SetStateAction<string | null>>;
}

export function useTwinSessionBootstrap({
  handle,
  initialPersona,
  initialAvatar,
  initialAction,
  initialScene,
  initialTheme,
  activePanel,
  callState,
  playbackState,
  talkButtonRef,
  setMessages,
  setSessionId,
}: UseTwinSessionBootstrapOptions) {
  const [persona, setPersona] = React.useState<Partial<Persona> | null>(initialPersona);
  const [avatarMeta, setAvatarMeta] = React.useState<AvatarMetadataResponse | null>(initialAvatar);
  const [loading, setLoading] = React.useState(!initialPersona);
  const [notFound, setNotFound] = React.useState(false);

  const [sceneId, setSceneId] = React.useState<SceneId>(() =>
    initialScene ? getSceneById(initialScene).id : 'warm_atelier'
  );
  const activeRoomBackdrop = avatarMeta?.active_room_backdrop ?? null;
  const [useCustomRoom, setUseCustomRoom] = React.useState<boolean>(() =>
    Boolean(!initialScene && initialAvatar?.active_room_backdrop?.splat_url)
  );
  const sceneUserPickedRef = React.useRef(Boolean(initialScene));
  const [ambienceEnabled, setAmbienceEnabled] = React.useState(false);
  const spatialAudioRef = React.useRef<SpatialRoomAudio | null>(null);
  const audioCtxRef = React.useRef<AudioContext | null>(null);

  const [starterPrompts, setStarterPrompts] = React.useState<string[]>([]);
  const [memories, setMemories] = React.useState<MemoryRecord[]>([]);
  const [memoriesLoaded, setMemoriesLoaded] = React.useState(false);
  const [memoriesLoading, setMemoriesLoading] = React.useState(false);
  const [activeMemoryCard, setActiveMemoryCard] = React.useState<MemoryRecord | null>(null);

  const [showReturningGreeting, setShowReturningGreeting] = React.useState(false);
  const [showIdleNudge, setShowIdleNudge] = React.useState(false);
  const [showTalkReadyPrompt, setShowTalkReadyPrompt] = React.useState(
    () => initialAction?.trim().toLowerCase() === 'talk'
  );
  const idleTimerRef = React.useRef<number | null>(null);

  const recordMemory = React.useCallback((mem: MemoryRecord, showCard: boolean = false) => {
    setMemories((prev) => upsertMemory(prev, mem));
    if (showCard && mem.image_url) {
      setActiveMemoryCard(mem);
    }
  }, []);

  // Client-side fetch fallback when SSR props were not provided
  React.useEffect(() => {
    if (initialPersona) {
      return;
    }
    let mounted = true;
    void (async () => {
      const [personaRes, avatarRes] = await Promise.all([
        api.getPersona(handle),
        api.avatars.getPublic(handle),
      ]);
      if (!mounted) {
        return;
      }
      if (personaRes.data) {
        setPersona(personaRes.data);
        setNotFound(false);
        setMessages((prev) =>
          prev[0]?.id === 'welcome'
            ? [
                {
                  ...prev[0],
                  text: `Hey, I'm ${personaRes.data!.display_name}'s AI twin. Tap Talk for a live voice call, or type a message below.`,
                },
                ...prev.slice(1),
              ]
            : prev
        );
      } else {
        setPersona(null);
        setNotFound(true);
      }
      if (avatarRes.data) {
        setAvatarMeta(avatarRes.data);
      }
      setLoading(false);
    })();
    return () => {
      mounted = false;
    };
  }, [handle, initialPersona, setMessages]);

  // Debounced voice warm-up once on page mount (client debounced max once per 5 min)
  React.useEffect(() => {
    if (notFound) {
      return;
    }
    void api.voiceWarm(handle);
  }, [handle, notFound]);

  // Focus Talk button & warm voice when linked with ?action=talk (respects mic gesture rules)
  React.useEffect(() => {
    if (initialAction?.trim().toLowerCase() !== 'talk' || notFound || loading) {
      return;
    }
    setShowTalkReadyPrompt(true);
    void api.voiceWarm(handle);
    talkButtonRef.current?.focus();
  }, [initialAction, handle, notFound, loading, talkButtonRef]);

  React.useEffect(() => {
    if (callState !== 'idle') {
      setShowTalkReadyPrompt(false);
    }
  }, [callState]);

  // Persist scene choice & honor ?scene= / ?theme= URL parameters
  React.useEffect(() => {
    if (initialTheme === 'ceramic' || initialTheme === 'obsidian') {
      applyCaliperTheme(initialTheme);
    }
    if (typeof window === 'undefined') {
      return;
    }
    const params = new URLSearchParams(window.location.search);
    const paramScene = params.get('scene') || initialScene;
    if (paramScene) {
      sceneUserPickedRef.current = true;
      setUseCustomRoom(false);
      setSceneId(getSceneById(paramScene).id);
      return;
    }
    try {
      const saved = window.localStorage.getItem(`parame:scene:${handle}`);
      if (saved) {
        sceneUserPickedRef.current = true;
        setUseCustomRoom(false);
        setSceneId(getSceneById(saved).id);
      }
    } catch {
      // Ignore storage errors.
    }
  }, [handle, initialScene, initialTheme]);

  React.useEffect(() => {
    if (!sceneUserPickedRef.current && activeRoomBackdrop?.splat_url) {
      setUseCustomRoom(true);
    }
  }, [activeRoomBackdrop?.splat_url]);

  const handleSelectScene = React.useCallback(
    (next: SceneId) => {
      sceneUserPickedRef.current = true;
      setUseCustomRoom(false);
      setSceneId(next);
      try {
        window.localStorage.setItem(`parame:scene:${handle}`, next);
      } catch {
        // Ignore storage errors.
      }
    },
    [handle]
  );

  // Opt-in SpatialRoomAudio: loads module, IR & ambient loop lazily only when toggled on
  React.useEffect(() => {
    if (!ambienceEnabled) {
      spatialAudioRef.current?.stopAmbient();
      return;
    }
    let cancelled = false;
    void (async () => {
      try {
        const AudioCtor =
          window.AudioContext ||
          (window as unknown as { webkitAudioContext?: typeof AudioContext }).webkitAudioContext;
        if (!AudioCtor) {
          return;
        }
        if (!audioCtxRef.current || audioCtxRef.current.state === 'closed') {
          audioCtxRef.current = new AudioCtor();
        }
        const ctx = audioCtxRef.current;
        if (ctx.state === 'suspended') {
          void ctx.resume().catch(() => {});
        }
        if (!spatialAudioRef.current) {
          const { SpatialRoomAudio: SpatialRoomAudioCtor } = await import(
            '@/lib/audio/spatial-room-audio'
          );
          if (cancelled) {
            return;
          }
          spatialAudioRef.current = new SpatialRoomAudioCtor(ctx);
        }
        const cfg = getSceneById(sceneId);
        const bus = spatialAudioRef.current;
        if (cfg.irUrl) {
          void bus.loadImpulseResponse(cfg.irUrl).catch(() => {});
        }
        if (cfg.ambientLoopUrl) {
          void bus.loadAmbientLoop(cfg.ambientLoopUrl).catch(() => {
            if (!cancelled) {
              setAmbienceEnabled(false);
            }
          });
        }
      } catch {
        if (!cancelled) {
          setAmbienceEnabled(false);
        }
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [ambienceEnabled, sceneId]);

  React.useEffect(() => {
    if (!ambienceEnabled || !spatialAudioRef.current) {
      return;
    }
    spatialAudioRef.current.setSpeaking(
      playbackState === 'speaking' || playbackState === 'singing'
    );
  }, [ambienceEnabled, playbackState]);

  React.useEffect(() => {
    return () => {
      spatialAudioRef.current?.dispose();
      spatialAudioRef.current = null;
      if (audioCtxRef.current && audioCtxRef.current.state !== 'closed') {
        void audioCtxRef.current.close().catch(() => {});
      }
      audioCtxRef.current = null;
    };
  }, []);

  // Returning-visitor greeting (shown once per session via localStorage/sessionStorage)
  React.useEffect(() => {
    if (shouldShowReturningGreeting(handle)) {
      setShowReturningGreeting(true);
      markReturningGreetingShown(handle);
    }
    markVisitorSeen(handle);
  }, [handle]);

  // Fetch persona-seeded starter prompts and hydrate persisted TurnLedger thread on reload
  React.useEffect(() => {
    if (notFound) {
      return;
    }
    let active = true;
    void api.getStarters?.(handle)?.then((items) => {
      if (active && Array.isArray(items) && items.length > 0) {
        setStarterPrompts(items);
      }
    });
    void api.getTwinSession?.(handle)?.then((sess) => {
      if (!active || !sess) {
        return;
      }
      if (sess.session_id) {
        setSessionId((prev) => prev || sess.session_id);
      }
      if (Array.isArray(sess.messages) && sess.messages.length > 0) {
        setMessages((prev) => {
          const alreadyHasUser = prev.some((m) => m.sender === 'user');
          if (alreadyHasUser) {
            return prev;
          }
          return sess.messages.map((m) => ({
            id: m.id,
            sender: m.sender,
            text: m.text,
            source: m.channel === 'voice' ? 'voice' : 'text',
          }));
        });
      }
    });
    return () => {
      active = false;
    };
  }, [handle, notFound, setMessages, setSessionId]);

  // Load public memories lazily when MemoryDrawer opens
  React.useEffect(() => {
    if (activePanel !== 'memories' || memoriesLoaded || memoriesLoading) {
      return;
    }
    setMemoriesLoading(true);
    void api.memories(handle).then(({ data }) => {
      if (data.length > 0) {
        setMemories((prev) => {
          let next = prev;
          for (const item of data) {
            next = upsertMemory(next, item);
          }
          return next;
        });
      }
      setMemoriesLoaded(true);
      setMemoriesLoading(false);
    });
  }, [activePanel, memoriesLoaded, memoriesLoading, handle]);

  // 20 s idle gentle prompt nudge
  const resetIdleTimer = React.useCallback(() => {
    setShowIdleNudge(false);
    if (idleTimerRef.current !== null) {
      window.clearTimeout(idleTimerRef.current);
    }
    idleTimerRef.current = window.setTimeout(() => {
      setShowIdleNudge(true);
    }, IDLE_NUDGE_MS);
  }, []);

  React.useEffect(() => {
    resetIdleTimer();
    return () => {
      if (idleTimerRef.current !== null) {
        window.clearTimeout(idleTimerRef.current);
      }
    };
  }, [resetIdleTimer]);

  return {
    persona,
    avatarMeta,
    loading,
    notFound,
    sceneId,
    activeRoomBackdrop,
    useCustomRoom,
    setUseCustomRoom,
    handleSelectScene,
    ambienceEnabled,
    setAmbienceEnabled,
    starterPrompts,
    memories,
    memoriesLoading,
    activeMemoryCard,
    setActiveMemoryCard,
    recordMemory,
    showReturningGreeting,
    setShowReturningGreeting,
    showIdleNudge,
    showTalkReadyPrompt,
    setShowTalkReadyPrompt,
    resetIdleTimer,
  };
}
