'use client';

import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import Link from 'next/link';
import { useAuth, useUser } from '@/lib/auth-client';
import { Sidebar } from '@/components/dashboard/Sidebar';
import {
  AlertTriangle,
  CheckCircle2,
  ChevronLeft,
  ChevronRight,
  Cpu,
  Headphones,
  Loader2,
  Mic,
  Pause,
  Play,
  RotateCcw,
  ShieldCheck,
  Square,
  Upload,
  Volume2,
} from 'lucide-react';
import { ReticleFrame } from '@/components/ui/reticle-frame';
import { VuRibbon } from '@/components/twin/VuRibbon';
import type { ModeName } from '@/components/twin/TwinStage';
import {
  api,
  selectVoiceAbModels,
  uploadBlobWithProgress,
  type JobStreamEvent,
  type TakeKind,
  type VoiceInterviewPromptItem,
  type VoiceModelRecord,
  type VoicePromptItem,
  type VoiceScriptResponse,
} from '@/lib/api';

type StudioTab = 'consent' | 'interview' | 'speech' | 'singing';
import {
  analyzeTake,
  encodeMonoWav16,
  MIN_DURATION_S,
  NOISY_ROOM_FLOOR_DB,
  resampleMonoHighQuality,
  type TakeAnalysis,
} from '@/lib/twin/wav-encoder';
import { cn } from '@/lib/utils';

const TARGET_SAMPLE_RATE = 22050;
const CONSENT_PROMPT_ID = 'consent_001';
const TRAINING_STAGES = [
  'queued',
  'downloading',
  'verifying_consent',
  'segmenting',
  'training_t1',
  'training_t2',
  'training_rvc',
  'uploading',
  'completed',
];

interface SavedTakeRecord {
  promptId: string;
  kind: TakeKind;
  r2Key: string;
  durationS: number;
  rmsDb: number;
  peakDb: number;
  noiseFloorDb: number;
  uploadedAt: string;
}

interface PendingTake {
  promptId: string;
  kind: TakeKind;
  blob: Blob;
  url: string;
  analysis: TakeAnalysis;
}

function formatSeconds(sec: number): string {
  const s = Math.max(0, Math.floor(sec));
  const m = Math.floor(s / 60);
  const rem = s % 60;
  return `${m}:${String(rem).padStart(2, '0')}`;
}

function storageKeyForHandle(handle: string): string {
  return `parame.voice.takes.${handle.toLowerCase()}`;
}

function loadSavedTakes(handle: string): Record<string, SavedTakeRecord> {
  if (typeof window === 'undefined') return {};
  try {
    const raw = window.localStorage.getItem(storageKeyForHandle(handle));
    if (!raw) return {};
    const parsed = JSON.parse(raw) as unknown;
    return parsed && typeof parsed === 'object' ? (parsed as Record<string, SavedTakeRecord>) : {};
  } catch {
    return {};
  }
}

function persistSavedTakes(handle: string, takes: Record<string, SavedTakeRecord>): void {
  if (typeof window === 'undefined') return;
  try {
    window.localStorage.setItem(storageKeyForHandle(handle), JSON.stringify(takes));
  } catch {
    // Ignore storage quota errors
  }
}

const VOICE_JOB_TTL_MS = 6 * 60 * 60 * 1000;

function voiceJobStorageKey(handle: string): string {
  return `parame:active-job:voice:${handle.toLowerCase()}`;
}

function readStoredVoiceJob(handle: string): string | null {
  if (typeof window === 'undefined' || !handle) return null;
  try {
    const raw = window.localStorage.getItem(voiceJobStorageKey(handle));
    if (!raw) return null;
    if (raw.startsWith('{')) {
      const parsed = JSON.parse(raw) as { jobId?: string; savedAt?: number };
      if (
        typeof parsed.jobId === 'string' &&
        typeof parsed.savedAt === 'number' &&
        Date.now() - parsed.savedAt <= VOICE_JOB_TTL_MS
      ) {
        return parsed.jobId;
      }
      window.localStorage.removeItem(voiceJobStorageKey(handle));
      return null;
    }
    return raw;
  } catch {
    return null;
  }
}

function writeStoredVoiceJob(handle: string, jobId: string | null): void {
  if (typeof window === 'undefined' || !handle) return;
  try {
    if (!jobId) window.localStorage.removeItem(voiceJobStorageKey(handle));
    else {
      window.localStorage.setItem(
        voiceJobStorageKey(handle),
        JSON.stringify({ jobId, savedAt: Date.now() })
      );
    }
  } catch {
    // Ignore storage errors.
  }
}

