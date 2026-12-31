'use client';

import React, { useCallback, useEffect, useState } from 'react';
import { useAuth, useUser } from '@/lib/auth-client';
import { Sidebar } from '@/components/dashboard/Sidebar';
import { api } from '@/lib/api';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from '@/components/ui/card';
import { Input } from '@/components/ui/input';
import { Download, Fingerprint, Loader2, ShieldCheck, Trash2 } from 'lucide-react';

export default function PrivacyPage() {
  const { user } = useUser();
  const { getToken } = useAuth();

  const [handle, setHandle] = useState('');
  const [consentVerified, setConsentVerified] = useState(false);
  const [consentHash, setConsentHash] = useState<string | null>(null);
  const [receipts, setReceipts] = useState<Array<{
    id: string;
    job_id: string | null;
    asset_prefix: string;
    deleted_count: number;
    receipt_sha256: string;
    deleted_at: string | null;
  }>>([]);
  const [confirmPhrase, setConfirmPhrase] = useState('');
  const [busy, setBusy] = useState<string | null>(null);
  const [notice, setNotice] = useState<{ ok: boolean; text: string } | null>(null);

  const loadAll = useCallback(async () => {
    const token = await getToken();
    if (!token) return;
    const budgetRes = await api.getBudgetMetrics(token);
    const firstHandle = budgetRes.data?.persona_handle ?? '';
    if (!firstHandle) return;
    setHandle(firstHandle);

    const [cRes, rRes] = await Promise.all([
      api.consent.status(firstHandle, token),
      api.privacy.receipts(firstHandle, token),
    ]);
    if (cRes.data) {
      setConsentVerified(cRes.data.verified);
      setConsentHash(cRes.data.latest_ledger?.ledger_hash ?? null);
    }
    if (rRes.data) {
      setReceipts(rRes.data.receipts);
    }
  }, [getToken]);

  useEffect(() => {
    void loadAll();
  }, [loadAll]);

  const handleExport = async () => {
    const token = await getToken();
    if (!token || !handle) return;
    setBusy('export');
    const res = await api.privacy.exportData(handle, token);
    setBusy(null);
    if (res.error || !res.data) {
      setNotice({ ok: false, text: res.error || 'Failed to export data.' });
      return;
    }
    const blob = new Blob([JSON.stringify(res.data, null, 2)], { type: 'application/json' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = `parame-${handle}-export.json`;
    a.click();
    URL.revokeObjectURL(url);
    setNotice({ ok: true, text: 'Exported full JSON archive (zero secrets or hashes included).' });
  };

  const handleDeleteAccount = async () => {
    const token = await getToken();
    if (!token || !handle) return;
    setBusy('delete');
    const res = await api.privacy.deleteAccount(handle, confirmPhrase, token);
    setBusy(null);
    if (res.error) {
      setNotice({ ok: false, text: res.error });
      return;
    }
    setNotice({
      ok: true,
      text: `Persona deleted permanently. Receipt SHA-256: ${res.data?.receipt_sha256.slice(0, 16)}…`,
    });
    setConfirmPhrase('');
  };

  return (
    <div className="flex min-h-screen flex-col bg-void text-ink-primary lg:flex-row">
      <Sidebar active="privacy" handle={handle || null} email={user?.email ?? null} />
      <main className="mx-auto w-full max-w-5xl flex-1 space-y-6 p-4 md:p-8">
        <div className="border-b border-hairline pb-5">
          <p className="caliper-label mb-1">Trust &amp; Sovereignty</p>
          <h1 className="text-2xl font-semibold tracking-tight">Privacy, Consent &amp; C2PA Center</h1>
          <p className="mt-1 text-sm text-ink-secondary">
            3-Tier Privacy: Offline Vault on phone by default, Ephemeral Cloud Build with auto-purged raw frames, and cryptographic consent receipts.
          </p>
        </div>

        {notice && (
          <div className={`rounded-[10px] border px-4 py-3 text-sm ${notice.ok ? 'border-state-live/40 bg-well' : 'border-state-error/40 bg-well text-state-error'}`}>
            {notice.text}
          </div>
        )}

        <div className="grid gap-4 md:grid-cols-2">
          <Card>
            <CardHeader>
              <div className="flex items-center justify-between">
                <CardTitle className="flex items-center gap-2 text-base">
                  <Fingerprint className="h-4 w-4 text-oxide" />
                  Biometric Voice Consent
                </CardTitle>
                <Badge variant={consentVerified ? 'success' : 'warning'}>
                  {consentVerified ? 'Verified' : 'Pending'}
                </Badge>
              </div>
              <CardDescription>Owner-authorized voice-only policy &amp; SHA-256 ledger.</CardDescription>
            </CardHeader>
            <CardContent className="text-xs text-ink-secondary">
              {consentHash ? (
                <div className="truncate rounded-[6px] border border-hairline bg-well p-2.5 font-mono text-[11px]">
                  SHA-256: {consentHash}
                </div>
              ) : (
                <p>No biometric verification recorded yet. Visit Voice Studio to sign your voice consent.</p>
              )}
            </CardContent>
          </Card>

          <Card>
            <CardHeader>
              <CardTitle className="flex items-center gap-2 text-base">
                <ShieldCheck className="h-4 w-4 text-state-live" />
                3-Tier Privacy Flags
              </CardTitle>
              <CardDescription>Embedded into every C2PA capture manifest.</CardDescription>
            </CardHeader>
            <CardContent className="space-y-1.5 font-mono text-[11px] text-ink-secondary">
              <div className="flex justify-between"><span>no-third-party-training</span><Badge variant="success">ON</Badge></div>
              <div className="flex justify-between"><span>owner-authorized-voice-only</span><Badge variant="success">ON</Badge></div>
              <div className="flex justify-between"><span>ephemeral-raw-frame-purge</span><Badge variant="success">ON</Badge></div>
            </CardContent>
          </Card>
        </div>

        <Card>
          <CardHeader>
            <CardTitle className="text-base">Ephemeral Raw-Frame Deletion Receipts</CardTitle>
            <CardDescription>Cryptographic proof that source photos/frames were purged after cloud GPU build.</CardDescription>
          </CardHeader>
          <CardContent className="space-y-2">
            {receipts.length === 0 ? (
              <p className="text-xs text-ink-muted">No cloud raw-frame purge receipts yet (local offline scans never leave your phone).</p>
            ) : (
              receipts.map((r) => (
                <div key={r.id} className="flex flex-wrap items-center justify-between gap-2 rounded-[8px] border border-hairline bg-well px-3 py-2 font-mono text-[11px]">
                  <div>
                    <div className="text-ink-primary">{r.asset_prefix} · {r.deleted_count} files purged</div>
                    <div className="text-[10px] text-ink-muted">SHA-256: {r.receipt_sha256}</div>
                  </div>
                  <Badge variant="success">Verified</Badge>
                </div>
              ))
            )}
          </CardContent>
        </Card>

        <div className="grid gap-4 md:grid-cols-2">
          <Card>
            <CardHeader>
              <CardTitle className="text-base">Export All Your Data</CardTitle>
              <CardDescription>Download persona metadata, memories, and deletion receipts as JSON.</CardDescription>
            </CardHeader>
            <CardContent>
              <Button disabled={busy === 'export' || !handle} onClick={() => void handleExport()}>
                {busy === 'export' ? <Loader2 className="mr-1.5 h-3.5 w-3.5 animate-spin" /> : <Download className="mr-1.5 h-3.5 w-3.5" />}
                Download JSON Archive
              </Button>
            </CardContent>
          </Card>

          <Card className="border-state-error/40">
            <CardHeader>
              <CardTitle className="text-base text-state-error">Delete Persona &amp; Cloud Data</CardTitle>
              <CardDescription>
                Type <code className="font-mono text-ink-primary">DELETE {handle || 'handle'}</code> to permanently wipe this twin.
              </CardDescription>
            </CardHeader>
            <CardContent className="flex gap-2">
              <label htmlFor="privacy-delete-confirm" className="sr-only">
                Type DELETE {handle || 'handle'} to confirm deletion
              </label>
              <Input
                id="privacy-delete-confirm"
                aria-label={`Type DELETE ${handle || 'handle'} to confirm deletion`}
                placeholder={`DELETE ${handle || 'handle'}`}
                value={confirmPhrase}
                onChange={(e) => setConfirmPhrase(e.target.value)}
              />
              <Button
                variant="destructive"
                disabled={busy === 'delete' || confirmPhrase.trim() !== `DELETE ${handle}`}
                onClick={() => void handleDeleteAccount()}
              >
                <Trash2 className="mr-1 h-3.5 w-3.5" aria-hidden="true" /> Delete
              </Button>
            </CardContent>
          </Card>
        </div>
      </main>
    </div>
  );
}
