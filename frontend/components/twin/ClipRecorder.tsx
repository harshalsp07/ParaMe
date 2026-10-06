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
  const [clipUrl, setClipUrl] = React.useState<string | null>(null);
  const recorderRef = React.useRef<MediaRecorder | null>(null);
  const stopTimerRef = React.useRef<number | null>(null);

  React.useEffect(() => {
    return () => {
      if (stopTimerRef.current !== null) {
        window.clearTimeout(stopTimerRef.current);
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
    setRecording(true);
    stopTimerRef.current = window.setTimeout(stop, maxDurationMs);
  }, [getAudioStream, getCanvas, maxDurationMs, stop]);

  return (
    <div className={cn('inline-flex items-center gap-2', className)}>
      <button
        type="button"
        onClick={recording ? stop : start}
        className={cn(
          'inline-flex items-center gap-1.5 rounded-full border px-3 py-1.5 font-mono text-[10px] uppercase tracking-[0.08em] transition-colors duration-150 ease-detent',
          recording
            ? 'border-signal bg-signal text-signal-ink'
            : 'border-strong bg-chassis text-ink-primary hover:border-signal'
        )}
      >
        {recording ? (
          <Square className="h-3 w-3" aria-hidden="true" />
        ) : (
          <Circle className="h-3 w-3 fill-current" aria-hidden="true" />
        )}
        <span>{recording ? 'Stop Clip' : 'Record Clip'}</span>
      </button>
      {clipUrl && (
        <a
          href={clipUrl}
          download="parame-ai-twin-clip.webm"
          className="rounded-full border border-hairline bg-well px-2.5 py-1 font-mono text-[10px] uppercase tracking-[0.06em] text-ink-secondary hover:text-ink-primary"
        >
          Save Clip · AI Twin
        </a>
      )}
    </div>
  );
}
