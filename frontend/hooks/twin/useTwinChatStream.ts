'use client';

import * as React from 'react';
import { api, type MemoryRecord } from '@/lib/api';
import type { VoiceBus } from '@/lib/twin/voice-bus';
import type { AnimatorHandle } from '@/components/twin/TwinStage';
import type { ActivePanel } from '@/components/twin/Dock';
import type { ChatMessageItem, ChatPhase } from '@/components/twin/ChatPanel';
import {
  readOfflineQueue,
  removeOfflineMessage,
  withOfflineFlushLock,
} from '@/lib/twin/offline-queue';

function decodeBase64ToArrayBuffer(b64: string): ArrayBuffer {
  const binary = window.atob(b64);
  const bytes = new Uint8Array(binary.length);
  for (let i = 0; i < binary.length; i += 1) {
    bytes[i] = binary.charCodeAt(i);
  }
  return bytes.buffer;
}

export interface UseTwinChatStreamOptions {
  handle: string;
  initialDisplayName: string;
  initialGreeting: string | null;
  initialPrompt: string | null;
  voiceBusRef: React.RefObject<VoiceBus | null>;
  animatorProxyRef: React.RefObject<AnimatorHandle | null>;
  hasInteractedRef: React.RefObject<boolean>;
  resetIdleTimer: () => void;
  setActivePanel: React.Dispatch<React.SetStateAction<ActivePanel>>;
  setMood: React.Dispatch<React.SetStateAction<string>>;
  setMoodIntensity: React.Dispatch<React.SetStateAction<number>>;
  recordMemory: (mem: MemoryRecord, showCard?: boolean) => void;
  clearActiveMemoryCard: () => void;
  setCaptionText: React.Dispatch<React.SetStateAction<string>>;
  setCaptionSpeaker: React.Dispatch<React.SetStateAction<'twin' | 'visitor' | null>>;
  setCaptionInterim: React.Dispatch<React.SetStateAction<boolean>>;
  captionSegmentsRef: React.RefObject<Map<string, { text: string; start: number; final: boolean }>>;
  captionSpeakerRef: React.RefObject<'twin' | 'visitor' | null>;
  captionStreamSeqRef: React.RefObject<number>;
}

