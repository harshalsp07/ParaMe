'use client';

import React, { useCallback, useEffect, useMemo, useState } from 'react';
import { Check, Copy, Loader2, QrCode, RefreshCw } from 'lucide-react';
import { encodeQrMatrix, renderQrSvgPath } from '@/lib/qr-svg';

interface QrPairCardProps {
  handle: string;
  getToken: () => Promise<string | null>;
}

interface PairTicket {
  code: string;
  handle: string;
  api_url: string | null;
  expires_s: number;
  qr_payload: string;
  qr_svg?: string | null;
}

/**
 * Generates a short-lived 6-digit pairing ticket for ParaMe Capture Android app.
 * Never sends pairing secrets to external third-party QR image APIs.
 */
export default function QrPairCard({ handle, getToken }: QrPairCardProps) {
  const [ticket, setTicket] = useState<PairTicket | null>(null);
  const [remainingS, setRemainingS] = useState(0);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [copied, setCopied] = useState(false);

  useEffect(() => {
    if (!ticket || remainingS <= 0) return;
    const id = setInterval(() => setRemainingS((s) => Math.max(0, s - 1)), 1000);
    return () => clearInterval(id);
  }, [ticket, remainingS]);

  const generate = useCallback(async () => {
    if (!handle) {
      setError('Set your persona handle first.');
      return;
    }
    setBusy(true);
    setError(null);
    setCopied(false);
    try {
      const token = await getToken();
      if (!token) throw new Error('Sign in again to pair your phone.');
      const apiBase = (process.env.NEXT_PUBLIC_API_URL || '').replace(/\/+$/, '');
      const res = await fetch(`${apiBase}/api/device/pair/init`, {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          Authorization: `Bearer ${token}`,
        },
        body: JSON.stringify({
          handle,
          api_url: apiBase || undefined,
        }),
      });
      if (!res.ok) {
        throw new Error((await res.text().catch(() => '')) || `HTTP ${res.status}`);
      }
      const data = (await res.json()) as PairTicket;
      setTicket(data);
      setRemainingS(data.expires_s);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to create pairing code.');
    } finally {
      setBusy(false);
    }
  }, [handle, getToken]);

  const copyPayload = useCallback(async () => {
    if (!ticket) return;
    try {
      await navigator.clipboard.writeText(ticket.qr_payload);
      setCopied(true);
      setTimeout(() => setCopied(false), 1600);
    } catch {
      setError('Clipboard blocked — copy the pairing URI manually.');
    }
  }, [ticket]);

  const qrSvg = useMemo(() => {
    if (!ticket?.qr_payload) return null;
    try {
      return renderQrSvgPath(encodeQrMatrix(ticket.qr_payload));
    } catch {
      return null;
    }
  }, [ticket]);

  return (
    <div className="caliper-panel p-5 space-y-4">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="space-y-1">
          <div className="caliper-label">PARAME CAPTURE · ANDROID APP</div>
          <h3 className="text-sm font-semibold text-ink-primary flex items-center gap-2">
            <QrCode className="w-4 h-4 text-signal" />
            <span>Pair Your Phone</span>
          </h3>
          <p className="text-xs text-ink-secondary">
            Creates a 5-minute single-use pairing code for ParaMe Capture&apos;s QR scanner and direct upload flow.
          </p>
        </div>
        <button
          type="button"
          onClick={() => void generate()}
          disabled={busy || !handle}
          className="caliper-btn-signal shrink-0"
        >
          {busy ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : ticket ? <RefreshCw className="w-3.5 h-3.5" /> : <QrCode className="w-3.5 h-3.5" />}
          <span>{ticket ? 'New Code' : 'Create Pairing Code'}</span>
        </button>
      </div>

      {ticket && (
        <div className="rounded-control border border-hairline bg-well p-4 space-y-3">
          <div className="flex flex-wrap items-center gap-4">
            {qrSvg && (
              <div className="rounded-badge bg-[#F6F4EE] p-2 shrink-0 border border-strong">
                <svg
                  viewBox={`0 0 ${qrSvg.viewBox} ${qrSvg.viewBox}`}
                  width={132}
                  height={132}
                  shapeRendering="crispEdges"
                  role="img"
                  aria-label="ParaMe Capture pairing QR code"
                >
                  <rect width={qrSvg.viewBox} height={qrSvg.viewBox} fill="#F6F4EE" />
                  <path d={qrSvg.d} fill="#0B0B0A" />
                </svg>
              </div>
            )}
            <div className="space-y-1 min-w-0">
              <div className="caliper-label">6-DIGIT CODE</div>
              <div className="font-mono text-2xl font-bold tracking-[0.22em] text-ink-primary mt-0.5">
                {ticket.code}
              </div>
              <div className="font-mono text-xs text-ink-muted">
                {remainingS > 0 ? `Expires in ${Math.floor(remainingS / 60)}:${String(remainingS % 60).padStart(2, '0')}` : 'Expired'}
              </div>
            </div>
          </div>

          <div className="flex items-center gap-2">
            <code className="flex-1 min-w-0 truncate rounded-badge border border-hairline bg-chassis px-2.5 py-1.5 font-mono text-[11px] text-ink-secondary">
              {ticket.qr_payload}
            </code>
            <button type="button" onClick={() => void copyPayload()} className="caliper-btn-ghost shrink-0 !px-2.5 !py-1.5 !text-[11px]">
              {copied ? <Check className="w-3.5 h-3.5 text-state-live" /> : <Copy className="w-3.5 h-3.5" />}
              <span>{copied ? 'Copied' : 'Copy URI'}</span>
            </button>
          </div>
          <p className="text-[11px] text-ink-muted">
            Rendered locally in your browser (zero third-party QR servers). Open ParaMe Capture → Export → Scan QR.
          </p>
        </div>
      )}

      {error && (
        <div role="alert" className="text-xs text-state-error border border-state-error rounded-control px-3 py-2">
          {error}
        </div>
      )}
    </div>
  );
}
