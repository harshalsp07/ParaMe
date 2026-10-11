'use client';
import React, { useState, useEffect, useRef } from 'react';
import { Camera, CheckCircle2, RefreshCw, X } from 'lucide-react';
import { ReticleFrame } from '@/components/ui/reticle-frame';

export default function AvaturnCreator({ onAvatarExported }) {
  const [isOpen, setIsOpen] = useState(false);
  const [glbUrl, setGlbUrl] = useState('');
  const iframeRef = useRef(null);

  const avaturnHubUrl =
    process.env.NEXT_PUBLIC_AVATURN_HUB_URL ||
    (process.env.NEXT_PUBLIC_AVATURN_SUBDOMAIN
      ? `https://${process.env.NEXT_PUBLIC_AVATURN_SUBDOMAIN}.avaturn.me/iframe`
      : 'https://hub.avaturn.me');
  const iframeUrl = avaturnHubUrl;

  useEffect(() => {
    let expectedOrigin;
    try {
      expectedOrigin = new URL(iframeUrl).origin;
    } catch {
      return undefined;
    }

    const handleMessage = (event) => {
      if (event.origin !== expectedOrigin) {
        return;
      }
      if (iframeRef.current?.contentWindow && event.source !== iframeRef.current.contentWindow) {
        return;
      }
      if (event.data?.source !== 'avaturn' || event.data?.eventName !== 'v2.avatar.exported') {
        return;
      }
      const exportedUrl = event.data?.url;
      if (typeof exportedUrl !== 'string' || !exportedUrl.trim()) {
        return;
      }
      let parsedUrl;
      try {
        parsedUrl = new URL(exportedUrl);
      } catch {
        return;
      }
      if (parsedUrl.protocol !== 'https:') {
        return;
      }

      const safeUrl = parsedUrl.toString();
      setGlbUrl(safeUrl);
      setIsOpen(false);
      if (onAvatarExported) {
        onAvatarExported(safeUrl);
      }
    };

    window.addEventListener('message', handleMessage);
    return () => window.removeEventListener('message', handleMessage);
  }, [iframeUrl, onAvatarExported]);

  return (
    <div className="space-y-4">
      {!isOpen ? (
        <div className="caliper-panel p-6 space-y-5">
          <div className="flex flex-wrap items-start justify-between gap-4">
            <div className="space-y-1.5 max-w-xl">
              <div className="caliper-label">OPTIONAL THIRD-PARTY MESH BUILDER</div>
              <h4 className="text-sm font-semibold text-ink-primary flex items-center gap-2">
                <Camera className="w-4 h-4 text-signal" />
                <span>Avaturn GLB Avatar (52 ARKit Blendshapes)</span>
              </h4>
              <p className="text-xs text-ink-secondary leading-relaxed">
                Uses Avaturn&apos;s current hub (demo.avaturn.me was retired). Prefer the self-hosted
                Local ARKit-52 GLB Builder above or the ParaMe Capture Android app for offline control.
              </p>
            </div>
            <button
              type="button"
              onClick={() => setIsOpen(true)}
              className="caliper-btn-signal shrink-0"
            >
              <Camera className="w-3.5 h-3.5" />
              <span>{glbUrl ? 'Rebuild GLB Mesh' : 'Launch Mesh Builder'}</span>
            </button>
          </div>

          {glbUrl && (
            <div className="p-3.5 rounded-control border border-state-live bg-[color-mix(in_srgb,var(--state-live)_10%,transparent)] text-xs text-state-live flex flex-wrap items-center justify-between gap-3">
              <div className="flex items-center gap-2 min-w-0">
                <CheckCircle2 className="w-4 h-4 shrink-0" />
                <span className="font-mono truncate">GLB EXPORTED: {glbUrl}</span>
              </div>
              <button
                type="button"
                onClick={() => setIsOpen(true)}
                className="inline-flex items-center gap-1.5 font-mono text-[11px] uppercase tracking-[0.06em] text-ink-primary hover:text-signal transition-colors"
              >
                <RefreshCw className="w-3 h-3" /> Rebuild
              </button>
            </div>
          )}
        </div>
      ) : (
        <ReticleFrame active className="overflow-hidden border border-strong bg-void rounded-card">
          <div className="flex items-center justify-between border-b border-hairline bg-chassis px-4 py-2.5">
            <span className="caliper-label">AVATURN / IFRAME SESSION</span>
            <button
              type="button"
              onClick={() => setIsOpen(false)}
              className="inline-flex items-center gap-1.5 rounded-badge border border-strong bg-raised px-2.5 py-1 font-mono text-[11px] uppercase tracking-[0.06em] text-ink-secondary hover:text-ink-primary transition-colors"
            >
              <X className="w-3 h-3" /> Close
            </button>
          </div>
          <div className="relative h-[600px] w-full bg-well">
            <iframe
              ref={iframeRef}
              src={iframeUrl}
              className="w-full h-full border-0"
              allow="camera *; microphone *"
              title="Avaturn 3D Mesh Builder"
            />
          </div>
        </ReticleFrame>
      )}
    </div>
  );
}
