'use client';

import * as React from 'react';
import type { Room, RemoteTrack, TranscriptionSegment } from 'livekit-client';
import { api, type MemoryRecord } from '@/lib/api';
import type { VoiceBus } from '@/lib/twin/voice-bus';
import type { AnimatorHandle, ModeName } from '@/components/twin/TwinStage';
import type { ChatMessageItem } from '@/components/twin/ChatPanel';
import { getSceneById, type SceneId } from '@/lib/twin/scenes';
import { parseTwinStateMessage } from '@/lib/twin/protocol';
import { normalizeCinemaCue } from '@/lib/twin/living-cinema';
import {
  PUPPET_TOPIC,
  decodePuppetFrame,
  isAuthorizedPuppetSender,
} from '@/lib/twin/puppet-bridge';
import {
  buildMicConstraints,
  probeAmbientNoiseFloor,
  subscribeAudioDeviceChanges,
  type NoiseMode,
} from '@/lib/audio/room-calibration';
import {
  combineOrderedVoiceSegments,
  createVoiceTurnState,
  finalizeActiveVoiceMessages,
  getSegmentOrder,
  isDuplicateRecentFinal,
  mergeUtteranceTexts,
  normalizeVoiceText,
  parseTranscriptionFinalAttr,
  recordRecentFinal,
  resetVoiceTurnState,
  upsertVoiceTurnMessage,
  type VoiceSpeaker,
} from '@/lib/twin/voice-transcript';

export interface UseTwinVoiceCallOptions {
  handle: string;
  voiceBusRef: React.RefObject<VoiceBus | null>;
  animatorProxyRef: React.RefObject<AnimatorHandle | null>;
  hasInteractedRef: React.RefObject<boolean>;
  resetIdleTimer: () => void;
  setMode: React.Dispatch<React.SetStateAction<ModeName>>;
  setMood: React.Dispatch<React.SetStateAction<string>>;
  setMoodIntensity: React.Dispatch<React.SetStateAction<number>>;
  setMessages: React.Dispatch<React.SetStateAction<ChatMessageItem[]>>;
  recordMemory: (mem: MemoryRecord, showCard?: boolean) => void;
  handleSelectScene: (next: SceneId) => void;
  setDyadicMicTrack: React.Dispatch<React.SetStateAction<MediaStreamTrack | null>>;
  setDyadicRemoteTrack: React.Dispatch<React.SetStateAction<MediaStreamTrack | null>>;
  setCaptionText: React.Dispatch<React.SetStateAction<string>>;
  setCaptionSpeaker: React.Dispatch<React.SetStateAction<'twin' | 'visitor' | null>>;
  setCaptionInterim: React.Dispatch<React.SetStateAction<boolean>>;
  captionSegmentsRef: React.RefObject<Map<string, { text: string; start: number; final: boolean }>>;
  captionSpeakerRef: React.RefObject<'twin' | 'visitor' | null>;
  captionStreamSeqRef: React.RefObject<number>;
}

