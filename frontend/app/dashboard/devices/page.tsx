'use client';

import React, { useCallback, useEffect, useState } from 'react';
import Link from 'next/link';
import { useAuth, useUser } from '@/lib/auth-client';
import { Sidebar } from '@/components/dashboard/Sidebar';
import QrPairCard from '@/components/QrPairCard';
import { useStudioMode } from '@/components/dashboard/StudioModeToggle';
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
import { Box, Check, Code2, Copy, KeyRound, Loader2, Smartphone, Trash2, Upload } from 'lucide-react';

export default function DevicesPage() {
  const { user } = useUser();
  const { getToken } = useAuth();
  const [studioMode] = useStudioMode();

  const [handle, setHandle] = useState('');
  const [devices, setDevices] = useState<Array<{
    device_id: string;
    handle: string;
    device_name: string;
    created_at: number | string | null;
    revoked: boolean;
  }>>([]);
  const [apiKeys, setApiKeys] = useState<Array<{
    id: string;
    label: string;
    key_prefix: string;
    scopes: string[];
    created_at: string | null;
  }>>([]);
  const [rooms, setRooms] = useState<Array<{
    id: string;
    name: string;
    format: 'sog' | 'spz';
    asset_url: string;
    size_bytes: number;
    is_active: boolean;
  }>>([]);

  const [roomName, setRoomName] = useState('');
  const [roomFile, setRoomFile] = useState<File | null>(null);
  const [uploadingRoom, setUploadingRoom] = useState(false);

  const [newKeyLabel, setNewKeyLabel] = useState('');
  const [revealedKey, setRevealedKey] = useState<string | null>(null);
  const [embedCopied, setEmbedCopied] = useState(false);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState<{ ok: boolean; text: string } | null>(null);

  const loadAll = useCallback(async () => {
    setLoading(true);
    const token = await getToken();
    if (!token) {
      setLoading(false);
      return;
    }
    const budgetRes = await api.getBudgetMetrics(token);
    const firstHandle = budgetRes.data?.persona_handle ?? '';
    if (firstHandle) setHandle(firstHandle);

    const [devRes, keyRes, roomRes] = await Promise.all([
      api.devices.list(token),
      api.privacy.listApiKeys(token),
      firstHandle ? api.privacy.listRooms(firstHandle, token) : Promise.resolve({ data: null, error: null }),
    ]);
    if (devRes.data) setDevices(devRes.data.devices);
    if (keyRes.data) setApiKeys(keyRes.data.api_keys);
    if (roomRes.data) setRooms(roomRes.data.rooms);
    setLoading(false);
  }, [getToken]);

  useEffect(() => {
    void loadAll();
  }, [loadAll]);

  const handleRevokeDevice = async (deviceId: string) => {
    const token = await getToken();
    if (!token) return;
    await api.devices.revoke(deviceId, token);
    void loadAll();
  };

  const handleUploadRoom = async () => {
    if (!roomFile || !handle) return;
    const token = await getToken();
    if (!token) return;
    setUploadingRoom(true);
    setNotice(null);
    const up = await api.avatars.uploadScene(handle, roomFile, token);
    if (up.error || !up.data?.splat_url) {
      setUploadingRoom(false);
      setNotice({ ok: false, text: up.error || 'Scene upload failed.' });
      return;
    }
    const reg = await api.privacy.createRoom(
      {
        handle,
        name: roomName.trim() || roomFile.name.replace(/\.(sog|spz)$/i, ''),
        format: up.data.format,
        asset_url: up.data.splat_url,
        storage_key: up.data.scene_key,
        size_bytes: up.data.bytes,
        set_active: rooms.length === 0,
      },
      token
    );
    setUploadingRoom(false);
    if (reg.error) {
      setNotice({ ok: false, text: reg.error });
      return;
    }
    setRoomName('');
    setRoomFile(null);
    setNotice({ ok: true, text: 'Room backdrop uploaded and registered.' });
    void loadAll();
  };

  const handleActivateRoom = async (roomId: string) => {
    if (!handle) return;
    const token = await getToken();
    if (!token) return;
    const res = await api.privacy.activateRoom(roomId, handle, token);
    if (res.error) {
      setNotice({ ok: false, text: res.error });
      return;
    }
    setNotice({ ok: true, text: `Activated "${res.data?.name ?? 'room'}" on /u/${handle}.` });
    void loadAll();
  };

  const handleCreateKey = async () => {
    const label = newKeyLabel.trim();
    if (!label) return;
    const token = await getToken();
    if (!token) return;
    setBusy(true);
    setNotice(null);
    const res = await api.privacy.createApiKey({ label, scopes: ['read:twin', 'chat:twin'] }, token);
    setBusy(false);
    if (res.error) {
      setNotice({ ok: false, text: res.error });
      return;
    }
    if (res.data) {
      setRevealedKey(res.data.api_key);
      setNewKeyLabel('');
      void loadAll();
    }
  };

  const handleRevokeKey = async (keyId: string) => {
    const token = await getToken();
    if (!token) return;
    await api.privacy.revokeApiKey(keyId, token);
    void loadAll();
  };

  const handleDeleteRoom = async (roomId: string) => {
    const token = await getToken();
    if (!token || !handle) return;
    await api.privacy.deleteRoom(roomId, handle, token);
    void loadAll();
  };

  const origin = typeof window !== 'undefined' ? window.location.origin : 'https://parame.harshalsp.com';
  const embedSnippet = handle
    ? `<script src="${origin}/widget.js" data-twin="${handle}" data-domain="${origin}" async></script>`
    : '';

  return (
    <div className="flex min-h-screen flex-col bg-void text-ink-primary lg:flex-row">
      <Sidebar active="devices" handle={handle || null} email={user?.email ?? null} />
      <main className="mx-auto w-full max-w-6xl flex-1 space-y-6 p-4 md:p-8">
        <div className="border-b border-hairline pb-5">
          <p className="caliper-label mb-1">Devices &amp; Integrations</p>
          <h1 className="text-2xl font-semibold tracking-tight">Paired Phones, Room Backdrops &amp; Keys</h1>
          <p className="mt-1 text-sm text-ink-secondary">
            Pair the standalone ParaMe Capture Android APK via QR code to unlock cloud builds and multi-device Twin Closet sync.
          </p>
        </div>

        {notice && (
          <div className={`rounded-[10px] border px-4 py-3 text-sm ${notice.ok ? 'border-state-live/40 bg-well text-ink-primary' : 'border-state-error/40 bg-well text-state-error'}`}>
            {notice.text}{' '}
            {!notice.ok && notice.text.toLowerCase().includes('upgrade') && (
              <Link href="/dashboard/billing" className="underline text-signal">View plans</Link>
            )}
          </div>
        )}

        <div className="grid gap-6 lg:grid-cols-2">
          <div>
            {handle ? (
              <QrPairCard handle={handle} getToken={getToken} />
            ) : (
              <Card>
                <CardHeader>
                  <CardTitle className="text-base">Create a Persona First</CardTitle>
                  <CardDescription>Complete onboarding to generate a QR pairing code for your phone.</CardDescription>
                </CardHeader>
              </Card>
            )}
          </div>

          <Card>
            <CardHeader>
              <CardTitle className="flex items-center gap-2 text-base">
                <Smartphone className="h-4 w-4 text-signal" />
                Paired Android Devices
              </CardTitle>
              <CardDescription>Durable Postgres-backed revocable device tokens stored as SHA-256 hashes.</CardDescription>
            </CardHeader>
            <CardContent className="space-y-2">
              {loading ? (
                <div className="flex items-center gap-2 text-xs text-ink-muted">
                  <Loader2 className="h-3.5 w-3.5 animate-spin" /> Loading devices…
                </div>
              ) : devices.length === 0 ? (
                <p className="text-xs text-ink-muted">No paired phones yet. Scan the QR code from ParaMe Capture.</p>
              ) : (
                devices.map((d) => (
                  <div
                    key={d.device_id}
                    className="flex items-center justify-between rounded-[8px] border border-hairline bg-well px-3 py-2.5 text-xs"
                  >
                    <div>
                      <div className="font-medium text-ink-primary">{d.device_name}</div>
                      <div className="font-mono text-[10px] text-ink-muted">@{d.handle}</div>
                    </div>
                    <div className="flex items-center gap-2">
                      <Badge variant={d.revoked ? 'secondary' : 'success'}>
                        {d.revoked ? 'Revoked' : 'Active'}
                      </Badge>
                      {!d.revoked && (
                        <Button size="sm" variant="ghost" onClick={() => void handleRevokeDevice(d.device_id)}>
                          Revoke
                        </Button>
                      )}
                    </div>
                  </div>
                ))
              )}
            </CardContent>
          </Card>
        </div>

        <Card>
          <CardHeader>
            <CardTitle className="flex items-center gap-2 text-base">
              <Box className="h-4 w-4 text-oxide" />
              Scanned .sog / .spz Room Backdrops
            </CardTitle>
            <CardDescription>
              Upload your real 3DGS room environments linked to TwinSceneConfig.splatUrl on /u/{handle || 'handle'}.
            </CardDescription>
          </CardHeader>
          <CardContent className="space-y-4">
            <div className="flex flex-wrap items-center gap-2">
              <label htmlFor="devices-room-name" className="sr-only">
                Room name
              </label>
              <Input
                id="devices-room-name"
                aria-label="Room name"
                placeholder="Room name (e.g. Warm Loft)"
                value={roomName}
                onChange={(e) => setRoomName(e.target.value)}
                className="max-w-xs"
              />
              <input
                type="file"
                accept=".sog,.spz"
                aria-label="Choose .sog or .spz room splat file"
                onChange={(e) => setRoomFile(e.target.files?.[0] ?? null)}
                className="text-xs text-ink-secondary file:mr-3 file:rounded-[6px] file:border file:border-hairline file:bg-well file:px-3 file:py-1.5 file:text-xs file:text-ink-primary"
              />
              <Button disabled={uploadingRoom || !roomFile || !handle} onClick={() => void handleUploadRoom()}>
                {uploadingRoom ? <Loader2 className="mr-1.5 h-3.5 w-3.5 animate-spin" /> : <Upload className="mr-1.5 h-3.5 w-3.5" />}
                Upload Room
              </Button>
            </div>
            {rooms.length === 0 ? (
              <p className="text-xs text-ink-muted">
                No custom rooms uploaded yet. Scan a room in ParaMe Capture or upload a .sog/.spz file above.
              </p>
            ) : (
              <div className="space-y-2">
                {rooms.map((rm) => (
                  <div key={rm.id} className="flex items-center justify-between rounded-[8px] border border-hairline bg-well px-3 py-2.5 text-xs">
                    <div>
                      <div className="font-medium text-ink-primary">{rm.name}</div>
                      <div className="font-mono text-[10px] uppercase text-ink-muted">
                        .{rm.format} · {(rm.size_bytes / 1_048_576).toFixed(2)} MB
                      </div>
                    </div>
                    <div className="flex items-center gap-2">
                      {rm.is_active ? (
                        <Badge variant="success">Active</Badge>
                      ) : (
                        <Button size="sm" variant="ghost" onClick={() => void handleActivateRoom(rm.id)}>
                          Activate
                        </Button>
                      )}
                      <Button size="sm" variant="ghost" onClick={() => void handleDeleteRoom(rm.id)} aria-label={`Delete ${rm.name}`}>
                        <Trash2 className="h-3.5 w-3.5" />
                      </Button>
                    </div>
                  </div>
                ))}
              </div>
            )}
          </CardContent>
        </Card>

        {handle && (
          <Card>
            <CardHeader>
              <CardTitle className="flex items-center gap-2 text-base">
                <Code2 className="h-4 w-4 text-state-live" />
                Embeddable Floating Twin Widget
              </CardTitle>
              <CardDescription>Drop this script onto any website, portfolio, or Notion embed.</CardDescription>
            </CardHeader>
            <CardContent className="flex flex-wrap items-center justify-between gap-3 bg-well/80 p-3 mx-6 mb-6 rounded-[8px]">
              <code className="break-all font-mono text-[11px] text-ink-primary">{embedSnippet}</code>
              <Button
                size="sm"
                variant="ghost"
                onClick={() => {
                  void navigator.clipboard?.writeText(embedSnippet);
                  setEmbedCopied(true);
                  window.setTimeout(() => setEmbedCopied(false), 1800);
                }}
              >
                {embedCopied ? <Check className="mr-1 h-3.5 w-3.5 text-state-live" /> : <Copy className="mr-1 h-3.5 w-3.5" />}
                {embedCopied ? 'Copied' : 'Copy'}
              </Button>
            </CardContent>
          </Card>
        )}

        {studioMode === 'pro' ? (
          <Card>
            <CardHeader>
              <CardTitle className="flex items-center gap-2 text-base">
                <KeyRound className="h-4 w-4 text-signal" />
                Developer API Keys (Pro Studio)
              </CardTitle>
              <CardDescription>Scoped SHA-256-hashed keys (<code className="font-mono text-ink-primary">pmk_…</code>) shown only once at creation and enforced on every request.</CardDescription>
            </CardHeader>
            <CardContent className="space-y-4">
              <div className="flex gap-2">
                <label htmlFor="devices-key-label" className="sr-only">
                  Key label
                </label>
                <Input
                  id="devices-key-label"
                  aria-label="Key label"
                  placeholder="Key label (e.g. OBS Virtual Webcam)"
                  value={newKeyLabel}
                  onChange={(e) => setNewKeyLabel(e.target.value)}
                />
                <Button disabled={busy || !newKeyLabel.trim()} onClick={() => void handleCreateKey()}>
                  {busy ? <Loader2 className="mr-1.5 h-3.5 w-3.5 animate-spin" /> : null}
                  Generate Key
                </Button>
              </div>
              {revealedKey && (
                <div className="flex items-center justify-between gap-3 rounded-[8px] border border-state-live/40 bg-well p-3 font-mono text-xs">
                  <code className="truncate text-state-live">{revealedKey}</code>
                  <Button
                    size="sm"
                    variant="ghost"
                    onClick={() => void navigator.clipboard?.writeText(revealedKey)}
                  >
                    <Copy className="mr-1 h-3 w-3" /> Copy
                  </Button>
                </div>
              )}
              <div className="space-y-2">
                {apiKeys.map((k) => (
                  <div key={k.id} className="flex items-center justify-between rounded-[8px] border border-hairline bg-well px-3 py-2 text-xs">
                    <div>
                      <span className="font-medium text-ink-primary">{k.label}</span>
                      <span className="ml-2 font-mono text-[10px] text-ink-muted">{k.key_prefix}…</span>
                    </div>
                    <Button size="sm" variant="ghost" onClick={() => void handleRevokeKey(k.id)}>
                      Revoke
                    </Button>
                  </div>
                ))}
                {apiKeys.length === 0 && (
                  <p className="text-xs text-ink-muted">No active API keys.</p>
                )}
              </div>
            </CardContent>
          </Card>
        ) : (
          <Card className="border-dashed">
            <CardContent className="py-5 text-xs text-ink-secondary">
              Switch to <span className="font-mono uppercase text-signal">Pro</span> in the sidebar to manage developer API keys, Live Link ports, and webhook integrations.
            </CardContent>
          </Card>
        )}
      </main>
    </div>
  );
}
