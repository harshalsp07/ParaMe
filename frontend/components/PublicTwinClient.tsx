'use client';

import * as React from 'react';
import Link from 'next/link';
import { Room, RoomEvent, Track, type RemoteTrack, type TranscriptionSegment } from 'livekit-client';
import { X } from 'lucide-react';
import {
  api,
  type AvatarMetadataResponse,
  type MemoryRecord,
  type Persona,
} from '@/lib/api';
import type { AvatarAsset } from '@/lib/twin/renderer';
import {
  RETURNING_VISITOR_GREETING,
  markReturningGreetingShown,
  markVisitorSeen,
  shouldShowReturningGreeting,
} from '@/lib/twin/visitor';
import { VoiceBus, type LipSyncFrame, type PlaybackState } from '@/lib/twin/voice-bus';
import { loadTwinCore, type TwinAnimator } from '@/lib/twin/wasm-loader';
import { ErrorBoundary } from '@/components/error-boundary';
import { TwinStage, type AnimatorHandle, type ModeName } from '@/components/twin/TwinStage';
import { Captions } from '@/components/twin/Captions';
import { Dock, type ActivePanel } from '@/components/twin/Dock';
import { ChatPanel, type ChatMessageItem } from '@/components/twin/ChatPanel';
import { SingPanel } from '@/components/twin/SingPanel';
import { MemoryCard } from '@/components/twin/MemoryCard';
import { MemoryDrawer } from '@/components/twin/MemoryDrawer';
import { cn } from '@/lib/utils';

const DEFAULT_FALLBACK_GLB_URL =
  'https://models.readyplayer.me/64b58e72e1858a74e548ab09.glb';
const IDLE_NUDGE_MS = 20_000;
const GAZE_COMPOSER_X = 0.55;
const GAZE_COMPOSER_Y = -0.5;

export interface PublicTwinClientProps {
  username: string;
  initialPersona?: Partial<Persona> | null;
  initialAvatar?: AvatarMetadataResponse | null;
  initialSongId?: string | null;
  initialAction?: string | null;
}

function createNoopAnimator(): AnimatorHandle {
  return {
    tick(_nowMs: number, out60: Float32Array) {
      out60.fill(0);
    },
    set_mode() {
      // No-op until twin-core WASM finishes loading.
    },
    set_gaze_target() {
      // No-op until twin-core WASM finishes loading.
    },
    set_reduced_motion() {
      // No-op until twin-core WASM finishes loading.
    },
    set_mood() {
      // No-op until twin-core WASM finishes loading.
    },
  };
}

function decodeBase64ToArrayBuffer(b64: string): ArrayBuffer {
  const binary = window.atob(b64);
  const bytes = new Uint8Array(binary.length);
  for (let i = 0; i < binary.length; i += 1) {
    bytes[i] = binary.charCodeAt(i);
  }
  return bytes.buffer;
}

function upsertMemory(prev: MemoryRecord[], next: MemoryRecord): MemoryRecord[] {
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
  return {
    kind: 'glb',
    url: fallbackGlbUrl,
  };
}

