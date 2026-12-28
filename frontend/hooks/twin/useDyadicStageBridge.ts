'use client';

import * as React from 'react';
import { VoiceBus, type LipSyncFrame, type PlaybackState } from '@/lib/twin/voice-bus';
import { ARKIT_COUNT, VISEME_COUNT, loadTwinCore, type TwinAnimator } from '@/lib/twin/wasm-loader';
import { DYADIC_DEFAULT_MODELS, DYADIC_MODE, isDyadicBrainEnabled } from '@/lib/dyadic-brain/config';
import { ActiveListeningEngine } from '@/lib/dyadic-brain/active-listening';
import { DyadicBrainController, type DyadicTelemetry } from '@/lib/dyadic-brain/controller';
import type { FaceFrame } from '@/lib/twin/renderer';
import type { AnimatorHandle, ModeName } from '@/components/twin/TwinStage';
import type { ActivePanel } from '@/components/twin/Dock';

const GAZE_COMPOSER_X = 0.55;
const GAZE_COMPOSER_Y = -0.5;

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

export interface UseDyadicStageBridgeOptions {
  activePanel: ActivePanel;
  callState: 'idle' | 'connecting' | 'connected';
  isStreaming: boolean;
  isTyping: boolean;
  isSinging: boolean;
  mood: string;
}

