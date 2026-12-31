'use client';

import React, { useEffect, useState } from 'react';
import Link from 'next/link';
import { CreditCard, Fingerprint, Loader2 } from 'lucide-react';
import { useAuth } from '@/lib/auth-client';
import { api } from '@/lib/api';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';
import { Badge } from '@/components/ui/badge';

export interface ConsentAndBillingPanelProps {
  handle: string;
}

export function ConsentAndBillingPanel({ handle }: ConsentAndBillingPanelProps) {
  const { getToken } = useAuth();
  const [verified, setVerified] = useState(false);
  const [verifiedAt, setVerifiedAt] = useState<string | null>(null);
  const [ledgerHash, setLedgerHash] = useState<string | null>(null);
  const [cosineScore, setCosineScore] = useState<number | null>(null);
  const [checkoutBusy, setCheckoutBusy] = useState(false);
  const [billingNote, setBillingNote] = useState<string | null>(null);

  useEffect(() => {
    if (!handle) return;
    let cancelled = false;
    void (async () => {
      const token = await getToken();
      if (!token || cancelled) return;
      const res = await api.consent.status(handle, token);
      if (!cancelled && res.data) {
        setVerified(res.data.verified);
        setVerifiedAt(res.data.consent_verified_at);
        setLedgerHash(res.data.latest_ledger?.ledger_hash ?? null);
        setCosineScore(res.data.latest_ledger?.cosine_score ?? null);
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [handle, getToken]);

  const handleUpgrade = async () => {
    const token = await getToken();
    if (!token) return;
    setCheckoutBusy(true);
    setBillingNote(null);
    const res = await api.billing.startCheckout(token, {
      kind: 'subscription',
      plan_id: 'creator_pro',
      billing_cycle: 'monthly',
      return_url: window.location.href,
    });
    setCheckoutBusy(false);
    if (res.error) {
      setBillingNote(
        res.error.toLowerCase().includes('not configured')
          ? 'Billing is disabled in this self-hosted deployment.'
          : res.error
      );
      return;
    }
    const checkoutUrl = res.data?.checkout_url || res.data?.url;
    if (checkoutUrl) {
      window.location.assign(checkoutUrl);
    }
  };

  return (
    <div className="grid gap-4 md:grid-cols-2">
      <Card>
        <CardHeader className="pb-3">
          <div className="flex items-center justify-between gap-2">
            <CardTitle className="flex items-center gap-2 text-base">
              <Fingerprint className="h-4 w-4 text-oxide" aria-hidden="true" />
              <span>Biometric Consent Ledger</span>
            </CardTitle>
            <Badge variant={verified ? 'success' : 'warning'}>
              {verified ? 'Verified' : 'Pending'}
            </Badge>
          </div>
          <CardDescription>
            EU AI Act Art. 50 immutable SHA-256 voice consent receipt.
          </CardDescription>
        </CardHeader>
        <CardContent className="space-y-3 text-xs text-ink-secondary">
          {verified ? (
            <div className="space-y-1.5 rounded-control border border-hairline bg-well p-3 font-mono text-[11px]">
              {verifiedAt && <div>Verified: {verifiedAt.slice(0, 10)}</div>}
              {cosineScore !== null && <div>ECAPA cosine: {cosineScore.toFixed(3)}</div>}
              {ledgerHash && (
                <div className="truncate text-ink-muted">SHA-256: {ledgerHash}</div>
              )}
            </div>
          ) : (
            <p>
              Record your spoken consent phrase in{' '}
              <Link href="/dashboard/voice" className="text-signal hover:underline">
                Voice Studio
              </Link>{' '}
              to verify ownership before training custom voice weights.
            </p>
          )}
        </CardContent>
      </Card>

      <Card>
        <CardHeader className="pb-3">
          <div className="flex items-center justify-between gap-2">
            <CardTitle className="flex items-center gap-2 text-base">
              <CreditCard className="h-4 w-4 text-signal" aria-hidden="true" />
              <span>Plan &amp; GPU Billing</span>
            </CardTitle>
            <Badge variant="secondary">Razorpay · Stripe</Badge>
          </div>
          <CardDescription>
            INR/UPI &amp; global card plans for relightable L4 builds, HD voice cloning, and GPU credit packs.
          </CardDescription>
        </CardHeader>
        <CardContent className="space-y-3">
          <div className="flex flex-wrap gap-2">
            <Link href="/dashboard/billing" className="caliper-btn-signal">
              Plans &amp; Credits
            </Link>
            <button
              type="button"
              disabled={checkoutBusy}
              onClick={() => void handleUpgrade()}
              className="caliper-btn-ghost"
            >
              {checkoutBusy ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : null}
              <span>Quick Checkout</span>
            </button>
          </div>
          {billingNote && (
            <p className="text-xs text-ink-muted">{billingNote}</p>
          )}
        </CardContent>
      </Card>
    </div>
  );
}
