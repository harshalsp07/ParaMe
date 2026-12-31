'use client';

import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import Link from 'next/link';
import { useAuth, useUser } from '@/lib/auth-client';
import { Sidebar } from '@/components/dashboard/Sidebar';
import {
  AlertTriangle,
  Camera,
  CheckCircle2,
  Cpu,
  History,
  Image as ImageIcon,
  Loader2,
  RefreshCw,
  Rocket,
  Sliders,
  Upload,
  X,
} from 'lucide-react';
import { ReticleFrame } from '@/components/ui/reticle-frame';
import { TwinStage, type AnimatorHandle, type FramingMode } from '@/components/twin/TwinStage';
import { resetRendererPreference, type RendererKind } from '@/lib/twin/capabilities';
import { SCENES, type SceneId } from '@/lib/twin/scenes';
import AvaturnCreator from '@/components/AvaturnCreator';
import LocalGlbCreator from '@/components/LocalGlbCreator';
import QrPairCard from '@/components/QrPairCard';
import {
  api,
  uploadAvatarPhotoWithFallback,
  type AvatarVersionItem,
  type JobStreamEvent,
} from '@/lib/api';
import {
  analyzeFaceImage,
  analyzeVideoFrame,
  disposeFaceLandmarker,
  FACE_QA_THRESHOLDS,
  type FaceQaResult,
} from '@/lib/twin/face-qa';
import { ARKIT_NAMES, loadTwinCore, type TwinAnimator } from '@/lib/twin/wasm-loader';
import type { AvatarAsset } from '@/lib/twin/renderer';
import { cn } from '@/lib/utils';

const DEFAULT_FALLBACK_GLB = '/models/default-avatar.glb';
const MAX_PHOTO_BYTES = 10 * 1024 * 1024;
const ALLOWED_MIME_TYPES = new Set(['image/jpeg', 'image/png', 'image/webp']);

const IDX_BROW_INNER_UP = ARKIT_NAMES.indexOf('browInnerUp');
const IDX_EYE_BLINK_LEFT = ARKIT_NAMES.indexOf('eyeBlinkLeft');
const IDX_EYE_BLINK_RIGHT = ARKIT_NAMES.indexOf('eyeBlinkRight');
const IDX_JAW_OPEN = ARKIT_NAMES.indexOf('jawOpen');
const IDX_SMILE_LEFT = ARKIT_NAMES.indexOf('mouthSmileLeft');
const IDX_SMILE_RIGHT = ARKIT_NAMES.indexOf('mouthSmileRight');

const BUILD_STAGES = [
  'uploading_photo',
  'queued',
  'downloading_photo',
  'validating_photo',
  'loading_model',
  'tracking_face',
  'running_lam',
  'exporting_mesh',
  'optimizing_splats',
  'rendering_preview',
  'uploading',
  'completed',
];

function faceJobStorageKey(handle: string): string {
  return `parame:active-job:face:${handle.toLowerCase()}`;
}

function readStoredFaceJob(handle: string): { jobId: string; avatarId?: string } | null {
  if (typeof window === 'undefined' || !handle) return null;
  try {
    const raw = window.sessionStorage.getItem(faceJobStorageKey(handle));
    if (!raw) return null;
    const parsed = JSON.parse(raw) as { jobId?: unknown; avatarId?: unknown };
    if (typeof parsed.jobId === 'string' && parsed.jobId) {
      return {
        jobId: parsed.jobId,
        ...(typeof parsed.avatarId === 'string' ? { avatarId: parsed.avatarId } : {}),
      };
    }
    return null;
  } catch {
    return null;
  }
}

function writeStoredFaceJob(handle: string, value: { jobId: string; avatarId?: string } | null): void {
  if (typeof window === 'undefined' || !handle) return;
  try {
    if (!value) {
      window.sessionStorage.removeItem(faceJobStorageKey(handle));
    } else {
      window.sessionStorage.setItem(faceJobStorageKey(handle), JSON.stringify(value));
    }
  } catch {
    // Ignore storage errors.
  }
}

interface ExpressionState {
  jawOpen: number;
  smile: number;
  blink: number;
  browUp: number;
}

