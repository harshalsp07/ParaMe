'use client';

import React, { useCallback, useEffect, useRef, useState } from 'react';
import { CheckCircle2, Download, Loader2, Upload, User } from 'lucide-react';
import { analyzeFaceImage, type FaceQaResult } from '@/lib/twin/face-qa';

export const STARTER_AVATAR_GLB_URL = '/models/default-avatar.glb';

export interface LocalGlbCreatorProps {
  handle?: string;
  onSaveGlbBlob?: (blob: Blob, fileName: string) => Promise<void> | void;
}

/**
 * Patches a self-hosted ARKit-52 starter GLB with an embedded JPEG portrait texture
 * so every exported GLB works completely offline with zero third-party avatar APIs.
 * Preserves all 52 morph targets, normals, UVs, and indices bit-for-bit.
 */
async function embedPortraitIntoStarterGlb(
  starterGlb: ArrayBuffer,
  jpegBytes: Uint8Array
): Promise<Blob> {
  const view = new DataView(starterGlb);
  const magic = view.getUint32(0, true);
  const version = view.getUint32(4, true);
  if (magic !== 0x46546c67 || version !== 2) {
    throw new Error('Starter avatar GLB is not a valid glTF 2.0 binary.');
  }
  const jsonLen = view.getUint32(12, true);
  const jsonType = view.getUint32(16, true);
  if (jsonType !== 0x4e4f534a) {
    throw new Error('Starter avatar GLB missing JSON chunk.');
  }
  const jsonBytes = new Uint8Array(starterGlb, 20, jsonLen);
  const gltf = JSON.parse(new TextDecoder().decode(jsonBytes));

  const binHeaderOffset = 20 + jsonLen;
  const binLen = view.getUint32(binHeaderOffset, true);
  const binType = view.getUint32(binHeaderOffset + 4, true);
  if (binType !== 0x004e4942) {
    throw new Error('Starter avatar GLB missing BIN chunk.');
  }
  const origBin = new Uint8Array(starterGlb, binHeaderOffset + 8, binLen);

  // Align image append offset to 4 bytes
  const padTo4 = (len: number) => (4 - (len % 4)) % 4;
  const imgOffset = origBin.byteLength + padTo4(origBin.byteLength);
  const combinedLen = imgOffset + jpegBytes.byteLength;
  const totalBinLen = combinedLen + padTo4(combinedLen);
  const nextBin = new Uint8Array(totalBinLen);
  nextBin.set(origBin, 0);
  nextBin.set(jpegBytes, imgOffset);

  const bvIdx = gltf.bufferViews.length;
  gltf.bufferViews.push({
    buffer: 0,
    byteOffset: imgOffset,
    byteLength: jpegBytes.byteLength,
  });
  gltf.buffers[0].byteLength = totalBinLen;
  gltf.images = [{ bufferView: bvIdx, mimeType: 'image/jpeg', name: 'portrait' }];
  gltf.samplers = [{ magFilter: 9729, minFilter: 9987, wrapS: 33071, wrapT: 33071 }];
  gltf.textures = [{ source: 0, sampler: 0 }];
  gltf.materials[0].pbrMetallicRoughness = {
    baseColorTexture: { index: 0 },
    baseColorFactor: [1, 1, 1, 1],
    metallicFactor: 0.0,
    roughnessFactor: 0.85,
  };

  const encodedJson = new TextEncoder().encode(JSON.stringify(gltf));
  const jsonPad = padTo4(encodedJson.byteLength);
  const paddedJsonLen = encodedJson.byteLength + jsonPad;
  const outLen = 12 + 8 + paddedJsonLen + 8 + totalBinLen;
  const out = new Uint8Array(outLen);
  const outView = new DataView(out.buffer);
  outView.setUint32(0, 0x46546c67, true);
  outView.setUint32(4, 2, true);
  outView.setUint32(8, outLen, true);
  outView.setUint32(12, paddedJsonLen, true);
  outView.setUint32(16, 0x4e4f534a, true);
  out.set(encodedJson, 20);
  for (let i = 0; i < jsonPad; i += 1) out[20 + encodedJson.byteLength + i] = 0x20;
  const binStart = 20 + paddedJsonLen;
  outView.setUint32(binStart, totalBinLen, true);
  outView.setUint32(binStart + 4, 0x004e4942, true);
  out.set(nextBin, binStart + 8);

  return new Blob([out], { type: 'model/gltf-binary' });
}