export default function PublicTwinClient({
  username,
  initialPersona = null,
  initialAvatar = null,
  initialSongId = null,
  initialAction = null,
}: PublicTwinClientProps) {
  const handle = username.trim().toLowerCase();
  const initialDisplayName =
    initialPersona?.display_name ||
    (handle ? handle.charAt(0).toUpperCase() + handle.slice(1) : 'Twin');

  const [persona, setPersona] = React.useState<Partial<Persona> | null>(
    initialPersona
  );
  const [avatarMeta, setAvatarMeta] = React.useState<AvatarMetadataResponse | null>(
    initialAvatar
  );
  const [loading, setLoading] = React.useState(!initialPersona);
  const [notFound, setNotFound] = React.useState(false);

  const mountedRef = React.useRef(true);
  const callEpochRef = React.useRef(0);

  const [activePanel, setActivePanel] = React.useState<ActivePanel>(
    initialSongId ? 'sing' : 'none'
  );
  const [mode, setMode] = React.useState<ModeName>('idle');
  const [mood, setMood] = React.useState<string>('neutral');
  const [moodIntensity, setMoodIntensity] = React.useState<number>(0.6);
  const [energy, setEnergy] = React.useState<number>(0);

  // LiveKit call state
  const [callState, setCallState] = React.useState<'idle' | 'connecting' | 'connected'>('idle');
  const [muted, setMuted] = React.useState(false);
  const [callError, setCallError] = React.useState<string | null>(null);
  const roomRef = React.useRef<Room | null>(null);
  const activeRemoteTrackIdRef = React.useRef<string | null>(null);

  // Chat state
  const [messages, setMessages] = React.useState<ChatMessageItem[]>(() => [
    {
      id: 'welcome',
      sender: 'twin',
      text: `Hey, I'm ${initialDisplayName}'s AI twin. Tap Talk for a live voice call, or type a message below.`,
    },
  ]);
  const [chatInput, setChatInput] = React.useState('');
  const [isStreaming, setIsStreaming] = React.useState(false);
  const [chatError, setChatError] = React.useState<string | null>(null);
  const [sessionId, setSessionId] = React.useState<string | null>(null);
  const [isTyping, setIsTyping] = React.useState(false);
  const [speakReplies, setSpeakReplies] = React.useState(true);
  const hasInteractedRef = React.useRef(false);
  const sseAbortRef = React.useRef<AbortController | null>(null);

  // Captions
  const [captionText, setCaptionText] = React.useState('');
  const [captionSpeaker, setCaptionSpeaker] = React.useState<'twin' | 'visitor' | null>('twin');
  const [captionInterim, setCaptionInterim] = React.useState(false);
  const captionSegmentsRef = React.useRef<Map<string, { text: string; start: number; final: boolean }>>(
    new Map()
  );
  const captionSpeakerRef = React.useRef<'twin' | 'visitor' | null>('twin');
  const captionStreamSeqRef = React.useRef(0);

  // Song playback
  const [isSinging, setIsSinging] = React.useState(false);
  const [playbackState, setPlaybackState] = React.useState<PlaybackState>('idle');

  // Memories
  const [memories, setMemories] = React.useState<MemoryRecord[]>([]);
  const [memoriesLoaded, setMemoriesLoaded] = React.useState(false);
  const [memoriesLoading, setMemoriesLoading] = React.useState(false);
  const [activeMemoryCard, setActiveMemoryCard] = React.useState<MemoryRecord | null>(null);

  // Returning visitor greeting & 20s idle nudge
  const [showReturningGreeting, setShowReturningGreeting] = React.useState(false);
  const [showIdleNudge, setShowIdleNudge] = React.useState(false);
  const [showTalkReadyPrompt, setShowTalkReadyPrompt] = React.useState(
    () => initialAction?.trim().toLowerCase() === 'talk'
  );
  const idleTimerRef = React.useRef<number | null>(null);
  const talkButtonRef = React.useRef<HTMLButtonElement | null>(null);

  // Singleton WASM animator + VoiceBus refs
  const wasmAnimatorRef = React.useRef<TwinAnimator | null>(null);
  const animatorProxyRef = React.useRef<AnimatorHandle | null>(null);
  if (!animatorProxyRef.current) {
    const noop = createNoopAnimator();
    animatorProxyRef.current = {
      tick: (nowMs, out60) => (wasmAnimatorRef.current ?? noop).tick(nowMs, out60),
      set_mode: (m) => (wasmAnimatorRef.current ?? noop).set_mode(m),
      set_gaze_target: (x, y) => (wasmAnimatorRef.current ?? noop).set_gaze_target(x, y),
      set_reduced_motion: (enabled) =>
        (wasmAnimatorRef.current ?? noop).set_reduced_motion(enabled),
      set_mood: (nextMood, intensity) => {
        const target = wasmAnimatorRef.current ?? noop;
        target.set_mood?.(nextMood, intensity);
      },
    };
  }

  const voiceBusRef = React.useRef<VoiceBus | null>(null);
  if (!voiceBusRef.current && typeof window !== 'undefined') {
    voiceBusRef.current = new VoiceBus();
  }

  const displayName = persona?.display_name || initialDisplayName;
  const bio = persona?.bio || '';
  const fallbackGlbUrl =
    avatarMeta?.fallback_glb_url ||
    persona?.avatar_glb_url ||
    DEFAULT_FALLBACK_GLB_URL;
  const stageAsset = React.useMemo(
    () => resolveAvatarAsset(avatarMeta, fallbackGlbUrl),
    [avatarMeta, fallbackGlbUrl]
  );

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
  }, [handle, initialPersona]);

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
  }, [initialAction, handle, notFound, loading]);

  React.useEffect(() => {
    if (callState !== 'idle') {
      setShowTalkReadyPrompt(false);
    }
  }, [callState]);

  // Returning-visitor greeting (shown once per session via localStorage/sessionStorage)
  React.useEffect(() => {
    if (shouldShowReturningGreeting(handle)) {
      setShowReturningGreeting(true);
      markReturningGreetingShown(handle);
    }
    markVisitorSeen(handle);
  }, [handle]);

  // Lazily initialize twin-core WASM Animator
  React.useEffect(() => {
    let active = true;
    void loadTwinCore()
      .then((twinCore) => {
        if (!active) {
          return;
        }
        const instance = new twinCore.Animator(42);
        wasmAnimatorRef.current = instance;
      })
      .catch(() => {
        // Gracefully remain on noop animator if WASM assets are unavailable.
      });
    return () => {
      active = false;
      if (wasmAnimatorRef.current) {
        try {
          wasmAnimatorRef.current.free();
        } catch {
          // Ignore double-free.
        }
        wasmAnimatorRef.current = null;
      }
    };
  }, []);

  // Wire VoiceBus frames to WASM Animator + VU Ribbon energy
  React.useEffect(() => {
    const bus = voiceBusRef.current;
    if (!bus) {
      return;
    }
    let lastEnergyUpdate = 0;

    const unsubFrame = bus.onFrame((frame: LipSyncFrame) => {
      const anim = wasmAnimatorRef.current;
      if (anim) {
        anim.push_prosody(frame.tMs, frame.energy);
        if (frame.source === 'arkit' && frame.arkit) {
          anim.push_arkit_override(frame.tMs, frame.arkit, 1);
        } else {
          anim.push_visemes(frame.tMs, frame.visemes);
        }
      }
      const now = typeof performance !== 'undefined' ? performance.now() : Date.now();
      if (now - lastEnergyUpdate >= 60) {
        lastEnergyUpdate = now;
        setEnergy(frame.energy);
      }
    });

    const unsubState = bus.onPlaybackState((next: PlaybackState) => {
      setPlaybackState(next);
      if (next === 'idle') {
        setEnergy(0);
      }
    });

    return () => {
      unsubFrame();
      unsubState();
    };
  }, []);

  // Resolve TwinStage mode deterministically from active signals
  React.useEffect(() => {
    if (isSinging || playbackState === 'singing') {
      setMode('singing');
    } else if (playbackState === 'speaking') {
      setMode('speaking');
    } else if (isStreaming) {
      setMode('thinking');
    } else if (isTyping || callState === 'connected') {
      setMode('listening');
    } else {
      setMode('idle');
    }
  }, [isSinging, playbackState, isStreaming, isTyping, callState]);

  // Direct twin gaze down-right toward chat composer while typing
  React.useEffect(() => {
    if (isTyping && activePanel === 'chat') {
      animatorProxyRef.current?.set_gaze_target(GAZE_COMPOSER_X, GAZE_COMPOSER_Y);
    } else if (!isTyping) {
      animatorProxyRef.current?.set_gaze_target(0, 0);
    }
  }, [isTyping, activePanel]);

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

  const disconnectRoom = React.useCallback(async () => {
    callEpochRef.current += 1;
    activeRemoteTrackIdRef.current = null;
    captionSegmentsRef.current.clear();
    captionStreamSeqRef.current += 1;
    const existing = roomRef.current;
    roomRef.current = null;
    voiceBusRef.current?.detachRemoteTrack();
    if (existing) {
      try {
        existing.unregisterTextStreamHandler?.('lk.transcription');
      } catch {
        // Handler may not be registered.
      }
      try {
        await existing.disconnect();
      } catch {
        // Already disconnected.
      }
    }
    if (mountedRef.current) {
      setCallState('idle');
      setMuted(false);
      setCaptionInterim(false);
    }
  }, []);

  // Cleanup LiveKit room and SSE stream on unmount
  React.useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
      callEpochRef.current += 1;
      sseAbortRef.current?.abort();
      voiceBusRef.current?.interrupt();
      voiceBusRef.current?.detachRemoteTrack();
      const existing = roomRef.current;
      roomRef.current = null;
      if (existing) {
        void existing.disconnect();
      }
    };
  }, []);

  const handleStop = React.useCallback(() => {
    sseAbortRef.current?.abort();
    sseAbortRef.current = null;
    voiceBusRef.current?.interrupt();
    setIsStreaming(false);
    setMessages((prev) =>
      prev.map((m) => (m.streaming ? { ...m, streaming: false } : m))
    );
  }, []);

  const handleTwinStatePayload = React.useCallback((raw: Uint8Array, topic?: string) => {
    if (topic && topic !== 'twin.state') {
      return;
    }
    try {
      const text = new TextDecoder().decode(raw);
      const payload = JSON.parse(text) as Record<string, unknown>;
      const type = typeof payload.type === 'string' ? payload.type : '';

      if (type === 'mood' || (typeof payload.mood === 'string' && !type)) {
        const nextMood = typeof payload.mood === 'string' ? payload.mood : 'neutral';
        const nextIntensity =
          typeof payload.intensity === 'number' ? payload.intensity : 0.6;
        setMood(nextMood);
        setMoodIntensity(nextIntensity);
        animatorProxyRef.current?.set_mood?.(nextMood, nextIntensity);
      }

      if (type === 'memory' || type === 'photo') {
        const mem: MemoryRecord = {
          id: String(payload.id ?? `mem-${Date.now()}`),
          image_url: typeof payload.image_url === 'string' ? payload.image_url : null,
          caption: typeof payload.caption === 'string' ? payload.caption : '',
          date: typeof payload.date === 'string' ? payload.date : null,
        };
        setMemories((prev) => upsertMemory(prev, mem));
        if (mem.image_url) {
          setActiveMemoryCard(mem);
        }
      } else if (payload.photo && typeof payload.photo === 'object') {
        const p = payload.photo as Record<string, unknown>;
        const mem: MemoryRecord = {
          id: String(p.id ?? `mem-${Date.now()}`),
          image_url: typeof p.image_url === 'string' ? p.image_url : null,
          caption: typeof p.caption === 'string' ? p.caption : '',
          date: typeof p.date === 'string' ? p.date : null,
        };
        setMemories((prev) => upsertMemory(prev, mem));
        if (mem.image_url) {
          setActiveMemoryCard(mem);
        }
      }

      if (typeof payload.mode === 'string') {
        const candidate = payload.mode.toLowerCase();
        if (
          candidate === 'idle' ||
          candidate === 'listening' ||
          candidate === 'thinking' ||
          candidate === 'speaking' ||
          candidate === 'singing'
        ) {
          setMode(candidate);
        }
      }
    } catch {
      // Ignore malformed data channel messages.
    }
  }, []);

  const handleToggleTalk = React.useCallback(async () => {
    hasInteractedRef.current = true;
    resetIdleTimer();
    setCallError(null);

    if (callState === 'connected') {
      await disconnectRoom();
      return;
    }
    if (callState === 'connecting') {
      return;
    }

    const epoch = ++callEpochRef.current;
    setCallState('connecting');
    let localRoom: Room | null = null;
    try {
      await voiceBusRef.current?.unlock();
      if (!mountedRef.current || epoch !== callEpochRef.current) {
        return;
      }

      const tokenRes = await api.getLivekitToken(handle);
      if (!mountedRef.current || epoch !== callEpochRef.current) {
        return;
      }

      if (!tokenRes.data?.token || !tokenRes.data?.livekit_url) {
        setCallError(tokenRes.error || 'Voice call is currently unavailable.');
        setCallState('idle');
        return;
      }

      const room = new Room({
        adaptiveStream: true,
        dynacast: true,
      });
      localRoom = room;
      roomRef.current = room;

      room.on(RoomEvent.TrackSubscribed, (track: RemoteTrack) => {
        if (!mountedRef.current || epoch !== callEpochRef.current) {
          return;
        }
        if (track.kind === Track.Kind.Audio && track.mediaStreamTrack) {
          const trackKey = track.sid || track.mediaStreamTrack.id;
          if (activeRemoteTrackIdRef.current === trackKey) {
            return;
          }
          activeRemoteTrackIdRef.current = trackKey;
          voiceBusRef.current?.attachRemoteTrack(track.mediaStreamTrack);
        }
      });

      room.on(RoomEvent.TrackUnsubscribed, (track: RemoteTrack) => {
        if (track.kind === Track.Kind.Audio) {
          const trackKey = track.sid || track.mediaStreamTrack?.id;
          if (!trackKey || activeRemoteTrackIdRef.current === trackKey) {
            activeRemoteTrackIdRef.current = null;
          }
          voiceBusRef.current?.detachRemoteTrack();
        }
      });

      room.on(
        RoomEvent.DataReceived,
        (payload: Uint8Array, _participant?: unknown, _kind?: unknown, topic?: string) => {
          if (!mountedRef.current || epoch !== callEpochRef.current) {
            return;
          }
          handleTwinStatePayload(payload, topic);
        }
      );

      room.on(
        RoomEvent.TranscriptionReceived,
        (segments: TranscriptionSegment[], participant?: { isLocal?: boolean }) => {
          if (!mountedRef.current || epoch !== callEpochRef.current) {
            return;
          }
          if (!Array.isArray(segments) || segments.length === 0) {
            return;
          }
          const speaker: 'twin' | 'visitor' = participant?.isLocal ? 'visitor' : 'twin';
          const segMap = captionSegmentsRef.current;
          if (captionSpeakerRef.current !== speaker) {
            segMap.clear();
            captionSpeakerRef.current = speaker;
          }
          segments.forEach((seg, idx) => {
            if (!seg) {
              return;
            }
            const key = seg.id || `${speaker}-${idx}-${seg.startTime ?? Date.now()}`;
            segMap.set(key, {
              text: seg.text ?? '',
              start: typeof seg.startTime === 'number' ? seg.startTime : idx,
              final: Boolean(seg.final),
            });
          });
          const ordered = Array.from(segMap.values()).sort((a, b) => a.start - b.start);
          const combined = ordered
            .map((seg) => seg.text.trim())
            .filter(Boolean)
            .join(' ');
          if (combined) {
            setCaptionSpeaker(speaker);
            setCaptionText(combined);
            setCaptionInterim(ordered.some((seg) => !seg.final));
          }
        }
      );

      room.on(RoomEvent.Disconnected, () => {
        voiceBusRef.current?.detachRemoteTrack();
        if (roomRef.current === room) {
          roomRef.current = null;
        }
        if (mountedRef.current && epoch === callEpochRef.current) {
          setCallState('idle');
          setMuted(false);
        }
      });

      if (typeof room.registerTextStreamHandler === 'function') {
        try {
          room.registerTextStreamHandler('lk.transcription', async (reader, participantInfo) => {
            const isVisitor = participantInfo.identity.startsWith('visitor_');
            const speaker: 'twin' | 'visitor' = isVisitor ? 'visitor' : 'twin';
            const streamSeq = ++captionStreamSeqRef.current;
            if (captionSpeakerRef.current !== speaker) {
              captionSegmentsRef.current.clear();
              captionSpeakerRef.current = speaker;
            }
            let acc = '';
            try {
              for await (const chunk of reader) {
                if (
                  !mountedRef.current ||
                  epoch !== callEpochRef.current ||
                  streamSeq !== captionStreamSeqRef.current
                ) {
                  break;
                }
                const text = typeof chunk === 'string' ? chunk : String(chunk ?? '');
                if (!text) {
                  continue;
                }
                acc += text;
                const trimmed = acc.trim();
                if (trimmed) {
                  setCaptionSpeaker(speaker);
                  setCaptionText(trimmed);
                  setCaptionInterim(true);
                }
              }
              if (
                mountedRef.current &&
                epoch === callEpochRef.current &&
                streamSeq === captionStreamSeqRef.current &&
                acc.trim()
              ) {
                setCaptionText(acc.trim());
                setCaptionInterim(false);
              }
            } catch {
              // Ignore closed stream errors.
            }
          });
        } catch {
          // Topic handler already registered.
        }
      }

      await room.connect(tokenRes.data.livekit_url, tokenRes.data.token);
      if (!mountedRef.current || epoch !== callEpochRef.current) {
        if (roomRef.current === room) {
          roomRef.current = null;
        }
        voiceBusRef.current?.detachRemoteTrack();
        void room.disconnect();
        return;
      }

      await room.localParticipant.setMicrophoneEnabled(true, {
        echoCancellation: true,
        noiseSuppression: true,
        autoGainControl: true,
      });
      if (!mountedRef.current || epoch !== callEpochRef.current) {
        if (roomRef.current === room) {
          roomRef.current = null;
        }
        voiceBusRef.current?.detachRemoteTrack();
        void room.disconnect();
        return;
      }

      setMuted(false);
      setCallState('connected');
    } catch (err) {
      const isCurrentAttempt = mountedRef.current && epoch === callEpochRef.current;
      if (localRoom && roomRef.current === localRoom) {
        roomRef.current = null;
      }
      if (localRoom) {
        voiceBusRef.current?.detachRemoteTrack();
        void localRoom.disconnect();
      } else {
        await disconnectRoom();
      }
      if (isCurrentAttempt && mountedRef.current) {
        setCallState('idle');
        setMuted(false);
        setCallError(
          err instanceof Error ? err.message : 'Unable to connect voice call.'
        );
      }
    }
  }, [callState, disconnectRoom, handle, handleTwinStatePayload, resetIdleTimer]);

  const handleToggleMute = React.useCallback(async () => {
    const room = roomRef.current;
    if (!room || callState !== 'connected') {
      return;
    }
    const nextMuted = !muted;
    try {
      await room.localParticipant.setMicrophoneEnabled(!nextMuted);
      setMuted(nextMuted);
    } catch {
      setCallError('Unable to update microphone state.');
    }
  }, [callState, muted]);

  const handleSendMessage = React.useCallback(
    async (text: string) => {
      const clean = text.trim();
      if (!clean) {
        return;
      }
      hasInteractedRef.current = true;
      resetIdleTimer();
      setChatError(null);
      setActivePanel('chat');

      // Interrupt any active response before starting a new turn
      sseAbortRef.current?.abort();
      voiceBusRef.current?.interrupt();

      const history = messages
        .filter((m) => m.id !== 'welcome' && m.text.trim().length > 0)
        .map((m) => ({
          role: m.sender === 'user' ? 'user' : 'assistant',
          content: m.text,
        }));

      const userMsgId = `u-${Date.now()}`;
      const twinMsgId = `t-${Date.now() + 1}`;
      setChatInput('');
      setCaptionSpeaker('visitor');
      setCaptionText(clean);
      setCaptionInterim(false);
      captionSegmentsRef.current.clear();
      captionSpeakerRef.current = 'visitor';
      captionStreamSeqRef.current += 1;
      setMessages((prev) => [
        ...prev,
        { id: userMsgId, sender: 'user', text: clean },
        { id: twinMsgId, sender: 'twin', text: '', streaming: true },
      ]);
      setIsStreaming(true);

      const controller = new AbortController();
      sseAbortRef.current = controller;
      let streamedReply = '';

      if (speakReplies) {
        void voiceBusRef.current?.unlock().catch(() => {
          // Audio unlock may fail in restricted autoplay environments.
        });
      }

      try {
        await api.chatStream(
          {
            persona_handle: handle,
            message: clean,
            channel: 'web',
            session_id: sessionId,
            history,
            speak: speakReplies,
          },
          (ev) => {
            if (ev.type === 'mood') {
              setMood(ev.mood);
              setMoodIntensity(ev.intensity);
              animatorProxyRef.current?.set_mood?.(ev.mood, ev.intensity);
            } else if (ev.type === 'memory') {
              const mem: MemoryRecord = {
                id: ev.id,
                image_url: ev.image_url,
                caption: ev.caption,
                date: ev.date,
              };
              setMemories((prev) => upsertMemory(prev, mem));
              if (mem.image_url) {
                setActiveMemoryCard(mem);
              }
            } else if (ev.type === 'token') {
              streamedReply += ev.t;
              setCaptionSpeaker('twin');
              setCaptionText(streamedReply);
              setCaptionInterim(false);
              captionSpeakerRef.current = 'twin';
              setMessages((prev) =>
                prev.map((m) =>
                  m.id === twinMsgId ? { ...m, text: streamedReply } : m
                )
              );
            } else if (ev.type === 'sentence') {
              if (speakReplies && ev.tts_error) {
                setChatError(ev.tts_error);
              }
              if (speakReplies && ev.audio_b64 && voiceBusRef.current) {
                try {
                  const audioBuf = decodeBase64ToArrayBuffer(ev.audio_b64);
                  void voiceBusRef.current
                    .playSentence(
                      audioBuf,
                      ev.media_type ?? 'audio/mpeg',
                      ev.phonemes
                    )
                    .catch((err) => {
                      console.warn('VoiceBus: playSentence failed', err);
                      setChatError('Audio playback could not start. Click the page and try again.');
                    });
                } catch {
                  // Ignore malformed sentence audio payload.
                }
              }
            } else if (ev.type === 'done') {
              if (ev.session_id) {
                setSessionId(ev.session_id);
              }
            } else if (ev.type === 'error') {
              setChatError(ev.detail);
            }
          },
          controller.signal
        );
      } catch (err) {
        if (!(err instanceof Error && err.name === 'AbortError')) {
          setChatError(
            err instanceof Error ? err.message : 'Unable to reach twin right now.'
          );
        }
      } finally {
        if (sseAbortRef.current === controller) {
          sseAbortRef.current = null;
        }
        setIsStreaming(false);
        setCaptionInterim(false);
        setMessages((prev) =>
          prev.map((m) =>
            m.id === twinMsgId
              ? {
                  ...m,
                  text: m.text || (streamedReply || ''),
                  streaming: false,
                }
              : m
          )
        );
      }
    },
    [handle, messages, resetIdleTimer, sessionId, speakReplies]
  );

  // Global keyboard shortcuts: T talk, M mute, Space stop/interrupt, Esc close panel
  const canStop = isStreaming || playbackState === 'speaking' || playbackState === 'singing';

  React.useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.metaKey || event.ctrlKey || event.altKey) {
        return;
      }
      if (event.key === 'Escape') {
        if (activeMemoryCard) {
          setActiveMemoryCard(null);
        }
        if (activePanel !== 'none') {
          setActivePanel('none');
        }
        return;
      }
      if (isEditableTarget(event.target)) {
        return;
      }
      const lower = event.key.toLowerCase();
      if (lower === 't') {
        event.preventDefault();
        void handleToggleTalk();
      } else if (lower === 'm' && callState === 'connected') {
        event.preventDefault();
        void handleToggleMute();
      } else if (event.code === 'Space' && canStop) {
        event.preventDefault();
        handleStop();
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [
    activeMemoryCard,
    activePanel,
    callState,
    canStop,
    handleStop,
    handleToggleMute,
    handleToggleTalk,
  ]);

  const panelOpen = activePanel !== 'none';

  if (notFound) {
    return (
      <div className="min-h-screen bg-void text-ink-primary flex flex-col">
        <header className="sticky top-0 z-30 border-b border-hairline bg-[color-mix(in_srgb,var(--bg-void)_90%,transparent)] backdrop-blur-md">
          <div className="mx-auto flex h-14 max-w-6xl items-center justify-between gap-4 px-4 sm:px-6">
            <Link
              href="/"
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

  const MODE_BADGE_TEXT: Record<ModeName, string> = {
    idle: 'READY',
    listening: 'LISTENING',
    thinking: 'THINKING',
    speaking: 'SPEAKING',
    singing: 'SINGING',
  };
  const energyPct = Math.min(100, Math.max(0, Math.round(energy * 100)));

  return (
    <div className="flex h-[100dvh] w-full flex-col overflow-hidden bg-void text-ink-primary lg:flex-row">
      {/* Full-viewport 1-on-1 video call stage */}
      <main
        className={cn(
          'relative flex min-h-0 flex-1 flex-col overflow-hidden',
          panelOpen && 'h-[48dvh] shrink-0 lg:h-full'
        )}
      >
        {loading ? (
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
              asset={stageAsset}
              fallbackGlbUrl={fallbackGlbUrl}
              animator={animatorProxyRef.current!}
              energy={energy}
              mode={mode}
              mood={mood}
              moodIntensity={moodIntensity}
              alt={`${displayName}'s AI twin portrait`}
              className="h-full w-full"
            />
          </ErrorBoundary>
        )}

        {/* Minimal floating top bar */}
        <header className="pointer-events-none absolute inset-x-0 top-0 z-30 flex items-center justify-between gap-3 px-4 py-3 sm:px-6 sm:py-4">
          <div className="pointer-events-auto flex min-w-0 items-center gap-2.5 rounded-full border border-hairline bg-[color-mix(in_srgb,var(--bg-void)_78%,transparent)] px-3.5 py-1.5 backdrop-blur-md">
            <Link
              href="/"
              className="shrink-0 font-mono text-[10px] font-semibold uppercase tracking-[0.12em] text-ink-muted transition-colors duration-150 ease-detent hover:text-ink-primary"
            >
              ParaMe
            </Link>
            <span aria-hidden="true" className="h-3 w-px bg-border-hairline" />
            <h1 className="truncate text-[13px] font-semibold text-ink-primary">
              {displayName}
            </h1>
            <span className="hidden truncate font-mono text-[11px] text-ink-muted sm:inline">
              @{handle}
            </span>
          </div>

          <div className="pointer-events-auto flex shrink-0 items-center gap-2">
            {(callState === 'connected' || mode !== 'idle') && (
              <span
                className={cn(
                  'inline-flex items-center gap-1.5 rounded-full border px-2.5 py-1 font-mono text-[10px] uppercase tracking-[0.08em] backdrop-blur-md',
                  callState === 'connected' || mode === 'speaking' || mode === 'singing'
                    ? 'border-[color-mix(in_srgb,var(--state-live)_45%,transparent)] bg-[color-mix(in_srgb,var(--bg-void)_80%,transparent)] text-state-live'
                    : mode === 'thinking'
                      ? 'border-[color-mix(in_srgb,var(--state-warn)_45%,transparent)] bg-[color-mix(in_srgb,var(--bg-void)_80%,transparent)] text-state-warn'
                      : 'border-[color-mix(in_srgb,var(--accent-signal)_45%,transparent)] bg-[color-mix(in_srgb,var(--bg-void)_80%,transparent)] text-signal'
                )}
              >
                <span
                  aria-hidden="true"
                  className={cn(
                    'h-1.5 w-1.5 rounded-full',
                    callState === 'connected' || mode === 'speaking' || mode === 'singing'
                      ? 'bg-state-live'
                      : mode === 'thinking'
                        ? 'bg-state-warn'
                        : 'bg-signal'
                  )}
                />
                {callState === 'connected' && mode === 'idle' ? 'LIVE' : MODE_BADGE_TEXT[mode]}
                {energyPct > 0 && (
                  <span className="hidden tabular-nums opacity-80 sm:inline">
                    {String(energyPct).padStart(2, '0')}%
                  </span>
                )}
              </span>
            )}
            <span className="inline-flex items-center rounded-full border border-strong bg-[color-mix(in_srgb,var(--bg-void)_78%,transparent)] px-2.5 py-1 font-mono text-[10px] font-medium uppercase tracking-[0.1em] text-ink-secondary backdrop-blur-md">
              AI TWIN
            </span>
          </div>
        </header>

        {/* Contextual banners (returning visitor, ?action=talk, call errors) */}
        <div className="pointer-events-none absolute inset-x-0 top-16 z-20 mx-auto flex max-w-lg flex-col items-center gap-2 px-4">
          {showReturningGreeting && (
            <div
              role="status"
              className="pointer-events-auto flex w-full items-center justify-between gap-3 rounded-full border border-hairline bg-[color-mix(in_srgb,var(--bg-chassis)_90%,transparent)] px-4 py-2 text-[12px] text-ink-secondary backdrop-blur-md"
            >
              <span>{RETURNING_VISITOR_GREETING}</span>
              <button
                type="button"
                onClick={() => setShowReturningGreeting(false)}
                aria-label="Dismiss greeting"
                className="inline-flex h-5 w-5 shrink-0 items-center justify-center rounded-full text-ink-muted hover:text-ink-primary"
              >
                <X className="h-3.5 w-3.5" aria-hidden="true" />
              </button>
            </div>
          )}

          {showTalkReadyPrompt && callState === 'idle' && (
            <div
              role="status"
              className="pointer-events-auto flex w-full items-center justify-between gap-3 rounded-full border border-strong bg-[color-mix(in_srgb,var(--bg-chassis)_90%,transparent)] px-4 py-2 text-[12px] text-ink-primary backdrop-blur-md"
            >
              <span>Ready to talk — press Talk or T</span>
              <button
                type="button"
                onClick={() => setShowTalkReadyPrompt(false)}
                aria-label="Dismiss talk prompt"
                className="inline-flex h-5 w-5 shrink-0 items-center justify-center rounded-full text-ink-muted hover:text-ink-primary"
              >
                <X className="h-3.5 w-3.5" aria-hidden="true" />
              </button>
            </div>
          )}

          {callError && (
            <div
              role="alert"
              className="pointer-events-auto w-full rounded-[var(--radius-control)] border border-[color-mix(in_srgb,var(--state-error)_45%,transparent)] bg-[color-mix(in_srgb,var(--bg-void)_88%,transparent)] px-4 py-2 text-center text-[12px] text-state-error backdrop-blur-md"
            >
              {callError}
            </div>
          )}
        </div>

        {/* Memory card pops cleanly beside the portrait when RAG returns a photo */}
        {activeMemoryCard && (
          <MemoryCard
            memory={activeMemoryCard}
            onAsk={(prompt) => {
              setActiveMemoryCard(null);
              void handleSendMessage(prompt);
            }}
            onDismiss={() => setActiveMemoryCard(null)}
            className="absolute right-4 top-20 z-30 sm:right-6"
          />
        )}

        {/* Bottom floating caption strip + single-row pill call dock */}
        <div className="pointer-events-none absolute inset-x-0 bottom-0 z-20 flex flex-col items-center gap-2.5 px-3 pb-4 sm:gap-3 sm:px-6 sm:pb-6">
          {bio && !panelOpen && !captionText && callState === 'idle' && (
            <p className="hidden max-w-lg rounded-full border border-hairline bg-[color-mix(in_srgb,var(--bg-void)_72%,transparent)] px-4 py-1.5 text-center text-[12px] leading-relaxed text-ink-secondary backdrop-blur-md sm:block sm:text-[13px]">
              {bio}
            </p>
          )}

          {captionText && (
            <Captions
              text={captionText}
              speaker={captionSpeaker}
              streaming={isStreaming || captionInterim}
              interim={captionInterim}
              className="pointer-events-auto max-w-2xl"
            />
          )}

          {showIdleNudge && activePanel === 'none' && callState === 'idle' && (
            <button
              type="button"
              onClick={() => {
                resetIdleTimer();
                setActivePanel('chat');
              }}
              className="pointer-events-auto rounded-full border border-hairline bg-[color-mix(in_srgb,var(--bg-chassis)_86%,transparent)] px-3.5 py-1 font-mono text-[10px] uppercase tracking-[0.08em] text-ink-muted backdrop-blur-md transition-colors duration-150 ease-detent hover:border-[color-mix(in_srgb,var(--accent-signal)_60%,transparent)] hover:text-ink-primary"
            >
              Say hello or ask {displayName} anything
            </button>
          )}

          <div className="pointer-events-auto max-w-full">
            <Dock
              callState={callState}
              muted={muted}
              canStop={canStop}
              activePanel={activePanel}
              memoryCount={memories.length}
              onToggleTalk={() => void handleToggleTalk()}
              onTalkHover={() => void api.voiceWarm(handle)}
              onToggleMute={() => void handleToggleMute()}
              onStop={handleStop}
              onSelectPanel={(next) => {
                hasInteractedRef.current = true;
                resetIdleTimer();
                setActivePanel(next);
              }}
              talkButtonRef={talkButtonRef}
            />
          </div>
        </div>
      </main>

      {/* Full-height side rail drawer (desktop) / bottom drawer (mobile) */}
      {panelOpen && (
        <aside className="flex min-h-0 flex-1 flex-col border-t border-hairline bg-chassis lg:h-full lg:w-[400px] lg:flex-none lg:border-l lg:border-t-0 xl:w-[440px]">
          {activePanel === 'chat' && (
            <ChatPanel
              displayName={displayName}
              messages={messages}
              inputValue={chatInput}
              onInputChange={(v) => {
                resetIdleTimer();
                setChatInput(v);
              }}
              onSend={(text) => void handleSendMessage(text)}
              onStop={handleStop}
              onTypingChange={setIsTyping}
              isStreaming={isStreaming}
              speakReplies={speakReplies}
              onToggleSpeakReplies={() => setSpeakReplies((prev) => !prev)}
              showIdleNudge={showIdleNudge}
              error={chatError}
              onClose={() => setActivePanel('none')}
            />
          )}

          {activePanel === 'sing' && (
            <SingPanel
              username={handle}
              voiceBus={voiceBusRef.current}
              onSingingChange={setIsSinging}
              initialSongId={initialSongId}
              onClose={() => setActivePanel('none')}
            />
          )}

          {activePanel === 'memories' && (
            <MemoryDrawer
              memories={memories}
              loading={memoriesLoading}
              onAsk={(prompt) => void handleSendMessage(prompt)}
              onClose={() => setActivePanel('none')}
            />
          )}
        </aside>
      )}
    </div>
  );
}