export default function FaceStudioPage() {
  const { user, isLoaded } = useUser();
  const { getToken } = useAuth();

  const [handleInput, setHandleInput] = useState('');
  const [handle, setHandle] = useState('');
  const [activeTab, setActiveTab] = useState<'lam' | 'avaturn'>('lam');

  // Capture / upload state
  const [sourceMode, setSourceMode] = useState<'camera' | 'file'>('camera');
  const [cameraActive, setCameraActive] = useState(false);
  const [cameraError, setCameraError] = useState<string | null>(null);
  const [photoBlob, setPhotoBlob] = useState<Blob | null>(null);
  const [photoMime, setPhotoMime] = useState<'image/jpeg' | 'image/png' | 'image/webp'>('image/jpeg');
  const [photoPreviewUrl, setPhotoPreviewUrl] = useState<string | null>(null);
  const [qaResult, setQaResult] = useState<FaceQaResult | null>(null);
  const [qaBusy, setQaBusy] = useState(false);
  const [qaError, setQaError] = useState<string | null>(null);

  // Build & SSE state
  const [buildModes, setBuildModes] = useState<
    Array<{
      id: string;
      label: string;
      license: string;
      enabled: boolean;
      credits: number;
      requires_bundle: boolean;
      status?: string;
    }>
  >([]);
  const [selectedBuildMode, setSelectedBuildMode] = useState<string>('single_lam');
  const [uploadPct, setUploadPct] = useState<number | null>(null);
  const [uploadVia, setUploadVia] = useState<'presigned' | 'direct' | null>(null);
  const [buildJobId, setBuildJobId] = useState<string | null>(null);
  const [buildStage, setBuildStage] = useState<string | null>(null);
  const [buildProgress, setBuildProgress] = useState(0);
  const [buildError, setBuildError] = useState<string | null>(null);
  const [building, setBuilding] = useState(false);
  const trackingJobIdRef = useRef<string | null>(null);

  // Avatar metadata & server-backed versions
  const [activeAvatarId, setActiveAvatarId] = useState<string | null>(null);
  const [fallbackGlbFromApi, setFallbackGlbFromApi] = useState<string | null>(null);
  const [versions, setVersions] = useState<AvatarVersionItem[]>([]);
  const [versionsLoading, setVersionsLoading] = useState(false);
  const [selectedVersionId, setSelectedVersionId] = useState<string | null>(null);
  const [publishingId, setPublishingId] = useState<string | null>(null);
  const [publishNotice, setPublishNotice] = useState<{ ok: boolean; text: string } | null>(null);

  // Interactive ARKit preview sliders & camera controls
  const [framing, setFraming] = useState<FramingMode>('portrait');
  const [rendererChoice, setRendererChoice] = useState<'auto' | RendererKind>('auto');
  const [previewSceneId, setPreviewSceneId] = useState<SceneId>('warm_atelier');
  const [showPreviewTelemetry, setShowPreviewTelemetry] = useState(false);
  const [resetViewSignal, setResetViewSignal] = useState(0);
  const [expressions, setExpressions] = useState<ExpressionState>({
    jawOpen: 0,
    smile: 0,
    blink: 0,
    browUp: 0,
  });
  const expressionsRef = useRef<ExpressionState>(expressions);
  expressionsRef.current = expressions;

  const wasmAnimatorRef = useRef<TwinAnimator | null>(null);
  const videoRef = useRef<HTMLVideoElement | null>(null);
  const streamRef = useRef<MediaStream | null>(null);
  const qaTimerRef = useRef<ReturnType<typeof setInterval> | null>(null);
  const qaInFlightRef = useRef(false);
  const sseAbortRef = useRef<AbortController | null>(null);
  const uploadAbortRef = useRef<AbortController | null>(null);
  const prevPhotoUrlRef = useRef<string | null>(null);
  const mountedRef = useRef(true);
  const activeTabRef = useRef<'lam' | 'avaturn'>('lam');
  const cameraReqIdRef = useRef(0);
  const fileReqIdRef = useRef(0);
  activeTabRef.current = activeTab;

  // Stable AnimatorHandle wrapper applying manual slider overrides onto out60
  const previewAnimator = useMemo<AnimatorHandle>(() => {
    return {
      tick(nowMs: number, out60: Float32Array) {
        if (wasmAnimatorRef.current) {
          wasmAnimatorRef.current.tick(nowMs, out60);
        } else {
          out60.fill(0);
        }
        const expr = expressionsRef.current;
        if (IDX_JAW_OPEN >= 0) out60[IDX_JAW_OPEN] = expr.jawOpen;
        if (IDX_SMILE_LEFT >= 0) out60[IDX_SMILE_LEFT] = expr.smile;
        if (IDX_SMILE_RIGHT >= 0) out60[IDX_SMILE_RIGHT] = expr.smile;
        if (IDX_EYE_BLINK_LEFT >= 0) out60[IDX_EYE_BLINK_LEFT] = expr.blink;
        if (IDX_EYE_BLINK_RIGHT >= 0) out60[IDX_EYE_BLINK_RIGHT] = expr.blink;
        if (IDX_BROW_INNER_UP >= 0) out60[IDX_BROW_INNER_UP] = expr.browUp;
      },
      set_mode(mode: number) {
        wasmAnimatorRef.current?.set_mode(mode);
      },
      set_gaze_target(x: number, y: number) {
        wasmAnimatorRef.current?.set_gaze_target(x, y);
      },
      set_reduced_motion(enabled: boolean) {
        wasmAnimatorRef.current?.set_reduced_motion(enabled);
      },
      set_mood(mood: string, intensity: number) {
        wasmAnimatorRef.current?.set_mood(mood, intensity);
      },
    };
  }, []);

  useEffect(() => {
    let cancelled = false;
    void loadTwinCore()
      .then((core) => {
        if (cancelled) return;
        const anim = new core.Animator(42);
        wasmAnimatorRef.current = anim;
      })
      .catch(() => {
        // Preview sliders continue working with pure JS ARKit frame output.
      });
    return () => {
      cancelled = true;
      if (wasmAnimatorRef.current) {
        wasmAnimatorRef.current.free();
        wasmAnimatorRef.current = null;
      }
    };
  }, []);

  useEffect(() => {
    let cancelled = false;
    void api.avatars
      .modes()
      .then((res) => {
        if (cancelled || !res.data?.modes) return;
        setBuildModes(res.data.modes);
        setSelectedBuildMode((prev) => {
          const current = res.data!.modes.find((m) => m.id === prev);
          if (current && current.enabled !== false && current.status !== 'coming_soon') {
            return prev;
          }
          const firstReady = res.data!.modes.find(
            (m) => m.enabled !== false && m.status !== 'coming_soon'
          );
          return firstReady?.id ?? prev;
        });
      })
      .catch(() => {
        // Leave build mode selector empty if capability endpoint is unreachable.
      });
    return () => {
      cancelled = true;
    };
  }, []);

  const userId = user?.id ?? null;

  useEffect(() => {
    if (!isLoaded || !userId) return;
    let cancelled = false;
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
    })();
    return () => {
      cancelled = true;
    };
  }, [isLoaded, userId, getToken]);

  const loadAvatarState = useCallback(
    async (targetHandle: string, preferredVersionId?: string) => {
      if (!targetHandle || !userId) return;
      const token = await getToken();
      if (!token || !mountedRef.current) return;

      setVersionsLoading(true);
      const res = await api.avatars.versions(targetHandle, token);
      if (!mountedRef.current) return;
      setVersionsLoading(false);

      if (res.data) {
        setActiveAvatarId(res.data.active_avatar_id);
        setFallbackGlbFromApi(res.data.fallback_glb_url);
        setVersions(res.data.versions);
        setSelectedVersionId((prev) => {
          if (preferredVersionId && res.data!.versions.some((v) => v.id === preferredVersionId)) {
            return preferredVersionId;
          }
          if (prev && res.data!.versions.some((v) => v.id === prev)) {
            return prev;
          }
          return res.data!.active_avatar_id ?? res.data!.versions[0]?.id ?? null;
        });
      }
    },
    [userId, getToken]
  );

  useEffect(() => {
    if (isLoaded && userId && handle) {
      void loadAvatarState(handle);
    }
  }, [isLoaded, userId, handle, loadAvatarState]);

  const stopCamera = useCallback(() => {
    cameraReqIdRef.current += 1;
    if (qaTimerRef.current) {
      clearInterval(qaTimerRef.current);
      qaTimerRef.current = null;
    }
    if (streamRef.current) {
      streamRef.current.getTracks().forEach((t) => t.stop());
      streamRef.current = null;
    }
    if (videoRef.current) {
      videoRef.current.srcObject = null;
    }
    setCameraActive(false);
  }, []);

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
      fileReqIdRef.current += 1;
      stopCamera();
      sseAbortRef.current?.abort();
      uploadAbortRef.current?.abort();
      disposeFaceLandmarker();
      if (prevPhotoUrlRef.current) URL.revokeObjectURL(prevPhotoUrlRef.current);
    };
  }, [stopCamera]);

  const startCamera = useCallback(async () => {
    setCameraError(null);
    setQaError(null);
    setQaResult(null);
    setPhotoBlob(null);
    fileReqIdRef.current += 1;
    if (prevPhotoUrlRef.current) {
      URL.revokeObjectURL(prevPhotoUrlRef.current);
      prevPhotoUrlRef.current = null;
    }
    setPhotoPreviewUrl(null);
    const reqId = ++cameraReqIdRef.current;

    try {
      const stream = await navigator.mediaDevices.getUserMedia({
        video: {
          facingMode: 'user',
          width: { ideal: 1280 },
          height: { ideal: 1280 },
        },
        audio: false,
      });
      if (!mountedRef.current || reqId !== cameraReqIdRef.current || activeTabRef.current !== 'lam') {
        stream.getTracks().forEach((t) => t.stop());
        return;
      }
      streamRef.current = stream;
      if (videoRef.current) {
        videoRef.current.srcObject = stream;
        await videoRef.current.play();
      }
      if (!mountedRef.current || reqId !== cameraReqIdRef.current || activeTabRef.current !== 'lam') {
        stopCamera();
        return;
      }
      setCameraActive(true);

      qaTimerRef.current = setInterval(() => {
        const video = videoRef.current;
        if (!video || video.readyState < 2 || qaInFlightRef.current) return;
        qaInFlightRef.current = true;
        void analyzeVideoFrame(video, performance.now())
          .then((res) => {
            if (!mountedRef.current || reqId !== cameraReqIdRef.current) return;
            setQaResult(res);
            setQaError(null);
          })
          .catch((err) => {
            if (!mountedRef.current || reqId !== cameraReqIdRef.current) return;
            setQaError(err instanceof Error ? err.message : 'Face QA model failed to load.');
          })
          .finally(() => {
            qaInFlightRef.current = false;
          });
      }, 280);
    } catch (err) {
      if (!mountedRef.current || reqId !== cameraReqIdRef.current) return;
      stopCamera();
      setCameraError(
        err instanceof Error
          ? err.message
          : 'Camera permission denied. Upload a sharp frontal photo instead.'
      );
    }
  }, [stopCamera]);

  const captureFromCamera = useCallback(async () => {
    const video = videoRef.current;
    if (!video || video.videoWidth <= 0) return;

    const canvas = document.createElement('canvas');
    canvas.width = video.videoWidth;
    canvas.height = video.videoHeight;
    const ctx = canvas.getContext('2d');
    if (!ctx) return;
    ctx.drawImage(video, 0, 0, canvas.width, canvas.height);

    const blob = await new Promise<Blob | null>((resolve) =>
      canvas.toBlob((b) => resolve(b), 'image/jpeg', 0.94)
    );
    if (!blob) return;

    if (prevPhotoUrlRef.current) URL.revokeObjectURL(prevPhotoUrlRef.current);
    const url = URL.createObjectURL(blob);
    prevPhotoUrlRef.current = url;

    stopCamera();
    setPhotoBlob(blob);
    setPhotoMime('image/jpeg');
    setPhotoPreviewUrl(url);

    const reqId = ++fileReqIdRef.current;
    setQaBusy(true);
    setQaError(null);
    try {
      const res = await analyzeFaceImage(canvas);
      if (!mountedRef.current || reqId !== fileReqIdRef.current) return;
      setQaResult(res);
    } catch (err) {
      if (!mountedRef.current || reqId !== fileReqIdRef.current) return;
      setQaError(err instanceof Error ? err.message : 'Failed to evaluate captured photo.');
    } finally {
      if (mountedRef.current && reqId === fileReqIdRef.current) {
        setQaBusy(false);
      }
    }
  }, [stopCamera]);

  const handleFileSelected = useCallback(
    async (file: File | null) => {
      if (!file) return;
      stopCamera();
      setBuildError(null);
      setQaError(null);

      const mime = file.type.toLowerCase();
      if (!ALLOWED_MIME_TYPES.has(mime)) {
        setQaError('Only JPEG, PNG, or WebP photos are supported.');
        return;
      }
      if (file.size <= 0 || file.size > MAX_PHOTO_BYTES) {
        setQaError('Photo must be smaller than 10 MB.');
        return;
      }

      const reqId = ++fileReqIdRef.current;
      if (prevPhotoUrlRef.current) URL.revokeObjectURL(prevPhotoUrlRef.current);
      const url = URL.createObjectURL(file);
      prevPhotoUrlRef.current = url;

      setPhotoBlob(file);
      setPhotoMime(mime as 'image/jpeg' | 'image/png' | 'image/webp');
      setPhotoPreviewUrl(url);
      setQaResult(null);

      setQaBusy(true);
      try {
        const img = new Image();
        img.src = url;
        await new Promise<void>((resolve, reject) => {
          img.onload = () => resolve();
          img.onerror = () => reject(new Error('Could not decode image file.'));
        });
        if (!mountedRef.current || reqId !== fileReqIdRef.current) {
          return;
        }
        const res = await analyzeFaceImage(img);
        if (!mountedRef.current || reqId !== fileReqIdRef.current) {
          return;
        }
        setQaResult(res);
      } catch (err) {
        if (!mountedRef.current || reqId !== fileReqIdRef.current) return;
        setQaError(err instanceof Error ? err.message : 'Face QA failed on this image.');
      } finally {
        if (mountedRef.current && reqId === fileReqIdRef.current) {
          setQaBusy(false);
        }
      }
    },
    [stopCamera]
  );

  const resetPhoto = useCallback(() => {
    fileReqIdRef.current += 1;
    if (prevPhotoUrlRef.current) {
      URL.revokeObjectURL(prevPhotoUrlRef.current);
      prevPhotoUrlRef.current = null;
    }
    setPhotoBlob(null);
    setPhotoPreviewUrl(null);
    setQaResult(null);
    setQaError(null);
    setQaBusy(false);
    setUploadPct(null);
    setBuildError(null);
  }, []);

  const trackBuildJob = useCallback(
    async (jobId: string, targetHandle: string, avatarId?: string) => {
      if (trackingJobIdRef.current === jobId) return;
      trackingJobIdRef.current = jobId;
      writeStoredFaceJob(targetHandle, { jobId, ...(avatarId ? { avatarId } : {}) });
      setBuilding(true);
      setBuildJobId(jobId);
      setBuildError(null);

      sseAbortRef.current?.abort();
      const sseAc = new AbortController();
      sseAbortRef.current = sseAc;

      try {
        await api.jobs.track(
          jobId,
          (ev: JobStreamEvent) => {
            if (!mountedRef.current) return;
            if (ev.type === 'stage') {
              setBuildStage(ev.stage);
            } else if (ev.type === 'progress') {
              setBuildStage(ev.stage);
              setBuildProgress(Math.round(ev.progress * 100));
            } else if (ev.type === 'done') {
              writeStoredFaceJob(targetHandle, null);
              setBuildStage('completed');
              setBuildProgress(100);
              void loadAvatarState(targetHandle, avatarId);
            } else if (ev.type === 'error') {
              writeStoredFaceJob(targetHandle, null);
              setBuildStage('failed');
              setBuildError(ev.error_hint || ev.error || '3D head generation failed.');
              void loadAvatarState(targetHandle);
            }
          },
          sseAc.signal,
          { getToken }
        );
      } catch (err) {
        if (err instanceof Error && err.name === 'AbortError') return;
        setBuildStage('failed');
        setBuildError(err instanceof Error ? err.message : 'Face build tracking interrupted.');
      } finally {
        if (trackingJobIdRef.current === jobId) {
          trackingJobIdRef.current = null;
        }
        if (mountedRef.current) {
          setBuilding(false);
          void loadAvatarState(targetHandle, avatarId);
        }
      }
    },
    [getToken, loadAvatarState]
  );

  useEffect(() => {
    if (!isLoaded || !userId || !handle) return;
    const stored = readStoredFaceJob(handle);
    if (stored?.jobId) {
      void trackBuildJob(stored.jobId, handle, stored.avatarId);
      return;
    }
    const inflight = versions.find(
      (v) => (v.status === 'queued' || v.status === 'building') && v.job_id
    );
    if (inflight?.job_id && !trackingJobIdRef.current) {
      void trackBuildJob(inflight.job_id, handle, inflight.id);
    }
  }, [isLoaded, userId, handle, versions, trackBuildJob]);

  const selectedModeInfo = buildModes.find((m) => m.id === selectedBuildMode) ?? null;
  const isSelectedModeDisabled = Boolean(
    selectedModeInfo &&
      (selectedModeInfo.enabled === false || selectedModeInfo.status === 'coming_soon')
  );

  const triggerUploadAndBuild = useCallback(async () => {
    if (!photoBlob || !qaResult?.ok) return;
    if (isSelectedModeDisabled) {
      setBuildError(
        `${selectedModeInfo?.label ?? 'This pipeline'} is coming soon and cannot be submitted yet.`
      );
      return;
    }
    if (!handle) {
      setBuildError('Your persona handle is still loading or missing. Set your handle above or finish onboarding.');
      return;
    }
    const token = await getToken();
    if (!token) {
      setBuildError('Session expired. Sign in again to build your 3D head.');
      return;
    }

    uploadAbortRef.current?.abort();
    const uploadAc = new AbortController();
    uploadAbortRef.current = uploadAc;

    setBuilding(true);
    setBuildError(null);
    setPublishNotice(null);
    setBuildStage('uploading_photo');
    setBuildProgress(5);
    setUploadPct(0);
    setUploadVia(null);

    try {
      const uploaded = await uploadAvatarPhotoWithFallback(
        handle,
        photoBlob,
        photoMime,
        token,
        (pct) => setUploadPct(pct),
        uploadAc.signal
      );
      setUploadVia(uploaded.via);

      setBuildStage('queued');
      setBuildProgress(12);
      const buildRes = await api.avatars.build(
        {
          handle,
          photo_key: uploaded.photo_key,
          mode: selectedBuildMode,
        },
        token
      );
      if (buildRes.error || !buildRes.data) {
        throw new Error(buildRes.error || 'Avatar build failed to start.');
      }

      const { job_id: jobId, avatar_id: avatarId } = buildRes.data;
      setBuildJobId(jobId);
      void loadAvatarState(handle, avatarId);
      await trackBuildJob(jobId, handle, avatarId);
    } catch (err) {
      if (err instanceof Error && err.name === 'AbortError') return;
      setBuildStage('failed');
      setBuildError(err instanceof Error ? err.message : 'Face build failed.');
      setBuilding(false);
    }
  }, [
    photoBlob,
    handle,
    qaResult,
    photoMime,
    selectedBuildMode,
    isSelectedModeDisabled,
    selectedModeInfo,
    getToken,
    loadAvatarState,
    trackBuildJob,
  ]);

  const handlePublish = useCallback(
    async (avatarId: string) => {
      const token = await getToken();
      if (!token) {
        setPublishNotice({ ok: false, text: 'Sign in again to publish an avatar.' });
        return;
      }
      setPublishingId(avatarId);
      setPublishNotice(null);
      const res = await api.avatars.publish(avatarId, token);
      setPublishingId(null);

      if (res.error || !res.data) {
        setPublishNotice({ ok: false, text: res.error || 'Publish failed.' });
        return;
      }
      setPublishNotice({ ok: true, text: `Published v${res.data.version} live to @${res.data.handle}.` });
      void loadAvatarState(handle);
    },
    [getToken, handle, loadAvatarState]
  );

  const handleSaveLocalGlb = useCallback(
    async (blob: Blob, fileName: string) => {
      if (!handle) {
        throw new Error('Set your persona handle before saving a fallback GLB.');
      }
      const token = await getToken();
      if (!token) {
        throw new Error('Session expired. Sign in again to save your GLB.');
      }
      const form = new FormData();
      form.append('handle', handle);
      form.append('file', blob, fileName);
      const apiBase = process.env.NEXT_PUBLIC_API_URL || '';
      const res = await fetch(`${apiBase}/api/avatars/upload-glb`, {
        method: 'POST',
        headers: { Authorization: `Bearer ${token}` },
        body: form,
      });
      if (!res.ok) {
        throw new Error((await res.text().catch(() => '')) || `HTTP ${res.status}`);
      }
      const payload = (await res.json()) as { avatar_glb_url?: string };
      if (payload.avatar_glb_url) {
        setFallbackGlbFromApi(payload.avatar_glb_url);
      }
      setPublishNotice({ ok: true, text: 'Saved self-hosted ARKit-52 fallback GLB.' });
      void loadAvatarState(handle);
    },
    [handle, getToken, loadAvatarState]
  );

  const handleAvaturnExported = useCallback(
    async (exportedUrl: string) => {
      if (!handle) return;
      const token = await getToken();
      const res = await api.updatePersona(handle, { avatar_glb_url: exportedUrl }, token);
      if (res.error) {
        setPublishNotice({ ok: false, text: `Failed to save fallback GLB: ${res.error}` });
      } else {
        setPublishNotice({ ok: true, text: 'Saved fallback Avaturn GLB mesh URL.' });
        void loadAvatarState(handle);
      }
    },
    [handle, getToken, loadAvatarState]
  );

  const activeVersion = versions.find((v) => v.id === activeAvatarId) ?? null;
  const selectedVersion = versions.find((v) => v.id === selectedVersionId) ?? null;
  const fallbackGlbUrl = fallbackGlbFromApi || DEFAULT_FALLBACK_GLB;

  const previewAsset: AvatarAsset = useMemo(() => {
    if (selectedVersion?.url) {
      return {
        kind: selectedVersion.kind,
        url: selectedVersion.url,
        ...(selectedVersion.iris_url ? { irisUrl: selectedVersion.iris_url } : {}),
        ...(selectedVersion.preview_url ? { previewUrl: selectedVersion.preview_url } : {}),
      };
    }
    if (activeVersion?.url) {
      return {
        kind: activeVersion.kind,
        url: activeVersion.url,
        ...(activeVersion.iris_url ? { irisUrl: activeVersion.iris_url } : {}),
        ...(activeVersion.preview_url ? { previewUrl: activeVersion.preview_url } : {}),
      };
    }
    return {
      kind: 'glb',
      url: fallbackGlbUrl,
    };
  }, [selectedVersion, activeVersion, fallbackGlbUrl]);

  const qaChecks = qaResult
    ? [
        {
          key: 'singleFace',
          label: 'Single Face',
          value: qaResult.checks.singleFace ? '1 FACE' : 'FAIL',
          pass: qaResult.checks.singleFace,
        },
        {
          key: 'yaw',
          label: 'Yaw (< ±10°)',
          value: `${qaResult.checks.yawDeg.toFixed(1)}°`,
          pass: qaResult.checks.singleFace && Math.abs(qaResult.checks.yawDeg) < FACE_QA_THRESHOLDS.maxAngleDeg,
        },
        {
          key: 'pitch',
          label: 'Pitch (< ±10°)',
          value: `${qaResult.checks.pitchDeg.toFixed(1)}°`,
          pass: qaResult.checks.singleFace && Math.abs(qaResult.checks.pitchDeg) < FACE_QA_THRESHOLDS.maxAngleDeg,
        },
        {
          key: 'roll',
          label: 'Roll (< ±10°)',
          value: `${qaResult.checks.rollDeg.toFixed(1)}°`,
          pass: qaResult.checks.singleFace && Math.abs(qaResult.checks.rollDeg) < FACE_QA_THRESHOLDS.maxAngleDeg,
        },
        {
          key: 'sharpness',
          label: 'Sharpness (>= 80)',
          value: qaResult.checks.sharpness.toFixed(0),
          pass: qaResult.checks.singleFace && qaResult.checks.sharpness >= FACE_QA_THRESHOLDS.minSharpness,
        },
        {
          key: 'exposure',
          label: 'Exposure (70–210)',
          value: qaResult.checks.exposure.toFixed(0),
          pass:
            qaResult.checks.singleFace &&
            qaResult.checks.exposure >= FACE_QA_THRESHOLDS.minExposure &&
            qaResult.checks.exposure <= FACE_QA_THRESHOLDS.maxExposure,
        },
        {
          key: 'eyeOpenness',
          label: 'Eyes Open (>= 45%)',
          value: `${Math.round(qaResult.checks.eyeOpenness * 100)}%`,
          pass:
            qaResult.checks.singleFace &&
            qaResult.checks.eyeOpenness >= FACE_QA_THRESHOLDS.minEyeOpenness,
        },
      ]
    : [];

  const passCount = qaChecks.filter((c) => c.pass).length;
  const allQaPass = Boolean(qaResult?.ok);
  const reticleStroke = allQaPass
    ? 'var(--state-live)'
    : qaResult
      ? 'var(--state-warn)'
      : 'var(--border-strong)';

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
          <h1 className="text-xl font-semibold">Sign in to open Face Studio</h1>
          <p className="text-xs text-ink-secondary">
            Uploading frontal portraits and publishing versioned 3D heads require a creator session.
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
      <Sidebar active="face" handle={handle || null} email={email} />

      <div className="flex-1 min-w-0">
        {/* Top Bar */}
        <header className="border-b border-hairline bg-void px-6 py-4">
          <div className="mx-auto flex max-w-6xl flex-wrap items-center justify-between gap-4">
            <div>
              <div className="caliper-label">Operate / Face Studio</div>
              <h1 className="mt-1 flex items-center gap-2 text-xl font-semibold tracking-tight text-ink-primary">
                <Camera className="w-4 h-4 text-signal shrink-0" />
                <span>3D Head &amp; Gaussian Builder</span>
              </h1>
            </div>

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
                aria-label="Persona handle"
                value={handleInput}
                onChange={(e) => setHandleInput(e.target.value)}
                className="w-28 rounded-badge border border-hairline bg-well px-2 py-1 font-mono text-xs text-ink-primary focus:border-signal focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-signal"
              />
              <button type="submit" className="caliper-btn-ghost !px-2.5 !py-1 !text-[11px]">
                Set
              </button>
            </form>
          </div>
        </header>

        <main className="mx-auto max-w-6xl px-6 py-6 space-y-6">
        {/* Mode Switch Tabs */}
        <div className="flex flex-wrap items-center justify-between gap-4">
          <div className="inline-flex border border-hairline bg-chassis p-1 rounded-control gap-1">
            <button
              type="button"
              onClick={() => setActiveTab('lam')}
              className={cn(
                'px-4 py-1.5 rounded-badge font-mono text-[11px] uppercase tracking-[0.06em] transition-colors',
                activeTab === 'lam'
                  ? 'bg-signal text-signal-ink font-semibold'
                  : 'text-ink-secondary hover:text-ink-primary hover:bg-raised'
              )}
            >
              Gaussian Head (LAM)
            </button>
            <button
              type="button"
              onClick={() => {
                stopCamera();
                setActiveTab('avaturn');
              }}
              className={cn(
                'px-4 py-1.5 rounded-badge font-mono text-[11px] uppercase tracking-[0.06em] transition-colors',
                activeTab === 'avaturn'
                  ? 'bg-signal text-signal-ink font-semibold'
                  : 'text-ink-secondary hover:text-ink-primary hover:bg-raised'
              )}
            >
              Fallback Mesh (Local GLB)
            </button>
          </div>

          <div className="font-mono text-[11px] uppercase tracking-[0.08em] text-ink-muted">
            LIVE VERSION:{' '}
            <span className="text-ink-primary">
              {activeVersion ? `v${activeVersion.version} (${activeVersion.kind})` : 'FALLBACK GLB'}
            </span>
          </div>
        </div>

        {publishNotice && (
          <div
            className={cn(
              'rounded-control border px-4 py-3 text-xs flex items-center gap-2',
              publishNotice.ok
                ? 'border-state-live bg-[color-mix(in_srgb,var(--state-live)_10%,transparent)] text-state-live'
                : 'border-state-error bg-[color-mix(in_srgb,var(--state-error)_10%,transparent)] text-state-error'
            )}
          >
            {publishNotice.ok ? (
              <CheckCircle2 className="w-4 h-4 shrink-0" />
            ) : (
              <AlertTriangle className="w-4 h-4 shrink-0" />
            )}
            <span>{publishNotice.text}</span>
          </div>
        )}

        {activeTab === 'lam' && buildModes.length > 0 && (
          <div className="flex flex-wrap items-center gap-2">
            {buildModes.map((mode) => {
              const disabled = mode.enabled === false || mode.status === 'coming_soon';
              const active = selectedBuildMode === mode.id && !disabled;
              return (
                <button
                  key={mode.id}
                  type="button"
                  disabled={disabled}
                  aria-pressed={active}
                  onClick={() => setSelectedBuildMode(mode.id)}
                  className={cn(
                    'inline-flex items-center gap-2 rounded-control border px-3 py-1.5 font-mono text-[11px] transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-signal',
                    disabled
                      ? 'cursor-not-allowed border-hairline bg-well text-ink-muted opacity-75'
                      : active
                        ? 'border-signal bg-[color-mix(in_srgb,var(--accent-signal)_10%,transparent)] text-ink-primary'
                        : 'border-hairline bg-chassis text-ink-secondary hover:border-strong hover:text-ink-primary'
                  )}
                >
                  <span>{mode.label}</span>
                  {disabled ? (
                    <span className="rounded-badge border border-hairline bg-raised px-1.5 py-0.5 text-[9px] uppercase tracking-[0.06em] text-ink-muted">
                      Coming soon
                    </span>
                  ) : (
                    <span className="tabular-nums text-[10px] text-ink-muted">
                      {mode.credits} cr
                    </span>
                  )}
                </button>
              );
            })}
          </div>
        )}

        {activeTab === 'avaturn' ? (
          <div className="space-y-4">
            <LocalGlbCreator handle={handle} onSaveGlbBlob={handleSaveLocalGlb} />
            <AvaturnCreator onAvatarExported={handleAvaturnExported} />
          </div>
        ) : (
          <div className="grid grid-cols-1 lg:grid-cols-12 gap-6 items-start">
            {/* LEFT: Capture + MediaPipe QA + Build Pipeline */}
            <section className="lg:col-span-6 space-y-4">
              <div className="flex items-center justify-between gap-3">
                <div className="inline-flex border border-hairline bg-chassis p-1 rounded-control gap-1">
                  <button
                    type="button"
                    onClick={() => {
                      resetPhoto();
                      setSourceMode('camera');
                    }}
                    className={cn(
                      'inline-flex items-center gap-1.5 px-3 py-1.5 rounded-badge font-mono text-[11px] uppercase tracking-[0.06em]',
                      sourceMode === 'camera'
                        ? 'bg-raised text-ink-primary border border-strong'
                        : 'text-ink-muted hover:text-ink-secondary'
                    )}
                  >
                    <Camera className="w-3.5 h-3.5" /> Camera
                  </button>
                  <button
                    type="button"
                    onClick={() => {
                      stopCamera();
                      resetPhoto();
                      setSourceMode('file');
                    }}
                    className={cn(
                      'inline-flex items-center gap-1.5 px-3 py-1.5 rounded-badge font-mono text-[11px] uppercase tracking-[0.06em]',
                      sourceMode === 'file'
                        ? 'bg-raised text-ink-primary border border-strong'
                        : 'text-ink-muted hover:text-ink-secondary'
                    )}
                  >
                    <ImageIcon className="w-3.5 h-3.5" /> File Upload
                  </button>
                </div>

                {qaResult && (
                  <span
                    className="inline-flex items-center gap-1.5 font-mono text-[11px] uppercase tracking-[0.08em]"
                    style={{ color: allQaPass ? 'var(--state-live)' : 'var(--state-warn)' }}
                  >
                    {allQaPass ? (
                      <>
                        <CheckCircle2 className="w-3.5 h-3.5" /> {qaChecks.length}/{qaChecks.length} QA PASS
                      </>
                    ) : (
                      <>
                        <AlertTriangle className="w-3.5 h-3.5" /> {passCount}/{qaChecks.length} QA
                      </>
                    )}
                  </span>
                )}
              </div>

              {/* Viewfinder / Reticle */}
              <ReticleFrame
                active={allQaPass || cameraActive}
                className="overflow-hidden border bg-void transition-colors duration-150"
                style={{
                  borderColor: allQaPass ? 'var(--state-live)' : 'var(--border-hairline)',
                }}
              >
                <div className="relative aspect-[4/5] w-full bg-well caliper-dot-grid flex items-center justify-center overflow-hidden">
                  {/* Live video element */}
                  <video
                    ref={videoRef}
                    playsInline
                    muted
                    className={cn(
                      'absolute inset-0 h-full w-full object-cover scale-x-[-1]',
                      cameraActive && !photoPreviewUrl ? 'opacity-100' : 'opacity-0 pointer-events-none'
                    )}
                  />

                  {/* Captured / uploaded photo */}
                  {photoPreviewUrl && (
                    // eslint-disable-next-line @next/next/no-img-element
                    <img
                      src={photoPreviewUrl}
                      alt="Face QA preview"
                      className="absolute inset-0 h-full w-full object-cover"
                    />
                  )}

                  {/* Calibrated Oval Reticle Overlay turning #78C864 when all 6 checks pass */}
                  {(cameraActive || photoPreviewUrl) && (
                    <svg
                      viewBox="0 0 400 500"
                      className="pointer-events-none absolute inset-0 h-full w-full"
                      aria-hidden="true"
                    >
                      <ellipse
                        cx="200"
                        cy="235"
                        rx="112"
                        ry="148"
                        fill="none"
                        stroke={reticleStroke}
                        strokeWidth={allQaPass ? '3' : '2'}
                        strokeDasharray={allQaPass ? undefined : '8 6'}
                      />
                      <line x1="200" y1="70" x2="200" y2="87" stroke={reticleStroke} strokeWidth="2" />
                      <line x1="200" y1="383" x2="200" y2="400" stroke={reticleStroke} strokeWidth="2" />
                      <line x1="72" y1="235" x2="88" y2="235" stroke={reticleStroke} strokeWidth="2" />
                      <line x1="312" y1="235" x2="328" y2="235" stroke={reticleStroke} strokeWidth="2" />
                    </svg>
                  )}

                  {/* Idle placeholder */}
                  {!cameraActive && !photoPreviewUrl && (
                    <div className="p-6 text-center space-y-4">
                      {sourceMode === 'camera' ? (
                        <>
                          <div className="caliper-label">FRONTLIT · NEUTRAL EXPRESSION</div>
                          <button
                            type="button"
                            onClick={() => void startCamera()}
                            className="caliper-btn-signal"
                          >
                            <Camera className="w-4 h-4" /> Enable Camera
                          </button>
                        </>
                      ) : (
                        <>
                          <div className="caliper-label">JPEG / PNG / WEBP · MAX 10 MB</div>
                          <label className="caliper-btn-signal cursor-pointer">
                            <Upload className="w-4 h-4" /> Choose Portrait
                            <input
                              type="file"
                              accept="image/jpeg,image/png,image/webp"
                              className="hidden"
                              onChange={(e) => void handleFileSelected(e.target.files?.[0] ?? null)}
                            />
                          </label>
                        </>
                      )}
                    </div>
                  )}

                  {qaBusy && (
                    <div className="absolute inset-0 bg-[color-mix(in_srgb,var(--bg-void)_70%,transparent)] flex items-center justify-center gap-2 font-mono text-xs text-ink-primary">
                      <Loader2 className="w-4 h-4 animate-spin text-signal" /> Running MediaPipe Face QA…
                    </div>
                  )}
                </div>
              </ReticleFrame>

              {/* Capture Controls */}
              <div className="flex flex-wrap items-center gap-2.5">
                {cameraActive && !photoPreviewUrl && (
                  <>
                    <button
                      type="button"
                      onClick={() => void captureFromCamera()}
                      className="caliper-btn-signal"
                    >
                      <Camera className="w-4 h-4" /> Capture Frame
                    </button>
                    <button type="button" onClick={stopCamera} className="caliper-btn-ghost">
                      <X className="w-4 h-4" /> Stop Camera
                    </button>
                  </>
                )}

                {photoPreviewUrl && (
                  <>
                    <button
                      type="button"
                      onClick={() => {
                        resetPhoto();
                        if (sourceMode === 'camera') void startCamera();
                      }}
                      className="caliper-btn-ghost"
                    >
                      <RefreshCw className="w-3.5 h-3.5" /> Retake
                    </button>
                    <button
                      type="button"
                      disabled={!qaResult?.ok || building || isSelectedModeDisabled}
                      onClick={() => void triggerUploadAndBuild()}
                      className="caliper-btn-signal"
                    >
                      {building ? (
                        <>
                          <Loader2 className="w-4 h-4 animate-spin" /> Building…
                        </>
                      ) : (
                        <>
                          <Cpu className="w-4 h-4" /> Build 3D Head
                        </>
                      )}
                    </button>
                  </>
                )}
              </div>

              {(cameraError || qaError || buildError) && (
                <div
                  role="alert"
                  className="rounded-control border border-state-error bg-[color-mix(in_srgb,var(--state-error)_10%,transparent)] px-3.5 py-2.5 text-xs text-state-error space-y-2"
                >
                  <div>{cameraError || qaError || buildError}</div>
                  {buildError && photoBlob && qaResult?.ok && !building && (
                    <button
                      type="button"
                      onClick={() => void triggerUploadAndBuild()}
                      className="caliper-btn-ghost !px-3 !py-1 !text-[11px]"
                    >
                      <RefreshCw className="w-3 h-3" /> Retry build with same photo
                    </button>
                  )}
                </div>
              )}

              {/* 6-Check Gate Matrix */}
              {qaResult && (
                <div className="caliper-panel p-4 space-y-3">
                  <div className="flex items-center justify-between">
                    <span className="caliper-label">MEDIAPIPE QA GATE</span>
                    <span
                      className="font-mono text-[11px] uppercase tracking-[0.08em]"
                      style={{ color: qaResult.ok ? 'var(--state-live)' : 'var(--state-warn)' }}
                    >
                      {qaResult.ok ? 'READY TO BUILD' : 'ADJUST FRAMING'}
                    </span>
                  </div>

                  <div className="grid grid-cols-2 sm:grid-cols-4 gap-2 font-mono text-[11px]">
                    {qaChecks.map((check) => (
                      <div
                        key={check.key}
                        className="rounded-badge border px-2.5 py-2 bg-well"
                        style={{
                          borderColor: check.pass ? 'var(--state-live)' : 'var(--border-hairline)',
                        }}
                      >
                        <div className="text-[10px] text-ink-muted uppercase">{check.label}</div>
                        <div
                          className="tabular-nums mt-0.5 font-semibold"
                          style={{ color: check.pass ? 'var(--state-live)' : 'var(--state-warn)' }}
                        >
                          {check.value}
                        </div>
                      </div>
                    ))}
                  </div>

                  {qaResult.warnings.length > 0 && (
                    <ul className="space-y-1 text-xs text-state-warn">
                      {qaResult.warnings.map((w) => (
                        <li key={w} className="flex items-start gap-2">
                          <AlertTriangle className="w-3.5 h-3.5 shrink-0 mt-0.5" />
                          <span>{w}</span>
                        </li>
                      ))}
                    </ul>
                  )}
                </div>
              )}

              {/* Upload & SSE Build Progress */}
              {(uploadPct !== null || buildStage) && (
                <div className="caliper-panel p-4 space-y-2.5">
                  <div className="flex items-center justify-between font-mono text-[11px] uppercase tracking-[0.06em]">
                    <span
                      className={
                        buildStage === 'completed'
                          ? 'text-state-live'
                          : buildStage === 'failed'
                            ? 'text-state-error'
                            : 'text-signal'
                      }
                    >
                      {buildStage ?? 'uploading'}
                      {uploadVia === 'direct' && buildStage === 'uploading_photo'
                        ? ' (direct fallback)'
                        : ''}
                    </span>
                    <span className="tabular-nums text-ink-muted">
                      {buildStage === 'uploading_photo' && uploadPct !== null
                        ? `${uploadPct}%`
                        : `${buildProgress}%`}
                    </span>
                  </div>
                  <div className="h-1.5 w-full bg-well overflow-hidden">
                    <div
                      className="h-full transition-[width] duration-150 ease-detent"
                      style={{
                        width: `${
                          buildStage === 'uploading_photo' && uploadPct !== null
                            ? uploadPct
                            : buildProgress
                        }%`,
                        backgroundColor:
                          buildStage === 'completed'
                            ? 'var(--state-live)'
                            : buildStage === 'failed'
                              ? 'var(--state-error)'
                              : 'var(--accent-signal)',
                      }}
                    />
                  </div>
                  <div className="flex flex-wrap gap-1">
                    {BUILD_STAGES.map((stage) => (
                      <span
                        key={stage}
                        className={cn(
                          'rounded-badge border px-1.5 py-0.5 font-mono text-[9px] uppercase tracking-[0.05em]',
                          buildStage === stage
                            ? 'border-signal text-signal bg-[color-mix(in_srgb,var(--accent-signal)_12%,transparent)]'
                            : 'border-hairline text-ink-muted'
                        )}
                      >
                        {stage}
                      </span>
                    ))}
                  </div>
                  {buildJobId && (
                    <div className="font-mono text-[10px] text-ink-muted truncate">
                      JOB {buildJobId}
                    </div>
                  )}
                </div>
              )}
            </section>

            {/* RIGHT: Interactive TwinStage Preview + ARKit Sliders + Publish/Rollback */}
            <aside className="lg:col-span-6 space-y-4">
              <div className="caliper-panel p-4 space-y-4">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div>
                    <div className="caliper-label">INTERACTIVE STAGE PREVIEW</div>
                    <h2 className="text-sm font-semibold mt-0.5">
                      {selectedVersion
                        ? `Version v${selectedVersion.version} (${selectedVersion.kind})`
                        : activeVersion
                          ? `Live v${activeVersion.version} (${activeVersion.kind})`
                          : 'Fallback GLB Preview'}
                    </h2>
                  </div>
                  <div className="flex items-center gap-1.5">
                    <button
                      type="button"
                      onClick={() => setResetViewSignal((n) => n + 1)}
                      className="caliper-btn-ghost !px-2.5 !py-1 !text-[11px]"
                    >
                      Reset View
                    </button>
                    <button
                      type="button"
                      onClick={() =>
                        setExpressions({ jawOpen: 0, smile: 0, blink: 0, browUp: 0 })
                      }
                      className="caliper-btn-ghost !px-2.5 !py-1 !text-[11px]"
                    >
                      Reset Pose
                    </button>
                  </div>
                </div>

                {/* Compact CALIPER preview toolbar */}
                <div className="flex flex-wrap items-center justify-between gap-2 rounded-control border border-hairline bg-well px-2.5 py-2">
                  <div className="flex items-center gap-1.5" role="group" aria-label="Camera framing">
                    <span className="font-mono text-[10px] uppercase tracking-[0.06em] text-ink-muted pr-1">
                      Framing
                    </span>
                    {(['portrait', 'bust'] as const).map((option) => (
                      <button
                        key={option}
                        type="button"
                        aria-pressed={framing === option}
                        onClick={() => setFraming(option)}
                        className={cn(
                          'rounded-badge border px-2 py-0.5 font-mono text-[10px] uppercase tracking-[0.06em] transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-signal',
                          framing === option
                            ? 'border-signal bg-[color-mix(in_srgb,var(--accent-signal)_12%,transparent)] text-ink-primary'
                            : 'border-hairline bg-chassis text-ink-muted hover:text-ink-primary'
                        )}
                      >
                        {option}
                      </button>
                    ))}
                  </div>

                  <div className="flex flex-wrap items-center gap-1.5" role="group" aria-label="Renderer backend">
                    <span className="font-mono text-[10px] uppercase tracking-[0.06em] text-ink-muted pr-1">
                      Renderer
                    </span>
                    {(['auto', 'mesh', 'splat'] as const).map((option) => (
                      <button
                        key={option}
                        type="button"
                        aria-pressed={rendererChoice === option}
                        onClick={() => setRendererChoice(option)}
                        className={cn(
                          'rounded-badge border px-2 py-0.5 font-mono text-[10px] uppercase tracking-[0.06em] transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-signal',
                          rendererChoice === option
                            ? 'border-signal bg-[color-mix(in_srgb,var(--accent-signal)_12%,transparent)] text-ink-primary'
                            : 'border-hairline bg-chassis text-ink-muted hover:text-ink-primary'
                        )}
                      >
                        {option}
                      </button>
                    ))}
                    <button
                      type="button"
                      onClick={() => {
                        resetRendererPreference();
                        setRendererChoice('auto');
                        setResetViewSignal((n) => n + 1);
                      }}
                      className="rounded-badge border border-hairline bg-chassis px-2 py-0.5 font-mono text-[10px] uppercase tracking-[0.06em] text-ink-secondary transition-colors hover:border-strong hover:text-ink-primary focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-signal"
                    >
                      Reset
                    </button>
                  </div>

                  <div className="flex w-full flex-wrap items-center justify-between gap-2 border-t border-hairline pt-2">
                    <label className="flex items-center gap-1.5">
                      <span className="font-mono text-[10px] uppercase tracking-[0.06em] text-ink-muted pr-1">
                        Lighting
                      </span>
                      <select
                        value={previewSceneId}
                        onChange={(e) => setPreviewSceneId(e.target.value as SceneId)}
                        className="rounded-badge border border-hairline bg-chassis px-2 py-0.5 font-mono text-[10px] text-ink-primary focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-signal"
                      >
                        {SCENES.map((scene) => (
                          <option key={scene.id} value={scene.id}>
                            {scene.label}
                          </option>
                        ))}
                      </select>
                    </label>
                    <button
                      type="button"
                      aria-pressed={showPreviewTelemetry}
                      onClick={() => setShowPreviewTelemetry((prev) => !prev)}
                      className={cn(
                        'rounded-badge border px-2 py-0.5 font-mono text-[10px] uppercase tracking-[0.06em] transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-signal',
                        showPreviewTelemetry
                          ? 'border-signal bg-[color-mix(in_srgb,var(--accent-signal)_12%,transparent)] text-ink-primary'
                          : 'border-hairline bg-chassis text-ink-muted hover:text-ink-primary'
                      )}
                    >
                      Telemetry {showPreviewTelemetry ? 'On' : 'Off'}
                    </button>
                  </div>
                </div>

                <TwinStage
                  asset={previewAsset}
                  fallbackGlbUrl={fallbackGlbUrl}
                  animator={previewAnimator}
                  energy={Math.max(expressions.jawOpen, expressions.smile * 0.6)}
                  mode="idle"
                  sceneId={previewSceneId}
                  showTelemetry={showPreviewTelemetry}
                  framing={framing}
                  rendererOverride={rendererChoice}
                  enableOrbit
                  resetViewSignal={resetViewSignal}
                  onResetRenderer={() => setRendererChoice('auto')}
                  alt="Avatar expression preview"
                />

                {/* ARKit Blendshape Sliders */}
                <div className="space-y-3 pt-2 border-t border-hairline">
                  <div className="flex items-center gap-2 caliper-label">
                    <Sliders className="w-3.5 h-3.5 text-signal" /> ARKit Expression Controls
                  </div>
                  <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                    {([
                      ['jawOpen', 'jawOpen'],
                      ['smile', 'smile'],
                      ['blink', 'blink'],
                      ['browUp', 'browUp'],
                    ] as const).map(([key, label]) => (
                      <label key={key} className="space-y-1.5 block">
                        <div className="flex items-center justify-between font-mono text-[11px]">
                          <span className="text-ink-secondary">{label}</span>
                          <span className="tabular-nums text-ink-muted">
                            {expressions[key].toFixed(2)}
                          </span>
                        </div>
                        <input
                          type="range"
                          min={0}
                          max={1}
                          step={0.01}
                          aria-label={label}
                          value={expressions[key]}
                          onChange={(e) =>
                            setExpressions((prev) => ({
                              ...prev,
                              [key]: Number(e.target.value),
                            }))
                          }
                          className="w-full h-1.5 bg-well rounded-full appearance-none cursor-pointer accent-[var(--accent-signal)]"
                        />
                      </label>
                    ))}
                  </div>
                </div>
              </div>

              {/* Phone Pairing Card */}
              <QrPairCard handle={handle} getToken={getToken} />

              {/* Version History: Publish / Rollback */}
              <div className="caliper-panel p-5 space-y-3">
                <div className="flex items-center justify-between">
                  <div>
                    <div className="caliper-label">RELEASES</div>
                    <h2 className="text-sm font-semibold mt-0.5 flex items-center gap-2">
                      <History className="w-4 h-4 text-signal" /> Publish &amp; Rollback
                    </h2>
                  </div>
                  <span className="font-mono text-[11px] text-ink-muted">
                    {versions.length} TOTAL
                  </span>
                </div>

                {versionsLoading ? (
                  <div className="flex items-center gap-2 text-xs font-mono text-ink-muted py-2">
                    <Loader2 className="w-3.5 h-3.5 animate-spin" /> Loading versions…
                  </div>
                ) : versions.length === 0 ? (
                  <div className="rounded-control border border-hairline bg-well p-3.5 text-xs text-ink-muted">
                    No built LAM versions yet for @{handle}. Build a head from a QA-passing photo to publish v1.
                  </div>
                ) : (
                  <div className="space-y-2 max-h-64 overflow-y-auto pr-1">
                    {versions.map((v) => {
                      const isLive = v.is_active || activeAvatarId === v.id;
                      const isSelected = selectedVersionId === v.id;
                      return (
                        <div
                          key={v.id}
                          className={cn(
                            'rounded-control border p-3 flex items-center justify-between gap-3 transition-colors',
                            isSelected ? 'border-signal bg-well' : 'border-hairline bg-well'
                          )}
                        >
                          <button
                            type="button"
                            onClick={() => setSelectedVersionId(v.id)}
                            className="text-left min-w-0 flex-1 space-y-0.5"
                          >
                            <div className="flex items-center gap-2">
                              <span className="font-mono text-xs font-semibold">v{v.version}</span>
                              <span className="font-mono text-[10px] uppercase tracking-[0.06em] px-1.5 py-0.5 rounded-badge border border-hairline bg-raised text-ink-secondary">
                                {v.kind}
                              </span>
                              {isLive && (
                                <span className="font-mono text-[10px] uppercase tracking-[0.06em] px-1.5 py-0.5 rounded-badge border border-state-live bg-[color-mix(in_srgb,var(--state-live)_12%,transparent)] text-state-live">
                                  LIVE
                                </span>
                              )}
                            </div>
                            <div className="text-[11px] text-ink-muted font-mono truncate">
                              {v.status} · {v.job_stage ? `${v.job_stage} · ` : ''}{v.id.slice(0, 8)}
                            </div>
                            {v.status === 'failed' && (v.error_hint || v.error_code) && (
                              <div className="text-[11px] text-state-error leading-snug pt-0.5">
                                {v.error_hint || v.error_code}
                              </div>
                            )}
                          </button>

                          <button
                            type="button"
                            disabled={v.status !== 'ready' || isLive || publishingId === v.id}
                            onClick={() => void handlePublish(v.id)}
                            className="caliper-btn-ghost !px-3 !py-1.5 !text-[11px] shrink-0"
                          >
                            {publishingId === v.id ? (
                              <Loader2 className="w-3.5 h-3.5 animate-spin" />
                            ) : isLive ? (
                              'Published'
                            ) : (
                              <>
                                <Rocket className="w-3 h-3" />
                                {activeVersion && v.version < activeVersion.version
                                  ? 'Rollback'
                                  : 'Publish'}
                              </>
                            )}
                          </button>
                        </div>
                      );
                    })}
                  </div>
                )}
              </div>
            </aside>
          </div>
        )}
        </main>
      </div>
    </div>
  );
}