export function useTwinChatStream({
  handle,
  initialDisplayName,
  initialGreeting,
  initialPrompt,
  voiceBusRef,
  animatorProxyRef,
  hasInteractedRef,
  resetIdleTimer,
  setActivePanel,
  setMood,
  setMoodIntensity,
  recordMemory,
  clearActiveMemoryCard,
  setCaptionText,
  setCaptionSpeaker,
  setCaptionInterim,
  captionSegmentsRef,
  captionSpeakerRef,
  captionStreamSeqRef,
}: UseTwinChatStreamOptions) {
  const [messages, setMessages] = React.useState<ChatMessageItem[]>(() => [
    {
      id: 'welcome',
      sender: 'twin',
      text:
        initialGreeting?.trim() ||
        `Hey, I'm ${initialDisplayName}'s AI twin. Tap Talk for a live voice call, or type a message below.`,
    },
  ]);
  const [chatInput, setChatInput] = React.useState(() => initialPrompt?.trim() || '');
  const [isStreaming, setIsStreaming] = React.useState(false);
  const [chatPhase, setChatPhase] = React.useState<ChatPhase>('idle');
  const [chatError, setChatError] = React.useState<string | null>(null);
  const [sessionId, setSessionId] = React.useState<string | null>(null);
  const [isTyping, setIsTyping] = React.useState(false);
  const [speakReplies, setSpeakReplies] = React.useState(true);
  const sseAbortRef = React.useRef<AbortController | null>(null);

  // Abort active SSE stream on unmount
  React.useEffect(() => {
    const bus = voiceBusRef.current;
    return () => {
      sseAbortRef.current?.abort();
      bus?.interrupt();
    };
  }, [voiceBusRef]);

  const handleStop = React.useCallback(() => {
    sseAbortRef.current?.abort();
    sseAbortRef.current = null;
    voiceBusRef.current?.interrupt();
    setIsStreaming(false);
    setMessages((prev) =>
      prev.map((m) => (m.streaming ? { ...m, streaming: false } : m))
    );
  }, [voiceBusRef]);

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
      setChatPhase('recalling');

      const controller = new AbortController();
      sseAbortRef.current = controller;
      let streamedReply = '';
      const turnMemories: MemoryRecord[] = [];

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
            if (ev.type === 'meta') {
              setChatPhase('thinking');
            } else if (ev.type === 'flywheel_offer') {
              setMessages((prev) =>
                prev.map((m) =>
                  m.id === twinMsgId
                    ? {
                        ...m,
                        flywheelOffer: {
                          question_draft: ev.question_draft,
                          prompt: ev.prompt,
                        },
                      }
                    : m
                )
              );
            } else if (ev.type === 'mood') {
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
              recordMemory(mem, true);
              if (!turnMemories.some((existing) => existing.id === mem.id)) {
                turnMemories.push(mem);
              }
              setMessages((prev) =>
                prev.map((m) =>
                  m.id === twinMsgId ? { ...m, memories: turnMemories.slice() } : m
                )
              );
            } else if (ev.type === 'token') {
              streamedReply += ev.t;
              setChatPhase('thinking');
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
              if (speakReplies && ev.audio_b64) {
                setChatPhase('speaking');
              }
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
              const totalMs =
                typeof ev.timings_ms?.total_ms === 'number'
                  ? ev.timings_ms.total_ms
                  : typeof ev.timings_ms?.llm_ttft_ms === 'number'
                    ? ev.timings_ms.llm_ttft_ms
                    : undefined;
              setMessages((prev) =>
                prev.map((m) =>
                  m.id === twinMsgId
                    ? {
                        ...m,
                        ...(ev.provider ? { provider: ev.provider } : {}),
                        ...(totalMs !== undefined ? { latencyMs: totalMs } : {}),
                      }
                    : m
                )
              );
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
        setChatPhase('idle');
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
    [
      animatorProxyRef,
      captionSegmentsRef,
      captionSpeakerRef,
      captionStreamSeqRef,
      handle,
      hasInteractedRef,
      messages,
      recordMemory,
      resetIdleTimer,
      sessionId,
      setActivePanel,
      setCaptionInterim,
      setCaptionSpeaker,
      setCaptionText,
      setMood,
      setMoodIntensity,
      speakReplies,
      voiceBusRef,
    ]
  );

  const handleRetry = React.useCallback(() => {
    for (let i = messages.length - 1; i >= 0; i -= 1) {
      if (messages[i].sender === 'user' && messages[i].text.trim()) {
        void handleSendMessage(messages[i].text);
        break;
      }
    }
  }, [handleSendMessage, messages]);

  const handleFeedback = React.useCallback(
    (msg: ChatMessageItem, verdict: 'like_me' | 'ai_slop') => {
      setMessages((prev) =>
        prev.map((item) =>
          item.id === msg.id ? { ...item, feedback: verdict } : item
        )
      );
      void api.sendMessageFeedback?.({
        persona_handle: handle,
        session_id: sessionId,
        verdict,
        message_excerpt: msg.text.slice(0, 500),
      });
    },
    [handle, sessionId]
  );

  const handleResetSession = React.useCallback(
    (displayName: string) => {
      handleStop();
      const oldSid = sessionId;
      setSessionId(null);
      setChatError(null);
      setCaptionText('');
      clearActiveMemoryCard();
      setMessages([
        {
          id: 'welcome',
          sender: 'twin',
          text:
            initialGreeting?.trim() ||
            `Hey, I'm ${displayName}'s AI twin. Tap Talk for a live voice call, or type a message below.`,
        },
      ]);
      void api.resetTwinSession?.(handle, { sessionId: oldSid });
    },
    [
      clearActiveMemoryCard,
      handle,
      handleStop,
      initialGreeting,
      sessionId,
      setCaptionText,
    ]
  );

  // Automatically flush any queued offline messages on reconnect using Web Locks.
  React.useEffect(() => {
    if (typeof window === 'undefined') {
      return;
    }
    const ownerId = `tab_${Math.random().toString(36).slice(2, 10)}`;
    const onOnline = () => {
      void withOfflineFlushLock(handle, ownerId, async () => {
        const queued = readOfflineQueue(handle);
        for (const item of queued) {
          removeOfflineMessage(handle, item.id);
          await handleSendMessage(item.text);
        }
      });
    };
    window.addEventListener('online', onOnline);
    return () => window.removeEventListener('online', onOnline);
  }, [handle, handleSendMessage]);

  const handleForgetVisitor = React.useCallback(
    (displayName: string) => {
      handleStop();
      setSessionId(null);
      setChatError(null);
      setCaptionText('');
      clearActiveMemoryCard();
      setMessages([
        {
          id: 'welcome',
          sender: 'twin',
          text: `Cleared your session history. Say hi anytime to start fresh with ${displayName}'s AI twin.`,
        },
      ]);
      void api.resetTwinSession?.(handle, { forgetAll: true });
    },
    [clearActiveMemoryCard, handle, handleStop, setCaptionText]
  );

  return {
    messages,
    setMessages,
    chatInput,
    setChatInput,
    isStreaming,
    chatPhase,
    chatError,
    sessionId,
    setSessionId,
    isTyping,
    setIsTyping,
    speakReplies,
    setSpeakReplies,
    handleStop,
    handleSendMessage,
    handleRetry,
    handleFeedback,
    handleResetSession,
    handleForgetVisitor,
  };
}
