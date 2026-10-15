'use client';

import React, { useCallback, useEffect, useRef, useState } from 'react';
import Link from 'next/link';
import { useAuth } from '@/lib/auth-client';
import type { Room, RemoteTrack } from 'livekit-client';
import {
  ArrowLeft,
  Loader2,
  Mic,
  MicOff,
  PhoneOff,
  Radio,
  RotateCcw,
  Send,
} from 'lucide-react';
import { API_BASE } from '@/lib/api';

interface TakeoverMessage {
  id: string;
  sender_type: 'user' | 'persona' | 'human_takeover' | string;
  message_text: string;
  channel: string;
  created_at: string | null;
}

interface TakeoverSessionData {
  session_id: string;
  persona_id: string;
  persona_handle: string;
  display_name: string;
  channel: string;
  is_active: boolean;
  triggered_by: string | null;
  messages: TakeoverMessage[];
}

export default function TakeoverPage({
  params,
}: {
  params: Promise<{ sessionId: string }>;
}) {
  const { getToken, isLoaded } = useAuth();

  const [sessionId, setSessionId] = useState<string>('');
  const [session, setSession] = useState<TakeoverSessionData | null>(null);
  const [messages, setMessages] = useState<TakeoverMessage[]>([]);
  const [inputText, setInputText] = useState('');
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [sending, setSending] = useState(false);
  const [releasing, setReleasing] = useState(false);

  // LiveKit state
  const [connState, setConnState] = useState<'idle' | 'connecting' | 'connected'>('idle');
  const [micEnabled, setMicEnabled] = useState(true);
  const roomRef = useRef<Room | null>(null);
  const audioContainerRef = useRef<HTMLDivElement | null>(null);
  const scrollEndRef = useRef<HTMLDivElement | null>(null);
  const mountedRef = useRef(true);
  const connEpochRef = useRef(0);

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
      connEpochRef.current += 1;
    };
  }, []);

  useEffect(() => {
    let active = true;
    params.then((p) => {
      if (active) {
        setSessionId(p.sessionId);
      }
    });
    return () => {
      active = false;
    };
  }, [params]);

  const loadSession = useCallback(async () => {
    if (!sessionId || !isLoaded) return;
    setLoading(true);
    setError(null);
    try {
      const token = await getToken();
      if (!token) {
        setError('Sign in as the persona owner to access live takeover.');
        setLoading(false);
        return;
      }
      const res = await fetch(
        `${API_BASE}/api/takeover/${encodeURIComponent(sessionId)}`,
        {
          headers: {
            Authorization: `Bearer ${token}`,
            Accept: 'application/json',
          },
        }
      );
      if (!res.ok) {
        const text = await res.text().catch(() => '');
        throw new Error(text || `Failed to load session (HTTP ${res.status})`);
      }
      const data = (await res.json()) as TakeoverSessionData;
      setSession(data);
      setMessages(Array.isArray(data.messages) ? data.messages : []);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Unable to load takeover session.');
    } finally {
      setLoading(false);
    }
  }, [sessionId, isLoaded, getToken]);

  useEffect(() => {
    void loadSession();
  }, [loadSession]);

  useEffect(() => {
    scrollEndRef.current?.scrollIntoView({ behavior: 'smooth' });
  }, [messages.length]);

  const disconnectRoom = useCallback(async () => {
    connEpochRef.current += 1;
    const existing = roomRef.current;
    roomRef.current = null;
    if (existing) {
      try {
        await existing.disconnect();
      } catch {
        // Already disconnected.
      }
    }
    if (audioContainerRef.current) {
      audioContainerRef.current.innerHTML = '';
    }
    if (mountedRef.current) {
      setConnState('idle');
      setMicEnabled(true);
    }
  }, []);

  useEffect(() => {
    return () => {
      void disconnectRoom();
    };
  }, [disconnectRoom]);

  const connectToRoom = async () => {
    if (!sessionId || connState !== 'idle') return;
    const epoch = ++connEpochRef.current;
    setError(null);
    setConnState('connecting');
    let localRoom: Room | null = null;
    try {
      const token = await getToken();
      if (!mountedRef.current || epoch !== connEpochRef.current) return;
      if (!token) {
        throw new Error('Authentication required to join room.');
      }
      const res = await fetch(
        `${API_BASE}/api/takeover/${encodeURIComponent(sessionId)}/token`,
        {
          method: 'POST',
          headers: {
            Authorization: `Bearer ${token}`,
            Accept: 'application/json',
          },
        }
      );
      if (!mountedRef.current || epoch !== connEpochRef.current) return;
      if (!res.ok) {
        const text = await res.text().catch(() => '');
        throw new Error(text || `Token request failed (HTTP ${res.status})`);
      }
      const data = (await res.json()) as {
        token: string;
        livekit_url: string;
      };
      if (!mountedRef.current || epoch !== connEpochRef.current) return;

      const { Room, RoomEvent, Track } = await import('livekit-client');
      if (!mountedRef.current || epoch !== connEpochRef.current) return;

      const room = new Room({
        adaptiveStream: true,
        dynacast: true,
      });
      localRoom = room;
      roomRef.current = room;

      room.on(RoomEvent.TrackSubscribed, (track: RemoteTrack) => {
        if (!mountedRef.current || epoch !== connEpochRef.current) return;
        if (track.kind === Track.Kind.Audio && audioContainerRef.current) {
          const el = track.attach();
          el.autoplay = true;
          audioContainerRef.current.appendChild(el);
        }
      });

      room.on(RoomEvent.TrackUnsubscribed, (track: RemoteTrack) => {
        if (track.kind === Track.Kind.Audio) {
          track.detach().forEach((el) => el.remove());
        }
      });

      room.on(RoomEvent.Disconnected, () => {
        if (roomRef.current === room) {
          roomRef.current = null;
        }
        if (audioContainerRef.current) {
          audioContainerRef.current.innerHTML = '';
        }
        if (mountedRef.current && epoch === connEpochRef.current) {
          setConnState('idle');
          setMicEnabled(true);
        }
      });

      await room.connect(data.livekit_url, data.token);
      if (!mountedRef.current || epoch !== connEpochRef.current) {
        await room.disconnect().catch(() => {});
        if (roomRef.current === room) {
          roomRef.current = null;
        }
        return;
      }

      await room.localParticipant.setMicrophoneEnabled(true);
      if (!mountedRef.current || epoch !== connEpochRef.current) {
        await room.disconnect().catch(() => {});
        if (roomRef.current === room) {
          roomRef.current = null;
        }
        return;
      }

      setMicEnabled(true);
      setConnState('connected');
      setSession((prev) => (prev ? { ...prev, is_active: true } : prev));
    } catch (err) {
      if (localRoom) {
        await localRoom.disconnect().catch(() => {});
        if (roomRef.current === localRoom) {
          roomRef.current = null;
        }
      }
      if (mountedRef.current && epoch === connEpochRef.current) {
        await disconnectRoom();
        setError(err instanceof Error ? err.message : 'Unable to join LiveKit room.');
      }
    }
  };

  const toggleMic = async () => {
    const room = roomRef.current;
    if (!room) return;
    const next = !micEnabled;
    try {
      await room.localParticipant.setMicrophoneEnabled(next);
      setMicEnabled(next);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to toggle microphone.');
    }
  };

  const sendMessage = async () => {
    const trimmed = inputText.trim();
    if (!trimmed || !sessionId || sending) return;
    setSending(true);
    setError(null);
    try {
      const token = await getToken();
      if (!token) {
        throw new Error('Authentication required.');
      }
      const res = await fetch(
        `${API_BASE}/api/takeover/${encodeURIComponent(sessionId)}/message`,
        {
          method: 'POST',
          headers: {
            Authorization: `Bearer ${token}`,
            'Content-Type': 'application/json',
          },
          body: JSON.stringify({ text: trimmed }),
        }
      );
      if (!res.ok) {
        const text = await res.text().catch(() => '');
        throw new Error(text || `Send failed (HTTP ${res.status})`);
      }
      const sent = (await res.json()) as {
        id: string | null;
        channel: string;
        sender_type: string;
        message_text: string;
        created_at: string | null;
      };
      setMessages((prev) => [
        ...prev,
        {
          id: sent.id ?? `local-${Date.now()}`,
          sender_type: sent.sender_type || 'human_takeover',
          message_text: sent.message_text || trimmed,
          channel: sent.channel || session?.channel || 'web',
          created_at: sent.created_at,
        },
      ]);
      setSession((prev) => (prev ? { ...prev, is_active: true } : prev));
      setInputText('');
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to send reply.');
    } finally {
      setSending(false);
    }
  };

  const releaseToAutopilot = async () => {
    if (!sessionId || releasing) return;
    connEpochRef.current += 1;
    setReleasing(true);
    setError(null);
    try {
      const token = await getToken();
      if (!token) {
        throw new Error('Authentication required.');
      }
      const res = await fetch(
        `${API_BASE}/api/takeover/${encodeURIComponent(sessionId)}/release`,
        {
          method: 'POST',
          headers: {
            Authorization: `Bearer ${token}`,
            Accept: 'application/json',
          },
        }
      );
      if (!res.ok) {
        const text = await res.text().catch(() => '');
        throw new Error(text || `Release failed (HTTP ${res.status})`);
      }
      await disconnectRoom();
      setSession((prev) => (prev ? { ...prev, is_active: false } : prev));
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to release takeover.');
    } finally {
      setReleasing(false);
    }
  };

  if (loading) {
    return (
      <div className="min-h-screen bg-void text-ink-primary flex items-center justify-center">
        <Loader2 className="w-6 h-6 animate-spin text-signal" />
      </div>
    );
  }

  return (
    <div className="min-h-screen bg-void text-ink-primary flex flex-col">
      <div ref={audioContainerRef} className="hidden" aria-hidden="true" />

      <header className="border-b border-hairline bg-chassis px-6 py-4">
        <div className="max-w-5xl mx-auto flex flex-wrap items-center justify-between gap-4">
          <div className="flex items-center gap-4">
            <Link
              href="/dashboard"
              className="caliper-btn-ghost py-2 px-3 text-xs"
            >
              <ArrowLeft className="w-3.5 h-3.5" />
              Dashboard
            </Link>
            <div>
              <div className="flex items-center gap-2.5">
                <h1 className="text-sm font-semibold text-ink-primary">
                  Live Takeover
                </h1>
                <span
                  className={
                    session?.is_active
                      ? 'px-2 py-0.5 rounded-badge border border-state-warn bg-well font-mono text-[10px] uppercase tracking-wider text-state-warn'
                      : 'px-2 py-0.5 rounded-badge border border-state-live bg-well font-mono text-[10px] uppercase tracking-wider text-state-live'
                  }
                >
                  {session?.is_active ? 'Human Active' : 'AI Autopilot'}
                </span>
              </div>
              <p className="text-[11px] font-mono text-ink-muted mt-0.5">
                {session
                  ? `${session.display_name} (@${session.persona_handle}) · ${session.channel.toUpperCase()} · ${session.session_id}`
                  : sessionId}
              </p>
            </div>
          </div>

          <div className="flex items-center gap-2.5">
            {connState === 'connected' ? (
              <>
                <button
                  type="button"
                  onClick={toggleMic}
                  className="caliper-btn-ghost text-xs py-2 px-3"
                >
                  {micEnabled ? (
                    <>
                      <Mic className="w-3.5 h-3.5 text-state-live" />
                      Mic On
                    </>
                  ) : (
                    <>
                      <MicOff className="w-3.5 h-3.5 text-state-error" />
                      Muted
                    </>
                  )}
                </button>
                <button
                  type="button"
                  onClick={disconnectRoom}
                  className="caliper-btn-ghost text-xs py-2 px-3"
                >
                  <PhoneOff className="w-3.5 h-3.5 text-state-error" />
                  Leave Audio
                </button>
              </>
            ) : (
              <button
                type="button"
                onClick={connectToRoom}
                disabled={connState === 'connecting' || !session}
                className="caliper-btn-signal text-xs py-2 px-3.5"
              >
                {connState === 'connecting' ? (
                  <Loader2 className="w-3.5 h-3.5 animate-spin" />
                ) : (
                  <Radio className="w-3.5 h-3.5" />
                )}
                Join Live Audio
              </button>
            )}

            <button
              type="button"
              onClick={releaseToAutopilot}
              disabled={releasing || !session?.is_active}
              className="caliper-btn-ghost text-xs py-2 px-3"
            >
              {releasing ? (
                <Loader2 className="w-3.5 h-3.5 animate-spin" />
              ) : (
                <RotateCcw className="w-3.5 h-3.5" />
              )}
              Release to AI
            </button>
          </div>
        </div>
      </header>

      <main className="max-w-3xl mx-auto w-full p-6 flex-1 flex flex-col gap-5">
        {error && (
          <div className="p-3.5 rounded-control border border-state-error bg-chassis text-xs text-state-error font-mono">
            {error}
          </div>
        )}

        <section className="caliper-panel p-5 flex-1 flex flex-col gap-4">
          <div className="flex items-center justify-between border-b border-hairline pb-3">
            <span className="caliper-label">Conversation Log</span>
            <span className="font-mono text-[11px] text-ink-muted">
              {messages.length} message{messages.length === 1 ? '' : 's'}
            </span>
          </div>

          <div className="flex-1 space-y-3 overflow-y-auto max-h-[55vh] pr-1">
            {messages.length === 0 ? (
              <p className="text-xs text-ink-muted font-mono py-8 text-center">
                No messages logged for this session yet.
              </p>
            ) : (
              messages.map((m) => {
                const isHuman = m.sender_type === 'human_takeover';
                const isVisitor = m.sender_type === 'user';
                const label = isHuman
                  ? 'You (Human Takeover)'
                  : isVisitor
                    ? 'Visitor'
                    : session?.display_name || 'AI Twin';

                return (
                  <div
                    key={m.id}
                    className={
                      isHuman
                        ? 'ml-auto max-w-[82%] rounded-control border border-signal bg-raised p-3'
                        : isVisitor
                          ? 'mr-auto max-w-[82%] rounded-control border border-hairline bg-well p-3'
                          : 'mr-auto max-w-[82%] rounded-control border border-strong bg-chassis p-3'
                    }
                  >
                    <div className="flex items-center justify-between gap-3 mb-1">
                      <span
                        className={
                          isHuman
                            ? 'font-mono text-[10px] uppercase tracking-wider text-signal'
                            : 'font-mono text-[10px] uppercase tracking-wider text-ink-muted'
                        }
                      >
                        {label}
                      </span>
                      {m.created_at && (
                        <span className="font-mono text-[10px] text-ink-muted">
                          {new Date(m.created_at).toLocaleTimeString([], {
                            hour: '2-digit',
                            minute: '2-digit',
                          })}
                        </span>
                      )}
                    </div>
                    <p className="text-sm text-ink-primary whitespace-pre-wrap leading-relaxed">
                      {m.message_text}
                    </p>
                  </div>
                );
              })
            )}
            <div ref={scrollEndRef} />
          </div>

          <div className="pt-3 border-t border-hairline space-y-2.5">
            <p className="text-[11px] font-mono text-ink-muted">
              Replies log as <span className="text-ink-secondary">human_takeover</span> and push to{' '}
              {session?.channel?.toUpperCase() || 'the active channel'}. Joining live audio publishes
              your mic directly to the visitor&apos;s room, driving your twin&apos;s face via VoiceBus.
            </p>
            <div className="flex items-center gap-2.5">
              <input
                type="text"
                value={inputText}
                onChange={(e) => setInputText(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === 'Enter' && !e.shiftKey) {
                    e.preventDefault();
                    void sendMessage();
                  }
                }}
                placeholder="Type your live reply..."
                disabled={!session || sending}
                className="flex-1 bg-well border border-hairline focus:border-signal rounded-control px-3.5 py-2.5 text-sm text-ink-primary placeholder:text-ink-muted outline-none transition-colors"
              />
              <button
                type="button"
                onClick={sendMessage}
                disabled={!session || sending || !inputText.trim()}
                className="caliper-btn-signal shrink-0"
              >
                {sending ? (
                  <Loader2 className="w-4 h-4 animate-spin" />
                ) : (
                  <Send className="w-4 h-4" />
                )}
                Send
              </button>
            </div>
          </div>
        </section>
      </main>
    </div>
  );
}