export default function VoiceStudioPage() {
  const { user, isLoaded } = useUser();
  const { getToken } = useAuth();

  const [handleInput, setHandleInput] = useState('');
  const [handle, setHandle] = useState('');
  const [script, setScript] = useState<VoiceScriptResponse | null>(null);
  const [scriptLoading, setScriptLoading] = useState(false);
  const [scriptError, setScriptError] = useState<string | null>(null);

  const [activeTab, setActiveTab] = useState<StudioTab>('consent');
  const activeKind: TakeKind = activeTab === 'interview' ? 'speech' : activeTab;
  const [promptIndex, setPromptIndex] = useState(0);
  const [savedTakes, setSavedTakes] = useState<Record<string, SavedTakeRecord>>({});

  // Recording state
  const [isRecording, setIsRecording] = useState(false);
  const [recordElapsedS, setRecordElapsedS] = useState(0);
  const [liveEnergy, setLiveEnergy] = useState(0);
  const [livePeakDb, setLivePeakDb] = useState(-120);
  const [liveNoiseFloorDb, setLiveNoiseFloorDb] = useState(-120);
  const [clipHold, setClipHold] = useState(false);
  const [pendingTake, setPendingTake] = useState<PendingTake | null>(null);
  const [lastRealClipUrl, setLastRealClipUrl] = useState<string | null>(null);
  const [recorderError, setRecorderError] = useState<string | null>(null);

  // Upload state
  const [uploadPct, setUploadPct] = useState<number | null>(null);
  const [uploadMessage, setUploadMessage] = useState<{ ok: boolean; text: string } | null>(null);

  // Training & SSE state
  const [trainJobId, setTrainJobId] = useState<string | null>(null);
  const [trainStage, setTrainStage] = useState<string | null>(null);
  const [trainProgress, setTrainProgress] = useState(0);
  const [trainError, setTrainError] = useState<string | null>(null);
  const [trainLoading, setTrainLoading] = useState(false);
  const [trainNote, setTrainNote] = useState<string | null>(null);
  const [creditBalance, setCreditBalance] = useState<number | null>(null);

  // Models & A/B player
  const [models, setModels] = useState<VoiceModelRecord[]>([]);
  const [activeVoiceVersion, setActiveVoiceVersion] = useState(0);
  const [modelsLoading, setModelsLoading] = useState(false);
  const [activatingId, setActivatingId] = useState<string | null>(null);
  const [playingChannel, setPlayingChannel] = useState<'real' | 't1' | 't2' | null>(null);
  const abAudioRef = useRef<HTMLAudioElement | null>(null);

  // Audio capture refs
  const audioCtxRef = useRef<AudioContext | null>(null);
  const sourceRef = useRef<MediaStreamAudioSourceNode | null>(null);
  const workletNodeRef = useRef<AudioWorkletNode | null>(null);
  const processorRef = useRef<ScriptProcessorNode | null>(null);
  const analyserRef = useRef<AnalyserNode | null>(null);
  const streamRef = useRef<MediaStream | null>(null);
  const chunksRef = useRef<Float32Array[]>([]);
  const inputSampleRateRef = useRef<number>(48000);
  const recordStartMsRef = useRef<number>(0);
  const rafRef = useRef<number | null>(null);
  const clipTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const sseAbortRef = useRef<AbortController | null>(null);
  const uploadAbortRef = useRef<AbortController | null>(null);
  const prevPendingUrlRef = useRef<string | null>(null);
  const prevRealClipUrlRef = useRef<string | null>(null);
  const noiseHistoryRef = useRef<number[]>([]);
  const mountedRef = useRef(true);
  const recordReqIdRef = useRef(0);

  const userId = user?.id ?? null;

  useEffect(() => {
    if (!isLoaded || !userId) return;
    let cancelled = false;
    const refreshCredits = async () => {
      const token = await getToken();
      if (!token || cancelled) return;
      const billRes = await api.billing.summary(token, 1);
      if (!cancelled && typeof billRes.data?.credit_balance === 'number') {
        setCreditBalance(billRes.data.credit_balance);
      }
    };
    void (async () => {
      const token = await getToken();
      if (!token || cancelled) return;
      const res = await api.getBudgetMetrics(token);
      if (cancelled) return;
      const resolvedHandle = res.data?.persona_handle?.trim().toLowerCase() || '';
      if (resolvedHandle) {
        setHandle((prev) => prev || resolvedHandle);
        setHandleInput((prev) => prev || resolvedHandle);
      }
      const billRes = await api.billing.summary(token, 1);
      if (!cancelled && typeof billRes.data?.credit_balance === 'number') {
        setCreditBalance(billRes.data.credit_balance);
      }
    })();
    const onFocus = () => void refreshCredits();
    const onVis = () => {
      if (document.visibilityState === 'visible') void refreshCredits();
    };
    const onStorage = (e: StorageEvent) => {
      if (e.key === 'parame:credits-updated') void refreshCredits();
    };
    window.addEventListener('focus', onFocus);
    document.addEventListener('visibilitychange', onVis);
    window.addEventListener('storage', onStorage);
    return () => {
      cancelled = true;
      window.removeEventListener('focus', onFocus);
      document.removeEventListener('visibilitychange', onVis);
      window.removeEventListener('storage', onStorage);
    };
  }, [isLoaded, userId, getToken]);

  useEffect(() => {
    if (!handle) return;
    setSavedTakes(loadSavedTakes(handle));
  }, [handle]);

  const loadScriptAndModels = useCallback(async () => {
    if (!userId || !handle) return;
    const token = await getToken();
    if (!token) return;

    setScriptLoading(true);
    setScriptError(null);
    const scriptRes = await api.voice.getScript(token);
    if (scriptRes.error || !scriptRes.data) {
      setScriptError(scriptRes.error || 'Could not load Voice Studio script.');
    } else {
      setScript(scriptRes.data);
    }
    setScriptLoading(false);

    setModelsLoading(true);
    const modelsRes = await api.voice.listModels(handle, token);
    if (modelsRes.data) {
      setModels(modelsRes.data.models);
      setActiveVoiceVersion(modelsRes.data.active_voice_version);
    }
    setModelsLoading(false);
  }, [userId, handle, getToken]);

  useEffect(() => {
    if (isLoaded && userId && handle) {
      void loadScriptAndModels();
    }
  }, [isLoaded, userId, handle, loadScriptAndModels]);

  const cleanupAudioGraph = useCallback(() => {
    if (rafRef.current !== null) {
      cancelAnimationFrame(rafRef.current);
      rafRef.current = null;
    }
    if (workletNodeRef.current) {
      try {
        workletNodeRef.current.port.postMessage({ type: 'stop' });
        workletNodeRef.current.port.onmessage = null;
      } catch {
        // Port may already be closed.
      }
      workletNodeRef.current.disconnect();
      workletNodeRef.current = null;
    }
    if (processorRef.current) {
      processorRef.current.onaudioprocess = null;
      processorRef.current.disconnect();
      processorRef.current = null;
    }
    if (analyserRef.current) {
      analyserRef.current.disconnect();
      analyserRef.current = null;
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
      void audioCtxRef.current.close().catch(() => undefined);
      audioCtxRef.current = null;
    }
  }, []);

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
      recordReqIdRef.current += 1;
      cleanupAudioGraph();
      if (clipTimerRef.current) clearTimeout(clipTimerRef.current);
      sseAbortRef.current?.abort();
      uploadAbortRef.current?.abort();
      if (abAudioRef.current) {
        abAudioRef.current.pause();
        abAudioRef.current = null;
      }
      if (prevPendingUrlRef.current) URL.revokeObjectURL(prevPendingUrlRef.current);
      if (prevRealClipUrlRef.current) URL.revokeObjectURL(prevRealClipUrlRef.current);
    };
  }, [cleanupAudioGraph]);

  const currentPrompts: (VoicePromptItem | VoiceInterviewPromptItem)[] = useMemo(() => {
    if (!script) return [];
    if (activeTab === 'consent') {
      const today = new Date().toISOString().slice(0, 10);
      const name = user?.fullName || user?.firstName || handle || 'Creator';
      const text = script.consent_template
        .replace('{name}', name)
        .replace('{date}', today)
        .replace('{handle}', handle || 'creator');
      return [{ id: CONSENT_PROMPT_ID, text }];
    }
    if (activeTab === 'interview') {
      return script.interview_prompts ?? [];
    }
    return activeTab === 'speech' ? script.speech_prompts : script.singing_prompts;
  }, [script, activeTab, user, handle]);

  const activePrompt = currentPrompts[promptIndex] ?? null;
  const activeInterviewPrompt: VoiceInterviewPromptItem | null =
    activeTab === 'interview' && activePrompt && 'topic' in activePrompt
      ? activePrompt
      : null;
  const activeSavedRecord = activePrompt ? savedTakes[`${activeKind}:${activePrompt.id}`] : undefined;

  // Duration summaries across accepted takes (interview takes upload as kind="speech" and count toward training)
  const totals = useMemo(() => {
    const records = Object.values(savedTakes);
    const consentCount = records.filter((r) => r.kind === 'consent').length;
    const speechRecords = records.filter((r) => r.kind === 'speech');
    const speechSeconds = speechRecords.reduce((acc, r) => acc + r.durationS, 0);
    const interviewCount = speechRecords.filter((r) => r.promptId.startsWith('interview_')).length;
    const scriptSpeechCount = speechRecords.length - interviewCount;
    const speechCount = speechRecords.length;
    const singingSeconds = records
      .filter((r) => r.kind === 'singing')
      .reduce((acc, r) => acc + r.durationS, 0);
    const singingCount = records.filter((r) => r.kind === 'singing').length;
    return {
      consentCount,
      speechSeconds,
      speechCount,
      interviewCount,
      scriptSpeechCount,
      singingSeconds,
      singingCount,
    };
  }, [savedTakes]);

  const minSpeechSeconds = script?.recommendations.min_speech_seconds ?? 300;
  const recommendedSpeechSeconds = script?.recommendations.recommended_speech_seconds ?? 1200;
  const minSingingForRvc = script?.recommendations.min_singing_seconds_for_rvc ?? 180;
  const canTrain = totals.consentCount >= 1 && totals.speechSeconds >= minSpeechSeconds;

  const stopRecording = useCallback(() => {
    if (!isRecording) return;
    setIsRecording(false);
    setLiveEnergy(0);

    const totalLen = chunksRef.current.reduce((acc, c) => acc + c.length, 0);
    const merged = new Float32Array(totalLen);
    let offset = 0;
    for (const chunk of chunksRef.current) {
      merged.set(chunk, offset);
      offset += chunk.length;
    }
    const sourceRate = inputSampleRateRef.current;
    const capturePromptId = activePrompt?.id ?? null;
    const captureKind = activeKind;
    cleanupAudioGraph();

    if (!capturePromptId || merged.length === 0) {
      return;
    }

    void (async () => {
      const mono22k = await resampleMonoHighQuality(merged, sourceRate, TARGET_SAMPLE_RATE);
      if (!mountedRef.current) return;
      const analysis = analyzeTake(mono22k, TARGET_SAMPLE_RATE);
      const wavBlob = encodeMonoWav16(mono22k, TARGET_SAMPLE_RATE);

      if (prevPendingUrlRef.current) {
        URL.revokeObjectURL(prevPendingUrlRef.current);
      }
      const blobUrl = URL.createObjectURL(wavBlob);
      prevPendingUrlRef.current = blobUrl;

      // Keep latest real recording separately for A/B player comparison.
      if (prevRealClipUrlRef.current) {
        URL.revokeObjectURL(prevRealClipUrlRef.current);
      }
      const realUrl = URL.createObjectURL(wavBlob);
      prevRealClipUrlRef.current = realUrl;
      setLastRealClipUrl(realUrl);

      setPendingTake({
        promptId: capturePromptId,
        kind: captureKind,
        blob: wavBlob,
        url: blobUrl,
        analysis,
      });
      setUploadMessage(null);
      setUploadPct(null);
    })();
  }, [isRecording, activePrompt, activeKind, cleanupAudioGraph]);

  const startRecording = useCallback(async () => {
    if (!activePrompt) return;
    setRecorderError(null);
    setUploadMessage(null);
    setUploadPct(null);
    const reqId = ++recordReqIdRef.current;

    try {
      const stream = await navigator.mediaDevices.getUserMedia({
        audio: {
          channelCount: 1,
          echoCancellation: false,
          noiseSuppression: false,
          autoGainControl: false,
        },
      });
      if (!mountedRef.current || reqId !== recordReqIdRef.current) {
        stream.getTracks().forEach((t) => t.stop());
        return;
      }
      const AudioCtx =
        window.AudioContext ||
        (window as unknown as { webkitAudioContext: typeof AudioContext }).webkitAudioContext;
      const ctx = new AudioCtx();
      const source = ctx.createMediaStreamSource(stream);
      const analyser = ctx.createAnalyser();
      analyser.fftSize = 1024;

      chunksRef.current = [];
      noiseHistoryRef.current = [];
      inputSampleRateRef.current = ctx.sampleRate || 48000;
      streamRef.current = stream;
      audioCtxRef.current = ctx;
      sourceRef.current = source;
      analyserRef.current = analyser;

      source.connect(analyser);

      let usedWorklet = false;
      if (ctx.audioWorklet && typeof AudioWorkletNode === 'function') {
        try {
          await ctx.audioWorklet.addModule('/worklets/pcm-capture-worklet.js');
          if (!mountedRef.current || reqId !== recordReqIdRef.current) {
            cleanupAudioGraph();
            return;
          }
          const workletNode = new AudioWorkletNode(ctx, 'pcm-capture-processor');
          workletNode.port.onmessage = (ev: MessageEvent<ArrayBuffer>) => {
            if (ev.data instanceof ArrayBuffer) {
              chunksRef.current.push(new Float32Array(ev.data));
            }
          };
          workletNodeRef.current = workletNode;
          analyser.connect(workletNode);
          usedWorklet = true;
        } catch {
          // Fall back cleanly to ScriptProcessorNode if worklet fails to load.
        }
      }

      if (!usedWorklet) {
        const processor = ctx.createScriptProcessor(4096, 1, 1);
        processorRef.current = processor;
        processor.onaudioprocess = (ev) => {
          const channel = ev.inputBuffer.getChannelData(0);
          chunksRef.current.push(new Float32Array(channel));
        };
        analyser.connect(processor);
        processor.connect(ctx.destination);
      }

      if (prevPendingUrlRef.current) {
        URL.revokeObjectURL(prevPendingUrlRef.current);
        prevPendingUrlRef.current = null;
      }
      setPendingTake(null);
      setClipHold(false);
      setRecordElapsedS(0);
      recordStartMsRef.current = performance.now();
      setIsRecording(true);

      const timeBuf = new Float32Array(analyser.fftSize);
      const meterTick = () => {
        if (!analyserRef.current) return;
        analyserRef.current.getFloatTimeDomainData(timeBuf);
        let sumSq = 0;
        let peak = 0;
        for (let i = 0; i < timeBuf.length; i++) {
          const s = timeBuf[i];
          const abs = Math.abs(s);
          if (abs > peak) peak = abs;
          sumSq += s * s;
        }
        const rms = Math.sqrt(sumSq / timeBuf.length);
        const peakDb = peak > 1e-6 ? 20 * Math.log10(peak) : -120;
        const rmsDb = rms > 1e-6 ? 20 * Math.log10(rms) : -120;

        noiseHistoryRef.current.push(rmsDb);
        if (noiseHistoryRef.current.length > 60) {
          noiseHistoryRef.current.shift();
        }
        const sorted = [...noiseHistoryRef.current].sort((a, b) => a - b);
        const p10 = sorted[Math.floor(sorted.length * 0.1)] ?? -120;

        setLiveEnergy(Math.min(1, rms * 3.2));
        setLivePeakDb(peakDb);
        setLiveNoiseFloorDb(p10);
        setRecordElapsedS((performance.now() - recordStartMsRef.current) / 1000);

        if (peakDb > -0.5) {
          setClipHold(true);
          if (clipTimerRef.current) clearTimeout(clipTimerRef.current);
          clipTimerRef.current = setTimeout(() => setClipHold(false), 1800);
        }

        rafRef.current = requestAnimationFrame(meterTick);
      };
      rafRef.current = requestAnimationFrame(meterTick);
    } catch (err) {
      cleanupAudioGraph();
      setRecorderError(
        err instanceof Error
          ? err.message
          : 'Microphone access denied. Enable mic permissions to record PCM16 WAV takes.'
      );
    }
  }, [activePrompt, cleanupAudioGraph]);

  const redoTake = useCallback(() => {
    if (prevPendingUrlRef.current) {
      URL.revokeObjectURL(prevPendingUrlRef.current);
      prevPendingUrlRef.current = null;
    }
    setPendingTake(null);
    setUploadMessage(null);
    setUploadPct(null);
    setClipHold(false);
  }, []);

  const uploadPendingTake = useCallback(async () => {
    if (!pendingTake || !handle) return;
    if (pendingTake.analysis.clipped) {
      setUploadMessage({
        ok: false,
        text: 'Take is clipped (peak > -0.5 dB). Lower mic gain and redo this take.',
      });
      return;
    }
    if (pendingTake.analysis.durationS < MIN_DURATION_S) {
      setUploadMessage({
        ok: false,
        text: `Take is too short (${pendingTake.analysis.durationS.toFixed(1)}s < ${MIN_DURATION_S}s minimum).`,
      });
      return;
    }

    const token = await getToken();
    if (!token) {
      setUploadMessage({ ok: false, text: 'Session expired. Sign in again to upload.' });
      return;
    }

    uploadAbortRef.current?.abort();
    const ac = new AbortController();
    uploadAbortRef.current = ac;

    setUploadPct(0);
    setUploadMessage(null);

    try {
      const presignRes = await api.voice.presignTake(
        { handle, prompt_id: pendingTake.promptId, kind: pendingTake.kind },
        token
      );
      if (presignRes.error || !presignRes.data) {
        throw new Error(presignRes.error || 'Failed to presign upload URL.');
      }

      await uploadBlobWithProgress(
        presignRes.data.upload_url,
        pendingTake.blob,
        'audio/wav',
        (pct) => setUploadPct(pct),
        ac.signal
      );

      const confirmRes = await api.voice.confirmTake(
        {
          handle,
          prompt_id: pendingTake.promptId,
          kind: pendingTake.kind,
          r2_key: presignRes.data.r2_key,
          duration_s: pendingTake.analysis.durationS,
          rms_db: pendingTake.analysis.rmsDb,
          peak_db: pendingTake.analysis.peakDb,
          noise_floor_db: pendingTake.analysis.noiseFloorDb,
        },
        token
      );
      if (confirmRes.error || !confirmRes.data) {
        throw new Error(confirmRes.error || 'Failed to confirm uploaded take.');
      }

      const key = `${pendingTake.kind}:${pendingTake.promptId}`;
      setSavedTakes((prev) => {
        const next: Record<string, SavedTakeRecord> = {
          ...prev,
          [key]: {
            promptId: pendingTake.promptId,
            kind: pendingTake.kind,
            r2Key: confirmRes.data!.r2_key,
            durationS: confirmRes.data!.duration_s,
            rmsDb: confirmRes.data!.rms_db,
            peakDb: confirmRes.data!.peak_db,
            noiseFloorDb: confirmRes.data!.noise_floor_db,
            uploadedAt: confirmRes.data!.created_at || new Date().toISOString(),
          },
        };
        persistSavedTakes(handle, next);
        return next;
      });

      setUploadMessage({ ok: true, text: `Saved ${pendingTake.promptId}.wav to R2.` });
    } catch (err) {
      if (err instanceof Error && err.name === 'AbortError') return;
      setUploadPct(null);
      setUploadMessage({
        ok: false,
        text: err instanceof Error ? err.message : 'Take upload failed.',
      });
    }
  }, [pendingTake, handle, getToken]);

  const trackingVoiceJobRef = useRef<string | null>(null);

  const trackTrainingJob = useCallback(
    async (jobId: string, targetHandle: string) => {
      if (trackingVoiceJobRef.current === jobId) return;
      trackingVoiceJobRef.current = jobId;
      writeStoredVoiceJob(targetHandle, jobId);
      setTrainJobId(jobId);
      setTrainError(null);

      sseAbortRef.current?.abort();
      const ac = new AbortController();
      sseAbortRef.current = ac;

      try {
        await api.jobs.track(
          jobId,
          (ev: JobStreamEvent) => {
            if (!mountedRef.current) return;
            if (ev.type === 'stage') {
              setTrainStage(ev.stage);
            } else if (ev.type === 'progress') {
              setTrainStage(ev.stage);
              setTrainProgress(Math.round(ev.progress * 100));
            } else if (ev.type === 'done') {
              writeStoredVoiceJob(targetHandle, null);
              setTrainStage('completed');
              setTrainProgress(100);
              void loadScriptAndModels();
            } else if (ev.type === 'error') {
              writeStoredVoiceJob(targetHandle, null);
              setTrainError(ev.error_hint || ev.error || 'Voice training failed.');
              setTrainStage('failed');
            }
          },
          ac.signal,
          { getToken }
        );
      } catch (err) {
        if (err instanceof Error && err.name === 'AbortError') return;
        setTrainError(err instanceof Error ? err.message : 'Training status stream interrupted.');
      } finally {
        if (trackingVoiceJobRef.current === jobId) {
          trackingVoiceJobRef.current = null;
        }
      }
    },
    [getToken, loadScriptAndModels]
  );

  useEffect(() => {
    if (!isLoaded || !userId || !handle) return;
    const savedJobId = readStoredVoiceJob(handle);
    if (savedJobId) {
      void trackTrainingJob(savedJobId, handle);
    }
  }, [isLoaded, userId, handle, trackTrainingJob]);

  const startTraining = useCallback(async () => {
    if (!handle || !canTrain) return;
    const token = await getToken();
    if (!token) {
      setTrainError('Sign in again to trigger voice training.');
      return;
    }

    setTrainLoading(true);
    setTrainError(null);
    setTrainNote(null);
    setTrainStage('queued');
    setTrainProgress(0);

    const res = await api.voice.train(handle, token);
    setTrainLoading(false);

    if (res.error || !res.data) {
      setTrainError(res.error || 'Voice training could not start.');
      setTrainStage(null);
      return;
    }

    if (res.data.recommendation) {
      setTrainNote(res.data.recommendation);
    }
    const billAfter = await api.billing.summary(token, 1);
    if (typeof billAfter.data?.credit_balance === 'number') {
      setCreditBalance(billAfter.data.credit_balance);
      try {
        window.localStorage.setItem('parame:credits-updated', String(Date.now()));
      } catch {
        // Ignore storage errors.
      }
    }
    await trackTrainingJob(res.data.job_id, handle);
  }, [handle, canTrain, getToken, trackTrainingJob]);

  const handleActivateModel = useCallback(
    async (modelId: string) => {
      const token = await getToken();
      if (!token) return;
      setActivatingId(modelId);
      const res = await api.voice.activateModel(modelId, token);
      setActivatingId(null);
      if (res.data) {
        setActiveVoiceVersion(res.data.active_voice_version);
        setModels((prev) =>
          prev.map((m) => ({
            ...m,
            active: m.version === res.data!.active_voice_version,
          }))
        );
      }
    },
    [getToken]
  );

  const { t1Model, t1Url, t2Model, t2Url } = useMemo(
    () => selectVoiceAbModels(models),
    [models]
  );

  const toggleAbPlayback = useCallback(
    (channel: 'real' | 't1' | 't2', url: string | null) => {
      if (!url) return;
      if (playingChannel === channel) {
        abAudioRef.current?.pause();
        setPlayingChannel(null);
        return;
      }
      if (abAudioRef.current) {
        abAudioRef.current.pause();
      }
      const audio = new Audio(url);
      abAudioRef.current = audio;
      audio.onended = () => setPlayingChannel(null);
      audio.onerror = () => setPlayingChannel(null);
      void audio.play().catch(() => setPlayingChannel(null));
      setPlayingChannel(channel);
    },
    [playingChannel]
  );

  const switchTab = (tab: StudioTab) => {
    if (isRecording) return;
    setActiveTab(tab);
    setPromptIndex(0);
    redoTake();
  };

  const stepPrompt = (delta: number) => {
    if (isRecording || currentPrompts.length === 0) return;
    setPromptIndex((prev) => Math.max(0, Math.min(currentPrompts.length - 1, prev + delta)));
    redoTake();
  };

  const liveNoisyWarning =
    (isRecording && liveNoiseFloorDb > NOISY_ROOM_FLOOR_DB) ||
    Boolean(pendingTake?.analysis.noisyRoom);
  const clippedActive = clipHold || Boolean(pendingTake?.analysis.clipped);
  const vuMode: ModeName = isRecording ? 'listening' : playingChannel ? 'speaking' : 'idle';

  if (!isLoaded) {
    return (
      <div className="min-h-screen bg-void text-ink-primary flex items-center justify-center">
        <Loader2 className="w-6 h-6 animate-spin text-signal" />
      </div>
    );
  }

  if (!user) {
    return (
      <div className="min-h-screen bg-void text-ink-primary flex items-center justify-center p-6">
        <div className="caliper-panel p-8 max-w-md w-full text-center space-y-4">
          <div className="caliper-label">AUTHENTICATION REQUIRED</div>
          <h1 className="text-xl font-semibold">Sign in to open Voice Studio</h1>
          <p className="text-xs text-ink-secondary">
            Recording takes and training personal voice models require a verified creator session.
          </p>
          <Link href="/dashboard" className="caliper-btn-signal">
            Return to Dashboard
          </Link>
        </div>
      </div>
    );
  }

  const email = user.primaryEmailAddress?.emailAddress || null;

  return (
    <div className="flex min-h-screen flex-col bg-void text-ink-primary lg:flex-row">
      <Sidebar active="voice" handle={handle || null} email={email} />

      <div className="flex-1 min-w-0">
        {/* Studio Top Bar */}
        <header className="border-b border-hairline bg-void px-6 py-4">
          <div className="mx-auto flex max-w-6xl flex-wrap items-center justify-between gap-4">
            <div>
              <div className="caliper-label">Operate / Voice Studio</div>
              <h1 className="mt-1 flex items-center gap-2 text-xl font-semibold tracking-tight text-ink-primary">
                <Mic className="w-4 h-4 text-signal shrink-0" />
                <span>Consent, Takes &amp; Voice Training</span>
              </h1>
            </div>

            <div className="flex flex-wrap items-center gap-3">
              {creditBalance !== null && (
                <Link
                  href="/dashboard/billing"
                  aria-label={`${creditBalance} GPU credits available; manage billing`}
                  className={cn(
                    'inline-flex items-center gap-1.5 rounded-badge border px-2.5 py-1 font-mono text-[11px] tabular-nums transition-colors hover:border-signal',
                    creditBalance < 150
                      ? 'border-state-warn bg-[color-mix(in_srgb,var(--state-warn)_12%,transparent)] text-state-warn'
                      : 'border-hairline bg-well text-ink-secondary'
                  )}
                >
                  <span>{creditBalance.toLocaleString()} CR</span>
                  {creditBalance < 150 ? <span className="text-[10px] uppercase">· Need 150</span> : null}
                </Link>
              )}
              <form
                onSubmit={(e) => {
                e.preventDefault();
                const cleaned = handleInput.trim().toLowerCase();
                if (cleaned) setHandle(cleaned);
              }}
              className="flex items-center gap-1.5"
            >
              <span className="caliper-label">@</span>
              <input
                name="handle"
                aria-label="Persona handle"
                spellCheck={false}
                value={handleInput}
                onChange={(e) => setHandleInput(e.target.value)}
                className="w-28 rounded-badge border border-hairline bg-well px-2 py-1 font-mono text-xs text-ink-primary focus-visible:border-signal focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-signal"
              />
              <button type="submit" className="caliper-btn-ghost !px-2.5 !py-1 !text-[11px]">
                Set
              </button>
              </form>
            </div>
          </div>
        </header>

        <main className="mx-auto max-w-6xl px-6 py-6 space-y-6">
        {/* Progress Telemetry Strip */}
        <section className="grid grid-cols-1 md:grid-cols-3 gap-4">
          <div className="caliper-panel p-4 space-y-1.5">
            <div className="flex items-center justify-between">
              <span className="caliper-label">01 / CONSENT</span>
              <span
                className={cn(
                  'font-mono text-[11px] uppercase tracking-[0.08em]',
                  totals.consentCount >= 1 ? 'text-state-live' : 'text-state-warn'
                )}
              >
                {totals.consentCount >= 1 ? 'RECORDED' : 'REQUIRED'}
              </span>
            </div>
            <div className="font-mono text-lg tabular-nums">
              {totals.consentCount >= 1 ? '1 / 1' : '0 / 1'}
            </div>
            <div className="h-1 w-full bg-well overflow-hidden">
              <div
                className="h-full origin-left transition-transform duration-150 ease-detent"
                style={{
                  transform: `scaleX(${totals.consentCount >= 1 ? 1 : 0})`,
                  backgroundColor: totals.consentCount >= 1 ? 'var(--state-live)' : 'var(--state-warn)',
                }}
              />
            </div>
          </div>

          <div className="caliper-panel p-4 space-y-1.5">
            <div className="flex items-center justify-between">
              <span className="caliper-label">02 / SPEECH TAKES</span>
              <span className="font-mono text-[11px] tabular-nums text-ink-secondary">
                {totals.interviewCount} interview · {totals.scriptSpeechCount} script
              </span>
            </div>
            <div className="font-mono text-lg tabular-nums">
              {formatSeconds(totals.speechSeconds)}{' '}
              <span className="text-xs text-ink-muted">
                / {formatSeconds(minSpeechSeconds)} min · {formatSeconds(recommendedSpeechSeconds)} ideal
              </span>
            </div>
            <div className="h-1 w-full bg-well overflow-hidden">
              <div
                className="h-full origin-left transition-transform duration-150 ease-detent"
                style={{
                  transform: `scaleX(${Math.min(1, totals.speechSeconds / minSpeechSeconds)})`,
                  backgroundColor:
                    totals.speechSeconds >= minSpeechSeconds ? 'var(--state-live)' : 'var(--accent-signal)',
                }}
              />
            </div>
          </div>

          <div className="caliper-panel p-4 space-y-1.5">
            <div className="flex items-center justify-between">
              <span className="caliper-label">03 / SINGING (RVC)</span>
              <span className="font-mono text-[11px] tabular-nums text-ink-secondary">
                {totals.singingCount} / {script?.counts.singing ?? 12}
              </span>
            </div>
            <div className="font-mono text-lg tabular-nums">
              {formatSeconds(totals.singingSeconds)}{' '}
              <span className="text-xs text-ink-muted">/ {formatSeconds(minSingingForRvc)} RVC</span>
            </div>
            <div className="h-1 w-full bg-well overflow-hidden">
              <div
                className="h-full origin-left transition-transform duration-150 ease-detent"
                style={{
                  transform: `scaleX(${Math.min(1, totals.singingSeconds / minSingingForRvc)})`,
                  backgroundColor:
                    totals.singingSeconds >= minSingingForRvc ? 'var(--state-live)' : 'var(--accent-oxide)',
                }}
              />
            </div>
          </div>
        </section>

        <div className="grid grid-cols-1 lg:grid-cols-12 gap-6 items-start">
          {/* LEFT: Teleprompter & Hardware Recorder */}
          <section className="lg:col-span-7 space-y-4">
            {/* Script Category Tabs */}
            <div className="flex flex-wrap items-center justify-between gap-3">
              <div className="inline-flex flex-wrap border border-hairline bg-chassis p-1 rounded-control gap-1">
                {([
                  ['consent', 'Consent (1)'],
                  ['interview', `Interview (${script?.counts.interview ?? 12})`],
                  ['speech', `Script (${script?.counts.speech ?? 240})`],
                  ['singing', `Singing (${script?.counts.singing ?? 12})`],
                ] as const).map(([tab, label]) => (
                  <button
                    key={tab}
                    type="button"
                    onClick={() => switchTab(tab)}
                    disabled={isRecording}
                    className={cn(
                      'px-3 py-1.5 rounded-badge font-mono text-[11px] uppercase tracking-[0.06em] transition-colors',
                      activeTab === tab
                        ? 'bg-signal text-signal-ink font-semibold'
                        : 'text-ink-secondary hover:text-ink-primary hover:bg-raised'
                    )}
                  >
                    {label}
                  </button>
                ))}
              </div>

              <div className="flex items-center gap-2 font-mono text-[11px] tabular-nums text-ink-secondary">
                <button
                  type="button"
                  onClick={() => stepPrompt(-1)}
                  disabled={isRecording || promptIndex <= 0}
                  className="p-1.5 rounded-badge border border-hairline bg-chassis hover:border-strong disabled:opacity-40"
                  aria-label="Previous prompt"
                >
                  <ChevronLeft className="w-3.5 h-3.5" />
                </button>
                <span className="min-w-[72px] text-center">
                  {currentPrompts.length > 0 ? `${promptIndex + 1} / ${currentPrompts.length}` : '0 / 0'}
                </span>
                <button
                  type="button"
                  onClick={() => stepPrompt(1)}
                  disabled={isRecording || promptIndex >= currentPrompts.length - 1}
                  className="p-1.5 rounded-badge border border-hairline bg-chassis hover:border-strong disabled:opacity-40"
                  aria-label="Next prompt"
                >
                  <ChevronRight className="w-3.5 h-3.5" />
                </button>
              </div>
            </div>

            {/* Teleprompter Deck */}
            <ReticleFrame active={isRecording} className="border border-hairline bg-chassis overflow-hidden">
              <div className="flex items-center justify-between border-b border-hairline bg-well px-4 py-2">
                <div className="flex items-center gap-2">
                  <span className="caliper-label">
                    {activePrompt ? activePrompt.id : 'LOADING SCRIPT'}
                  </span>
                  {activeSavedRecord && (
                    <span className="inline-flex items-center gap-1 rounded-badge border border-state-live bg-[color-mix(in_srgb,var(--state-live)_12%,transparent)] px-1.5 py-0.5 font-mono text-[10px] uppercase tracking-[0.06em] text-state-live">
                      <CheckCircle2 className="w-3 h-3" /> SAVED
                    </span>
                  )}
                </div>

                {/* Hardware LEDs: Clipping & Noise Floor */}
                <div className="flex items-center gap-4">
                  <div className="flex items-center gap-1.5" role="status" aria-label="Clipping indicator">
                    <span
                      className="h-2.5 w-2.5 rounded-full border border-strong transition-colors"
                      style={{
                        backgroundColor: clippedActive ? 'var(--state-error)' : 'var(--bg-raised)',
                      }}
                    />
                    <span
                      className="font-mono text-[10px] uppercase tracking-[0.08em]"
                      style={{ color: clippedActive ? 'var(--state-error)' : 'var(--ink-muted)' }}
                    >
                      CLIP
                    </span>
                  </div>
                  <div className="flex items-center gap-1.5" role="status" aria-label="Noise floor indicator">
                    <span
                      className="h-2.5 w-2.5 rounded-full border border-strong transition-colors"
                      style={{
                        backgroundColor: liveNoisyWarning ? 'var(--state-warn)' : 'var(--bg-raised)',
                      }}
                    />
                    <span
                      className="font-mono text-[10px] uppercase tracking-[0.08em]"
                      style={{ color: liveNoisyWarning ? 'var(--state-warn)' : 'var(--ink-muted)' }}
                    >
                      NOISE
                    </span>
                  </div>
                </div>
              </div>

              <div className="p-6 md:p-8 min-h-[176px] flex flex-col justify-center caliper-dot-grid">
                {scriptLoading ? (
                  <div className="flex items-center gap-2 text-xs text-ink-secondary font-mono">
                    <Loader2 className="w-4 h-4 animate-spin text-signal" /> Loading guided script…
                  </div>
                ) : scriptError ? (
                  <div className="text-xs text-state-error font-mono">{scriptError}</div>
                ) : activePrompt ? (
                  <div className="space-y-4">
                    {activeInterviewPrompt && (
                      <div className="flex flex-wrap items-center gap-2 font-mono text-[10px] uppercase tracking-[0.08em]">
                        <span className="rounded-badge border border-signal bg-[color-mix(in_srgb,var(--accent-signal)_12%,transparent)] px-2 py-0.5 text-signal">
                          {activeInterviewPrompt.topic}
                        </span>
                        <span className="rounded-badge border border-hairline bg-well px-2 py-0.5 text-ink-secondary">
                          AIM ~{activeInterviewPrompt.target_seconds}s · COUNTS TOWARD VOICE CLONE
                        </span>
                      </div>
                    )}
                    <p className="text-xl md:text-2xl font-medium leading-snug tracking-[-0.01em] text-ink-primary">
                      {activePrompt.text}
                    </p>
                    {activeInterviewPrompt && (
                      <div className="flex flex-wrap items-center justify-between gap-2 pt-2 border-t border-hairline/60 text-xs text-ink-secondary">
                        <span>
                          <strong className="font-mono text-[10px] uppercase tracking-[0.08em] text-ink-muted mr-1.5">
                            Coach Tip:
                          </strong>
                          {activeInterviewPrompt.coach_tip}
                        </span>
                        <Link
                          href="/dashboard/interview"
                          className="font-mono text-[10px] uppercase tracking-[0.06em] text-signal hover:underline shrink-0"
                        >
                          Memory Interview →
                        </Link>
                      </div>
                    )}
                  </div>
                ) : (
                  <p className="text-sm text-ink-muted">No prompts available.</p>
                )}
              </div>

              <VuRibbon energy={liveEnergy} mode={vuMode} className="border-x-0 border-b-0 border-t border-hairline" />
            </ReticleFrame>

            {/* Noise-floor warning banner */}
            {liveNoisyWarning && (
              <div className="flex items-center gap-2.5 rounded-control border border-state-warn bg-[color-mix(in_srgb,var(--state-warn)_10%,transparent)] px-3.5 py-2.5 text-xs text-state-warn">
                <AlertTriangle className="w-4 h-4 shrink-0" />
                <span>
                  High room noise floor detected (
                  {(pendingTake?.analysis.noiseFloorDb ?? liveNoiseFloorDb).toFixed(1)} dB &gt;{' '}
                  {NOISY_ROOM_FLOOR_DB} dB). Move away from fans or close a window for cleaner training.
                </span>
              </div>
            )}

            {/* Transport & Upload Controls */}
            <div className="caliper-panel p-5 space-y-4">
              <div className="flex flex-wrap items-center justify-between gap-3">
                <div className="flex flex-wrap items-center gap-2.5">
                  {!isRecording ? (
                    <button
                      type="button"
                      onClick={() => void startRecording()}
                      disabled={!activePrompt}
                      className="caliper-btn-signal"
                    >
                      <Mic className="w-4 h-4" />
                      {pendingTake ? 'Re-record' : 'Record Take'}
                    </button>
                  ) : (
                    <button
                      type="button"
                      onClick={stopRecording}
                      className="inline-flex items-center justify-center gap-2 rounded-control border border-state-error bg-state-error px-4 py-2.5 text-xs font-semibold text-void"
                    >
                      <Square className="w-3.5 h-3.5" />
                      Stop ({recordElapsedS.toFixed(1)}s)
                    </button>
                  )}

                  {pendingTake && !isRecording && (
                    <>
                      <button
                        type="button"
                        onClick={redoTake}
                        className="caliper-btn-ghost"
                      >
                        <RotateCcw className="w-3.5 h-3.5" /> Redo
                      </button>
                      <button
                        type="button"
                        onClick={() => void uploadPendingTake()}
                        disabled={
                          pendingTake.analysis.clipped ||
                          pendingTake.analysis.durationS < MIN_DURATION_S ||
                          (uploadPct !== null && uploadPct < 100)
                        }
                        className="caliper-btn-signal"
                      >
                        <Upload className="w-3.5 h-3.5" />
                        {uploadPct !== null && uploadPct < 100
                          ? `Uploading ${uploadPct}%`
                          : 'Upload WAV to R2'}
                      </button>
                    </>
                  )}
                </div>

                <div className="font-mono text-[11px] tabular-nums uppercase tracking-[0.06em] text-ink-muted">
                  PEAK {isRecording ? livePeakDb.toFixed(1) : pendingTake?.analysis.peakDb.toFixed(1) ?? '--'} dB
                </div>
              </div>

              {recorderError && (
                <div className="rounded-control border border-state-error bg-[color-mix(in_srgb,var(--state-error)_10%,transparent)] px-3.5 py-2.5 text-xs text-state-error">
                  {recorderError}
                </div>
              )}

              {pendingTake && (
                <div className="space-y-3 pt-2 border-t border-hairline">
                  <audio src={pendingTake.url} controls className="w-full h-9" />
                  <div className="grid grid-cols-2 sm:grid-cols-4 gap-2 font-mono text-[11px]">
                    <div className="rounded-badge bg-well border border-hairline px-3 py-2">
                      <div className="text-ink-muted uppercase">Duration</div>
                      <div className={cn('tabular-nums mt-0.5', pendingTake.analysis.durationS < MIN_DURATION_S ? 'text-state-error' : 'text-ink-primary')}>
                        {pendingTake.analysis.durationS.toFixed(2)}s
                      </div>
                    </div>
                    <div className="rounded-badge bg-well border border-hairline px-3 py-2">
                      <div className="text-ink-muted uppercase">RMS Level</div>
                      <div className={cn('tabular-nums mt-0.5', pendingTake.analysis.tooQuiet ? 'text-state-warn' : 'text-ink-primary')}>
                        {pendingTake.analysis.rmsDb.toFixed(1)} dB
                      </div>
                    </div>
                    <div className="rounded-badge bg-well border border-hairline px-3 py-2">
                      <div className="text-ink-muted uppercase">Peak</div>
                      <div className={cn('tabular-nums mt-0.5', pendingTake.analysis.clipped ? 'text-state-error' : 'text-state-live')}>
                        {pendingTake.analysis.peakDb.toFixed(1)} dB
                      </div>
                    </div>
                    <div className="rounded-badge bg-well border border-hairline px-3 py-2">
                      <div className="text-ink-muted uppercase">Noise Floor</div>
                      <div className={cn('tabular-nums mt-0.5', pendingTake.analysis.noisyRoom ? 'text-state-warn' : 'text-state-live')}>
                        {pendingTake.analysis.noiseFloorDb.toFixed(1)} dB
                      </div>
                    </div>
                  </div>
                </div>
              )}

              {uploadPct !== null && (
                <div className="space-y-1">
                  <div className="flex justify-between font-mono text-[10px] uppercase tracking-[0.08em] text-ink-muted">
                    <span>Direct R2 PUT</span>
                    <span className="tabular-nums">{uploadPct}%</span>
                  </div>
                  <div className="h-1.5 w-full bg-well overflow-hidden">
                    <div
                      className="h-full origin-left transition-transform duration-100 ease-detent"
                      style={{
                        transform: `scaleX(${Math.max(0, Math.min(1, uploadPct / 100))})`,
                        backgroundColor: uploadPct >= 100 ? 'var(--state-live)' : 'var(--accent-signal)',
                      }}
                    />
                  </div>
                </div>
              )}

              {uploadMessage && (
                <div
                  className={cn(
                    'rounded-control border px-3.5 py-2.5 text-xs flex items-center gap-2',
                    uploadMessage.ok
                      ? 'border-state-live bg-[color-mix(in_srgb,var(--state-live)_10%,transparent)] text-state-live'
                      : 'border-state-error bg-[color-mix(in_srgb,var(--state-error)_10%,transparent)] text-state-error'
                  )}
                >
                  {uploadMessage.ok ? (
                    <CheckCircle2 className="w-4 h-4 shrink-0" />
                  ) : (
                    <AlertTriangle className="w-4 h-4 shrink-0" />
                  )}
                  <span>{uploadMessage.text}</span>
                </div>
              )}
            </div>
          </section>

          {/* RIGHT: Training, A/B Player & Model Versions */}
          <aside className="lg:col-span-5 space-y-4">
            {/* Train Voice Card */}
            <div className="caliper-panel p-5 space-y-4">
              <div className="flex items-start justify-between gap-3">
                <div>
                  <div className="caliper-label">PIPELINE / MODAL L4</div>
                  <h2 className="text-sm font-semibold mt-1 flex items-center gap-2">
                    <Cpu className="w-4 h-4 text-signal" /> Train Voice Model
                  </h2>
                </div>
                <span className="rounded-badge border border-hairline bg-well px-2 py-0.5 font-mono text-[10px] uppercase tracking-[0.06em] text-ink-muted">
                  T1 + T2{totals.singingSeconds >= minSingingForRvc ? ' + RVC' : ''}
                </span>
              </div>

              <div className="space-y-1.5 text-xs text-ink-secondary">
                <div className="flex items-center gap-2">
                  <ShieldCheck
                    className={cn('w-3.5 h-3.5', totals.consentCount >= 1 ? 'text-state-live' : 'text-ink-muted')}
                  />
                  <span>Consent recording verified ({totals.consentCount}/1)</span>
                </div>
                <div className="flex items-center gap-2">
                  <Volume2
                    className={cn('w-3.5 h-3.5', totals.speechSeconds >= minSpeechSeconds ? 'text-state-live' : 'text-ink-muted')}
                  />
                  <span>
                    Speech audio: {formatSeconds(totals.speechSeconds)} / {formatSeconds(minSpeechSeconds)} min required
                  </span>
                </div>
              </div>

              <button
                type="button"
                onClick={() => void startTraining()}
                disabled={!canTrain || trainLoading || (trainStage !== null && trainStage !== 'completed' && trainStage !== 'failed')}
                className="caliper-btn-signal w-full"
              >
                {trainLoading ? (
                  <>
                    <Loader2 className="w-4 h-4 animate-spin" /> Dispatching…
                  </>
                ) : (
                  'Train Voice · 150 credits'
                )}
              </button>
              <p className="text-[11px] font-mono text-ink-muted text-center">
                Reserves 150 GPU credits on dispatch; auto-refunds if training fails.
              </p>

              {trainNote && (
                <p className="text-[11px] text-state-warn font-mono">{trainNote}</p>
              )}

              {trainError && (
                <div className="rounded-control border border-state-error bg-[color-mix(in_srgb,var(--state-error)_10%,transparent)] px-3 py-2 text-xs text-state-error space-y-1.5">
                  <p>{trainError}</p>
                  {/credit|402|insufficient/i.test(trainError) && (
                    <a
                      href="/dashboard/billing"
                      className="inline-block font-mono text-[10px] uppercase tracking-[0.06em] underline hover:text-ink-primary"
                    >
                      Top up GPU credits →
                    </a>
                  )}
                </div>
              )}

              {trainStage && (
                <div className="space-y-2 pt-2 border-t border-hairline">
                  <div className="flex items-center justify-between font-mono text-[11px] uppercase tracking-[0.06em]">
                    <span className={trainStage === 'completed' ? 'text-state-live' : trainStage === 'failed' ? 'text-state-error' : 'text-signal'}>
                      {trainStage}
                    </span>
                    <span className="tabular-nums text-ink-muted">{trainProgress}%</span>
                  </div>
                  <div className="h-1.5 w-full bg-well overflow-hidden">
                    <div
                      className="h-full origin-left transition-transform duration-150 ease-detent"
                      style={{
                        transform: `scaleX(${Math.max(0, Math.min(1, trainProgress / 100))})`,
                        backgroundColor:
                          trainStage === 'completed'
                            ? 'var(--state-live)'
                            : trainStage === 'failed'
                              ? 'var(--state-error)'
                              : 'var(--accent-signal)',
                      }}
                    />
                  </div>
                  <div className="flex flex-wrap gap-1 pt-1">
                    {TRAINING_STAGES.map((stage) => (
                      <span
                        key={stage}
                        className={cn(
                          'rounded-badge border px-1.5 py-0.5 font-mono text-[9px] uppercase tracking-[0.05em]',
                          trainStage === stage
                            ? 'border-signal text-signal bg-[color-mix(in_srgb,var(--accent-signal)_12%,transparent)]'
                            : 'border-hairline text-ink-muted'
                        )}
                      >
                        {stage.replace('_', ' ')}
                      </span>
                    ))}
                  </div>
                  {trainJobId && (
                    <div className="font-mono text-[10px] text-ink-muted truncate">
                      JOB {trainJobId}
                    </div>
                  )}
                </div>
              )}
            </div>

            {/* A/B Comparison Player */}
            <div className="caliper-panel p-5 space-y-3">
              <div className="flex items-center justify-between">
                <div>
                  <div className="caliper-label">CALIBRATION CHECK</div>
                  <h2 className="text-sm font-semibold mt-1 flex items-center gap-2">
                    <Headphones className="w-4 h-4 text-signal" /> A/B Voice Player
                  </h2>
                </div>
                <span className="font-mono text-[10px] uppercase tracking-[0.08em] text-ink-muted">
                  Real · T1 · T2
                </span>
              </div>

              <div className="space-y-2">
                {([
                  { key: 'real', label: 'Real', sub: lastRealClipUrl ? 'Latest local WAV take' : 'Record a take to audition', url: lastRealClipUrl },
                  { key: 't1', label: 'T1', sub: t1Model ? `v${t1Model.version} · ${t1Model.provider}` : 'Not trained yet', url: t1Url },
                  { key: 't2', label: 'T2', sub: t2Model ? (t2Url ? `v${t2Model.version} · ${t2Model.provider}` : `v${t2Model.version} · No preview audio`) : 'Not trained yet', url: t2Url },
                ] as const).map((slot) => {
                  const isPlaying = playingChannel === slot.key;
                  return (
                    <div
                      key={slot.key}
                      className={cn(
                        'flex items-center justify-between gap-3 rounded-control border px-3 py-2.5 transition-colors',
                        isPlaying
                          ? 'border-signal bg-[color-mix(in_srgb,var(--accent-signal)_10%,transparent)]'
                          : 'border-hairline bg-well'
                      )}
                    >
                      <div className="min-w-0">
                        <div className="font-mono text-xs font-semibold uppercase tracking-[0.06em]">
                          {slot.label}
                        </div>
                        <div className="text-[11px] text-ink-muted truncate">{slot.sub}</div>
                      </div>
                      <button
                        type="button"
                        disabled={!slot.url}
                        onClick={() => toggleAbPlayback(slot.key, slot.url)}
                        className="caliper-btn-ghost !px-3 !py-1.5 !text-[11px] shrink-0"
                        aria-label={`${isPlaying ? 'Pause' : 'Play'} ${slot.label} voice preview`}
                      >
                        {isPlaying ? <Pause className="w-3.5 h-3.5" /> : <Play className="w-3.5 h-3.5" />}
                        {isPlaying ? 'Stop' : 'Play'}
                      </button>
                    </div>
                  );
                })}
              </div>
            </div>

            {/* Version History + Activate */}
            <div className="caliper-panel p-5 space-y-3">
              <div className="flex items-center justify-between">
                <div>
                  <div className="caliper-label">MODEL REGISTRY</div>
                  <h2 className="text-sm font-semibold mt-1">Version History</h2>
                </div>
                <span className="font-mono text-[11px] text-ink-secondary">
                  ACTIVE {activeVoiceVersion > 0 ? `v${activeVoiceVersion}` : 'NONE'}
                </span>
              </div>

              {modelsLoading ? (
                <div className="text-xs font-mono text-ink-muted flex items-center gap-2 py-2">
                  <Loader2 className="w-3.5 h-3.5 animate-spin" /> Loading models…
                </div>
              ) : models.length === 0 ? (
                <div className="rounded-control border border-hairline bg-well p-3.5 text-xs text-ink-muted">
                  No trained voice models yet for @{handle}. Record consent + at least {formatSeconds(minSpeechSeconds)} min of speech to train v1.
                </div>
              ) : (
                <div className="space-y-2 max-h-72 overflow-y-auto pr-1">
                  {models.map((m) => (
                    <div
                      key={m.id}
                      className="rounded-control border border-hairline bg-well p-3 flex items-center justify-between gap-3"
                    >
                      <div className="min-w-0 space-y-0.5">
                        <div className="flex items-center gap-2">
                          <span className="font-mono text-xs font-semibold">v{m.version}</span>
                          <span className="font-mono text-[10px] uppercase tracking-[0.06em] px-1.5 py-0.5 rounded-badge border border-hairline bg-raised text-ink-secondary">
                            {m.tier}
                          </span>
                          {m.active && (
                            <span className="font-mono text-[10px] uppercase tracking-[0.06em] px-1.5 py-0.5 rounded-badge border border-state-live bg-[color-mix(in_srgb,var(--state-live)_12%,transparent)] text-state-live">
                              ACTIVE
                            </span>
                          )}
                        </div>
                        <div className="text-[11px] text-ink-muted truncate font-mono">
                          {m.provider} · {m.status ?? 'ready'}
                        </div>
                      </div>

                      <button
                        type="button"
                        disabled={m.active || activatingId === m.id}
                        onClick={() => void handleActivateModel(m.id)}
                        className="caliper-btn-ghost !px-3 !py-1.5 !text-[11px] shrink-0"
                      >
                        {activatingId === m.id ? (
                          <Loader2 className="w-3.5 h-3.5 animate-spin" />
                        ) : m.active ? (
                          'Live'
                        ) : (
                          'Activate'
                        )}
                      </button>
                    </div>
                  ))}
                </div>
              )}
            </div>
          </aside>
        </div>
        </main>
      </div>
    </div>
  );
}
