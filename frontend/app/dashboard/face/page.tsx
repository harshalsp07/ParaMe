'use client';

import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import Link from 'next/link';
import { useAuth, useUser } from '@/lib/auth-client';
import { AccountMenu } from '@/components/auth/AccountMenu';
import {
  AlertTriangle,
  ArrowLeft,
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
import { TwinStage, type AnimatorHandle } from '@/components/twin/TwinStage';
import AvaturnCreator from '@/components/AvaturnCreator';
import {
  api,
  uploadBlobWithProgress,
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

const DEFAULT_FALLBACK_GLB = 'https://models.readyplayer.me/64b58e72e1858a74e548ab09.glb';
const MAX_PHOTO_BYTES = 10 * 1024 * 1024;
const ALLOWED_MIME_TYPES = new Set(['image/jpeg', 'image/png', 'image/webp']);

const IDX_BROW_INNER_UP = ARKIT_NAMES.indexOf('browInnerUp');
const IDX_EYE_BLINK_LEFT = ARKIT_NAMES.indexOf('eyeBlinkLeft');
const IDX_EYE_BLINK_RIGHT = ARKIT_NAMES.indexOf('eyeBlinkRight');
const IDX_JAW_OPEN = ARKIT_NAMES.indexOf('jawOpen');
const IDX_SMILE_LEFT = ARKIT_NAMES.indexOf('mouthSmileLeft');
const IDX_SMILE_RIGHT = ARKIT_NAMES.indexOf('mouthSmileRight');

const BUILD_STAGES = [
  'queued',
  'downloading',
  'reconstructing',
  'optimizing',
  'uploading',
  'completed',
];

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
  const [uploadPct, setUploadPct] = useState<number | null>(null);
  const [buildJobId, setBuildJobId] = useState<string | null>(null);
  const [buildStage, setBuildStage] = useState<string | null>(null);
  const [buildProgress, setBuildProgress] = useState(0);
  const [buildError, setBuildError] = useState<string | null>(null);
  const [building, setBuilding] = useState(false);

  // Avatar metadata & server-backed versions
  const [activeAvatarId, setActiveAvatarId] = useState<string | null>(null);
  const [fallbackGlbFromApi, setFallbackGlbFromApi] = useState<string | null>(null);
  const [versions, setVersions] = useState<AvatarVersionItem[]>([]);
  const [versionsLoading, setVersionsLoading] = useState(false);
  const [selectedVersionId, setSelectedVersionId] = useState<string | null>(null);
  const [publishingId, setPublishingId] = useState<string | null>(null);
  const [publishNotice, setPublishNotice] = useState<{ ok: boolean; text: string } | null>(null);

  // Interactive ARKit preview sliders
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

  const triggerUploadAndBuild = useCallback(async () => {
    if (!photoBlob || !handle || !qaResult?.ok) return;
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

    try {
      const uploadReq = await api.avatars.createUpload(
        {
          handle,
          content_type: photoMime,
          content_length: photoBlob.size,
        },
        token
      );
      if (uploadReq.error || !uploadReq.data) {
        throw new Error(uploadReq.error || 'Failed to presign photo upload URL.');
      }

      await uploadBlobWithProgress(
        uploadReq.data.upload_url,
        photoBlob,
        photoMime,
        (pct) => setUploadPct(pct),
        uploadAc.signal
      );

      setBuildStage('queued');
      setBuildProgress(12);
      const buildRes = await api.avatars.build(
        {
          handle,
          photo_key: uploadReq.data.photo_key,
        },
        token
      );
      if (buildRes.error || !buildRes.data) {
        throw new Error(buildRes.error || 'Avatar build failed to start.');
      }

      const { job_id: jobId, avatar_id: avatarId } = buildRes.data;
      setBuildJobId(jobId);
      void loadAvatarState(handle, avatarId);

      sseAbortRef.current?.abort();
      const sseAc = new AbortController();
      sseAbortRef.current = sseAc;

      await api.jobs.streamEvents(
        jobId,
        (ev: JobStreamEvent) => {
          if (ev.type === 'stage') {
            setBuildStage(ev.stage);
          } else if (ev.type === 'progress') {
            setBuildStage(ev.stage);
            setBuildProgress(Math.round(ev.progress * 100));
          } else if (ev.type === 'done') {
            setBuildStage('completed');
            setBuildProgress(100);
            void loadAvatarState(handle, avatarId);
          } else if (ev.type === 'error') {
            setBuildStage('failed');
            setBuildError(ev.error);
            void loadAvatarState(handle);
          }
        },
        sseAc.signal,
        token
      );
    } catch (err) {
      if (err instanceof Error && err.name === 'AbortError') return;
      setBuildStage('failed');
      setBuildError(err instanceof Error ? err.message : 'Face build failed.');
    } finally {
      setBuilding(false);
    }
  }, [photoBlob, handle, qaResult, photoMime, getToken, loadAvatarState]);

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
    ? '#78C864'
    : qaResult
      ? '#F0B429'
      : 'rgba(242,239,230,0.28)';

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

  return (
    <div className="min-h-screen bg-void text-ink-primary">
      {/* Top Bar */}
      <header className="sticky top-0 z-30 border-b border-hairline bg-chassis">
        <div className="max-w-7xl mx-auto px-5 h-14 flex items-center justify-between gap-4">
          <div className="flex items-center gap-4 min-w-0">
            <Link
              href="/dashboard"
              className="inline-flex items-center gap-1.5 font-mono text-[11px] uppercase tracking-[0.08em] text-ink-secondary hover:text-ink-primary transition-colors"
            >
              <ArrowLeft className="w-3.5 h-3.5" /> Dashboard
            </Link>
            <span className="h-4 w-px bg-border-strong" aria-hidden="true" />
            <div className="flex items-center gap-2 min-w-0">
              <Camera className="w-4 h-4 text-signal shrink-0" />
              <span className="font-semibold text-sm truncate">Face Studio</span>
              <span className="hidden sm:inline-block rounded-badge border border-hairline bg-well px-2 py-0.5 font-mono text-[10px] uppercase tracking-[0.08em] text-ink-muted">
                LAM SPLAT · MEDIAPIPE QA
              </span>
            </div>
          </div>

          <div className="flex items-center gap-3">
            <form
              onSubmit={(e) => {
                e.preventDefault();
                const cleaned = handleInput.trim().toLowerCase();
                if (cleaned) setHandle(cleaned);
              }}
              className="hidden sm:flex items-center gap-1.5"
            >
              <span className="caliper-label">@</span>
              <input
                aria-label="Persona handle"
                value={handleInput}
                onChange={(e) => setHandleInput(e.target.value)}
                className="w-28 rounded-badge border border-hairline bg-well px-2 py-1 font-mono text-xs text-ink-primary focus:border-signal focus:outline-none"
              />
              <button type="submit" className="caliper-btn-ghost !px-2.5 !py-1 !text-[11px]">
                Set
              </button>
            </form>
            <Link
              href="/dashboard/voice"
              className="font-mono text-[11px] uppercase tracking-[0.08em] text-ink-secondary hover:text-signal transition-colors"
            >
              Voice Studio
            </Link>
            <AccountMenu afterSignOutUrl="/" align="right" />
          </div>
        </div>
      </header>

      <main className="max-w-7xl mx-auto px-5 py-6 space-y-6">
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
              Fallback Mesh (Avaturn GLB)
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
                ? 'border-[#78C864] bg-[color-mix(in_srgb,#78C864_10%,transparent)] text-[#78C864]'
                : 'border-[#FF5C5C] bg-[color-mix(in_srgb,#FF5C5C_10%,transparent)] text-[#FF5C5C]'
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

        {activeTab === 'avaturn' ? (
          <AvaturnCreator onAvatarExported={handleAvaturnExported} />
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
                    style={{ color: allQaPass ? '#78C864' : '#F0B429' }}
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
                  borderColor: allQaPass ? '#78C864' : 'var(--border-hairline)',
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
                      disabled={!qaResult?.ok || building}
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
                <div className="rounded-control border border-[#FF5C5C] bg-[color-mix(in_srgb,#FF5C5C_10%,transparent)] px-3.5 py-2.5 text-xs text-[#FF5C5C]">
                  {cameraError || qaError || buildError}
                </div>
              )}

              {/* 6-Check Gate Matrix */}
              {qaResult && (
                <div className="caliper-panel p-4 space-y-3">
                  <div className="flex items-center justify-between">
                    <span className="caliper-label">MEDIAPIPE QA GATE</span>
                    <span
                      className="font-mono text-[11px] uppercase tracking-[0.08em]"
                      style={{ color: qaResult.ok ? '#78C864' : '#F0B429' }}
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
                          borderColor: check.pass ? '#78C864' : 'var(--border-hairline)',
                        }}
                      >
                        <div className="text-[10px] text-ink-muted uppercase">{check.label}</div>
                        <div
                          className="tabular-nums mt-0.5 font-semibold"
                          style={{ color: check.pass ? '#78C864' : '#F0B429' }}
                        >
                          {check.value}
                        </div>
                      </div>
                    ))}
                  </div>

                  {qaResult.warnings.length > 0 && (
                    <ul className="space-y-1 text-xs text-[#F0B429]">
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
                          ? 'text-[#78C864]'
                          : buildStage === 'failed'
                            ? 'text-[#FF5C5C]'
                            : 'text-signal'
                      }
                    >
                      {buildStage ?? 'uploading'}
                    </span>
                    <span className="tabular-nums text-ink-muted">
                      {buildStage === 'uploading_photo' && uploadPct !== null
                        ? `${uploadPct}%`
                        : `${buildProgress}%`}
                    </span>
                  </div>
                  <div className="h-1.5 w-full bg-well overflow-hidden">
                    <div
                      className="h-full transition-all duration-150 ease-detent"
                      style={{
                        width: `${
                          buildStage === 'uploading_photo' && uploadPct !== null
                            ? uploadPct
                            : buildProgress
                        }%`,
                        backgroundColor:
                          buildStage === 'completed'
                            ? '#78C864'
                            : buildStage === 'failed'
                              ? '#FF5C5C'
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
                <div className="flex items-center justify-between">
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

                <TwinStage
                  asset={previewAsset}
                  fallbackGlbUrl={fallbackGlbUrl}
                  animator={previewAnimator}
                  energy={Math.max(expressions.jawOpen, expressions.smile * 0.6)}
                  mode="idle"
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
                          className="w-full h-1.5 bg-well rounded-full appearance-none cursor-pointer accent-[#FF4A1C]"
                        />
                      </label>
                    ))}
                  </div>
                </div>
              </div>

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
                                <span className="font-mono text-[10px] uppercase tracking-[0.06em] px-1.5 py-0.5 rounded-badge border border-[#78C864] bg-[color-mix(in_srgb,#78C864_12%,transparent)] text-[#78C864]">
                                  LIVE
                                </span>
                              )}
                            </div>
                            <div className="text-[11px] text-ink-muted font-mono truncate">
                              {v.status} · {v.id.slice(0, 8)}
                            </div>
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
  );
}
