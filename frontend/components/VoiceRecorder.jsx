'use client';
import React, { useState, useRef, useEffect } from 'react';
import Link from 'next/link';
import { useAuth } from '@/lib/auth-client';
import { Mic, Square, Upload, CheckCircle, AlertCircle, ArrowUpRight } from 'lucide-react';
import { encodeMonoWav16, resampleMonoHighQuality, analyzeTake } from '@/lib/twin/wav-encoder';

const TARGET_SAMPLE_RATE = 22050;

/**
 * @deprecated Legacy quick-recorder kept only for `/dashboard` compatibility until Task 24 migrates it.
 * Use Voice Studio (`/dashboard/voice`) for guided teleprompter recording, R2 presigned uploads, and training.
 */
export default function VoiceRecorder({ handle = 'harshal', onUploadSuccess }) {
  const { getToken } = useAuth();
  const [isRecording, setIsRecording] = useState(false);
  const [duration, setDuration] = useState(0);
  const [audioBlob, setAudioBlob] = useState(null);
  const [audioUrl, setAudioUrl] = useState(null);
  const [analysis, setAnalysis] = useState(null);
  const [isUploading, setIsUploading] = useState(false);
  const [uploadStatus, setUploadStatus] = useState(null);

  const audioCtxRef = useRef(null);
  const workletNodeRef = useRef(null);
  const processorRef = useRef(null);
  const sourceRef = useRef(null);
  const streamRef = useRef(null);
  const chunksRef = useRef([]);
  const sampleRateRef = useRef(TARGET_SAMPLE_RATE);
  const timerRef = useRef(null);
  const prevUrlRef = useRef(null);

  useEffect(() => {
    return () => {
      if (timerRef.current) clearInterval(timerRef.current);
      if (prevUrlRef.current) URL.revokeObjectURL(prevUrlRef.current);
      if (streamRef.current) streamRef.current.getTracks().forEach((t) => t.stop());
      if (processorRef.current) processorRef.current.disconnect();
      if (sourceRef.current) sourceRef.current.disconnect();
      if (audioCtxRef.current && audioCtxRef.current.state !== 'closed') {
        audioCtxRef.current.close().catch(() => {});
      }
    };
  }, []);

  const cleanupGraph = () => {
    if (workletNodeRef.current) {
      try {
        workletNodeRef.current.port.postMessage({ type: 'stop' });
        workletNodeRef.current.port.onmessage = null;
      } catch {
        // Port already closed.
      }
      workletNodeRef.current.disconnect();
      workletNodeRef.current = null;
    }
    if (processorRef.current) {
      processorRef.current.onaudioprocess = null;
      processorRef.current.disconnect();
      processorRef.current = null;
    }
    if (sourceRef.current) {
      sourceRef.current.disconnect();
      sourceRef.current = null;
    }
    if (streamRef.current) {
      streamRef.current.getTracks().forEach((t) => t.stop());
      streamRef.current = null;
    }
    if (audioCtxRef.current && audioCtxRef.current.state !== 'closed') {
      audioCtxRef.current.close().catch(() => {});
      audioCtxRef.current = null;
    }
  };

  const startRecording = async () => {
    setUploadStatus(null);
    try {
      const stream = await navigator.mediaDevices.getUserMedia({
        audio: {
          channelCount: 1,
          echoCancellation: false,
          noiseSuppression: false,
          autoGainControl: false,
        },
      });
      const AudioCtx = window.AudioContext || window.webkitAudioContext;
      const ctx = new AudioCtx();
      const source = ctx.createMediaStreamSource(stream);
      chunksRef.current = [];
      sampleRateRef.current = ctx.sampleRate || 48000;
      streamRef.current = stream;
      audioCtxRef.current = ctx;
      sourceRef.current = source;

      let usedWorklet = false;
      if (ctx.audioWorklet && typeof AudioWorkletNode === 'function') {
        try {
          await ctx.audioWorklet.addModule('/worklets/pcm-capture-worklet.js');
          const workletNode = new AudioWorkletNode(ctx, 'pcm-capture-processor');
          workletNode.port.onmessage = (ev) => {
            if (ev.data instanceof ArrayBuffer) {
              chunksRef.current.push(new Float32Array(ev.data));
            }
          };
          workletNodeRef.current = workletNode;
          source.connect(workletNode);
          usedWorklet = true;
        } catch {
          // Fallback to ScriptProcessorNode below.
        }
      }

      if (!usedWorklet) {
        const processor = ctx.createScriptProcessor(4096, 1, 1);
        processorRef.current = processor;
        processor.onaudioprocess = (event) => {
          const input = event.inputBuffer.getChannelData(0);
          chunksRef.current.push(new Float32Array(input));
        };
        source.connect(processor);
        processor.connect(ctx.destination);
      }

      setIsRecording(true);
      setDuration(0);
      setAnalysis(null);
      setAudioBlob(null);
      if (prevUrlRef.current) {
        URL.revokeObjectURL(prevUrlRef.current);
        prevUrlRef.current = null;
      }
      setAudioUrl(null);

      timerRef.current = setInterval(() => {
        setDuration((prev) => prev + 1);
      }, 1000);
    } catch (err) {
      console.error('Microphone permission error:', err);
      setUploadStatus({
        success: false,
        message: 'Allow microphone permissions to record a 16-bit PCM WAV sample.',
      });
    }
  };

  const stopRecording = () => {
    if (!isRecording) return;
    setIsRecording(false);
    if (timerRef.current) {
      clearInterval(timerRef.current);
      timerRef.current = null;
    }

    const totalLen = chunksRef.current.reduce((acc, c) => acc + c.length, 0);
    const merged = new Float32Array(totalLen);
    let offset = 0;
    for (const chunk of chunksRef.current) {
      merged.set(chunk, offset);
      offset += chunk.length;
    }
    const inputRate = sampleRateRef.current;
    cleanupGraph();

    void (async () => {
      const mono = await resampleMonoHighQuality(merged, inputRate, TARGET_SAMPLE_RATE);
      const stats = analyzeTake(mono, TARGET_SAMPLE_RATE);
      const wavBlob = encodeMonoWav16(mono, TARGET_SAMPLE_RATE);

      if (prevUrlRef.current) {
        URL.revokeObjectURL(prevUrlRef.current);
      }
      const url = URL.createObjectURL(wavBlob);
      prevUrlRef.current = url;

      setAnalysis(stats);
      setAudioBlob(wavBlob);
      setAudioUrl(url);
    })();
  };

  const uploadVoiceSample = async () => {
    if (!audioBlob) return;
    setIsUploading(true);
    setUploadStatus(null);

    const formData = new FormData();
    formData.append('handle', handle);
    formData.append('audio_file', audioBlob, 'calibration_sample.wav');

    try {
      const token = await getToken();
      if (!token) {
        setUploadStatus({
          success: false,
          message: 'Sign in required to upload voice samples.',
        });
        return;
      }
      const apiBase = process.env.NEXT_PUBLIC_API_URL || 'https://api.harshalsp.com';
      const res = await fetch(`${apiBase}/api/voice/upload`, {
        method: 'POST',
        headers: { Authorization: `Bearer ${token}` },
        body: formData,
      });

      const data = await res.json();
      if (res.ok) {
        setUploadStatus({ success: true, message: data.message });
        if (onUploadSuccess) onUploadSuccess(data.file_url);
      } else {
        setUploadStatus({ success: false, message: data.detail || 'Upload failed' });
      }
    } catch {
      setUploadStatus({ success: false, message: 'Server connection error.' });
    } finally {
      setIsUploading(false);
    }
  };

  return (
    <div className="caliper-panel p-5 space-y-4">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="space-y-1">
          <div className="flex items-center gap-2">
            <Mic className="w-4 h-4 text-signal" />
            <h4 className="text-sm font-semibold text-ink-primary">
              Quick Voice Sample (Legacy PCM16 WAV)
            </h4>
          </div>
          <p className="text-xs text-ink-secondary">
            Encodes true mono 16-bit PCM WAV at 22,050 Hz. For guided training and consent verification, use{' '}
            <Link href="/dashboard/voice" className="text-signal hover:underline inline-flex items-center gap-0.5">
              Voice Studio <ArrowUpRight className="w-3 h-3" />
            </Link>
            .
          </p>
        </div>
        <div className="font-mono text-xs tabular-nums text-ink-secondary">
          {Math.floor(duration / 60)}:{String(duration % 60).padStart(2, '0')}
        </div>
      </div>

      <div className="p-3.5 rounded-control bg-well border border-hairline text-xs text-ink-secondary leading-relaxed">
        &ldquo;Hi, I&apos;m recording my voice to calibrate my digital twin. I enjoy building high-performance systems, collaborating with global teams, and exploring innovative technology.&rdquo;
      </div>

      <div className="flex flex-wrap items-center gap-3">
        {!isRecording ? (
          <button type="button" onClick={startRecording} className="caliper-btn-signal">
            <Mic className="w-4 h-4" /> Start Recording
          </button>
        ) : (
          <button
            type="button"
            onClick={stopRecording}
            className="inline-flex items-center justify-center gap-2 rounded-control border border-state-error bg-state-error px-4 py-2.5 text-xs font-semibold text-void"
          >
            <Square className="w-3.5 h-3.5" /> Stop ({duration}s)
          </button>
        )}

        {audioUrl && !isRecording && (
          <>
            <audio src={audioUrl} controls className="h-9 max-w-[240px]" />
            <button
              type="button"
              onClick={uploadVoiceSample}
              disabled={isUploading || Boolean(analysis?.clipped)}
              className="caliper-btn-ghost"
            >
              <Upload className="w-4 h-4" /> {isUploading ? 'Uploading...' : 'Save WAV Sample'}
            </button>
          </>
        )}
      </div>

      {analysis && (
        <div className="flex flex-wrap items-center gap-4 font-mono text-[11px] uppercase tracking-[0.06em] text-ink-muted">
          <span>DUR {analysis.durationS.toFixed(1)}s</span>
          <span>RMS {analysis.rmsDb.toFixed(1)} dB</span>
          <span className={analysis.clipped ? 'text-state-error' : 'text-state-live'}>
            PEAK {analysis.peakDb.toFixed(1)} dB
          </span>
          <span className={analysis.noisyRoom ? 'text-state-warn' : 'text-ink-muted'}>
            FLOOR {analysis.noiseFloorDb.toFixed(1)} dB
          </span>
        </div>
      )}

      {uploadStatus && (
        <div
          className={`p-3 rounded-control border text-xs flex items-center gap-2 ${
            uploadStatus.success
              ? 'border-state-live bg-[color-mix(in_srgb,var(--state-live)_10%,transparent)] text-state-live'
              : 'border-state-error bg-[color-mix(in_srgb,var(--state-error)_10%,transparent)] text-state-error'
          }`}
        >
          {uploadStatus.success ? (
            <CheckCircle className="w-4 h-4 shrink-0" />
          ) : (
            <AlertCircle className="w-4 h-4 shrink-0" />
          )}
          <span>{uploadStatus.message}</span>
        </div>
      )}
    </div>
  );
}