export default function LocalGlbCreator({ handle, onSaveGlbBlob }: LocalGlbCreatorProps) {
  const [photoUrl, setPhotoUrl] = useState<string | null>(null);
  const [qa, setQa] = useState<FaceQaResult | null>(null);
  const [building, setBuilding] = useState(false);
  const [saving, setSaving] = useState(false);
  const [glbBlob, setGlbBlob] = useState<Blob | null>(null);
  const [status, setStatus] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const prevUrlRef = useRef<string | null>(null);

  useEffect(() => {
    return () => {
      if (prevUrlRef.current) URL.revokeObjectURL(prevUrlRef.current);
    };
  }, []);

  const handleFile = useCallback(async (file: File | null) => {
    if (!file) return;
    setError(null);
    setStatus(null);
    setGlbBlob(null);
    setQa(null);

    if (!['image/jpeg', 'image/png', 'image/webp'].includes(file.type.toLowerCase())) {
      setError('Choose a JPEG, PNG, or WebP portrait.');
      return;
    }

    if (prevUrlRef.current) URL.revokeObjectURL(prevUrlRef.current);
    const url = URL.createObjectURL(file);
    prevUrlRef.current = url;
    setPhotoUrl(url);

    setBuilding(true);
    try {
      const img = new Image();
      img.src = url;
      await new Promise<void>((resolve, reject) => {
        img.onload = () => resolve();
        img.onerror = () => reject(new Error('Could not decode selected photo.'));
      });

      // Run MediaPipe Face QA when available; fall back gracefully to full-frame crop offline.
      let detectedQa: FaceQaResult | null = null;
      try {
        detectedQa = await analyzeFaceImage(img);
        setQa(detectedQa);
      } catch {
        detectedQa = null;
      }

      const canvas = document.createElement('canvas');
      canvas.width = 512;
      canvas.height = 512;
      const ctx = canvas.getContext('2d');
      if (!ctx) throw new Error('Canvas unavailable.');

      const crop = detectedQa?.crop;
      if (crop && crop.width > 16 && crop.height > 16) {
        ctx.drawImage(img, crop.x, crop.y, crop.width, crop.height, 0, 0, 512, 512);
      } else {
        const side = Math.min(img.naturalWidth, img.naturalHeight);
        const sx = (img.naturalWidth - side) / 2;
        const sy = (img.naturalHeight - side) / 2;
        ctx.drawImage(img, sx, sy, side, side, 0, 0, 512, 512);
      }

      const jpegBlob = await new Promise<Blob>((resolve, reject) => {
        canvas.toBlob(
          (b) => (b ? resolve(b) : reject(new Error('Failed to encode portrait texture.'))),
          'image/jpeg',
          0.9
        );
      });
      const jpegBytes = new Uint8Array(await jpegBlob.arrayBuffer());

      const starterRes = await fetch(STARTER_AVATAR_GLB_URL);
      if (!starterRes.ok) {
        throw new Error(`Starter mesh unavailable (${starterRes.status}).`);
      }
      const starterBuf = await starterRes.arrayBuffer();
      const baked = await embedPortraitIntoStarterGlb(starterBuf, jpegBytes);
      setGlbBlob(baked);
      setStatus(`Ready · ${(baked.size / (1024 * 1024)).toFixed(2)} MB · 52 ARKit morph targets`);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to build local GLB.');
    } finally {
      setBuilding(false);
    }
  }, []);

  const handleDownload = useCallback(() => {
    if (!glbBlob) return;
    const dlUrl = URL.createObjectURL(glbBlob);
    const a = document.createElement('a');
    a.href = dlUrl;
    a.download = `${handle || 'parame'}-arkit52.glb`;
    document.body.appendChild(a);
    a.click();
    a.remove();
    URL.revokeObjectURL(dlUrl);
  }, [glbBlob, handle]);

  const handleSave = useCallback(async () => {
    if (!glbBlob || !onSaveGlbBlob) return;
    setSaving(true);
    setError(null);
    try {
      await onSaveGlbBlob(glbBlob, `${handle || 'parame'}-arkit52.glb`);
      setStatus('Saved as fallback ARKit-52 GLB for your twin.');
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Upload failed.');
    } finally {
      setSaving(false);
    }
  }, [glbBlob, handle, onSaveGlbBlob]);

  return (
    <div className="caliper-panel p-6 space-y-5">
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div className="space-y-1.5 max-w-xl">
          <div className="caliper-label">SELF-HOSTED · ZERO EXTERNAL API</div>
          <h4 className="text-sm font-semibold text-ink-primary flex items-center gap-2">
            <User className="w-4 h-4 text-signal" />
            <span>Local ARKit-52 GLB Builder</span>
          </h4>
          <p className="text-xs text-ink-secondary leading-relaxed">
            Replaces Ready Player Me and demo.avaturn.me. Projects your portrait onto our
            self-hosted 52-blendshape bust entirely in your browser and exports a portable `.glb`.
          </p>
        </div>

        <label className="caliper-btn-signal shrink-0 cursor-pointer">
          {building ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Upload className="w-3.5 h-3.5" />}
          <span>{glbBlob ? 'Replace Photo' : 'Choose Portrait'}</span>
          <input
            type="file"
            accept="image/jpeg,image/png,image/webp"
            className="hidden"
            onChange={(e) => void handleFile(e.target.files?.[0] ?? null)}
          />
        </label>
      </div>

      {photoUrl && (
        <div className="flex flex-wrap items-center gap-4">
          {/* eslint-disable-next-line @next/next/no-img-element */}
          <img
            src={photoUrl}
            alt="Selected portrait preview"
            width={80}
            height={80}
            className="w-20 h-20 rounded-control object-cover border border-strong"
          />
          <div className="space-y-1 min-w-0">
            {qa && (
              <div className="text-xs text-ink-secondary">
                {qa.ok ? 'Face framing passed QA.' : qa.warnings[0] || 'Adjust lighting for sharper results.'}
              </div>
            )}
            {status && (
              <div className="inline-flex items-center gap-1.5 text-xs text-state-live font-mono">
                <CheckCircle2 className="w-3.5 h-3.5 shrink-0" />
                <span>{status}</span>
              </div>
            )}
          </div>
        </div>
      )}

      {error && (
        <div role="alert" className="text-xs text-state-error border border-state-error rounded-control px-3 py-2">
          {error}
        </div>
      )}

      {glbBlob && (
        <div className="flex flex-wrap items-center gap-2.5">
          <button type="button" onClick={handleDownload} className="caliper-btn-ghost">
            <Download className="w-3.5 h-3.5" /> Download .glb
          </button>
          {onSaveGlbBlob && (
            <button type="button" onClick={() => void handleSave()} disabled={saving} className="caliper-btn-signal">
              {saving ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Upload className="w-3.5 h-3.5" />}
              <span>Save to Twin</span>
            </button>
          )}
        </div>
      )}
    </div>
  );
}
