'use client';

import React from 'react';
import { Circle, Square } from 'lucide-react';
import { cn } from '@/lib/utils';

export interface ClipRecorderProps {
  getCanvas: () => HTMLCanvasElement | null;
  getAudioStream?: () => MediaStream | null;
  maxDurationMs?: number;
  className?: string;
}

export function ClipRecorder({
  getCanvas,
  getAudioStream,
  maxDurationMs = 20_000,
  className,
}: ClipRecorderProps) {
  const [recording, setRecording] = React.useState(false);
  const [elapsedS, setElapsedS] = React.useState(0);
  const [clipUrl, setClipUrl] = React.useState<string | null>(null);
  const recorderRef = React.useRef<MediaRecorder | null>(null);
  const stopTimerRef = React.useRef<number | null>(null);
  const tickTimerRef = React.useRef<number | null>(null);
  const startMsRef = React.useRef<number>(0);

  React.useEffect(() => {
    return () => {
      if (stopTimerRef.current !== null) {
        window.clearTimeout(stopTimerRef.current);
      }
      if (tickTimerRef.current !== null) {
        window.clearInterval(tickTimerRef.current);
      }
      if (clipUrl) {
        URL.revokeObjectURL(clipUrl);
      }
    };
  }, [clipUrl]);

  const stop = React.useCallback(() => {
    if (stopTimerRef.current !== null) {
      window.clearTimeout(stopTimerRef.current);
      stopTimerRef.current = null;
    }
    if (tickTimerRef.current !== null) {
      window.clearInterval(tickTimerRef.current);
      tickTimerRef.current = null;
    }
    if (recorderRef.current && recorderRef.current.state !== 'inactive') {
      recorderRef.current.stop();
    }
    setRecording(false);
  }, []);

  const start = React.useCallback(() => {
    const canvas = getCanvas();
    if (!canvas || typeof canvas.captureStream !== 'function' || typeof MediaRecorder === 'undefined') {
      return;
    }
    const videoStream = canvas.captureStream(30);
    const tracks = [...videoStream.getVideoTracks()];
    const audioStream = getAudioStream?.();
    if (audioStream) {
      tracks.push(...audioStream.getAudioTracks());
    }
    const combined = new MediaStream(tracks);
    const chunks: Blob[] = [];
    const preferredMime =
      typeof MediaRecorder.isTypeSupported === 'function'
        ? MediaRecorder.isTypeSupported('video/webm;codecs=vp9,opus')
          ? 'video/webm;codecs=vp9,opus'
          : MediaRecorder.isTypeSupported('video/webm')
            ? 'video/webm'
            : undefined
        : undefined;
    const recorder = preferredMime
      ? new MediaRecorder(combined, { mimeType: preferredMime })
      : new MediaRecorder(combined);
    recorder.ondataavailable = (ev) => {
      if (ev.data.size > 0) {
        chunks.push(ev.data);
      }
    };
    recorder.onstop = () => {
      const blob = new Blob(chunks, { type: 'video/webm' });
      const url = URL.createObjectURL(blob);
      setClipUrl((prev) => {
        if (prev) URL.revokeObjectURL(prev);
        return url;
      });
    };
    recorderRef.current = recorder;
    recorder.start(250);
    startMsRef.current = Date.now();
    setElapsedS(0);
    setRecording(true);
    tickTimerRef.current = window.setInterval(() => {
      setElapsedS(Math.floor((Date.now() - startMsRef.current) / 1000));
    }, 250);
    stopTimerRef.current = window.setTimeout(stop, maxDurationMs);
  }, [getAudioStream, getCanvas, maxDurationMs, stop]);

  const maxSec = Math.round(maxDurationMs / 1000);
  const fmt = (s: number) => `0:${String(Math.min(maxSec, s)).padStart(2, '0')}`;

  return (
    <div className={cn('inline-flex items-center gap-2', className)}>
      <button
        type="button"
        onClick={recording ? stop : start}
        aria-pressed={recording}
        title="Record a short video clip with live twin audio"
        className={cn(
          'inline-flex items-center gap-1.5 rounded-full border px-2.5 py-1 font-mono text-[10px] uppercase tracking-[0.08em] backdrop-blur-md transition-colors duration-150 ease-detent',
          recording
            ? 'border-signal bg-signal text-signal-ink'
            : 'border-hairline bg-[color-mix(in_srgb,var(--bg-void)_78%,transparent)] text-ink-secondary hover:border-strong hover:text-ink-primary'
        )}
      >
        {recording ? (
          <Square className="h-2.5 w-2.5 fill-current" aria-hidden="true" />
        ) : (
          <Circle className="h-2.5 w-2.5 text-signal" strokeWidth={2.2} aria-hidden="true" />
        )}
        <span className="tabular-nums">
          {recording ? `Stop ${fmt(elapsedS)}` : 'Record Clip'}
        </span>
      </button>
      {clipUrl && (
        <a
          href={clipUrl}
          download="parame-ai-twin-clip.webm"
          className="rounded-full border border-strong bg-chassis px-2.5 py-1 font-mono text-[10px] uppercase tracking-[0.06em] text-state-live hover:border-state-live"
        >
          Save Clip · AI Twin
        </a>
      )}
    </div>
  );
}