export function useTwinVoiceCall({
  handle,
  voiceBusRef,
  animatorProxyRef,
  hasInteractedRef,
  resetIdleTimer,
  setMode,
  setMood,
  setMoodIntensity,
  setMessages,
  recordMemory,
  handleSelectScene,
  setDyadicMicTrack,
  setDyadicRemoteTrack,
  setCaptionText,
  setCaptionSpeaker,
  setCaptionInterim,
  captionSegmentsRef,
  captionSpeakerRef,
  captionStreamSeqRef,
}: UseTwinVoiceCallOptions) {
  const mountedRef = React.useRef(true);
  const callEpochRef = React.useRef(0);
  const roomRef = React.useRef<Room | null>(null);
  const activeRemoteTrackIdRef = React.useRef<string | null>(null);
  const voiceTurnRef = React.useRef(createVoiceTurnState());
  const segmentSeqMapRef = React.useRef<Map<string, number>>(new Map());

  const [callState, setCallState] = React.useState<'idle' | 'connecting' | 'connected'>('idle');
  const [callDurationS, setCallDurationS] = React.useState(0);
  const [muted, setMuted] = React.useState(false);
  const [noiseMode, setNoiseMode] = React.useState<NoiseMode>('auto');
  const [ambientDb, setAmbientDb] = React.useState<number | null>(null);
  const [pttActive, setPttActive] = React.useState(false);
  const [echoWarning, setEchoWarning] = React.useState(false);
  const [watermarkTier, setWatermarkTier] = React.useState<string>('disclosure_only');
  const [callError, setCallError] = React.useState<string | null>(null);

  React.useEffect(() => {
    if (callState !== 'connected') {
      setCallDurationS(0);
      return;
    }
    const started = Date.now();
    const id = window.setInterval(() => {
      setCallDurationS(Math.floor((Date.now() - started) / 1000));
    }, 1000);
    return () => window.clearInterval(id);
  }, [callState]);

  const disconnectRoom = React.useCallback(async () => {
    callEpochRef.current += 1;
    activeRemoteTrackIdRef.current = null;
    captionSegmentsRef.current.clear();
    captionStreamSeqRef.current += 1;
    resetVoiceTurnState(voiceTurnRef.current);
    segmentSeqMapRef.current.clear();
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
      setMessages((prev) => finalizeActiveVoiceMessages(prev));
      setCallState('idle');
      setMuted(false);
      setCaptionInterim(false);
      setDyadicMicTrack(null);
      setDyadicRemoteTrack(null);
    }
  }, [captionSegmentsRef, captionStreamSeqRef, setCaptionInterim, setDyadicMicTrack, setDyadicRemoteTrack, setMessages, voiceBusRef]);

  // Cleanup LiveKit room on unmount
  React.useEffect(() => {
    mountedRef.current = true;
    const bus = voiceBusRef.current;
    return () => {
      mountedRef.current = false;
      callEpochRef.current += 1;
      bus?.detachRemoteTrack();
      const existing = roomRef.current;
      roomRef.current = null;
      if (existing) {
        void existing.disconnect();
      }
    };
  }, [voiceBusRef]);

  const publishTwinState = React.useCallback((payload: Record<string, unknown>) => {
    const room = roomRef.current;
    if (!room || !room.localParticipant?.publishData) {
      return;
    }
    try {
      const encoded = new TextEncoder().encode(JSON.stringify(payload));
      void room.localParticipant.publishData(encoded, {
        reliable: true,
        topic: 'twin.state',
      });
    } catch {
      // Ignore transient data-channel failures.
    }
  }, []);

  const handleTwinStatePayload = React.useCallback(
    (raw: Uint8Array, topic?: string, participantIdentity?: string) => {
      if (topic === PUPPET_TOPIC) {
        if (!isAuthorizedPuppetSender(participantIdentity)) {
          return;
        }
        const puppet = decodePuppetFrame(raw);
        if (puppet) {
          animatorProxyRef.current?.set_gaze_target(
            Math.max(-1, Math.min(1, puppet.headYxzRad[0])),
            Math.max(-1, Math.min(1, puppet.headYxzRad[1]))
          );
        }
        return;
      }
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
          recordMemory(mem, true);
        } else if (payload.photo && typeof payload.photo === 'object') {
          const p = payload.photo as Record<string, unknown>;
          const mem: MemoryRecord = {
            id: String(p.id ?? `mem-${Date.now()}`),
            image_url: typeof p.image_url === 'string' ? p.image_url : null,
            caption: typeof p.caption === 'string' ? p.caption : '',
            date: typeof p.date === 'string' ? p.date : null,
          };
          recordMemory(mem, true);
        }

        if (type === 'echo_warning') {
          setEchoWarning(Boolean(payload.active ?? true));
        }

        const parsed = parseTwinStateMessage(payload);
        if (parsed?.type === 'audio_epoch_flush') {
          voiceBusRef.current?.handleEpochFlush(parsed.epoch);
        } else if (parsed?.type === 'scene_switch') {
          const cue = normalizeCinemaCue({ sceneId: parsed.scene_id });
          handleSelectScene(getSceneById(cue.sceneId).id);
        } else if (parsed?.type === 'provenance_badge') {
          setWatermarkTier(parsed.watermark_tier);
        } else if (parsed?.type === 'show_card') {
          animatorProxyRef.current?.set_glance_override_deg?.(parsed.glance_deg ?? 12);
          window.setTimeout(() => animatorProxyRef.current?.set_glance_override_deg?.(0), 2200);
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
    },
    [animatorProxyRef, handleSelectScene, recordMemory, setMode, setMood, setMoodIntensity, voiceBusRef]
  );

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

      const { Room, RoomEvent, Track } = await import('livekit-client');
      if (!mountedRef.current || epoch !== callEpochRef.current) {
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
          setDyadicRemoteTrack(track.mediaStreamTrack);
          voiceBusRef.current?.attachRemoteTrack(track.mediaStreamTrack);
        }
      });

      room.on(RoomEvent.TrackUnsubscribed, (track: RemoteTrack) => {
        if (track.kind === Track.Kind.Audio) {
          const trackKey = track.sid || track.mediaStreamTrack?.id;
          if (!trackKey || activeRemoteTrackIdRef.current === trackKey) {
            activeRemoteTrackIdRef.current = null;
            setDyadicRemoteTrack(null);
          }
          voiceBusRef.current?.detachRemoteTrack();
        }
      });

      room.on(
        RoomEvent.DataReceived,
        (payload: Uint8Array, participant?: { identity?: string }, _kind?: unknown, topic?: string) => {
          if (!mountedRef.current || epoch !== callEpochRef.current) {
            return;
          }
          handleTwinStatePayload(payload, topic, participant?.identity);
        }
      );

      const applyTranscriptionSegments = (
        speaker: VoiceSpeaker,
        updates: Array<{ id: string; text: string; start?: number; final: boolean }>
      ) => {
        const segMap = captionSegmentsRef.current;
        const turn = voiceTurnRef.current;
        const nowMs = Date.now();

        // Sync if another hook (e.g. typed chat submit) cleared captionSegmentsRef externally.
        if (segMap.size === 0 && turn.messageId !== null) {
          resetVoiceTurnState(turn);
          segmentSeqMapRef.current.clear();
        }

        if (captionSpeakerRef.current !== speaker || turn.speaker !== speaker) {
          // Close the previous speaker's live bubble before starting a new turn.
          if (turn.messageId !== null) {
            setMessages((prev) => finalizeActiveVoiceMessages(prev));
          }
          segMap.clear();
          segmentSeqMapRef.current.clear();
          resetVoiceTurnState(turn);
          captionSpeakerRef.current = speaker;
          turn.speaker = speaker;
        }

        let hadNonEmpty = false;
        for (const seg of updates) {
          const cleanText = normalizeVoiceText(seg.text);
          if (!cleanText) {
            continue;
          }
          hadNonEmpty = true;
          const prevSeg = segMap.get(seg.id);
          const mergedSegText = prevSeg && prevSeg.final && seg.final
            ? mergeUtteranceTexts(prevSeg.text, cleanText)
            : cleanText;
          const order = getSegmentOrder(turn, seg.id, seg.start);
          segMap.set(seg.id, {
            text: mergedSegText,
            start: order,
            final: prevSeg ? prevSeg.final && !seg.final ? true : seg.final : seg.final,
          });
        }

        if (!hadNonEmpty) {
          return;
        }

        const combined = combineOrderedVoiceSegments(segMap.values());
        if (!combined) {
          return;
        }

        const hasInterim = Array.from(segMap.values()).some((seg) => !seg.final);
        setCaptionSpeaker(speaker);
        setCaptionText(combined);
        setCaptionInterim(hasInterim);

        // Suppress stale duplicate replays that arrive after this turn already finalized.
        if (!turn.messageId && !hasInterim && isDuplicateRecentFinal(turn, speaker, combined)) {
          return;
        }

        if (!turn.messageId) {
          turn.messageId = `vt-${speaker}-${nowMs}-${Math.random().toString(36).slice(2, 6)}`;
        }
        turn.lastUpdateMs = nowMs;
        const messageId = turn.messageId;

        setMessages((prev) =>
          upsertVoiceTurnMessage(prev, {
            messageId,
            speaker,
            text: combined,
            interim: hasInterim,
          })
        );

        if (!hasInterim) {
          recordRecentFinal(turn, speaker, combined);
        }
      };

      room.on(
        RoomEvent.TranscriptionReceived,
        (segments: TranscriptionSegment[], participant?: { isLocal?: boolean; identity?: string }) => {
          if (!mountedRef.current || epoch !== callEpochRef.current) {
            return;
          }
          if (!Array.isArray(segments) || segments.length === 0) {
            return;
          }
          const localId = room.localParticipant?.identity;
          const isVisitor =
            Boolean(participant?.isLocal) ||
            (Boolean(participant?.identity) &&
              (participant?.identity === localId ||
                Boolean(participant?.identity?.startsWith('visitor_'))));
          const speaker: VoiceSpeaker = isVisitor ? 'visitor' : 'twin';
          const updates = segments
            .filter(Boolean)
            .map((seg, idx) => ({
              id: seg.id || `${speaker}-legacy-${idx}-${seg.startTime ?? 0}`,
              text: seg.text ?? '',
              start: typeof seg.startTime === 'number' ? seg.startTime : undefined,
              final: Boolean(seg.final),
            }));
          applyTranscriptionSegments(speaker, updates);
        }
      );

      room.on(RoomEvent.Disconnected, () => {
        voiceBusRef.current?.detachRemoteTrack();
        if (roomRef.current === room) {
          roomRef.current = null;
        }
        if (mountedRef.current && epoch === callEpochRef.current) {
          setMessages((prev) => finalizeActiveVoiceMessages(prev));
          setCallState('idle');
          setMuted(false);
        }
      });

      if (typeof room.registerTextStreamHandler === 'function') {
        try {
          room.registerTextStreamHandler('lk.transcription', async (reader, participantInfo) => {
            const localId = room.localParticipant?.identity;
            const isVisitor =
              participantInfo.identity === localId ||
              participantInfo.identity.startsWith('visitor_');
            const speaker: VoiceSpeaker = isVisitor ? 'visitor' : 'twin';
            const initialAttrs = reader.info?.attributes;
            const segmentId =
              (typeof initialAttrs?.['lk.segment_id'] === 'string' &&
                initialAttrs['lk.segment_id']) ||
              reader.info?.id ||
              `${speaker}-stream-${Date.now()}`;
            const speakerTurnSeq = captionStreamSeqRef.current;
            const nextRev = (segmentSeqMapRef.current.get(segmentId) ?? 0) + 1;
            segmentSeqMapRef.current.set(segmentId, nextRev);

            let acc = '';
            try {
              for await (const chunk of reader) {
                if (
                  !mountedRef.current ||
                  epoch !== callEpochRef.current ||
                  speakerTurnSeq !== captionStreamSeqRef.current ||
                  segmentSeqMapRef.current.get(segmentId) !== nextRev
                ) {
                  break;
                }
                const text = typeof chunk === 'string' ? chunk : String(chunk ?? '');
                if (!text) {
                  continue;
                }
                acc += text;
                const trimmed = normalizeVoiceText(acc);
                if (trimmed) {
                  const midAttrs = reader.info?.attributes;
                  const isFinalChunk = parseTranscriptionFinalAttr(midAttrs, speaker);
                  applyTranscriptionSegments(speaker, [
                    {
                      id: segmentId,
                      text: trimmed,
                      final: isFinalChunk,
                    },
                  ]);
                }
              }
              if (
                mountedRef.current &&
                epoch === callEpochRef.current &&
                speakerTurnSeq === captionStreamSeqRef.current &&
                segmentSeqMapRef.current.get(segmentId) === nextRev
              ) {
                const finalText = normalizeVoiceText(acc);
                if (finalText) {
                  // Re-read attributes after stream completion because LiveKit merges
                  // streamTrailer attributes (including lk.transcription_final="true") on close.
                  const closeAttrs = reader.info?.attributes;
                  const isFinal = parseTranscriptionFinalAttr(closeAttrs, speaker);
                  applyTranscriptionSegments(speaker, [
                    {
                      id: segmentId,
                      text: finalText,
                      final: isFinal,
                    },
                  ]);
                }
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

      const micConstraints = buildMicConstraints({
        cloudBvcActive: true,
      });
      await room.localParticipant.setMicrophoneEnabled(true, micConstraints);
      if (!mountedRef.current || epoch !== callEpochRef.current) {
        if (roomRef.current === room) {
          roomRef.current = null;
        }
        voiceBusRef.current?.detachRemoteTrack();
        void room.disconnect();
        return;
      }

      setMuted(false);
      setEchoWarning(false);
      setCallState('connected');

      // Probe ambient noise floor once after connecting to suggest noisy_room automatically.
      const micTrack = room.localParticipant
        .getTrackPublication?.(Track.Source.Microphone)
        ?.track?.mediaStreamTrack;
      setDyadicMicTrack(micTrack ?? null);
      if (micTrack && typeof MediaStream !== 'undefined') {
        void probeAmbientNoiseFloor(new MediaStream([micTrack]), 1500)
          .then(({ dbfs, recommendedMode }) => {
            if (!mountedRef.current || epoch !== callEpochRef.current) {
              return;
            }
            setAmbientDb(dbfs);
            if (recommendedMode === 'noisy_room') {
              setNoiseMode('noisy_room');
              const encoded = new TextEncoder().encode(
                JSON.stringify({ type: 'noise_mode_set', mode: 'noisy_room' })
              );
              void room.localParticipant.publishData(encoded, {
                reliable: true,
                topic: 'twin.state',
              });
            }
          })
          .catch(() => {});
      }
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
  }, [
    callState,
    captionSegmentsRef,
    captionSpeakerRef,
    captionStreamSeqRef,
    disconnectRoom,
    handle,
    handleTwinStatePayload,
    hasInteractedRef,
    resetIdleTimer,
    setCaptionInterim,
    setCaptionSpeaker,
    setCaptionText,
    setDyadicMicTrack,
    setDyadicRemoteTrack,
    setMessages,
    voiceBusRef,
  ]);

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

  const handleNoiseModeChange = React.useCallback(
    (nextMode: NoiseMode) => {
      setNoiseMode(nextMode);
      if (nextMode !== 'push_to_talk') {
        setPttActive(false);
      }
      publishTwinState({ type: 'noise_mode_set', mode: nextMode });
    },
    [publishTwinState]
  );

  // Rebind mic constraints cleanly on Bluetooth/AirPods device change & auto-mute on hidden tab.
  React.useEffect(() => {
    if (callState !== 'connected') {
      return;
    }
    const unsubDevices = subscribeAudioDeviceChanges(() => {
      const room = roomRef.current;
      if (room && !muted) {
        void room.localParticipant
          .setMicrophoneEnabled(true, buildMicConstraints({ cloudBvcActive: true }))
          .catch(() => {});
      }
    });
    const onVisibility = () => {
      if (document.hidden && !muted) {
        void roomRef.current?.localParticipant
          .setMicrophoneEnabled(false)
          .then(() => {
            if (mountedRef.current) setMuted(true);
          })
          .catch(() => {});
      }
    };
    document.addEventListener('visibilitychange', onVisibility);
    return () => {
      unsubDevices();
      document.removeEventListener('visibilitychange', onVisibility);
    };
  }, [callState, muted]);

  return {
    callState,
    callDurationS,
    muted,
    noiseMode,
    ambientDb,
    pttActive,
    setPttActive,
    echoWarning,
    watermarkTier,
    callError,
    publishTwinState,
    handleToggleTalk,
    handleToggleMute,
    handleNoiseModeChange,
  };
}