export function useDyadicStageBridge({
  activePanel,
  callState,
  isStreaming,
  isTyping,
  isSinging,
  mood,
}: UseDyadicStageBridgeOptions) {
  const [mode, setMode] = React.useState<ModeName>('idle');
  const [energy, setEnergy] = React.useState<number>(0);
  const [playbackState, setPlaybackState] = React.useState<PlaybackState>('idle');

  const dyadicEnabled = isDyadicBrainEnabled();
  const dyadicControllerRef = React.useRef<DyadicBrainController | null>(null);
  const dyadicFrameRef = React.useRef<FaceFrame | null>(null);
  const activeListeningRef = React.useRef<ActiveListeningEngine | null>(null);
  if (!activeListeningRef.current) {
    activeListeningRef.current = new ActiveListeningEngine();
  }
  const [dyadicTelemetry, setDyadicTelemetry] = React.useState<DyadicTelemetry | null>(null);
  const [dyadicMicTrack, setDyadicMicTrack] = React.useState<MediaStreamTrack | null>(null);
  const [dyadicRemoteTrack, setDyadicRemoteTrack] = React.useState<MediaStreamTrack | null>(null);

  const wasmAnimatorRef = React.useRef<TwinAnimator | null>(null);
  const animatorProxyRef = React.useRef<AnimatorHandle | null>(null);
  if (!animatorProxyRef.current) {
    const noop = createNoopAnimator();
    animatorProxyRef.current = {
      tick: (nowMs, out60) => {
        const dyadicFrame = dyadicFrameRef.current;
        if (dyadicControllerRef.current?.isActive() && dyadicFrame && out60.length >= 60) {
          out60.set(dyadicFrame.blendshapes, 0);
          out60.set(dyadicFrame.head, 52);
          out60.set(dyadicFrame.eyeL, 56);
          out60.set(dyadicFrame.eyeR, 58);
          return;
        }
        (wasmAnimatorRef.current ?? noop).tick(nowMs, out60);
      },
      set_mode: (m) => (wasmAnimatorRef.current ?? noop).set_mode(m),
      set_gaze_target: (x, y) => (wasmAnimatorRef.current ?? noop).set_gaze_target(x, y),
      set_reduced_motion: (enabled) => {
        dyadicControllerRef.current?.setReducedMotion(enabled);
        (wasmAnimatorRef.current ?? noop).set_reduced_motion(enabled);
      },
      set_mood: (nextMood, intensity) => {
        dyadicControllerRef.current?.setEmotion(nextMood);
        const target = wasmAnimatorRef.current ?? noop;
        target.set_mood?.(nextMood, intensity);
      },
      set_glance_override_deg: (deg) => {
        const target = wasmAnimatorRef.current ?? noop;
        target.set_glance_override_deg?.(deg);
      },
      push_visitor_audio_features: (rms, pitchSlope) => {
        const target = wasmAnimatorRef.current ?? noop;
        target.push_visitor_audio_features?.(rms, pitchSlope);
      },
    };
  }

  const voiceBusRef = React.useRef<VoiceBus | null>(null);
  if (!voiceBusRef.current && typeof window !== 'undefined') {
    voiceBusRef.current = new VoiceBus();
  }

  // Lazily initialize twin-core WASM Animator
  React.useEffect(() => {
    let active = true;
    void loadTwinCore()
      .then((twinCore) => {
        if (!active) {
          return;
        }
        wasmAnimatorRef.current = new twinCore.Animator(42);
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

  // Lazily initialize optional Unified Dyadic Brain when NEXT_PUBLIC_DYADIC_BRAIN=true
  React.useEffect(() => {
    if (!dyadicEnabled) {
      return;
    }
    let lastHudUpdate = 0;
    const ctrl = new DyadicBrainController({
      enabled: true,
      onFrame: (frame) => {
        dyadicFrameRef.current = frame;
        const anim = wasmAnimatorRef.current;
        if (anim?.push_dyadic_frame) {
          anim.push_dyadic_frame(
            performance.now(),
            frame.blendshapes,
            [frame.head[0] ?? 0, frame.head[1] ?? 0, frame.head[2] ?? 0],
            [frame.eyeL[0] ?? 0, frame.eyeL[1] ?? 0],
            [frame.blendshapes[8] ?? 0, frame.blendshapes[9] ?? 0],
            1.0
          );
        }
      },
      onTelemetry: (tel) => {
        const now = typeof performance !== 'undefined' ? performance.now() : Date.now();
        if (now - lastHudUpdate >= 100 || !tel.active) {
          lastHudUpdate = now;
          setDyadicTelemetry(tel);
        }
      },
    });
    dyadicControllerRef.current = ctrl;
    void ctrl.init();
    return () => {
      ctrl.dispose();
      if (dyadicControllerRef.current === ctrl) {
        dyadicControllerRef.current = null;
      }
      dyadicFrameRef.current = null;
    };
  }, [dyadicEnabled]);

  // Route Dyadic Brain mode (m=0 speaking <-> m=1 listening) and emotion cleanly
  React.useEffect(() => {
    const ctrl = dyadicControllerRef.current;
    if (!dyadicEnabled || !ctrl) {
      return;
    }
    ctrl.setMode(mode === 'listening' ? DYADIC_MODE.LISTENING : DYADIC_MODE.SPEAKING);
    ctrl.setEmotion(mood);
  }, [dyadicEnabled, mode, mood]);

  // Route active audio track (m=0 speaking remote/TTS stream vs m=1 local mic) into AudioWorklet log-Mel
  React.useEffect(() => {
    if (!dyadicEnabled) {
      return;
    }
    const isListening = mode === 'listening';
    const activeTrack = isListening
      ? dyadicMicTrack
      : dyadicRemoteTrack ?? voiceBusRef.current?.getActiveAudioStream()?.getAudioTracks()[0] ?? null;
    if (!activeTrack || typeof AudioContext === 'undefined' || typeof AudioWorkletNode === 'undefined') {
      return;
    }
    let disposed = false;
    const ctx = new AudioContext();
    let src: MediaStreamAudioSourceNode | null = null;
    let node: AudioWorkletNode | null = null;
    void (async () => {
      try {
        await ctx.audioWorklet.addModule(DYADIC_DEFAULT_MODELS.melWorkletUrl);
        if (disposed) {
          return;
        }
        src = ctx.createMediaStreamSource(new MediaStream([activeTrack]));
        node = new AudioWorkletNode(ctx, 'dyadic-mel-processor');
        node.port.onmessage = (ev: MessageEvent<{ type?: string; frame?: Float32Array }>) => {
          if (ev.data?.type === 'mel' && ev.data.frame) {
            dyadicControllerRef.current?.pushMelFrame(ev.data.frame, isListening);
          }
        };
        src.connect(node);
      } catch {
        // Gracefully remain on twin-core fallback if AudioWorklet fails to load.
      }
    })();
    return () => {
      disposed = true;
      try {
        node?.port.postMessage({ type: 'stop' });
        src?.disconnect();
        node?.disconnect();
      } catch {
        // Ignore teardown race.
      }
      void ctx.close().catch(() => {});
    };
  }, [dyadicEnabled, mode, dyadicMicTrack, dyadicRemoteTrack]);

  // Wire VoiceBus frames to WASM Animator + VU Ribbon energy
  const lastRemoteVoiceMsRef = React.useRef<number>(0);
  const [remoteVoiceActive, setRemoteVoiceActive] = React.useState(false);

  React.useEffect(() => {
    const bus = voiceBusRef.current;
    if (!bus) {
      return;
    }
    let lastEnergyUpdate = 0;
    let hadArkitOverride = false;
    let voiceHoldTimer: number | null = null;
    const zeroVisemes = new Float32Array(VISEME_COUNT);
    const zeroArkit = new Float32Array(ARKIT_COUNT);

    const clearVoiceHold = () => {
      if (voiceHoldTimer !== null) {
        window.clearTimeout(voiceHoldTimer);
        voiceHoldTimer = null;
      }
    };

    const unsubFrame = bus.onFrame((frame: LipSyncFrame) => {
      const now = typeof performance !== 'undefined' ? performance.now() : Date.now();
      const anim = wasmAnimatorRef.current;
      if (anim) {
        anim.push_prosody(frame.tMs, frame.energy);
        if (frame.source === 'arkit' && frame.arkit) {
          hadArkitOverride = true;
          anim.push_arkit_override(frame.tMs, frame.arkit, 1);
        } else {
          if (hadArkitOverride) {
            hadArkitOverride = false;
            anim.push_arkit_override(frame.tMs, zeroArkit, 0);
          }
          anim.push_visemes(frame.tMs, frame.visemes);
        }
      }
      if (frame.energy > 0.015) {
        lastRemoteVoiceMsRef.current = now;
        setRemoteVoiceActive(true);
        clearVoiceHold();
        voiceHoldTimer = window.setTimeout(() => {
          voiceHoldTimer = null;
          setRemoteVoiceActive(false);
        }, 700);
      }
      if (now - lastEnergyUpdate >= 60) {
        lastEnergyUpdate = now;
        setEnergy(frame.energy);
      }
    });

    const unsubState = bus.onPlaybackState((next: PlaybackState) => {
      setPlaybackState(next);
      if (next === 'idle') {
        clearVoiceHold();
        setRemoteVoiceActive(false);
        setEnergy(0);
        const anim = wasmAnimatorRef.current;
        if (anim) {
          const now = typeof performance !== 'undefined' ? performance.now() : Date.now();
          anim.push_visemes(now, zeroVisemes);
          anim.push_prosody(now, 0);
          if (hadArkitOverride) {
            hadArkitOverride = false;
            anim.push_arkit_override(now, zeroArkit, 0);
          }
        }
      }
    });

    return () => {
      clearVoiceHold();
      unsubFrame();
      unsubState();
    };
  }, []);

  // Resolve TwinStage mode deterministically from active signals.
  // During an open LiveKit call, `playbackState` stays 'speaking' while the remote audio track
  // is attached, so gate body-gesture mode on recent remote audio activity with a 700 ms hold.
  React.useEffect(() => {
    if (isSinging || playbackState === 'singing') {
      setMode('singing');
    } else if (playbackState === 'speaking' && (callState !== 'connected' || remoteVoiceActive)) {
      setMode('speaking');
    } else if (isStreaming) {
      setMode('thinking');
    } else if (isTyping || callState === 'connected') {
      setMode('listening');
    } else {
      setMode('idle');
    }
  }, [isSinging, playbackState, isStreaming, isTyping, callState, remoteVoiceActive]);

  // Direct twin gaze down-right toward chat composer while typing
  React.useEffect(() => {
    if (isTyping && activePanel === 'chat') {
      animatorProxyRef.current?.set_gaze_target(GAZE_COMPOSER_X, GAZE_COMPOSER_Y);
    } else if (!isTyping) {
      animatorProxyRef.current?.set_gaze_target(0, 0);
    }
  }, [isTyping, activePanel]);

  return {
    mode,
    setMode,
    energy,
    playbackState,
    dyadicEnabled,
    dyadicTelemetry,
    setDyadicMicTrack,
    setDyadicRemoteTrack,
    animatorProxyRef,
    voiceBusRef,
  };
}
