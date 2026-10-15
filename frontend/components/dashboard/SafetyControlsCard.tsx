'use client';

import React, { useState } from 'react';
import { ShieldAlert, ShieldCheck, Loader2 } from 'lucide-react';
import { useAuth } from '@/lib/auth-client';
import { api } from '@/lib/api';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';
import { Badge } from '@/components/ui/badge';

export interface SafetyControlsCardProps {
  personaId: string;
  handle: string;
  initialIsPublic: boolean;
  onVisibilityChange?: (isPublic: boolean) => void;
}

export function SafetyControlsCard({
  personaId,
  handle,
  initialIsPublic,
  onVisibilityChange,
}: SafetyControlsCardProps) {
  const { getToken } = useAuth();
  const [isPublic, setIsPublic] = useState(initialIsPublic);
  const [confirming, setConfirming] = useState(false);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState<{ ok: boolean; text: string } | null>(null);

  const handleFreeze = async () => {
    const token = await getToken();
    if (!token) return;
    setBusy(true);
    setNotice(null);
    const res = await api.safety.freeze(personaId, token);
    setBusy(false);
    setConfirming(false);
    if (res.error || !res.data) {
      setNotice({ ok: false, text: res.error || 'Could not freeze persona.' });
      return;
    }
    setIsPublic(false);
    onVisibilityChange?.(false);
    setNotice({
      ok: true,
      text: `Frozen @${handle} (${res.data.rooms_terminated} active call${res.data.rooms_terminated === 1 ? '' : 's'} closed).`,
    });
  };

  const handleUnfreeze = async () => {
    const token = await getToken();
    if (!token) return;
    setBusy(true);
    setNotice(null);
    const res = await api.safety.unfreeze(personaId, token);
    setBusy(false);
    if (res.error || !res.data) {
      setNotice({ ok: false, text: res.error || 'Could not restore persona.' });
      return;
    }
    setIsPublic(true);
    onVisibilityChange?.(true);
    setNotice({ ok: true, text: `Restored @${handle} to public visibility.` });
  };

  return (
    <Card>
      <CardHeader className="pb-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div>
            <CardTitle className="flex items-center gap-2 text-base">
              {isPublic ? (
                <ShieldCheck className="h-4 w-4 text-state-live" aria-hidden="true" />
              ) : (
                <ShieldAlert className="h-4 w-4 text-state-error" aria-hidden="true" />
              )}
              <span>Instant Kill-Switch</span>
            </CardTitle>
            <CardDescription>
              Flip visibility off, set the Redis lock flag, and close active WebRTC calls in under one second.
            </CardDescription>
          </div>
          <Badge variant={isPublic ? 'success' : 'destructive'}>
            {isPublic ? 'Public' : 'Frozen'}
          </Badge>
        </div>
      </CardHeader>
      <CardContent className="space-y-3">
        {isPublic ? (
          confirming ? (
            <div className="flex flex-wrap items-center gap-2">
              <button
                type="button"
                disabled={busy}
                onClick={() => void handleFreeze()}
                className="inline-flex items-center gap-2 rounded-control border border-state-error bg-state-error px-3.5 py-2 text-xs font-semibold text-void"
              >
                {busy ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : null}
                <span>Confirm Freeze @{handle}</span>
              </button>
              <button
                type="button"
                disabled={busy}
                onClick={() => setConfirming(false)}
                className="caliper-btn-ghost"
              >
                Cancel
              </button>
            </div>
          ) : (
            <button
              type="button"
              onClick={() => setConfirming(true)}
              className="caliper-btn-ghost border-state-error text-state-error hover:bg-[color-mix(in_srgb,var(--state-error)_10%,transparent)]"
            >
              <ShieldAlert className="h-3.5 w-3.5" aria-hidden="true" />
              <span>Freeze @{handle}</span>
            </button>
          )
        ) : (
          <button
            type="button"
            disabled={busy}
            onClick={() => void handleUnfreeze()}
            className="caliper-btn-signal"
          >
            {busy ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <ShieldCheck className="h-3.5 w-3.5" />}
            <span>Restore Public Access</span>
          </button>
        )}

        {notice && (
          <p
            role="status"
            className={`text-xs ${notice.ok ? 'text-state-live' : 'text-state-error'}`}
          >
            {notice.text}
          </p>
        )}
      </CardContent>
    </Card>
  );
}
